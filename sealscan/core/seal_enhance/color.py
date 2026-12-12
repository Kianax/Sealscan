"""颜色空间与红章不透明度（alpha）反演。

核心观测模型（Beer-Lambert / 线性混合的简化形式）：

    I_c = a * S_c + (1 - a) * B_c ,  c ∈ {B, G, R}

    I  观测像素，S 印泥本色（saturated ink），B 纸面背景，a 墨水覆盖度 0~1

只要 B 与 S 已知，a 就可以用三通道最小二乘闭式解出，且 a 天然是"软"的：
章体实心处 a≈1，印泥洇开的晕圈 a≈0.1~0.3。后续"去晕墨"因此变成
对 a 的一维曲线整形，而不是对 RGB 做暴力阈值——这是本方案与
"HSV 双区间硬阈值"最大的区别。
"""

from __future__ import annotations

import cv2
import numpy as np

# 常见公章印泥的 BGR 先验（朱红），仅在无法估计时兜底
DEFAULT_SEAL_INK = np.array([45.0, 38.0, 205.0], dtype=np.float32)


#: redness_map 的 256 项查找表（uint8 输入专用，见下方说明）
_RED_LUTS: tuple | None = None


def _red_luts() -> tuple:
    """按 redness_map 的两条判据各建一张 256 项 LUT（float32 [0,1]）。

    两条判据的自变量都只取 0~255 的整数（LAB 的 a* 通道、R−max(G,B) 的饱和差），
    所以整条算式就是"整数 → [0,1]"的查表，不必在 6MP 图上跑 float 除法与 clip。
    """
    global _RED_LUTS
    if _RED_LUTS is None:
        a = np.arange(256, dtype=np.float32) - 128.0          # cvtColor 的 a* 带 128 偏移
        a_norm = np.clip((a - 2.0) / 34.0, 0.0, 1.0)
        d = np.arange(256, dtype=np.float32) / 255.0
        d_norm = np.clip((d - 0.015) / 0.30, 0.0, 1.0)
        _RED_LUTS = (a_norm.astype(np.float32), d_norm.astype(np.float32))
    return _RED_LUTS


def redness_map(bgr: np.ndarray) -> np.ndarray:
    """红度图 float32[0,1]。

    融合两种互补判据：
      1) CIELAB a*：对彩度敏感，浅粉晕圈也能拿到 0.2~0.4 的响应；
      2) R - max(G,B)：对亮度不敏感，抵抗阴影与曝光差异。

    性能：uint8 三通道输入走 256 项 LUT（数值与逐像素算式**逐位相同**，因为两条
    判据的自变量都是 0~255 的整数）；其余 dtype 走原逐像素路径。
    """
    if (isinstance(bgr, np.ndarray) and bgr.dtype == np.uint8
            and bgr.ndim == 3 and bgr.shape[2] == 3):
        a_lut, d_lut = _red_luts()
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        b, g, r = cv2.split(bgr)
        d = cv2.subtract(r, cv2.max(g, b))        # 饱和减法：负差值截到 0，与 clip 一致
        return cv2.max(a_lut[lab[..., 1]], d_lut[d])

    b, g, r = cv2.split(bgr.astype(np.float32))
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    a_star = lab[..., 1].astype(np.float32) - 128.0
    a_norm = np.clip((a_star - 2.0) / 34.0, 0.0, 1.0)

    d = (r - np.maximum(g, b)) / 255.0
    d_norm = np.clip((d - 0.015) / 0.30, 0.0, 1.0)
    return np.maximum(a_norm, d_norm).astype(np.float32)


