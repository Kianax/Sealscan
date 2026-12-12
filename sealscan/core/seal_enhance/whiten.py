# -*- coding: utf-8 -*-
"""纯白纸张输出：把魔法增强拼接结果整体拉成"纸面=纯白、红章清晰"的扫描版。

为什么放在拼接之后、整页一次做完
--------------------------------
纯白化是**整页单一变换**：每个像素走同一条流水线，框内框外不存在"两路估计"，
接缝色差不可能被重新引入。若对裁剪块和整页各自白化再拼，两边白点估计的差异
会立刻变成新的矩形色差——所以顺序必须是：裁剪 → 双路增强 → 配准 → 拼接 → **纯白化**。

算法顺序（每张图固定 5 步）
--------------------------
1. **估计逐通道纸面背景场 B(x,y)**（大核闭运算 + 高斯平滑）——吸收阴影、渐晕、
   光照不均；纸面每个角落的 B 都不同，但都是"该处纸应有的亮度"。
2. **背景除法归一** ``I' = I × gain``，``gain = 255 / B``——纸面各处统一向白收敛；
   红章像素只是被轻微整体提亮，R:G:B 通道比值不变 → 章的颜色形状保真，不会被冲掉。
3. **文字保真**：墨芯像素（text_ink_mask）改用**全图统一增益**（纸面增益的中位数），
   黑字不随局部光照起伏，页面各处颜色一致——"黑字一致"从拼接阶段顺延到这里。
4. **白点吸附（红度门控）**：接近白且**不红**的像素平滑吸附到 (255,255,255)，
   消掉背景估计残余颗粒，纸面真正纯白；淡章像素红度高于门槛被保护、不参与吸附
   ——这是"淡章不被拉白冲掉"的关键闸门。
5. **红章提饱和**（可选，默认轻度 1.12×）：只对红度高的像素做饱和增强，观感更清晰；
   与滤镜模块独立，可整体关掉。

已知边界
--------
照片里纸张以外的深色背景（如木桌面）也会被归一变亮——这是"扫描件白底化"的
预期行为；若只想白化纸张区域，可在外围先做页面检测/透视裁剪（sealscan 已有）。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional, Sequence, Tuple

import cv2
import numpy as np

from . import color
from . import roi
from . import redhead as redhead_mod
from . import seal as seal_mod

__all__ = ["WhitenParams", "whiten", "seal_strength", "auto_params", "seal_alpha_map"]


def _smoothstep(x: np.ndarray) -> np.ndarray:
    """s = x²(3-2x)，x 先夹到 [0,1]。

    性能：改成**原地**写法，只产生 1 个临时数组而不是 4 个（6MP 图上少约 460 MB
    内存流量，单次调用 63 ms → 38 ms）。乘法顺序与 ``x * x * (3.0 - 2.0 * x)``
    完全一致（先 x·x，再乘 3-2x），IEEE 逐位相同，实测输出零差异。
    """
    np.clip(x, 0.0, 1.0, out=x)
    t = x * np.float32(-2.0)
    t += np.float32(3.0)
    x *= x
    x *= t
    return x


_GAIN_LUT_CACHE = {}


def _ink_gain_lut(gain: float, lo: float, hi: float) -> np.ndarray:
    """相对纸面亮度（0~255 量化）→ 墨密度增益 s 的 256 级查找表。

    t≈1（纸）时 s≈1（dist≈0，乘了也不动），t 小（墨芯）时 s=gain。
    """
    key = (round(float(gain), 4), round(float(lo), 4), round(float(hi), 4))
    lut = _GAIN_LUT_CACHE.get(key)
    if lut is None:
        x = np.arange(256, dtype=np.float32)
        x *= np.float32(1.0 / 255.0)
        x -= np.float32(lo)
        x *= np.float32(1.0 / max(1e-6, hi - lo))
        dark = np.float32(1.0) - _smoothstep(x)
        lut = np.float32(1.0) + dark * np.float32(gain - 1.0)
        lut = np.ascontiguousarray(lut, dtype=np.float32)
        _GAIN_LUT_CACHE[key] = lut
    return lut


def _hist_median_u8(vals: np.ndarray) -> list:
    """(N,3) uint8 的逐通道中位数，与 ``np.median(vals, axis=0)`` 精确相等。

    报告里的"纸面中位数"要取 500 万个像素的中位数：``np.median`` 会先整块复制
    15MB 再做 introselect，实测 0.15~0.18 s/次。这里用 256 格直方图一次扫过去，
    耗时 ~0.02 s，且按 np.median 的定义（偶数个取中间两个的平均）给出完全相同的值。
    """
    out = []
    for i in range(vals.shape[1]):
        cs = np.cumsum(np.bincount(vals[:, i], minlength=256))
        n = int(cs[-1])
        v0 = int(np.searchsorted(cs, (n - 1) // 2 + 1))
        v1 = int(np.searchsorted(cs, n // 2 + 1))
        out.append((v0 + v1) / 2.0)
    return out


def _hist_median_masked(img_u8: np.ndarray, mask: np.ndarray) -> list:
    """掩膜内逐通道中位数，与 ``_hist_median_u8(img_u8[mask])`` 逐位相同。

    改成 ``cv2.calcHist`` + 掩膜：省掉 ``img[mask]`` 那次 (N,3) 大 gather
    （6MP 纸面 ~500 万行 = 15 MB 复制 ×2 通道级），实测报告段 0.45 s → 0.26 s。
    """
    m = mask.astype(np.uint8)
    out = []
    for c in range(img_u8.shape[2]):
        h = cv2.calcHist([img_u8], [c], m, [256], [0, 256]).ravel()
        cs = np.cumsum(h)
        n = int(cs[-1])
        v0 = int(np.searchsorted(cs, (n - 1) // 2 + 1))
        v1 = int(np.searchsorted(cs, n // 2 + 1))
        out.append((v0 + v1) / 2.0)
    return out


@dataclass(frozen=True)
class WhitenParams:
    """纯白化参数（默认值面向手机拍照 + 扫描件，已按 5 张真实样本调过）。"""

    bg_floor: float = 60.0        # 背景估计下限，防暗块除法炸开
    max_gain: float = 2.2         # 除法增益上限，双重保险
    snap_lo: int = 230            # 白点吸附起始灰度（此值以下不动）
    snap_hi: int = 246            # 到此灰度视为纯白
    red_gate_lo: float = 0.03     # 红度低于此值：允许吸附到白
    red_gate_hi: float = 0.10     # 红度高于此值：完全保护（淡章靠这道闸门活下来）
    seal_boost: float = 1.12      # 红章饱和增强倍率，1.0 = 关闭
    seal_boost_lo: float = 0.06   # 饱和增强的红度下限
    protect_text: bool = True     # 墨芯像素改用全图统一增益（黑字全页一致）
    text_blur_sigma: float = 2.0  # 墨掩膜软化，避免硬边增益突变
    adaptive: bool = True         # 按印章浓淡自动调整红度闸门与提饱和（见下方参数表）

    # ---- 白点判据的"相对化"（治"整页很白、章局部发灰"）----
    snap_local: bool = True       # 白点阈值按**局部纸面亮度**换算，而不是绝对灰度
    snap_local_sigma: float = 0.0 # 局部纸面参考的平滑半径（0=按页短边自适应 2%）
    snap_local_ref: str = "paper" # 参考量："paper"=像纸的像素归一化均值

    # ---- 印泥油晕压制（治"章周围一圈粉灰底"）----
    veil_suppress: float = 1.0    # 压制强度 0~1（0=关；只压低频红雾，高频笔画不动）
    veil_sigma_ratio: float = 0.15  # 低频尺度 = 章半径 × 此值
    veil_red_lo: float = 0.05     # 红度低于此值：不算油晕
    veil_red_hi: float = 0.13     # 红度高于此值：按油晕处理（还要过"低频"判据）
    veil_detail_lo: float = 0.02  # 高频残差低于此值：算低频面（可压）
    veil_detail_hi: float = 0.06  # 高频残差高于此值：算笔画（保护）

    debug: bool = False           # 把中间量塞进 report["_dbg"]（调参/排障用，正式流程别开）
    halo_bleach: bool = True      # 章圈外侧油晕压白（几何环带判据）
    halo_r0: float = 1.05         # 环带内界（×章半径）
    halo_r1: float = 1.60         # 环带外界（之后淡出）
    halo_red_lo: float = 0.015    # 环带内红度下限
    halo_red_hi: float = 0.060
    halo_gray_lo: float = 200.0   # 太暗的不压（那是文字/笔画）    # ---- 印章保字闸门 + 淡章重建（"缺字/断圈"的根治手段）----
    seal_guard: bool = True       # 用印章 alpha 掩膜保护章墨不被白点吸附（淡章必开）
    guard_a_lo: float = 0.02      # alpha 低于此值：不算章墨，照常吸附
    guard_a_hi: float = 0.10      # alpha 高于此值：完全保护（章墨/晕圈都不吸附）
    seal_rebuild: bool = True     # 淡章按物理 alpha 重建：把"几乎看不见"的笔画拉回可读
    rebuild_gain: float = 1.0     # 重建前的 alpha 增益（>1 更浓）
    rebuild_gamma: float = 0.55   # alpha 曲线（<1 提淡笔画的相对权重，章圈不会过粗）
    rebuild_ink_mix: float = 0.55 # 印泥色向标准朱红靠拢的比例（0=完全用原图色）
    rebuild_cap: float = 0.92     # 单像素最大覆盖度（<1 保留纸张透感，不糊成实心）
    rebuild_blur: float = 0.7     # 覆盖率平滑（填掉笔画内部的针孔，别用形态学——会把细笔画并粗）
    rebuild_floor: float = 0.05   # 覆盖率下限（低于它的算晕圈/纸底，先减掉再抬曲线，否则章圈发胖）
    rebuild_anchor_ring: bool = False
    rebuild_perp_gate: bool = False
    rebuild_perp_lo: float = 12.0
    rebuild_perp_hi: float = 26.0
    rebuild_perp_rel: bool = False   # True 时阈值改成相对量 perp/|色轴|，随章浓淡自动缩放
    rebuild_perp_rel_lo: float = 0.22
    rebuild_perp_rel_hi: float = 0.45
    rebuild_no_lighten: bool = False  # 重建只许加浓不许变淡（已浓的章芯不被冲淡）
    # 纸面保护：比本章纸色暗不够 lo 灰阶的像素不重建（γ<1 会把 0.05 的残差抬成 0.3，
    # 把纸缝染成淡粉）；lo~hi 之间线性过渡，护住淡笔画的同时让纸保持纯白。
    rebuild_paper_protect: bool = False
    rebuild_paper_lo: float = 4.0
    rebuild_paper_hi: float = 12.0
    seal_axis: bool = True     # 是否允许 auto_params 给 normal/strong 挂"色轴重建"（默认开）

    # ---- 性能开关（只影响速度，不影响算法结构）----
    # 纸面背景场是低频量，默认降采样后做大核闭运算（6MP 图上 1.4 s → 0.18 s）。
    # 降采样必然带来灰阶误差（纹理剧烈的图上 bg max 差 ~10），会被 gain=255/bg 放大，
    # 所以留一个严格开关：对数值敏感的场景设 paper_downscale=1，逐位等于旧实现。
    paper_downscale: int = 0     # 0=自动(ksize/40，上限 3)；1=全分辨率（严格逐位等价）；>=2 指定倍率

    # ---- 文字/章墨回浓（治"白化后字变浅、笔画变细、章发粉"）--------------
    # 白化的核心是 gain=255/bg：纸被推到 255 的同时，**墨被同比例抬高**。纸 187、
    # 墨 96 的欠曝件，墨会变成 96×255/187≈131——颜色"物理正确"（相对反射率不变），
    # 观感却是"字变灰、笔画变细、章发粉"。这一项在**相对纸面亮度** t∈[0,1] 上把
    # 墨的密度 dist=255-norm 放大 ink_gain 倍：t≈1 的纸面 dist≈0，乘多少都还是
    # 白（吸附再兜一次底），t 小的墨芯/笔画边被拉回近黑。章墨一起吃这个增益，
    # 所以章的覆盖度、笔画宽度跟着回来；seal_excl 可单独给章减免。
    # 1.0=关闭（旧行为）。
    ink_gain: float = 1.45
    ink_gate_lo: float = 0.72  # 相对纸面亮度低于此值：算墨，全量加浓
    ink_gate_hi: float = 0.90  # 高于此值：算纸，不加浓（中间线性过渡，护住抗锯齿边）
    seal_excl: float = 0.0     # 章墨免加浓比例（1=章完全不吃 ink_gain，0=与文字同权）
    # 中性浅灰抑制：纸纹、印刷网点残影、字边灰边这类"绝对灰度中等、三通道接近"的
    # 像素不是墨，但它们的相对纸面亮度 t 常落在 ink_gate_lo 之下，会被 ink_gain 当
    # 成墨全额加浓 → 变成明显黑点（实测原图 91~113 的中性灰被加浓到 12~68）。
    # 这里按"绝对灰度带 + 中性度"把这段的增益拉回 1.0：真墨(更暗)/纸(更亮)/彩墨(更红)
    # 都不受影响。0=关闭（默认，与旧版逐位相同）；1=完全抑制。
    ink_neutral_suppress: float = 0.0
    neutral_lo: float = 88.0   # 抑制带下界（绝对灰度，低于此值算真墨，不抑制）
    neutral_hi: float = 132.0  # 抑制带上界（高于此值算纸，本来就不加浓）
    # 中性暗否决：用"本章纸色→章墨色"这条色轴给章外/章内的黑字、纯灰阴影投否决票。
    # 只否决"既不红又更暗且偏离色轴"的像素，带红的墨一像素不动（默认关）。
    neutral_veto: bool = False
    veto_lo: float = 30.0      # 离轴距离低于此值：认为仍在该章色轴上（当成墨）
    veto_hi: float = 55.0      # 高于此值：确定不在轴上（当成黑字/阴影），中间平滑过渡

    # ---- 章内边缘锐化（治"印章小字边缘模糊 + 红色杂边"）------------------
    # 白点吸附是软判决：文字边缘的浅红（红度 0.03~0.15）落在"吸白 vs 保护"的
    # 过渡区，既不完全吸白、也不够红归入章墨 → 留成一层浅红边。细密小字（环上
    # 文字、编号）笔画间距仅 1~3px，相邻笔画的浅红边相互叠加，视觉上"糊成一片红"。
    # 参数层面治不了根（实测 red_gate / guard_a / seal_boost / veil_suppress 全部
    # <13%），因为"吸白→丢笔画 / 保护→留红边"是二值化逻辑的固有二难。
    # 锐化让笔画边界更陡：边缘外侧过冲变白、内侧变红，浅红过渡带被压窄。
    # 只在章盘内做（纸面已是 255，不受影响）。0 = 关闭（默认，与旧版逐位相同）。
    seal_sharpen: float = 0.0    # unsharp 强度，建议 0.5~1.2
    sharpen_sigma: float = 1.0   # 锐化半径（像素），建议 0.6~1.5
    sharpen_ratio: float = 0.95  # 只在章盘该比例内锐化（盘外原样保留）

    # ---- 纸边缝隙填白（治"纸边是弯的、裁边是直的 → 边缘露深色缝隙"）------
    # 透视裁剪按直线裁，纸张边缘本身有弧度/倾斜，直线外侧就会露出一条桌面、
    # 阴影或缝隙，白化只在纸面内推白，这些缝会留成深色边条。
    # 做法：四条边各自逐列/逐行找"第一个纸面像素"（灰度 > edge_paper_thr），
    # 该距离 ≤ band 就把这段非纸带整段填 255；超过 band 不动——那是裁切偏离
    # 太多，靠填白会吃掉纸内正文。
    #
    # **band 怎么定（按图片自身尺度，不是写死像素）**
    #   1) 物理上限：纸边弯曲/裁切误差是毫米级。常规打印页边距 20~30mm，这里
    #      取"小一个数量级"的 2.5mm。A4 短边 210mm → 2.5/210 ≈ 1.2%。
    #      故上限 = 短边 × edge_band_ratio，默认 0.012（A4 上即 2.5mm）。
    #      小图自动变小（短边 800 → 10px），大图自动变大（短边 4096 → 49px）。
    #   2) 实际带宽：从 8px 起逐级翻倍，直到"该边 ≥95% 的行/列都能在带内找到
    #      纸面"，或撞到物理上限。缝隙只有 3px 的图就只开 8px，不会无谓挖宽。
    #   3) edge_band > 0 时按手动值（仍受 短边/6 保护）。
    # 默认关闭，与旧版逐位相同。
    edge_fill: bool = False
    edge_band: int = 0           # 0=自动（比例上限 + 迭代探测）；>0=手动固定 px
    edge_band_ratio: float = 0.012  # 自动上限 = 短边 × 此值（A4 下约 2.5mm）
    edge_paper_thr: int = 245    # 灰度高于此值算"纸面"
    edge_smooth: int = 15        # 纸边位置序列的中值平滑窗口（px），抗锯齿


# --------------------------------------------------------------------------- #
# 印章浓淡分级与自适应参数
# --------------------------------------------------------------------------- #
def _axis_rebuild_kw() -> dict:
    """色轴重建的默认参数组（normal/strong 用，faint 不用）。

    为什么这套组合是安全的：

    * ``rebuild_anchor_ring``：印泥色取本章圆环(0.93~1.03r)上最红的一批像素，
      而不是"α>0.6 的中位"——环是满墨纯样本，淡章/多章混页不会被纸缝稀释成浅粉；
    * ``rebuild_perp_rel``：用"像素到本章纸→墨直线的垂直距离 ÷ 色轴长度"当否决票。
      实测相对离轴：章墨 0.03~0.21、黑字手写 0.26~1.8，所以黑字不会被涂红；
      用相对量而非绝对像素，才不会把淡章（色轴只有浓章 1/3 长）的真墨一起切掉；
    * ``rebuild_no_lighten``：重建只许加浓，已比印泥深的章芯原样保留（历史版本
      在浓章上会把它重画浅，这是"浓章被冲淡"的根因）；
    * ``rebuild_paper_protect``：比纸色暗不够 4 灰阶的像素不重建。γ<1 会把 0.05 的
      残差抬到 0.3，不挡就把纸缝染成淡粉（实测该闸把纸白 >250 占比从 0.92 拉回 0.95）。
    """
    return dict(rebuild_anchor_ring=True, rebuild_perp_gate=True, rebuild_perp_rel=True,
                rebuild_perp_rel_lo=0.30, rebuild_perp_rel_hi=0.58,
                rebuild_no_lighten=True, rebuild_paper_protect=True,
                rebuild_paper_lo=4.0, rebuild_paper_hi=12.0,
                rebuild_gain=1.0, rebuild_gamma=0.72, rebuild_ink_mix=0.40,
                rebuild_cap=0.85, rebuild_floor=0.05)


def _disk_window(shape: Tuple[int, int], c: "roi.SealCircle", pad: float):
    """圆盘（半径 r×pad）的外接窗口 + 窗口内的平方距离。返回 (y0,y1,x0,x1,d2)。

    只在外接矩形里建坐标，不建全图网格：6MP 图上全图 ``np.mgrid`` 约 0.15 s，
    而章的窗口只占页面的 1~2%。
    """
    H, W = shape
    R = c.r * pad
    x0 = max(0, int(np.floor(c.cx - R)))
    y0 = max(0, int(np.floor(c.cy - R)))
    x1 = min(W, int(np.ceil(c.cx + R)) + 1)
    y1 = min(H, int(np.ceil(c.cy + R)) + 1)
    if x1 <= x0 or y1 <= y0:
        return 0, 0, 0, 0, None
    # 用 float64：章心坐标在 2000~4000 量级，float32 的 1/4096 相对精度会让
    # "正好落在圆盘边界上"的像素判定与全图 mgrid 版不一致，进而改变 p99 归一化。
    xs = np.arange(x0, x1, dtype=np.float64) - float(c.cx)
    ys = np.arange(y0, y1, dtype=np.float64) - float(c.cy)
    d2 = ys[:, None] ** 2 + xs[None, :] ** 2
    return y0, y1, x0, x1, d2


def seal_strength(bgr: np.ndarray, seals: Optional[Sequence] = None,
                  exclude: Optional[np.ndarray] = None,
                  red: Optional[np.ndarray] = None) -> dict:
    """评估页面上印章的"浓淡"，返回分级与实测强度。

    * 有 ``seals`` 时在各章圆盘内量红度 p90（圈内大部分是纸，中位数会被纸淹没）；
    * 无 ``seals`` 时对全图红度取 p99.5 作兜底；
    * ``exclude``：红头掩膜——红头红度常高于印章，不排除会把"淡章+大红标题"
      的页面误判成浓章档（红头识别的价值之一）；
    * ``red``：调用方已算好的红度图，传入即复用（省一次全图 LAB 转换）；
    * 分级：``faint``（淡，红度<0.22）/ ``normal``（0.22~0.45）/ ``strong``（浓，>0.45）。
      d5084 那种极淡章实测 p99≈0.21，归 faint；1796265862846 实测≈0.29，归 normal；
      mmexport 浓墨章≈1.0，归 strong。
    """
    if red is None:
        red = color.redness_map(bgr)
    usable = (exclude == 0) if exclude is not None and exclude.any() else None
    if seals:
        vals = []
        for s in seals:
            c = roi.SealCircle.from_anything(s)
            y0, y1, x0, x1, d2 = _disk_window(bgr.shape[:2], c, 0.9)
            if d2 is None:
                continue
            disk = d2 <= (c.r * 0.9) ** 2
            if usable is not None:
                disk &= usable[y0:y1, x0:x1]
            if int(disk.sum()) > 100:
                vals.append(float(np.percentile(red[y0:y1, x0:x1][disk], 90)))
        sel = usable if usable is not None else slice(None)
        strength = float(np.median(vals)) if vals else float(np.percentile(red[sel], 99.5))
    else:
        sel = usable if usable is not None else slice(None)
        strength = float(np.percentile(red[sel], 99.5))

    if strength < 0.22:
        level = "faint"
    elif strength < 0.45:
        level = "normal"
    else:
        level = "strong"
    return {"level": level, "redness": round(strength, 4)}


def auto_params(strength: dict, base: Optional[WhitenParams] = None) -> WhitenParams:
    """按印章浓淡换档返回新参数（只调"提明显"相关的三档，白点/文字保护不动）。

    ============  ===================  ==============  ========================
    档位          red_gate_lo/hi       seal_boost      + 淡章重建
    ============  ===================  ==============  ========================
    faint 淡章    0.02 / 0.07          1.00            开：gain1.10 γ0.65
                                                      mix0.45 cap0.85 floor0.05
    normal 常规   0.03 / 0.10          1.12            关（只靠 alpha 闸门保笔画）
    strong 浓章   0.05 / 0.14          1.05            关（重建会抹掉真实浓淡层次）
    ============  ===================  ==============  ========================

    说明：淡章"加滤镜后缺字"的根因不在提饱和，而在**白点吸附的闸门用了绝对
    红度**——扫描纸自带色偏时纸面红度就有 ~0.05，淡章笔画 0.06~0.10，闸门只
    开 0.35，笔画被 35% 混向 255 洗淡，随后又被 snap 区间二次吸附。所以：
    1) 三档共用 `seal_guard`（alpha 保字闸门，gate=min(gate_red, gate_a)）；
    2) faint 档沿用原来的"物理 alpha 重建"（gain1.10/γ0.65）；
    3) normal/strong 档新增**色轴重建**（`_axis_rebuild_kw`）：不换档、不调增益，
       只补一道"按本章纸→墨色轴把丢掉的那部分覆盖度补回来"的重建。实测 9 枚章
       红度 +0.086、章墨面积 ×9.65、纸白 +0.49、黑字红偏 +0.02，环宽偏差从
       1.58px 收到 0.92px（更贴原图）。想关掉传 `seal_axis=False`。

    想手动微调时以此表为基准：淡章优先降 red_gate，浓章优先升 red_gate；
    seal_boost 只影响观感浓淡，不参与白点判定，1.0~1.3 之间安全；
    rebuild_gain/gamma 越大越浓，但 gamma 过大（<0.5）会让淡笔画"糊成块"。
    """
    p = base or WhitenParams()
    level = strength.get("level", "normal")
    if level == "faint":
        # 淡章：闸门下移 + 全强度重建（去掉 5% 以下的晕圈，γ0.55 把 0.1~0.3 的淡笔画抬到可读）
        # 这条路已单独调优，色轴机制一律不介入（实测介入只会掉浓度）
        return replace(p, red_gate_lo=0.02, red_gate_hi=0.07, seal_boost=1.0,
                       seal_rebuild=True, rebuild_gain=1.10, rebuild_gamma=0.65,
                       rebuild_ink_mix=0.45, rebuild_cap=0.85, rebuild_floor=0.05,
                       rebuild_anchor_ring=False, rebuild_perp_gate=False,
                       rebuild_no_lighten=False, rebuild_paper_protect=False)
    axis = _axis_rebuild_kw() if p.seal_axis else {}
    if level == "strong":
        # 浓章：闸门收紧，历史版本完全不做重建（会把浓章重画浅）。现在重建加了
        # "只许加浓"和"离纸够远才重建"两道闸，可以放心补回被吸掉的那部分覆盖度。
        return replace(p, red_gate_lo=0.05, red_gate_hi=0.14, seal_boost=1.05,
                       seal_rebuild=True, **axis)
    # 常规：原来完全不重建，实测这是"章看着在、但淡得发粉"的主要来源
    return replace(p, seal_rebuild=True, **axis)


# --------------------------------------------------------------------------- #
# 印章 alpha：比"红度"更可靠的保字判据
# --------------------------------------------------------------------------- #
def _median1d(a: np.ndarray, k: int) -> np.ndarray:
    """一维中值平滑（edge 边界填充），用于抑制纸边位置序列的锯齿。"""
    if k < 3 or a.size < k:
        return a
    pad = k // 2
    ap = np.pad(a, pad, mode="edge")
    win = np.lib.stride_tricks.sliding_window_view(ap, k)
    return np.median(win, axis=1).astype(a.dtype)


def _edge_band_hard(short: int, p: "WhitenParams") -> int:
    """单条边的物理带宽上限：短边 × edge_band_ratio（A4 下 ≈2.5mm），clamp 到 [8,64]。

    为什么按"短边比例"而不是固定像素：纸边弯曲/裁切误差是毫米级，同一个 24px
    在 4000px 大图上是 1.5mm（偏小），在 800px 小图上却是 7.5mm（偏大）。用短边
    比例把像素换算成物理尺度，才能让不同分辨率的图得到一致的边距。
    """
    hard = int(round(short * float(p.edge_band_ratio)))
    hard = int(np.clip(hard, 8, 64))
    return max(1, min(hard, short // 6))


def _edge_gap_fill(out_u8: np.ndarray, p: "WhitenParams") -> np.ndarray:
    """纸边缝隙填白：把四条边"第一个连续纸面像素"之外的非纸像素填成 255。

    判据只看几何位置，不看颜色——实测缝隙灰度跨度 0~233（黑色阴影到浅色木纹
    都有），用颜色阈值必然误伤纸内黑字/黑表格线；而"从图像边界到第一个纸面
    像素"这段区间在纸内永远为空（纸是白的），只会覆盖纸外缝隙。

    带宽只有一级：``hard``（短边 × ``edge_band_ratio``，A4 下 ≈2.5mm）。
    实际填白深度由逐行/列的"第一个连续纸面"决定，缝只有几像素就只填几像素；
    角部纸边跑出物理带宽、带内找不到纸面的行/列，用相邻行/列的深度插值延拓，
    不再"整段跳过"——但延拓值仍被 ``hard`` 截断，不会无节制往里推。

    两个护栏：

    1. "纸面"要求连续 9px 都亮（先做 1×9 / 9×1 腐蚀再回退 4px）：缝隙里的浅色
       木纹、白噪点不足以冒充纸边，否则会在缝中间停住、只填一半；
    2. 填白深度上限就是 ``hard``：纸边弯曲/裁切误差是毫米级，超过 2.5mm 的
       "缝"更可能是页边距上的正文或装饰线，宁可留着也不刷白。
    """
    H, W = out_u8.shape[:2]
    short = min(H, W)
    thr = int(p.edge_paper_thr)
    k = int(max(1, p.edge_smooth))

    if p.edge_band and p.edge_band > 0:
        hard = int(min(max(1, p.edge_band), max(1, short // 6)))
    else:
        hard = _edge_band_hard(short, p)
    if hard < 2:
        return out_u8

    search = hard
    run = 9
    off = run // 2                      # 腐蚀把纸边起点推进 off 像素，回退补偿

    gray = cv2.cvtColor(out_u8, cv2.COLOR_BGR2GRAY)
    paper = (gray > thr).astype(np.uint8)
    if not paper.any():
        return out_u8
    core_h = cv2.erode(paper, np.ones((1, run), np.uint8))   # 左右扫描用
    core_v = cv2.erode(paper, np.ones((run, 1), np.uint8))   # 上下扫描用

    # 只允许刷"与画面边界连通"的非纸区域：纸外缝隙必然连着边界，而纸内的
    # 表格线/黑字即使压到 2.5mm 带内，也和边界隔着一圈白纸，不会被误刷。
    non_paper = (paper == 0).astype(np.uint8)
    # 必须用 8 邻接：cv2 4.5.5 的 connectedComponents(connectivity=4) 在小图上会抛
    # "Unknown C++ exception"（已知库缺陷，tests/test_filters_registry.py 有记录），
    # 而 seal_enhance 其余连通域一律 8 邻接。改成 8 邻接后小图不再崩。
    n_lab, lab = cv2.connectedComponents(non_paper, connectivity=8)
    border = np.concatenate([lab[0, :], lab[-1, :], lab[:, 0], lab[:, -1]])
    border = np.unique(border[border > 0])
    keep = np.zeros(n_lab, bool)
    keep[border] = True
    allow = keep[lab] if border.size else np.zeros(non_paper.shape, bool)
    del non_paper, lab, keep
    del paper

    o = out_u8.copy()

    def depth(core: np.ndarray, limit: int):
        """core: (limit+off, L)，第 0 行 = 最外。返回每列/行的填白深度。"""
        b = int(min(core.shape[0], limit + off))
        sub = core[:b, :]
        has = sub.any(axis=0)
        f = np.where(has, np.argmax(sub, axis=0), -1).astype(np.float32)
        valid = f >= 0
        if int(valid.sum()) < max(8, int(0.15 * f.size)):
            return None
        if not valid.all():
            idx = np.arange(f.size, dtype=np.float32)
            f[~valid] = np.interp(idx[~valid], idx[valid], f[valid])
        f += off
        f = _median1d(f, k)
        return np.clip(f, 0.0, float(limit))

    yy = np.arange(search)[:, None]
    xx = np.arange(search)[None, :]

    d = depth(core_v[:search + off, :], search)                       # top
    if d is not None:
        o[:search, :][(yy < d[None, :]) & allow[:search, :]] = 255
    d = depth(core_v[::-1][:search + off, :], search)                 # bottom
    if d is not None:
        o[H - search:, :][((yy < d[None, :]) & allow[H - search:, :])[::-1]] = 255
    d = depth(core_h[:, :search + off].T, search)                     # left
    if d is not None:
        o[:, :search][(xx < d[:, None]) & allow[:, :search]] = 255
    d = depth(core_h[:, ::-1][:, :search + off].T, search)            # right
    if d is not None:
        o[:, W - search:][((xx < d[:, None]) [:, ::-1]) & allow[:, W - search:]] = 255
    return o


def seal_disk_mask(shape: Tuple[int, int], seals: Optional[Sequence],
                   pad: float = 1.02) -> np.ndarray:
    """印章圆盘并集（1/0 浮点），作为重建的作用域——几何量，不依赖颜色响应。"""
    out = np.zeros(shape, np.float32)
    if not seals:
        return out
    for s in seals:
        c = roi.SealCircle.from_anything(s)
        y0, y1, x0, x1, d2 = _disk_window(shape, c, pad)
        if d2 is None:
            continue
        out[y0:y1, x0:x1] = np.maximum(out[y0:y1, x0:x1],
                                        (d2 <= (c.r * pad) ** 2).astype(np.float32))
    return out


def seal_alpha_map(bgr: np.ndarray, seals: Optional[Sequence] = None,
                   k: int = 13, gamma: float = 0.7, floor: float = 0.03,
                   pad: float = 1.03,
                   red: Optional[np.ndarray] = None,
                   neutral_veto: bool = False,
                   veto_lo: float = 30.0, veto_hi: float = 55.0) -> np.ndarray:
    """印章覆盖率 alpha（0~1，章外为 0），用于"哪些像素是章墨、不许被吸附"。

    为什么不能用红度直接当闸门：扫描纸本身带色偏，纸面红度常有 0.04~0.06，
    与淡章笔画的 0.06~0.10 只差一点点，绝对阈值分不开——这就是淡章在纯白化
    里"圈断、字少"的根因。top-hat 只看"比周围更红多少"，纸底色偏被减掉，
    淡笔画也能拿到 0.4~1.0 的 alpha，判据干净得多。

    每枚章单独按本盘 top-hat 的 p99 归一化（多章浓淡不一时各自拉满），
    并用圆盘（1.03r）限制作用范围，章外不计入。

    性能：top-hat 与归一化都只在**各章窗口内**做（窗口 = 圆盘外扩 k/2），
    不在全图上跑形态学；``red`` 可由调用方传入复用。
    """
    if red is None:
        red = color.redness_map(bgr)
    out = np.zeros(bgr.shape[:2], np.float32)
    if not seals:
        return out
    kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    # 窗口必须比圆盘外扩"形态学核 + 高斯核"两个半径，否则圆盘内的 top-hat 会
    # 被窗口边界污染（morphologyEx 默认把窗口外当 +inf，膨胀把边界外当极大值，
    # 圆盘最外一圈的 alpha 会跟着变）。实测外扩 k//2+1 时圆盘边缘仍有 371 px 不同。
    half = k + 5
    for s in seals:
        c = roi.SealCircle.from_anything(s)
        R = c.r * pad
        H, W = bgr.shape[:2]
        x0 = max(0, int(np.floor(c.cx - R)) - half)
        y0 = max(0, int(np.floor(c.cy - R)) - half)
        x1 = min(W, int(np.ceil(c.cx + R)) + half + 1)
        y1 = min(H, int(np.ceil(c.cy + R)) + half + 1)
        if x1 <= x0 or y1 <= y0:
            continue
        sub = red[y0:y1, x0:x1]
        top = cv2.morphologyEx(sub, cv2.MORPH_TOPHAT, kern)
        top = cv2.GaussianBlur(top, (0, 0), 1.0)
        xs = np.arange(x0, x1, dtype=np.float64) - float(c.cx)
        ys = np.arange(y0, y1, dtype=np.float64) - float(c.cy)
        disk = (ys[:, None] ** 2 + xs[None, :] ** 2) <= R * R
        if not disk.any():
            continue
        scale = float(np.percentile(top[disk], 99))
        if scale < 1e-4:
            continue
        a = np.clip(top / scale, 0.0, 1.0) ** gamma
        a = np.where(a < floor, 0.0, a) * disk
        if neutral_veto:
            # 中性暗否决：只有"既不红、又明显更暗、且偏离本章纸→墨色轴"的像素才被
            # 判为不是章墨（压在章上的黑字、纯灰阴影、扫描脏点都属此类）。
            # 带红的像素一个都不动，所以淡笔画的 alpha 逐位不变。
            win = bgr[y0:y1, x0:x1].astype(np.float32)
            gy = cv2.cvtColor(win, cv2.COLOR_BGR2GRAY).astype(np.float32)
            d2 = (ys[:, None] ** 2 + xs[None, :] ** 2)
            dr = np.sqrt(d2)
            ring = (dr >= 0.93 * c.r) & (dr <= 1.03 * c.r)
            pap = (((dr <= 0.85 * c.r) | ((dr >= 1.05 * c.r) & (dr <= 1.30 * c.r)))
                   & (sub < 0.03) & (gy > np.percentile(gy[ring], 90))) if ring.any() else None
            ink = ring & (sub >= np.percentile(sub[ring], 70)) if ring.any() else None
            if pap is not None and int(pap.sum()) >= 50 and int(ink.sum()) >= 50:
                cp = np.median(win[pap], 0)
                ci = np.median(win[ink], 0)
                dv = cp - ci
                dd = float((dv * dv).sum())
                if dd > 1.0:
                    u = cp[None, None, :] - win
                    par = (u * dv).sum(2) / dd
                    perp = np.sqrt(np.maximum((u * u).sum(2) - par * par * dd, 0.0))
                    paper_g = float(np.median(gy[pap]))
                    neu = (np.clip((0.06 - sub) / 0.02, 0, 1)
                           * np.clip((0.58 * paper_g - gy) / 20.0, 0, 1))
                    t = np.clip((perp - veto_lo) / max(1e-3, veto_hi - veto_lo), 0, 1)
                    a = a * (1.0 - neu * t * t * (3 - 2 * t))
        out[y0:y1, x0:x1] = np.maximum(out[y0:y1, x0:x1], a)
    return out.astype(np.float32)


def whiten(bgr: np.ndarray, params: Optional[WhitenParams] = None,
           seals: Optional[Sequence] = None,
           red_head: Optional[np.ndarray] = None,
           report: bool = True) -> Tuple[np.ndarray, dict]:
    """整页纯白化。返回 ``(out, report)``。

    * ``bgr``：拼接完成的整页（BGR uint8），也接受任意文档图；
    * ``seals``：印章几何。既用于报告，也用于**印章保字闸门与墨色拉伸**
      （淡章不被吸附成白、章墨更清晰）；为 None 时内部自动检测；
    * ``red_head``：红头保护掩膜（(H,W)，来自 :func:`redhead.detect_red_header`）；
      None 时自动识别（无红头的普通文档零副作用）。红头标题/红线整段不参与
      白点吸附，字形边缘不被啃掉；
    * ``report``：True 时额外统计 white_ratio / 纸中位数前后 / 章红度前后 /
      文字改动等指标。这些**不参与输出图**，纯自检；6MP 图上要 0.45 s 左右
      （4 次全图掩膜索引 + 6 次中位数/分位数）。批处理正式跑图传 False，
      输出图**逐位不变**。
    """
    p = params or WhitenParams()
    img = bgr.astype(np.float32)

    # ---- 0. 全图只算一次的基础量（红度 / 灰度 / 墨掩膜），后面各处复用 ----
    # 旧版在这里每一步各自重算 redness_map / text_ink_mask / mgrid，6MP 图上
    # 单张要 20+ 次全图运算；现在算一次传下去，数值不变。
    red_raw = color.redness_map(bgr)
    gray_in = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    # ---- 0a. 红头识别（与印章识别分开；只被消费，不影响印章检测）---------
    if red_head is None:
        rh = redhead_mod.detect_red_header(bgr, seals, red=red_raw)
        red_head = rh.mask
    head_soft = cv2.GaussianBlur(red_head.astype(np.float32), (0, 0), 2.0) \
        if red_head is not None and red_head.any() else np.zeros(bgr.shape[:2], np.float32)

    # ---- 0b. 印章浓淡分级 → 自适应换档（只影响红度闸门与提饱和）----------
    strength = seal_strength(bgr, seals, exclude=red_head, red=red_raw)
    p = auto_params(strength, p) if p.adaptive else p

    # ---- 0c. 印章 alpha（保字闸门 + 淡章重建都用它）----------------------
    if p.seal_guard or p.seal_rebuild:
        if seals is None:
            seals = seal_mod.detect_seals(bgr)
        a_seal = seal_alpha_map(bgr, seals, red=red_raw,
                                neutral_veto=p.neutral_veto,
                                veto_lo=p.veto_lo, veto_hi=p.veto_hi) if seals \
            else np.zeros(bgr.shape[:2], np.float32)
    else:
        a_seal = np.zeros(bgr.shape[:2], np.float32)
    has_seal_alpha = bool(a_seal.any())

    # ---- 1. 纸面背景场（逐通道）------------------------------------------
    bg = color.estimate_paper(bgr, downscale=p.paper_downscale)
    bg = np.maximum(bg, p.bg_floor)

    # ---- 2. 背景除法归一 -------------------------------------------------
    gain = np.clip(255.0 / bg, 1.0, p.max_gain)          # (H,W,3)

    # ---- 3. 文字保真：墨芯用全图统一增益，且不参与白点吸附 ---------------
    ink_u8 = roi.text_ink_mask(bgr, red=red_raw)
    ink = ink_u8.astype(np.float32)
    w_ink = cv2.GaussianBlur(ink, (0, 0), p.text_blur_sigma)[..., None]
    # 纸面选区：第 3 步（求全图统一增益）与报告段共用，只算一次
    paper_sel = (red_raw < 0.05) & (gray_in > 120)
    if p.protect_text:
        # g_global 只喂给墨芯像素（w_ink 软掩膜），是个鲁棒统计量而不是逐像素量；
        # 全图精确中位数要在 500 万行上复制+introselect（0.2 s），这里按 2×2 抽样
        # 估计（1/4 数据），实测偏差 <0.0005，对黑字灰度的影响 <0.1 级。
        sub_g = gain[::2, ::2]
        sub_m = paper_sel[::2, ::2]
        g_global = float(np.median(sub_g[sub_m])) if sub_m.any() else 1.0
        # 等价于 gain*(1-w_ink) + g_global*w_ink；复用同一个临时数组，
        # 避免 (H,W,3) 的减法结果和乘法结果同时占用内存带宽。
        tmp_gain = np.subtract(g_global, gain)
        tmp_gain *= w_ink
        gain += tmp_gain
        del tmp_gain

    norm = np.clip(img * gain, 0.0, 255.0)

    # 墨/红头的"允许吸附"软掩膜：后面 paper_w 与 w 各要用一次同样的 (1-w_ink)(1-head_soft)，
    # 合并成一次乘法，少 2 个 (H,W) 临时数组（6MP 上 ~30 ms，且数值逐位相同）。
    m01 = (1.0 - w_ink[..., 0]) * (1.0 - head_soft)

    # ---- 4. 白点吸附（红度门控 + 文字软掩膜 + 红头整段保护）-------------
    norm_u8 = norm.astype(np.uint8)
    red = color.redness_map(norm_u8)
    gray = cv2.cvtColor(norm_u8, cv2.COLOR_BGR2GRAY).astype(np.float32)
    if p.snap_local:
        # 绝对灰度判白点在"局部纸面偏灰"时会失灵：ROI 里的纸比整页低 10~20 级，
        # 大核背景场又跟着变亮 → 240 的纸被判成"不到 246，不吸附"，于是整页纯白、
        # 只有章那块留一块灰底。这里把灰度换算成"相对局部纸面的百分比"再判白点。
        paper_w = (m01
                   * _smoothstep((0.06 - red) / 0.04)          # 不红才算纸
                   * _smoothstep((gray - 170.0) / 40.0))       # 太暗的不算纸（章墨/文字/桌布）
        sig = p.snap_local_sigma if p.snap_local_sigma > 0 else max(8.0, min(gray.shape) * 0.02)
        num = cv2.GaussianBlur(gray * paper_w, (0, 0), sig)
        den = cv2.GaussianBlur(paper_w, (0, 0), sig)
        g_all = float(np.median(gray[paper_w > 0.5])) if (paper_w > 0.5).any() else float(np.median(gray))
        low_den = den <= 0.08
        np.maximum(den, 1e-3, out=den)
        num /= den
        num[low_den] = g_all
        ref = num
        np.maximum(ref, 1.0, out=ref)
        np.divide(255.0, ref, out=ref)
        gray_rel = gray * ref
    else:
        gray_rel = gray
    t_snap = _smoothstep((gray_rel - p.snap_lo) / max(1, p.snap_hi - p.snap_lo))
    gate_red = _smoothstep((red - p.red_gate_lo) / max(1e-6, p.red_gate_hi - p.red_gate_lo))
    np.subtract(1.0, gate_red, out=gate_red)
    gate = gate_red
    if p.seal_guard and has_seal_alpha:
        # a_seal==0 处 gate_a 恒为 1，min(gate_red, 1) 就是 gate_red。
        # 因此只需在 alpha 非零的章区像素计算 smoothstep 和最小值。
        ay, ax = np.nonzero(a_seal > 0)
        if len(ay):
            gate_a = 1.0 - _smoothstep(
                (a_seal[ay, ax] - p.guard_a_lo) / max(1e-6, p.guard_a_hi - p.guard_a_lo))
            gate[ay, ax] = np.minimum(gate_red[ay, ax], gate_a)

    # ---- 4a. 印泥油晕压制（只压"弥散的一层红雾"，不碰笔画）---------------
    # 章圈外侧常有一圈几十像素宽的红雾（印泥渗油 + 拍照串色）。它的红度 0.05~0.20，
    # 正好落在红度闸门的保护带里，于是纸面白了、章周围却留一圈粉灰底。
    # 判据：**低频**。笔画是高频脊（几像素宽，去掉低频后残差大）；
    # 油晕是低频面（自身就是模糊的，残差≈0）。命中处**加强吸附**（而不是减弱）：
    # gate 只是"允许吸附"的上限，压油晕要的是把 w 抬到 1。
    has_haze = False
    if p.veil_suppress > 0 and has_seal_alpha:
        ranges = [roi.SealCircle.from_anything(s).r for s in (seals or [])]
        r_ref = float(np.median(ranges)) if ranges else 60.0
        red_big = cv2.GaussianBlur(red, (0, 0), max(6.0, r_ref * p.veil_sigma_ratio))
        # red<=veil_red_lo 时第一个 smoothstep 恒为 0，haze 后续所有乘子都可跳过。
        # 直接只在这些有效像素上计算 detail/flat/haze，避免三轮整页临时数组。
        vy, vx = np.nonzero(red > p.veil_red_lo)
        w_haze = np.zeros(bgr.shape[:2], np.float32)
        if len(vy):
            rv = red[vy, vx]
            detail = rv - red_big[vy, vx]
            flat = 1.0 - _smoothstep(
                (detail - p.veil_detail_lo) / max(1e-6, p.veil_detail_hi - p.veil_detail_lo))
            haze = _smoothstep((rv - p.veil_red_lo) /
                               max(1e-6, p.veil_red_hi - p.veil_red_lo)) * flat
            keep = haze > 0
            if keep.any():
                hy, hx = vy[keep], vx[keep]
                w_haze[hy, hx] = (haze[keep] * p.veil_suppress
                                  * (1.0 - w_ink[hy, hx, 0]) * (1.0 - head_soft[hy, hx])
                                  * _smoothstep((gray_rel[hy, hx] - 200.0) / 35.0))
                has_haze = True
    else:
        w_haze = 0.0

    # ---- 4a-2. 章圈外侧"油晕"压白 -------------------------------------
    # 上面的 veil_suppress 只在"红度已达 0.05~0.13 且低频"时加分，实测仍有一圈
    # 1.3~1.5r 的淡粉（红度 0.10 左右）被红度闸门当成章墨保护住，w 只有 0.3。
    # 圈外环带里本来就没有章体信息：那里的红只能是印泥渗油。所以直接用**几何环带**
    # 兜底——圈外 1.05~1.6r、红度 ≥0.02、灰度已经不深（≥200）的低频像素，一律压白。
    # 圈内绝不动（淡章笔画、章内小字都在圈里，动了就是"少字"复现）。
    has_halo = False
    if p.halo_bleach and seals:
        H, W = bgr.shape[:2]
        band = np.zeros((H, W), np.float32)
        for s in seals:
            c = roi.SealCircle.from_anything(s)
            y0, y1, x0, x1, d2 = _disk_window((H, W), c, p.halo_r1 + 0.15)
            if d2 is None:
                continue
            dd = np.sqrt(d2) / max(c.r, 1.0)
            b = (_smoothstep((dd - p.halo_r0) / 0.05)
                 * (1.0 - _smoothstep((dd - p.halo_r1) / 0.15)))
            np.maximum(band[y0:y1, x0:x1], b, out=band[y0:y1, x0:x1])
        w_halo = np.zeros((H, W), np.float32)
        hl_y, hl_x = np.nonzero(band > 0)
        if len(hl_y):
            w_halo[hl_y, hl_x] = (band[hl_y, hl_x]
                                  * (1.0 - w_ink[hl_y, hl_x, 0]) * (1.0 - head_soft[hl_y, hl_x])
                                  * _smoothstep((red[hl_y, hl_x] - p.halo_red_lo) / max(1e-6, p.halo_red_hi - p.halo_red_lo))
                                  * _smoothstep((gray[hl_y, hl_x] - p.halo_gray_lo) / 30.0))
            has_halo = True
    else:
        w_halo = 0.0

    wfull = t_snap
    wfull *= gate
    wfull *= m01
    w = wfull[..., None]
    del wfull
    if has_haze:
        np.maximum(w, np.asarray(w_haze)[..., None], out=w)
    if has_halo:
        np.maximum(w, np.asarray(w_halo)[..., None], out=w)
    # out = norm + (255-norm)*w：原地三次运算，只留 1 个 (H,W,3) 临时数组
    if p.ink_gain != 1.0:
        # 墨浓增益：dist=255-norm 乘 s(t)，t=相对纸面亮度（0=墨，1=纸）。
        # smoothstep 走 256 级 LUT：gray_rel 本身是"0~255 的亮度换了把尺子"，
        # 量化误差 ≤1/255，对输出不到 1 个灰阶；换来的是省掉 3 次全图浮点。
        t8 = np.clip(gray_rel, 0.0, 255.0).astype(np.uint8)
        s = cv2.LUT(t8, _ink_gain_lut(p.ink_gain, p.ink_gate_lo, p.ink_gate_hi))
        if p.seal_excl > 0 and has_seal_alpha:
            s = 1.0 + (s - 1.0) * (1.0 - p.seal_excl * np.clip(a_seal * 3.0, 0.0, 1.0))
        # 中性浅灰抑制：纸纹/网点残影/字边灰边（绝对灰度 88~132 且三通道接近）不是墨，
        # 把这段的增益拉回 1.0，避免被加浓成黑点。真墨(<lo)/纸(>hi)/彩墨(不中性)不受影响。
        if p.ink_neutral_suppress > 0:
            b_, g_, r_ = cv2.split(bgr)
            gi = gray_in.astype(np.float32)
            band = (_smoothstep((gi - np.float32(p.neutral_lo)) / 12.0)
                    * (1.0 - _smoothstep((gi - np.float32(p.neutral_hi)) / 12.0)))
            mx = np.maximum(np.maximum(b_, g_), r_).astype(np.float32)
            mn = np.minimum(np.minimum(b_, g_), r_).astype(np.float32)
            neutral = 1.0 - _smoothstep(((mx - mn) - np.float32(18.0)) / 12.0)
            sup = np.float32(p.ink_neutral_suppress) * band * neutral
            s = 1.0 + (s - 1.0) * (1.0 - sup)
        s *= (1.0 - w[..., 0])          # 已经吸附成白的像素 dist=0，乘多少都不动
        # norm 此后不再使用，直接原地变成 dist，再生成 out，少一张整页三通道临时图。
        np.subtract(np.float32(255.0), norm, out=norm)
        norm *= s[..., None]
        out = np.float32(255.0) - norm
        del t8, s
    else:
        out = np.float32(255.0) - norm
        out *= w
        out += norm
    del norm

    # ---- 4b. 淡章重建（物理 alpha + 印泥重合成）--------------------------
    # 淡章的笔画只比纸深几个灰阶，白化后"圈断、字少"。这里按 Beer-Lambert 反解
    # 覆盖率 a=(B-I)·(B-S)/|B-S|²，再用 a'=(a·gain)^γ 抬曲线（γ<1 专门抬淡笔画，
    # 章圈不至于被一起加粗），最后以"原图印泥色向标准朱红靠拢 mix"重合成。
    # 只作用于 alpha>0 的章墨；黑字/手写被墨掩膜挡住，仍走原像素。
    if p.seal_rebuild and has_seal_alpha:
        # bg 在第 1 步已经做过 maximum(bg, bg_floor)，此处直接复用，避免再生成整页副本。
        paper = bg
        if p.rebuild_anchor_ring:
            # 环带锚定印泥色：每枚章取 0.93~1.03r 环上最红的一批像素（环是满墨纯样本）
            vals = []
            for s in seals:
                c = roi.SealCircle.from_anything(s)
                y0, y1, x0, x1, d2 = _disk_window((bgr.shape[0], bgr.shape[1]), c, 1.05)
                if d2 is None:
                    continue
                rr = np.sqrt(d2)
                rd = red_raw[y0:y1, x0:x1]
                ring_m = (rr >= 0.93 * c.r) & (rr <= 1.03 * c.r)
                if int(ring_m.sum()) < 80:
                    continue
                sel_r = ring_m & (rd >= np.percentile(rd[ring_m], 70))
                if int(sel_r.sum()) >= 50:
                    vals.append(np.median(bgr[y0:y1, x0:x1][sel_r].reshape(-1, 3), axis=0))
            if vals:
                obs = np.median(np.stack(vals, 0), axis=0).astype(np.float32)
            else:
                sel = a_seal > 0.6
                obs = (np.median(bgr[sel].reshape(-1, 3), axis=0).astype(np.float32)
                       if int(sel.sum()) > 200 else color.DEFAULT_SEAL_INK.astype(np.float32))
        else:
            sel = a_seal > 0.6
            if int(sel.sum()) > 200:
                obs = np.median(bgr[sel].reshape(-1, 3), axis=0).astype(np.float32)
            else:
                obs = color.DEFAULT_SEAL_INK.astype(np.float32)
        # dv 只在下面的章区窗口消费，直接在窗口内由 paper-obs 计算，不生成整页三通道差图。
        # 只在章盘内重建。不能再用 top-hat alpha 当门（它在淡圈断点处为 0，
        # 重建后章圈会留下白洞）；圆盘是几何量，可靠。
        # 这一步全部是**逐像素**代数（反解 → 圆盘 → 色相闸门 → floor），所以只在
        # 每枚章的圆盘窗口里算即可，圆盘外本来就是 0；窗口外扩 rebuild_blur 的
        # 3 倍半径，保证后面那道高斯在圆盘边缘读到的东西与全图版本一致。
        H, W = bgr.shape[:2]
        pad_px = 1.02 + (3.0 * p.rebuild_blur + 1.0) / max(1.0, min(
            roi.SealCircle.from_anything(s).r for s in seals))
        a_phys = np.zeros((H, W), np.float32)
        for s in seals:
            c = roi.SealCircle.from_anything(s)
            y0, y1, x0, x1, d2 = _disk_window((H, W), c, pad_px)
            if d2 is None:
                continue
            sp = paper[y0:y1, x0:x1]
            si = img[y0:y1, x0:x1]
            dvw = sp - obs.reshape(1, 1, 3)
            dd0 = (dvw ** 2).sum(axis=2) + 1e-6
            par = ((sp - si) * dvw).sum(axis=2) / dd0
            a = np.clip(par, 0.0, 1.0)
            a = a * (d2 <= (c.r * 1.02) ** 2)
            if p.rebuild_perp_gate:
                # 离轴距离否决：中性物（黑字/手写/阴影）会落在纸→墨直线上，投影看
                # 起来像满覆盖，但垂直距离极远；真墨几乎贴着这条线。
                perp = np.sqrt(np.maximum(((sp - si) ** 2).sum(axis=2) - par * par * dd0, 0.0))
                if p.rebuild_perp_rel:
                    # 相对量 perp/|色轴|：淡章的 |dv| 只有浓章的三分之一，绝对阈值会
                    # 把淡章真墨一起切掉。实测墨 0.03~0.21、黑字 0.26~1.8，可切。
                    perp = perp / np.sqrt(dd0)
                    lo_, hi_ = p.rebuild_perp_rel_lo, p.rebuild_perp_rel_hi
                else:
                    lo_, hi_ = p.rebuild_perp_lo, p.rebuild_perp_hi
                a = a * (1.0 - _smoothstep((perp - lo_) / max(1e-3, hi_ - lo_)))
            # 色相闸门：纸上的折痕/阴影是"中性变暗"（R、G 同幅下降），会被上面的
            # 反解误当成满覆盖涂成红块。印泥的特征是**绿通道比红通道掉得多**，
            # 用 (ΔG-ΔR) 一刀切开：实测章圈 ≈30、环上淡文字 ≈10、中性阴影 ≈0。
            # 开了 perp 闸门后这条留着当第二道兜底（两者都要过）。
            hue = (sp[..., 1] - si[..., 1]) - (sp[..., 2] - si[..., 2])
            a = a * _smoothstep((hue - 2.0) / 5.0)
            if p.rebuild_floor > 0:
                a = np.clip((a - p.rebuild_floor) / (1.0 - p.rebuild_floor), 0.0, 1.0)
            np.maximum(a_phys[y0:y1, x0:x1], a, out=a_phys[y0:y1, x0:x1])
        if p.rebuild_blur > 0:
            a_phys = cv2.GaussianBlur(a_phys, (0, 0), p.rebuild_blur)
        # a_phys 只在章盘及模糊羽化范围内非零；0**gamma 在其余整页区域恒为 0。
        # 幂运算只对这些有效像素执行，保持每个非零值的公式与顺序不变。
        a_rec = np.zeros((H, W), np.float32)
        py, px = np.nonzero(a_phys > 0)
        if len(py):
            a_rec[py, px] = np.clip(
                (a_phys[py, px] * p.rebuild_gain) ** p.rebuild_gamma, 0.0, 1.0)
        if p.rebuild_paper_protect:
            # 原实现先对整页求 paper.mean/img.mean，再乘到仅章区非零的 a_rec。
            # 改为在覆盖 a_phys 支持域的窗口里求同样的逐像素均值和保护系数。
            protect = np.zeros((H, W), np.float32)
            for s in seals:
                c = roi.SealCircle.from_anything(s)
                y0, y1, x0, x1, d2 = _disk_window((H, W), c, pad_px + 0.05)
                if d2 is None:
                    continue
                gp = paper[y0:y1, x0:x1].mean(axis=2)
                gi = img[y0:y1, x0:x1].mean(axis=2)
                protect[y0:y1, x0:x1] = np.clip(
                    (gp - gi - p.rebuild_paper_lo)
                    / max(1e-3, p.rebuild_paper_hi - p.rebuild_paper_lo), 0.0, 1.0)
            a_rec = a_rec * protect
        # 宽文字守卫同样只在 a_rec 的支持域有消费者。支持域重叠的章先连成组，
        # 每组只在联合窗口计算一次；窗口在支持域外再留 32px，覆盖
        # adaptiveThreshold(31) 的 15px 半径、3x3 膨胀和 sigma=1.5 高斯边界。
        # 这样重叠区不会由两个小窗口分别计算，也不会发生窗口互相覆盖。
        guard = np.zeros((H, W), np.float32)
        circles = [roi.SealCircle.from_anything(s) for s in seals]
        parent = list(range(len(circles)))

        def _root(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        for i, ci in enumerate(circles):
            for j in range(i):
                cj = circles[j]
                # 按方形上下文窗口是否可能相交分组，而不只按圆盘支持域分组。
                # 这样各组写回窗口互不覆盖，也不会截断 a_phys 高斯的有效尾部。
                if (abs(ci.cx-cj.cx) <= (ci.r+cj.r)*pad_px + 64.0
                        and abs(ci.cy-cj.cy) <= (ci.r+cj.r)*pad_px + 64.0):
                    ri, rj = _root(i), _root(j)
                    if ri != rj:
                        parent[ri] = rj
        groups = {}
        for i, c in enumerate(circles):
            groups.setdefault(_root(i), []).append((i, c))
        for members in groups.values():
            rects = [_disk_window((H, W), c, pad_px + 32.0/max(c.r, 1.0))
                     for _, c in members]
            y0 = min(r[0] for r in rects); y1 = max(r[1] for r in rects)
            x0 = min(r[2] for r in rects); x1 = max(r[3] for r in rects)
            if y0 >= y1 or x0 >= x1:
                continue
            bsub = bgr[y0:y1, x0:x1]
            rsub = red_raw[y0:y1, x0:x1]
            g = (ink_u8[y0:y1, x0:x1] > 0) | (
                (roi.text_ink_mask(bsub, wide=True, red=rsub) > 0) & (rsub < 0.05))
            g = cv2.dilate(g.astype(np.uint8), np.ones((3, 3), np.uint8))
            guard[y0:y1, x0:x1] = cv2.GaussianBlur(g.astype(np.float32), (0, 0), 1.5)
        a_rec *= (1.0 - guard) * (1.0 - head_soft)
        ink = np.clip((1.0 - p.rebuild_ink_mix) * obs + p.rebuild_ink_mix *
                      color.DEFAULT_SEAL_INK.astype(np.float32), 0.0, 255.0)
        # a_rec>0 只在章墨那不到 1% 的像素上；重合成只在这些像素上做，逐位等价。
        ry, rx = np.nonzero(a_rec > 0)
        if len(ry):
            a3 = (a_rec[ry, rx] * p.rebuild_cap)[:, None]
            cur = out[ry, rx]
            new = cur * (1.0 - a3) + ink.reshape(1, 3) * a3
            if p.rebuild_no_lighten:
                # 重建只许加浓：已比目标印泥深的章芯保持原样（否则浓章会被"重画浅"）
                new = np.minimum(new, cur)
            out[ry, rx] = new

    # ---- 5. 红章提饱和（只动红度高的像素）-------------------------------
    if p.seal_boost != 1.0:
        # sel>0 ⟺ red > seal_boost_lo，天然只覆盖章墨/红头（不到 1% 的像素）。
        # 提饱和是纯逐像素代数，所以只在这批像素上算：结果与全图算逐位相同，
        # 但省掉 4 次 (H,W,3) 全图临时数组（实测 0.45 s）。
        by, bx = np.nonzero(red > p.seal_boost_lo)
        if len(by):
            cur = out[by, bx]
            lum = cur @ np.array([0.114, 0.587, 0.299], np.float32)
            sel = _smoothstep((red[by, bx] - p.seal_boost_lo) / 0.10)[:, None]
            boosted = np.clip(lum[:, None] + (cur - lum[:, None]) * p.seal_boost, 0.0, 255.0)
            out[by, bx] = cur * (1.0 - sel) + boosted * sel

    # ---- 6. 章内边缘锐化（压窄文字边缘的浅红过渡带）---------------------
    # 见 WhitenParams.seal_sharpen 的说明。unsharp 让笔画边界更陡：内侧变红，
    # 中间态被压窄、红色杂边减少。
    # **只允许"变暗/变红"的过冲，禁止"变白"的过冲**：正过冲会把淡笔画（如
    # "地租征收"四个字，笔画中心本就不够红）推成 255，在笔画上留下白点、腰部
    # 字形断裂（实测：地租征收区 maxdiff 57，右侧明显"花"）。裁掉正过冲后，
    # 锐化只会加浓笔画内侧，不再产生任何白点。
    # 只在章盘 sharpen_ratio 内混合，盘外原样保留（纸面 255 不动）。
    if p.seal_sharpen > 0 and seals:
        H, W = bgr.shape[:2]
        sig = max(0.3, float(p.sharpen_sigma))
        amt = np.float32(p.seal_sharpen)
        for s in seals:
            c = roi.SealCircle.from_anything(s)
            pad = p.sharpen_ratio + 3.0 * sig / max(c.r, 1.0)
            y0, y1, x0, x1, d2 = _disk_window((H, W), c, pad)
            if d2 is None:
                continue
            sub = out[y0:y1, x0:x1]
            blur = cv2.GaussianBlur(sub, (0, 0), sig)
            delta = sub - blur
            np.minimum(delta, 0.0, out=delta)   # 禁止正过冲（变白）
            sharp = sub + amt * delta
            rr = np.sqrt(d2) / max(c.r, 1.0)
            m = _smoothstep(((rr - p.sharpen_ratio) / 0.05).astype(np.float32))[..., None]
            m = 1.0 - m                       # 盘内 1、盘外 0，边界平滑过渡
            out[y0:y1, x0:x1] = sub * (1.0 - m) + sharp * m

    out_u8 = np.clip(out, 0, 255).astype(np.uint8)

    # ---- 7. 纸边缝隙填白（见 WhitenParams.edge_fill）--------------------
    # 放在最后：此时纸面已是 255，"第一个纸面像素"的判据最干净。
    if p.edge_fill:
        out_u8 = _edge_gap_fill(out_u8, p)

    # ---- 报告指标（report=False 时全部跳过：这些量**不参与输出图**）--------
    rep: dict = {"seal_level": strength.get("level"), "seal_strength": strength.get("redness"),
                 "seal_rebuild": bool(p.seal_rebuild),
                 "rebuild_gamma": round(float(p.rebuild_gamma), 2) if p.seal_rebuild else None,
                 "ink_gain": round(float(p.ink_gain), 2),
                 "guard_px": int((a_seal > 0.5).sum())}
    if not report:
        if p.debug:
            rep["_dbg"] = {"red": red, "gray": gray, "gray_rel": gray_rel, "t_snap": t_snap,
                           "gate": gate, "w": w[..., 0], "a": a_seal, "w_ink": w_ink[..., 0],
                           "haze": w_haze, "bg": bg}
        return out_u8, rep

    paper_mask = paper_sel
    gray_out = cv2.cvtColor(out_u8, cv2.COLOR_BGR2GRAY)
    n_paper = int(np.count_nonzero(paper_mask))
    if n_paper:
        # 白占比用 count_nonzero 而不是 gray_out[py,px].mean()：同一批像素、同一个
        # 整数比值，省掉一次 (N,) 级花式索引。
        rep["white_ratio"] = round(
            float(np.count_nonzero(paper_mask & (gray_out >= 254))) / n_paper, 4)
        rep["paper_med_before"] = [int(v) for v in _hist_median_masked(bgr, paper_mask)]
        rep["paper_med_after"] = [int(v) for v in _hist_median_masked(out_u8, paper_mask)]
    else:
        rep["white_ratio"] = None

    # red_after 只被章窗口和红头区域用到：改为按需在小窗口里算 redness_map
    # （它是纯逐像素量，BGR2LAB + 256 项 LUT，与全图算完全等价），省一次全图 0.09 s。
    def _red_after_win(y0, y1, x0, x1):
        return color.redness_map(out_u8[y0:y1, x0:x1])

    if seals:
        rb, ra = [], []
        for s in seals:
            c = roi.SealCircle.from_anything(s)
            y0, y1, x0, x1, d2 = _disk_window(bgr.shape[:2], c, 0.9)
            if d2 is None:
                continue
            disk = d2 <= (c.r * 0.9) ** 2
            if int(disk.sum()) > 100:
                # 圈内大部分是纸，用 p90 看"章体像素"的红度，中位数会被纸淹没
                rb.append(float(np.percentile(red_raw[y0:y1, x0:x1][disk], 90)))
                ra.append(float(np.percentile(_red_after_win(y0, y1, x0, x1)[disk], 90)))
        if rb:
            rep["seal_redness_before"] = round(float(np.median(rb)), 4)
            rep["seal_redness_after"] = round(float(np.median(ra)), 4)

    if red_head is not None and red_head.any():
        hy, hx = np.nonzero(red_head > 0)
        rep["red_head_px"] = int(len(hy))
        by0, by1 = int(hy.min()), int(hy.max()) + 1
        bx0, bx1 = int(hx.min()), int(hx.max()) + 1
        hm = red_head[by0:by1, bx0:bx1] > 0
        rep["red_head_redness_before"] = round(
            float(np.percentile(red_raw[by0:by1, bx0:bx1][hm], 90)), 4)
        rep["red_head_redness_after"] = round(
            float(np.percentile(_red_after_win(by0, by1, bx0, bx1)[hm], 90)), 4)
    else:
        rep["red_head_px"] = 0

    ink_sel = ink_u8 > 0
    if ink_sel.any():
        # 一次 cv2.absdiff 出整图三通道差值，再只在墨芯像素上取（N×3，N 通常 <5%
        # 页面）；比"两次花式索引 + 两次 astype(int32)"少两次 154MB 级临时数组。
        dd = cv2.absdiff(out_u8, bgr)
        d = dd[ink_sel]
        rep["text_shift_med"] = int(np.median(d))
        rep["text_shift_p95"] = int(np.percentile(d, 95))
    else:
        rep["text_shift_med"] = rep["text_shift_p95"] = 0

    if p.debug:
        rep["_dbg"] = {"red": red, "gray": gray, "gray_rel": gray_rel, "t_snap": t_snap,
                       "gate": gate, "w": w[..., 0], "a": a_seal, "w_ink": w_ink[..., 0],
                       "haze": w_haze, "bg": bg}

    return out_u8, rep
