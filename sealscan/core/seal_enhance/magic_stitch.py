# -*- coding: utf-8 -*-
"""印章区"独立增强 → 整页增强 → 无缝拼接"功能模块（默认滤镜：魔法增强）。

sealscan 需求映射
----------------
1. 调用 V3 版"裁剪印章及周边文字"（:func:`roi.plan_crop` / :func:`roi.take`）裁剪；
2. 只对裁剪块做魔法增强；
3. 同时对整页做魔法增强；
4. 两者拼回一张完整文档，硬约束：**纸张颜色一致、黑字颜色一致、无矩形色差**。

色差从哪来、怎么消
------------------
魔法增强的第一步 flatten 是"除以图内估计的背景光斑"，背景估计依赖整图统计——
同一块纸放在整页里和放在小裁剪块里，估出的光斑不同，输出纸色就不同，直接贴回
必有矩形色差。本模块两步消掉它：

  ① **纸/墨两点配准**（:func:`match_tone`）：在接缝两侧（框外 ring 带、框内同宽
     边带）统计纸色与墨色的中位数，对裁剪块做每通道线性映射 ``gain·x+offset``，
     让纸色、墨色与整页增强图在接缝处一致；
  ② **text_guard 贴回**（:func:`roi.put`）：文字像素保留整页增强图的原值，一个
     像素都不动，羽化只发生在纸上——黑字颜色一致天然成立。

滤镜外接：``enhancer`` 签名 ``f(bgr)->bgr``，默认加载 sealscan 的"魔法增强"
（``three_filters.ModeMagicColor``），可整体替换为其他滤镜，本模块不感知。
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from . import color
from . import roi
from . import seal as seal_mod
from . import _magic_cache

__all__ = [
    "StitchParams",
    "load_magic_filter",
    "match_tone",
    "stitch",
    "seam_report_post",
]

#: sealscan 项目根目录（三滤镜实现版所在处），可用环境变量覆盖。
#: 默认从当前文件位置推导，避免把开发机绝对路径带进公开仓库。
_DEFAULT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
DEFAULT_SEALSCAN_ROOT = os.environ.get("SEALSCAN_ROOT", _DEFAULT_ROOT)

Enhancer = Callable[[np.ndarray], np.ndarray]


# --------------------------------------------------------------------------- #
# 参数
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class StitchParams:
    """拼接参数。裁剪几何参数另走 :class:`roi.CropParams`。"""

    ring_px: int = 24              # 取样环宽度（框外 / 框内同宽边带）
    paper_gray: int = 150          # 纸色初判阈值（低对比区域会自适应放宽）
    ink_gray: int = 110            # 墨色初判阈值
    seal_red_thr: float = 0.30     # 红度高于此值的像素（印章）不参与配准统计
    min_stat_px: int = 150         # 统计样本下限，不足则退回更宽的分位数判据
    gain_clip: Tuple[float, float] = (0.85, 1.20)  # 增益钳位，防止极端拟合改色
    guard_text: bool = True        # True=text_guard 回贴（文字零改动）
    harmonize: bool = True         # False=不配准（用于对比实验）


# --------------------------------------------------------------------------- #
# 魔法增强滤镜加载（sealscan.core.three_filters，BGR 进 BGR 出）
# --------------------------------------------------------------------------- #
_MAGIC_CACHE: dict = {}


def load_magic_filter(sealscan_root: str = DEFAULT_SEALSCAN_ROOT,
                      fast_resize: bool = True) -> Enhancer:
    """加载 sealscan 的"魔法增强"（ModeMagicColor），返回 ``f(bgr)->bgr``。

    只读引用 sealscan 项目，不做任何集成/修改；root 里找不到时抛 ImportError，
    调用方可以自行传 ``enhancer`` 换滤镜。

    ``fast_resize``
    ----------------
    True（默认）：**滤镜数值等价、速度快 3~4 倍**的实现——把
    ``imaging_compat`` 里那两个"稠密权重矩阵 + float64"的重采样换成

        * 下采样：``cv2.resize(INTER_AREA)``（= 面积平均，与原 Box 同义）
        * 上采样：``cv2.resize(INTER_LINEAR_EXACT)``（整数权重双线性，无 5bit 定点损失）
        * 逐像素除法/混合：float32（原 float64；8bit 输入下差别 <1 个灰阶）

    实测（2096×3073，6.4MP）：单次 flatten 1633 ms → 363 ms；输出与 float64 原版
    最大差 1 个灰阶、均值 0.039、PSNR 62 dB。仓库内 ``_exp_resize.py`` 有完整对照。
    False：逐位复现原项目 ``three_filters.process``（排障/对拍用，慢 3~4 倍）。

    环境变量 ``SEAL_ENHANCE_FAST_RESIZE=0`` 可全局关掉 fast 路径。
    """
    key = "enhancer_fast" if fast_resize else "enhancer_exact"
    if fast_resize and os.environ.get("SEAL_ENHANCE_FAST_RESIZE", "1") == "0":
        fast_resize = False
        key = "enhancer_exact"
    if key in _MAGIC_CACHE:
        return _MAGIC_CACHE[key]

    root = os.path.abspath(sealscan_root)
    if not os.path.isdir(os.path.join(root, "sealscan", "core")):
        raise ImportError(f"找不到 sealscan 项目: {root}")
    if root not in sys.path:
        sys.path.insert(0, root)

    from sealscan.core import three_filters  # 延迟导入，保持模块轻量
    from sealscan.core import imaging_compat as _ic

    opts = three_filters.default_options()
    opts.filter_mode = three_filters.ModeMagicColor  # 1：去阴影(0.5)+饱和度20+对比度15

    # 预热：原项目首次构建 256³ 饱和度查找表要 2.4 s，且只在进程内缓存。
    # 这里把它落盘（见 _magic_cache），第二次启动起直接命中，逐位相同、零副作用。
    try:
        _magic_cache.ensure_sat_lut(_ic, 20.0)
    except Exception:
        pass                                    # 缓存失败不影响滤镜结果

    if fast_resize:
        strength = 0.5 + float(opts.shadow_removal_strength) / 100.0
        strength = min(1.5, strength)
        sat = 20.0
        contrast = 15 + float(opts.contrast_enhance) * 0.5

        def enhancer(bgr: np.ndarray) -> np.ndarray:
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            h, w = rgb.shape[:2]
            scale = 400.0 / float(w)
            if scale > 1.0:
                scale = 1.0
            sw, sh = int(float(w) * scale), int(float(h) * scale)
            small = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA)
            bg = cv2.resize(_ic.blur(small, 25.0), (w, h),
                            interpolation=cv2.INTER_LINEAR_EXACT)
            s = rgb.astype(np.float32)
            b = np.maximum(bg.astype(np.float32), 1.0)
            val = s / b
            val *= np.float32(255.0)
            val *= np.float32(strength)
            val += s * np.float32(1.0 - strength)
            np.clip(val, 0.0, 255.0, out=val)
            res = val.astype(np.uint8)          # 截断取整，与原版 uint8(clamp()) 一致
            res = _ic.adjust_saturation(res, sat)
            res = _ic.adjust_contrast(res, contrast)
            return cv2.cvtColor(res, cv2.COLOR_RGB2BGR)
    else:
        def enhancer(bgr: np.ndarray) -> np.ndarray:
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            out = three_filters.process(rgb, opts)
            return cv2.cvtColor(out, cv2.COLOR_RGB2BGR)

    _MAGIC_CACHE[key] = enhancer
    return enhancer


# --------------------------------------------------------------------------- #
# 纸/墨两点配准
# --------------------------------------------------------------------------- #
def _tone_masks(img_bgr: np.ndarray, p: StitchParams) -> Tuple[np.ndarray, np.ndarray]:
    """纸/墨/红三分掩膜。阈值跟着区域分位数走，适配欠曝手机照。"""
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    red = color.redness_map(img_bgr)
    non_red = red < p.seal_red_thr

    g = gray[non_red] if non_red.any() else gray.ravel()
    paper_thr = max(120, int(np.percentile(g, 60)))
    ink_thr = min(p.ink_gray, max(40, int(np.percentile(g, 12))))
    paper = (gray >= paper_thr) & non_red
    ink = (gray <= ink_thr) & non_red
    return paper, ink


def _band_paper_median(bgr: np.ndarray, sl, seal_red_thr: float,
                       min_px: int = 40) -> Optional[np.ndarray]:
    """薄带内的纸色中位数（逐通道）。

    与"整图掩膜 + ``_median``"取到的像素集合完全相同（薄带 == 原先的全图 bool
    掩膜），灰度/红度都是逐像素算子，切片上的值与原图一致，故中位数逐位相同；
    但只在这条 3px 带上算，6MP 图上单次从 ~80 ms 降到 ~4 ms。
    """
    sub = bgr[sl]
    if sub.size == 0:
        return None
    gray = cv2.cvtColor(sub, cv2.COLOR_BGR2GRAY)
    non_red = color.redness_map(sub) < seal_red_thr
    g = gray[non_red]
    if g.size < min_px:
        return None
    thr = max(120, int(np.percentile(g, 60)))
    m = non_red & (gray >= thr)
    if int(np.count_nonzero(m)) < min_px:
        return None
    return np.median(sub[m].reshape(-1, 3), axis=0).astype(np.float32)


def _median(img_bgr: np.ndarray, mask: np.ndarray,
            min_px: int) -> Optional[np.ndarray]:
    """掩膜内逐通道中位数（稳健统计）；样本不足返回 None。"""
    n = int(np.count_nonzero(mask))
    if n < min_px:
        return None
    return np.median(img_bgr[mask].reshape(-1, 3), axis=0).astype(np.float32)


def match_tone(patch_enh: np.ndarray, page_enh: np.ndarray,
               plan: roi.CropPlan, params: StitchParams | None = None,
               ) -> Tuple[np.ndarray, dict]:
    """把增强后裁剪块的纸面色调校准到增强后整页（消除矩形色差）。

    关键观察：patch 和整页是**同一批像素的两种增强结果**，框内每个纸像素在
    ``page_enh`` 里都有严格对应的参照值——不需要跨区域比对统计量，直接在框内
    纸像素上拟合**逐通道残差平面** ``res(x,y) = c + ax·x/W + ay·y/H``（稳健
    最小二乘，两轮裁剪离群点），把平面加回 patch。

    * 只做**加性**校正 → 局部对比度、印章保真度一点不动；
    * 平面吸收的是常量偏移 + 线性渐变，正是 flatten 对整页/小 patch 背景估计
      不同造成的两类误差；
    * 纸像素足够多时拟合平面；不足时退回框内外纸中位数的常量偏移；
    * 文字一致性不靠这里——text_guard 回贴天然保证。
    """
    p = params or StitchParams()
    x0, y0, x1, y1 = plan.x0, plan.y0, plan.x1, plan.y1
    ref = page_enh[y0:y1, x0:x1]

    # 纸掩膜：两侧都判定为"纸"才参与（同一像素、同一内容，无配准问题）
    paper_ref, _ = _tone_masks(ref, p)
    paper_src, _ = _tone_masks(patch_enh, p)
    sel = paper_ref & paper_src
    h, w = patch_enh.shape[:2]

    def _plane_fit(sel_mask: np.ndarray) -> Tuple[Optional[np.ndarray], dict]:
        ys, xs = np.nonzero(sel_mask[::2, ::2])
        ys, xs = ys * 2, xs * 2
        n = xs.size
        if n < max(p.min_stat_px, 30):
            return None, {}
        X = np.stack([np.ones(n, np.float32),
                      xs.astype(np.float32) / max(w, 1),
                      ys.astype(np.float32) / max(h, 1)], axis=1)
        D = (ref[ys, xs].astype(np.float32) - patch_enh[ys, xs].astype(np.float32))
        keep = np.ones(n, bool)
        for _ in range(2):                       # 稳健：两轮裁剪离群点
            coef, *_ = np.linalg.lstsq(X[keep], D[keep], rcond=None)
            res = X @ coef - D
            mad = np.median(np.abs(res[keep] - np.median(res[keep]))) + 1e-6
            keep = np.max(np.abs(res), axis=1) < max(2.5 * 1.4826 * mad, 2.0)
        res_after = float(np.sqrt(np.mean(np.square((X @ coef - D)[keep]))))
        res_before = float(np.sqrt(np.mean(np.square(D[keep]))))
        return coef, {"n_px": int(n), "rms_before": round(res_before, 2),
                      "rms_after": round(res_after, 2)}

    coef, info = _plane_fit(sel)
    if coef is not None:
        yy = np.arange(h, dtype=np.float32)[:, None] / max(h, 1)
        xx = np.arange(w, dtype=np.float32)[None, :] / max(w, 1)
        plane = (coef[0][None, None, :]
                 + coef[1][None, None, :] * xx[..., None]
                 + coef[2][None, None, :] * yy[..., None])
        np.clip(plane, -40.0, 40.0, out=plane)  # 防极端拟合改色
        fixed = np.clip(patch_enh.astype(np.float32) + plane, 0, 255).astype(np.uint8)
        stats = {"mode": "plane",
                 "offset": [round(float(v), 2) for v in coef[0]],
                 "tilt_x": [round(float(v), 2) for v in coef[1]],
                 "tilt_y": [round(float(v), 2) for v in coef[2]],
                 **info}
        return fixed, stats

    # 退化情形：框内纸像素太少，用框内/框外纸中位数做常量偏移
    ring_px = int(p.ring_px)
    H, W = page_enh.shape[:2]
    rx0, ry0 = max(0, x0 - ring_px), max(0, y0 - ring_px)
    rx1, ry1 = min(W, x1 + ring_px), min(H, y1 + ring_px)
    ring = page_enh[ry0:ry1, rx0:rx1]
    ring_paper, _ = _tone_masks(ring, p)
    inner = np.zeros(ring.shape[:2], bool)
    inner[max(0, y0 - ry0):max(0, y1 - ry0), max(0, x0 - rx0):max(0, x1 - rx0)] = True
    tgt = _median(ring, ring_paper & ~inner, p.min_stat_px)
    src = _median(patch_enh, paper_src, p.min_stat_px)
    if tgt is None or src is None:
        return patch_enh, {"mode": "none"}
    off = np.clip(tgt - src, -40.0, 40.0).astype(np.float32)
    fixed = np.clip(patch_enh.astype(np.float32) + off, 0, 255).astype(np.uint8)
    return fixed, {"mode": "offset",
                   "offset": [round(float(v), 2) for v in off]}


# --------------------------------------------------------------------------- #
# 拼接主流程
# --------------------------------------------------------------------------- #
def stitch(page_bgr: np.ndarray, seals: Optional[Sequence] = None,
           enhancer: Optional[Enhancer] = None,
           params: StitchParams | None = None,
           crop_params: roi.CropParams | None = None,
           report: bool = True,
           plans: Optional[Sequence[roi.CropPlan]] = None,
           page_enh: Optional[np.ndarray] = None,
           ) -> Tuple[np.ndarray, List[dict]]:
    """裁剪 → 双路魔法增强 → 配准 → 无缝拼接。

    * ``seals``：印章几何（SealCircle / (cx,cy,r) / (x,y,w,h) 均可）；
      None 时用 :func:`seal_mod.detect_seals` 自动检测；
    * ``enhancer``：``f(bgr)->bgr``，默认 :func:`load_magic_filter`（魔法增强）；
    * ``report``：False 时跳过 :func:`seam_report_post`（每枚章 0.3~0.35 s，
      6MP 两枚章约 0.65 s）。报告只用于**自检/回归**，不参与像素，
      返回的列表里只保留 ``seal / rect / tone / warnings``，输出图逐位不变。
    * ``plans`` / ``page_enh``：集成层的可选优化参数。调用方已经算好
      :func:`roi.plan_crop` 或整页增强图时传入，避免重复计算；两者长度/形状
      不匹配时自动忽略，行为与不传一致。
    * 返回 ``(完整文档, 每枚章的报告列表)``。
    """
    p = params or StitchParams()
    cp = crop_params or roi.CropParams()
    enh = enhancer or load_magic_filter()

    if page_enh is None:
        page_enh = enh(page_bgr)                   # 整页魔法增强（一次）
    if seals is None:
        seals = seal_mod.detect_seals(page_bgr)
    if plans is not None and len(plans) != len(seals):
        plans = None

    # 墨掩膜 / 字形掩膜整页各算一次即可：plan_crop / take / put 原本每枚章各算一遍
    # （全图 redness + 自适应阈值 + 长核开运算），N 枚章就是 N 倍开销。
    # 注意 put 回贴用的是**增强后**的整页，掩膜必须在那张图上重算一次，不能复用。
    red = color.redness_map(page_bgr)
    ink = roi.text_ink_mask(page_bgr, cp, red=red)
    gink = roi.glyph_ink_mask(roi.text_ink_mask(page_bgr, cp, wide=True, red=red))
    gink_enh = roi.glyph_ink_mask(roi.text_ink_mask(page_enh, cp, wide=True))

    out = page_enh.copy()
    reports: List[dict] = []
    for k, cand in enumerate(seals, start=1):
        if plans is not None:
            plan = plans[k - 1]
        else:
            plan = roi.plan_crop(page_bgr, cand, cp, ink=ink, gink=gink)   # V3 裁剪计划
        patch = roi.take(page_bgr, plan, params=cp, gink=gink)  # 残片已擦成纸色
        patch_enh = enh(patch)                     # 裁剪块单独魔法增强

        if p.harmonize:
            patch_fix, tone = match_tone(patch_enh, page_enh, plan, p)
        else:
            patch_fix, tone = patch_enh, {"mode": "off"}

        mode = "text_guard" if p.guard_text else "ink_safe"
        out = roi.put(out, patch_fix, plan, mode=mode, params=cp, gink=gink_enh)

        rep = seam_report_post(out, page_enh, plan, p, crop_params=cp) if report else {}
        rep.update({
            "seal": k,
            "rect": list(plan.rect),
            "tone": tone,
            "warnings": list(plan.warnings),
        })
        reports.append(rep)

    return out, reports


# --------------------------------------------------------------------------- #
# 拼接质量评估
# --------------------------------------------------------------------------- #
def seam_report_post(final_bgr: np.ndarray, ref_bgr: np.ndarray,
                     plan: roi.CropPlan, params: StitchParams | None = None,
                     band: int = 6, crop_params: roi.CropParams | None = None,
                     ) -> dict:
    """拼接后的接缝质量。

    * ``paper_step``：**边界线两侧紧贴的纸色阶跃**（内侧 3px 带 vs 外侧 3px 带
      各自纸像素中位数之差）。这才是"矩形色差"的直接度量——用内外两片大区域
      的中位数差会被页面本身的光照渐变污染（纸本来就有渐变时，完美拼接也能量
      出"色差"）；理想 0，验收线 ≤ 3。
    * ``text_mismatch_px``：框内文字像素相对整页增强图被改动的数量
      （text_guard 下应为 0）。

    性能（只检一遍）
    ----------------
    判据只用到**紧贴框线的 3px 薄带**，所以灰度/红度也只在薄带上算：一页
    6MP 图从"整页 cvtColor + 整页 redness_map + 8 张整图 bool 掩膜 + 8 次整图
    花式索引"降到 8 个 3px 薄带的小算子，两枚章 0.65 s → 0.03 s。
    取到的像素集合与整页版完全相同（薄带 ≡ 原先的全图掩膜），中位数/分位数
    因此**逐位相同**，报告数值不变。
    """
    p = params or StitchParams()
    cp = crop_params or roi.CropParams()
    H, W = final_bgr.shape[:2]
    x0, y0, x1, y1 = plan.x0, plan.y0, plan.x1, plan.y1
    t = max(2, min(int(band), 3))     # 紧贴边界取 3px 带

    diffs = []
    for side in ("left", "right", "top", "bottom"):
        if side == "left" and x0 == 0:
            continue
        if side == "right" and x1 == W:
            continue
        if side == "top" and y0 == 0:
            continue
        if side == "bottom" and y1 == H:
            continue
        if side == "left":
            inn_sl, out_sl = (slice(y0, y1), slice(x0, x0 + t)), (slice(y0, y1), slice(x0 - t, x0))
        elif side == "right":
            inn_sl, out_sl = (slice(y0, y1), slice(x1 - t, x1)), (slice(y0, y1), slice(x1, x1 + t))
        elif side == "top":
            inn_sl, out_sl = (slice(y0, y0 + t), slice(x0, x1)), (slice(y0 - t, y0), slice(x0, x1))
        else:
            inn_sl, out_sl = (slice(y1 - t, y1), slice(x0, x1)), (slice(y1, y1 + t), slice(x0, x1))
        pi = _band_paper_median(final_bgr, inn_sl, p.seal_red_thr)
        po = _band_paper_median(final_bgr, out_sl, p.seal_red_thr)
        if pi is not None and po is not None:
            diffs.append((pi - po).astype(np.float32))

    if diffs:
        step = np.median(np.stack(diffs), axis=0)
        paper_step = [round(float(v), 2) for v in step]
        paper_step_max = round(float(np.max(np.abs(step))), 2)
    else:
        paper_step, paper_step_max = None, None

    # 文字一致性：框内文字像素是否与整页增强图逐像素相同
    ref_sub = ref_bgr[y0:y1, x0:x1]
    fin_sub = final_bgr[y0:y1, x0:x1]
    wide = roi.text_ink_mask(ref_sub, cp, wide=True) > 0
    text_mismatch = int(np.count_nonzero(wide & np.any(ref_sub != fin_sub, axis=2)))

    return {
        "paper_step": paper_step,
        "paper_step_max": paper_step_max,
        "text_mismatch_px": text_mismatch,
    }