def estimate_paper(bgr: np.ndarray, ksize: int | None = None,
                   downscale: int = 0) -> np.ndarray:
    """估计纸面背景 B（逐通道）。

    大核形态学闭运算 ≈ 局部最大值滤波，把文字/印章"抹掉"只留纸面；
    再用高斯把台阶磨平，得到平滑的光照场，可同时承担平场校正。

    性能：闭运算核默认是短边的 1/12（6MP 图上约 175×175 椭圆核），全分辨率跑
    一次要 1.4 s。背景场是**低频**量，所以默认先降采样再闭运算、最后放大回原尺寸。

    降采样必须**保留"局部最大值"语义**：直接 INTER_AREA 取均值会把闭运算的上包络
    整体拉低 8~10 个灰阶（gain 跟着变大、纸更白），效果就变了。这里先做一次
    ``ds×ds`` 矩形膨胀（= 块内最大值）再用 INTER_NEAREST 取样，实测与全分辨率
    相比 mean|Δ|≈0.3 灰阶、p99≈2、均值差 0.26，速度快约 20 倍。
    ``downscale=1`` 即旧的全分辨率行为（可作对照/排障用）。
    """
    h, w = bgr.shape[:2]
    if ksize is None:
        ksize = max(15, int(round(min(h, w) / 12.0)))
    ksize |= 1
    sigma = max(1.0, ksize / 6.0)

    if downscale == 0:
        # 实测 ds=3 是精度/速度的最佳折中：ds=4 起纹理剧烈区域 bg 误差明显变大
        # （样本 02：max 10→19，>8 灰阶的像素 0.022%→0.120%），而 ds=3 只多花 80 ms。
        downscale = min(3, max(1, int(round(ksize / 40.0))))
    if downscale <= 1:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksize, ksize))
        bg = cv2.morphologyEx(bgr, cv2.MORPH_CLOSE, kernel)
        bg = cv2.GaussianBlur(bg, (0, 0), sigma)
        return bg.astype(np.float32)

    sw, sh = max(8, w // downscale), max(8, h // downscale)
    pool = cv2.dilate(bgr, np.ones((downscale, downscale), np.uint8))
    small = cv2.resize(pool, (sw, sh), interpolation=cv2.INTER_NEAREST)
    k_small = max(3, int(round(ksize / downscale))) | 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_small, k_small))
    bg_s = cv2.morphologyEx(small, cv2.MORPH_CLOSE, kernel)
    bg_s = cv2.GaussianBlur(bg_s, (0, 0), max(0.8, sigma / downscale))
    bg = cv2.resize(bg_s, (w, h), interpolation=cv2.INTER_LINEAR)
    return bg.astype(np.float32)


def estimate_ink(bgr: np.ndarray, core_mask: np.ndarray, pct: float = 12.0) -> np.ndarray:
    """由章体实心像素估计印泥本色 S（逐通道低分位数，避开高光与边缘）。"""
    sel = core_mask > 0
    px = bgr[sel].reshape(-1, 3).astype(np.float32)
    if px.shape[0] < 50:
        return DEFAULT_SEAL_INK.copy()
    return np.percentile(px, pct, axis=0).astype(np.float32)


