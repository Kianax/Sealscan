# -*- coding: utf-8 -*-
"""sealscan 滤镜适配层 ——「印章增强·纯白版」（注册表 kind="seal_stitch"）。

流水线（顺序即算法，与 demo_white_stitch 验证版逐序一致，不可换序）：

    检测印章 → V3 裁剪(不切字) → 双路魔法增强（整页一次 + 每个裁剪块）
    → 残差平面配准（消矩形色差） → text_guard 拼接（文字像素零改动）
    → 整页纯白化（印章浓淡自动分级换档，淡章保护）

通道契约（集成边界，出了本文件就是 RGB 世界）：
  * sealscan 全项目（filters / GUI / three_filters）：**RGB uint8**；
  * seal_enhance 包内（roi / magic_stitch / whiten / seal / color）：**BGR uint8**
    （cv2 惯例，与算法验证时的口径一致）；
  * RGB↔BGR 转换只发生在本文件出入口各一次，包内不做任何转换。

行为保证：
  * 不修改入参（撤销栈安全），返回与入参同形状同 dtype 的新数组；
  * 未检出印章时退化为「整页魔法增强 + 纯白化」，不会报错、不会空转输出原图；
  * 无外部状态、无随机源，同输入必得同输出（可逐像素对拍）。

已知取舍（与研究验收口径一致，改动前先看 docs/HANDOFF_印章增强拼接纯白版.md）：
  * **不做边缘背景清理**（clean_edge=False）：研究样本全部在未清理整图上验收，
    加清理反而对不上；纸张以外深色背景会被白化是"扫描件白底化"的预期行为；
  * **适用对象是"已裁剪的文档页"**：整页拍照（带桌面/暖色背景）时，背景纹理可能
    被误检成章，应先用「自动框选 / 手动框选」裁出纸张再用本滤镜；
  * 裁剪框重叠的章只处理先检出的一枚（防同区域二次贴回，见 _drop_overlapping）；
  * 最多处理 MAX_SEALS 枚章（防病态输入拖垮批量）。
"""

from __future__ import annotations

from typing import Optional, Tuple

import cv2
import numpy as np

from .. import _par
from .. import three_filters
from . import magic_stitch
from . import _magic_cache
from . import roi as roi_mod
from . import seal as seal_mod
from . import whiten as whiten_mod

__all__ = ["MAX_SEALS", "SEAL_SHARPEN", "apply", "apply_whiten_only",
           "run_full", "run_whiten_only"]

#: 一页最多处理的印章数（防病态输入；正常文档极少超过 4 枚）
MAX_SEALS = 4

#: 两枚章的裁剪框重叠超过较小者的这个比例时，后到的一枚跳过（防同一区域二次贴回）
OVERLAP_SKIP_FRAC = 0.5

#: 章内边缘锐化的生产强度。交接包默认 0（向后兼容），集成层按整页推荐值开 1.0：
#: 压窄白化后的浅红杂边、章内小字更利；极淡单章如出现浅笔画被吃，可降到 0.6。
SEAL_SHARPEN = 1.0


#: 魔法增强滤镜（BGR 进 BGR 出）。集成在包内，直接用相对导入，
#: 不再走 magic_stitch 的 SEALSCAN_ROOT / sys.path 回退路径。
_ENHANCER = None


def get_enhancer():
    """返回 ``f(bgr)->bgr`` 的魔法增强（ModeMagicColor），进程内缓存一份。"""
    global _ENHANCER
    if _ENHANCER is None:
        opts = three_filters.default_options()
        opts.filter_mode = three_filters.ModeMagicColor

        # 新版集成交接包附带磁盘缓存：把 256³ 饱和度表落到 %TEMP%，
        # 二次启动直接复用，避免每次进程首次滤镜都重建 2.4s。失败静默退回现场构建。
        try:
            _magic_cache.ensure_sat_lut(three_filters.ic, 20.0)
        except Exception:
            pass

        def enhancer(bgr: np.ndarray) -> np.ndarray:
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            out = three_filters.process(rgb, opts)
            return cv2.cvtColor(out, cv2.COLOR_RGB2BGR)

        _ENHANCER = enhancer
    return _ENHANCER


def _check_rgb(rgb: np.ndarray) -> None:
    if rgb is None:
        raise ValueError("没有可处理的图像")
    if not isinstance(rgb, np.ndarray):
        raise ValueError("输入必须是 numpy 数组，收到 %s" % type(rgb).__name__)
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("输入必须是 (H, W, 3) 的 RGB 数组，收到 %s" % (rgb.shape,))
    if rgb.dtype != np.uint8:
        raise ValueError("输入必须是 uint8，收到 %s" % rgb.dtype)


def _whiten_params():
    """本项目的纯白化生产参数（新包默认值 + 章内锐化 + 纸边缝隙填白）。

    纸边填白（``edge_fill``）治的是"透视裁剪走直线、纸边本身是弯的/斜的"：
    直线外侧会露一条桌面、阴影或缝，纯白化只在纸面内推白，这条边就留成深色。
    放到纯白化最后一步做，此时纸面已是 255，"第一个连续纸面像素"判据最干净。
    """
    return whiten_mod.WhitenParams(seal_sharpen=SEAL_SHARPEN, edge_fill=True)


def _drop_overlapping(bgr: np.ndarray, cands, frac: float = OVERLAP_SKIP_FRAC):
    """集成层防重叠：裁剪框压盖时只保留先检出的一枚。

    为什么在集成层做：多枚章顺序拼接时，同一块区域被两枚章各贴回一次，第二枚
    的 text_guard 掩膜是在"已被第一枚改过"的图上重算的，边界处可能与基准掩膜
    漂移，导致文字像素被改动（真实复现：整页照片的背景误检章互相压盖时
    text_mismatch 上千像素）。研究验收集上各章裁剪框互不重叠，本守卫零行为差异。

    返回 ``(保留的候选, 对应裁剪计划)``——裁剪计划直接交给 :func:`magic_stitch.stitch`
    复用，省掉它在拼接阶段对同一批章再算一遍（每章约 0.6s / 6.4MP）。
    """
    kept = []
    plans = []
    rects = []          # (x0, y0, x1, y1, area)
    for c in cands:
        plan = roi_mod.plan_crop(bgr, c)
        x0, y0, x1, y1 = plan.x0, plan.y0, plan.x1, plan.y1
        area = max(1, (x1 - x0) * (y1 - y0))
        drop = False
        for rx0, ry0, rx1, ry1, rarea in rects:
            ox = max(0, min(x1, rx1) - max(x0, rx0))
            oy = max(0, min(y1, ry1) - max(y0, ry0))
            if ox * oy > frac * min(area, rarea):
                drop = True
                break
        if not drop:
            kept.append(c)
            plans.append(plan)
            rects.append((x0, y0, x1, y1, area))
    return kept, plans


def run_full(rgb: np.ndarray
             ) -> Tuple[np.ndarray, dict]:
    """跑完整条流水线，返回 ``(输出 RGB, 报告)``。

    报告含：检出章数、每枚章的接缝阶跃/文字改动（拼接质量）、纯白化档位与
    白占比等（来自 seam_report_post / whiten 的 report），供调参与回归用。

    并发安排（都不改变任何数值，只把互不依赖的纯函数同时算）：
      * 整页魔法增强 ∥ 印章检测——两者都只读入参图；
      * 裁剪计划在防重叠筛选里算一次，拼接阶段直接复用；
      * 各枚章的"裁剪→增强→配准"在 stitch 内部并发。
    """
    _check_rgb(rgb)

    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)          # 入口：唯一一次 RGB→BGR

    enh = get_enhancer()
    page_enh, cands = _par.run_parallel([
        lambda: enh(bgr),
        lambda: seal_mod.detect_seals(bgr)[:MAX_SEALS],
    ])
    cands, plans = _drop_overlapping(bgr, cands)
    stitched, stitch_reps = magic_stitch.stitch(
        bgr, cands or None, enhancer=enh,
        plans=plans or None, page_enh=page_enh)
    # 默认参数启用纸→墨色轴重建 + ink_gain=1.45；SEAL_SHARPEN 再压窄章内浅红边。
    # 要回到旧重建路径，显式传 WhitenParams(adaptive=False, ink_gain=1.45,
    # seal_rebuild=False, seal_sharpen=0.0)；新包部分浮点改写不承诺与 0.3.2 逐位相同。
    white, white_rep = whiten_mod.whiten(stitched, _whiten_params(),
                                         seals=cands or None)
    out = cv2.cvtColor(white, cv2.COLOR_BGR2RGB)        # 出口：唯一一次 BGR→RGB

    report = {
        "seal_count": len(cands),
        "seals": [c for c in stitch_reps],
        "white": white_rep,
    }
    return out, report


def run_whiten_only(rgb: np.ndarray) -> Tuple[np.ndarray, dict]:
    """弱边/背景未裁净时的安全模式：整页增强 + 纯白化，不做印章拼接。

    为什么不直接跑 run_full：弱边外侧可能还有桌面、另一张纸或红色文件夹，
    印章检测会把它们当成章，拼回去就是假章补丁。这里跳过印章检测/拼接，
    只做 page enhance + whiten（``seals=[]``，不做 alpha 重建）；红章仍会被
    whiten 的红度闸门保护，不会被白点吸附吃掉。
    """
    _check_rgb(rgb)

    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    page_enh = get_enhancer()(bgr)
    white, white_rep = whiten_mod.whiten(page_enh, _whiten_params(),
                                         seals=[])
    out = cv2.cvtColor(white, cv2.COLOR_BGR2RGB)
    report = {"seal_count": 0, "seals": [], "white": white_rep,
              "mode": "whiten_only"}
    return out, report


def apply(rgb: np.ndarray) -> np.ndarray:
    """滤镜入口（filters._run 的 kind="seal_stitch" 分支），RGB 进 RGB 出。"""
    out, _rep = run_full(rgb)
    return out


def apply_whiten_only(rgb: np.ndarray) -> np.ndarray:
    """安全模式入口：只增强 + 白化，不拼章。"""
    out, _rep = run_whiten_only(rgb)
    return out