def alpha_map(
    bgr: np.ndarray,
    paper: np.ndarray | None = None,
    ink: np.ndarray | None = None,
    gate: bool = True,
    gate_lo: float | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """反演印泥覆盖度 a。

    返回 (alpha, paper, ink)。alpha 已按红度做门控，黑色文字/表格线
    （R≈G≈B）不会被误判成"浓墨"。

    gate_lo=None 时按本 ROI 的红度分位数自适应：整张纸只有一枚极淡的章时，
    固定 0.10 的门槛会把章连同晕圈一起抹掉，自适应门槛能跟着降下来。
    """
    img = bgr.astype(np.float32)
    if paper is None:
        paper = estimate_paper(bgr)
    red = redness_map(bgr)

    if ink is None:
        hi = red[red > 0.35]
        if hi.size > 50:
            core = red > np.percentile(hi, 60)
        else:
            # 极淡章：全图没有"浓红"像素，改取红度最高的那 2%
            core = red > max(0.10, float(np.percentile(red, 98)) * 0.7)
        ink = estimate_ink(bgr, core)

    diff = paper - ink  # (H,W,3)
    num = ((paper - img) * diff).sum(axis=2)
    den = (diff * diff).sum(axis=2) + 1e-6
    a = np.clip(num / den, 0.0, 1.0)

    if gate:
        if gate_lo is None:
            gate_lo = float(np.clip(0.35 * np.percentile(red, 99), 0.03, 0.14))
        gate_hi = gate_lo + 0.15
        # smoothstep 门控：gate_lo→gate_hi 之间平滑过渡，避免出现硬边
        t = np.clip((red - gate_lo) / (gate_hi - gate_lo), 0.0, 1.0)
        a = a * (t * t * (3.0 - 2.0 * t))

    return a.astype(np.float32), paper, ink


def suppress_veil(
    alpha: np.ndarray,
    t0: float | None = 0.55,
    t1: float | None = 0.92,
    sharpen: float = 1.2,
    sigma: float = 1.2,
    keep_edge: float = 0.55,
    median: int = 0,
    t0_floor: float = 0.10,
) -> np.ndarray:
    """去晕墨：压掉低覆盖度的洇开层，同时保留笔画内部灰度与 1px 抗锯齿边。

    1) 自适应确定阈值：t0 = 0.55 × p90(alpha)，夹在 [0.18, 0.62]，
       淡墨章自动降低门槛，浓墨章抬高门槛；
    2) smoothstep(t0,t1,a) 得到"章体核心"权重 core；
    3) a * core 直接把 a<t0 的晕圈清零；
    4) 把 core 膨胀 1px 回贴，恢复边缘抗锯齿（否则边缘会发锯齿、变瘦）；
    5) 对 a 做限制性 unsharp，提高边缘斜率，补偿扫描/JPEG 造成的糊边。
    """
    a = np.clip(alpha, 0.0, 1.0).astype(np.float32)
    if median >= 3:
        a = cv2.medianBlur((a * 255).astype(np.uint8), median | 1).astype(np.float32) / 255.0

    if t0 is None or t1 is None:
        pos = a[a > 0.02]
        p90 = float(np.percentile(pos, 90)) if pos.size > 100 else 1.0
        t0 = float(np.clip(0.55 * p90, t0_floor, 0.62))
        t1 = min(0.95, max(t0 + 0.20, t0 + 0.37))

    t = np.clip((a - t0) / max(1e-6, (t1 - t0)), 0.0, 1.0)
    core = t * t * (3.0 - 2.0 * t)

    out = a * core
    if keep_edge > 0:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
        core_d = cv2.dilate(core, k, iterations=1)
        out = np.maximum(out, a * core_d * keep_edge)

    if sharpen > 0:
        blur = cv2.GaussianBlur(out, (0, 0), sigma)
        out = out + sharpen * (out - blur)

    return np.clip(out, 0.0, 1.0).astype(np.float32)


def pale_alpha(bgr: np.ndarray, k: int = 13, gamma: float = 0.7,
               pct: float = 99.0, floor: float = 0.06) -> np.ndarray:
    """极淡章专用 alpha：顶帽去掉大面积纸底/红头，再按局部峰值归一化。

    对"盖章很轻 + 扫描发灰"的样本，绝对阈值反演（alpha_map）会因为红度只有
    0.05~0.2 而在门控环节被整体压掉；顶帽归一化只保留"比周围明显更红"的细
    笔画，把这类章拉回可用对比度，同时不会把黑色文字带进来。
    """
    red = redness_map(bgr)
    top = cv2.morphologyEx(red, cv2.MORPH_TOPHAT,
                           cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))
    top = cv2.GaussianBlur(top, (0, 0), 1.0)
    s = float(np.percentile(top, pct))
    if s < 1e-4:
        return np.zeros_like(red)
    a = np.clip(top / s, 0.0, 1.0) ** gamma
    a = np.where(a < floor, 0.0, a)
    return a.astype(np.float32)


def deink(bgr: np.ndarray, alpha: np.ndarray, ink: np.ndarray,
          paper: np.ndarray | None = None, a_max: float = 0.80) -> np.ndarray:
    """按混合模型反解"没有盖章时该长什么样"：I_clean = (I - a·S) / (1 - a)。

    比 inpaint 更适合压章保字：印章笔画很粗时，inpaint 只能从红色边界往里
    插值，填出来还是红的；而这里是把印泥层按已知 alpha 减掉，被半透明章体
    盖住的黑色笔画可以原样还原。a 接近 1 时反演病态，直接退回纸色。
    """
    a = np.clip(alpha, 0.0, 1.0)[..., None]
    img = bgr.astype(np.float32)
    if paper is None:
        paper = estimate_paper(bgr)
    rec = (img - a * ink.reshape(1, 1, 3)) / np.maximum(1.0 - a, 1e-3)
    rec = np.clip(rec, 0.0, 255.0)
    w = np.clip((a - a_max) / max(1e-6, 1.0 - a_max), 0.0, 1.0)
    out = rec * (1.0 - w) + paper * w
    return np.clip(out, 0, 255).astype(np.uint8)


def composite(alpha: np.ndarray, ink: np.ndarray, bg: int | tuple = 255) -> np.ndarray:
    """按 alpha 把印泥合成到指定底色上（默认白底），输出 BGR uint8。"""
    a = alpha[..., None]
    base = np.full(alpha.shape + (3,), bg, dtype=np.float32) if np.isscalar(bg) else np.array(bg, np.float32)
    out = a * ink.reshape(1, 1, 3) + (1.0 - a) * base
    return np.clip(out, 0, 255).astype(np.uint8)


def to_rgba(alpha: np.ndarray, ink: np.ndarray) -> np.ndarray:
    """输出透明底 PNG（BGRA）：颜色用统一印泥色，透明度用 alpha。"""
    h, w = alpha.shape
    rgba = np.zeros((h, w, 4), np.uint8)
    rgba[..., :3] = np.clip(ink, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    return rgba

