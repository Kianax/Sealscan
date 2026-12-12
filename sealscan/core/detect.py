# -*- coding: utf-8 -*-
"""自动找边（OpenCV 加速）。

算法流程：
1. 预处理：宽度降到 600px（Lanczos）→ AdjustSigmoid(0.5, 5.0) 拉中间调对比度
   → Sharpen(1.0) → Blur(2.0) 压掉木纹/桌垫等高频噪声
2. 背景亮度：取四角 (5,5) 的 luma 均值，用于放宽低对比场景的阈值
3. RGB 梯度：R/G/B 三通道各做 3x3 Sobel，取幅值最大的通道
4. 动态阈值：步长 5 采样全图梯度，取 85 分位，下限 25
5. 雷达扫描：每 4px 一条扫描线，掐头去尾 10%；由外向内扫到 62% 深度
6. RANSAC 拟合四条边：1000 次迭代，点线距 <4px 为内点，按高斯核计分
7. 相邻边求交得四角 → 坐标还原到原图 → 几何校验

RANSAC 使用固定随机种子，保证同一张图多次点击结果一致。"""

import math

import numpy as np

try:
    import cv2
    HAS_CV2 = True
except Exception:  # noqa: BLE001  老 CPU 上 cv2 可能 import 即崩，见 check_env.py
    cv2 = None
    HAS_CV2 = False

# 雷达扫描深度：精确模式为 50%，这里放宽到 62%。
# 实测（1200×900 合成图）：居中/正常摆放的检出结果与 50% 完全一致
# （边缘在前 50% 就被找到并提前 break）；而"纸偏在一侧、边越过中线"的图
# 误差从 736px 降到 3px。更深的 0.7/0.8 收益不再增加，故取 0.62。
_SCAN_DEPTH = 0.62


# ======================================================================
# 预处理算子（对齐 imaging 的 AdjustSigmoid / Sharpen / Blur）
# ======================================================================

def adjust_sigmoid(rgb, midpoint=0.5, factor=5.0):
    """对齐 imaging.AdjustSigmoid：sigmoid(a,b,x)=1/(1+exp(b*(a-x)))，再归一化到 0..255。"""
    if factor == 0:
        return rgb.copy()

    a = min(max(midpoint, 0.0), 1.0)
    b = abs(factor)
    x = rgb.astype(np.float64) / 255.0

    def sig(v):
        return 1.0 / (1.0 + np.exp(b * (a - v)))

    sig0 = sig(0.0)
    sig1 = sig(1.0)
    out = (sig(x) - sig0) / (sig1 - sig0) * 255.0
    return np.clip(out, 0, 255).astype(np.uint8)


def sharpen(rgb, sigma=1.0):
    """对齐 imaging.Sharpen：clip(2*src - blur)。"""
    if sigma <= 0:
        return rgb.copy()
    blur = cv2.GaussianBlur(rgb, (0, 0), sigma)
    out = 2 * rgb.astype(np.int16) - blur.astype(np.int16)
    return np.clip(out, 0, 255).astype(np.uint8)


def _background_luma(rgb):
    """四角 (5,5) 的 luma 均值，对齐 getBackgroundLuma。"""
    h, w = rgb.shape[:2]
    ys = (5, 5, h - 5, h - 5)
    xs = (5, w - 5, 5, w - 5)
    vals = []
    for y, x in zip(ys, xs):
        y = min(max(y, 0), h - 1)
        x = min(max(x, 0), w - 1)
        r, g, b = rgb[y, x][:3]
        vals.append(0.299 * float(r) + 0.587 * float(g) + 0.114 * float(b))
    return sum(vals) / len(vals)


def _rgb_gradient(rgb):
    """RGB 三通道 Sobel，取幅值最大的通道。对齐 computeRGBGradientMap。"""
    h, w = rgb.shape[:2]
    mags, gxs, gys = [], [], []

    for c in range(3):
        f = rgb[:, :, c].astype(np.float32)
        gx = cv2.Sobel(f, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(f, cv2.CV_32F, 0, 1, ksize=3)
        mags.append(np.sqrt(gx * gx + gy * gy))
        gxs.append(np.abs(gx))
        gys.append(np.abs(gy))

    mags = np.stack(mags, axis=0)
    gxs = np.stack(gxs, axis=0)
    gys = np.stack(gys, axis=0)

    # argmax 返回第一个最大值索引 -> 与 "if mG > bestMag"（相等保留 R）一致
    idx = np.argmax(mags, axis=0)[None, :, :]
    mag = np.take_along_axis(mags, idx, axis=0)[0]
    gx = np.take_along_axis(gxs, idx, axis=0)[0]
    gy = np.take_along_axis(gys, idx, axis=0)[0]

    # 忽略最外圈 1px（不赋值 -> 零值），这里同样置零，保证扫描从边缘开始时行为一致
    for arr in (mag, gx, gy):
        arr[0, :] = 0
        arr[-1, :] = 0
        arr[:, 0] = 0
        arr[:, -1] = 0

    return mag, gx, gy


def _dynamic_threshold(mag):
    """步长 5 采样，取 85 分位，下限 25。对齐 calculateDynamicThreshold。"""
    step = 5
    h, w = mag.shape
    if h <= 2 * step or w <= 2 * step:
        return 30.0

    samples = mag[step:h - step:step, step:w - step:step].ravel()
    if samples.size == 0:
        return 30.0

    samples.sort()
    idx = int(float(samples.size) * 0.85)
    if idx >= samples.size:
        idx = samples.size - 1
    return max(25.0, float(samples[idx]))


# ======================================================================
# 雷达扫描
# ======================================================================

def _radar_scan(mag, gx, gy, region, threshold, bg_luma):
    """由外向内扫描一侧边缘。对齐 radarScan。"""
    h, w = mag.shape
    step = 4
    is_h = region in ("top", "bottom")

    # 背景越亮/越暗，边缘对比越弱，放宽阈值与方向性约束
    if bg_luma >= 240.0:
        adjust = 0.65
    elif bg_luma >= 220.0:
        adjust = 0.80
    elif bg_luma <= 15.0:
        adjust = 0.65
    elif bg_luma <= 35.0:
        adjust = 0.80
    else:
        adjust = 1.0

    local_th = threshold * adjust
    dir_factor = 1.6 if adjust < 1.0 else 2.0

    axis_end = w if is_h else h
    margin = int(float(axis_end) * 0.1)
    axis_start = margin
    axis_stop = axis_end - margin

    # 每侧的扫描方向与深度（_SCAN_DEPTH = 62%，见文件头）
    if region == "top":
        scan_range = range(0, int(h * _SCAN_DEPTH))
        scan_start = 0
    elif region == "bottom":
        scan_range = range(h - 1, int(h * (1.0 - _SCAN_DEPTH)), -1)
        scan_start = h - 1
    elif region == "left":
        scan_range = range(0, int(w * _SCAN_DEPTH))
        scan_start = 0
    else:  # right
        scan_range = range(w - 1, int(w * (1.0 - _SCAN_DEPTH)), -1)
        scan_start = w - 1

    points = []

    for i in range(axis_start, axis_stop, step):
        best_pos = -1
        max_score = 0.0

        for j in scan_range:
            if is_h:
                x, y = i, j
            else:
                x, y = j, i

            m = float(mag[y, x])
            if m < local_th:
                continue

            # 方向性约束：横边看 Gy，竖边看 Gx
            if is_h:
                if gy[y, x] < gx[y, x] * dir_factor:
                    continue
            else:
                if gx[y, x] < gy[y, x] * dir_factor:
                    continue

            # 孤立噪声：法线方向两侧梯度都远小于当前点
            if is_h:
                if y <= 0 or y >= h - 1:
                    continue
                if mag[y - 1, x] < m * 0.2 and mag[y + 1, x] < m * 0.2:
                    continue
            else:
                if x <= 0 or x >= w - 1:
                    continue
                if mag[y, x - 1] < m * 0.2 and mag[y, x + 1] < m * 0.2:
                    continue

            # 距离衰减：越靠外越可能是真实边缘
            dist = abs(j - scan_start)
            score = m / (1.0 + 0.008 * dist)

            if score > max_score:
                max_score = score
                best_pos = j
            elif max_score > 0.0 and score < max_score * 0.3:
                # 越过强峰后信号骤降 -> 已穿过边缘，提前停止
                break

        if best_pos != -1:
            if is_h:
                points.append((float(i), float(best_pos)))
            else:
                points.append((float(best_pos), float(i)))

    return points


# ======================================================================
# RANSAC 直线拟合
# ======================================================================

def _fit_line_ransac(pts, default_line, iterations=1000, seed=12345):
    """对齐 fitLineRANSAC。直线为归一化的 Ax+By+C=0。"""
    n = len(pts)
    if n < 10:
        return default_line

    arr = np.asarray(pts, dtype=np.float64)
    px, py = arr[:, 0], arr[:, 1]
    rng = np.random.default_rng(seed)

    best = default_line
    best_score = -1.0
    dist_th = 4.0
    two_var = 2.0 * dist_th * dist_th

    idx_pairs = rng.integers(0, n, size=(iterations, 2))

    for k in range(iterations):
        i, j = int(idx_pairs[k, 0]), int(idx_pairs[k, 1])
        if i == j:
            continue

        x1, y1 = px[i], py[i]
        x2, y2 = px[j], py[j]
        if math.hypot(x1 - x2, y1 - y2) < 20.0:
            continue

        a = y1 - y2
        b = x2 - x1
        c = -a * x1 - b * y1
        norm = math.sqrt(a * a + b * b)
        if norm == 0:
            continue
        a, b, c = a / norm, b / norm, c / norm

        d = np.abs(a * px + b * py + c)
        inside = d < dist_th
        # 高斯核计分：距离越近权重越高
        score = float(np.exp(-(d[inside] * d[inside]) / two_var).sum())

        if score > best_score:
            best_score = score
            best = (a, b, c)

    if best_score < float(n) * 0.15:
        return default_line
    return best


def _intersect(l1, l2):
    """Ax+By+C=0 两直线交点。对齐 intersectLines。"""
    a1, b1, c1 = l1
    a2, b2, c2 = l2
    det = a1 * b2 - a2 * b1
    if abs(det) < 1e-9:
        return (0.0, 0.0)
    x = (b1 * c2 - b2 * c1) / det
    y = (a2 * c1 - a1 * c2) / det
    return (x, y)


def _is_valid_quad(pts, max_w, max_h):
    """对齐 isValidQuad：边界、凸性、面积。"""
    if len(pts) != 4:
        return False

    margin = max_w * 0.5
    for x, y in pts:
        if x < -margin or x > max_w + margin:
            return False
        if y < -margin or y > max_h + margin:
            return False

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    cp = [
        cross(pts[0], pts[1], pts[2]),
        cross(pts[1], pts[2], pts[3]),
        cross(pts[2], pts[3], pts[0]),
        cross(pts[3], pts[0], pts[1]),
    ]
    all_pos = all(v > 0 for v in cp)
    all_neg = all(v < 0 for v in cp)
    if not (all_pos or all_neg):
        return False

    area = 0.5 * abs(
        pts[0][0] * pts[1][1] + pts[1][0] * pts[2][1]
        + pts[2][0] * pts[3][1] + pts[3][0] * pts[0][1]
        - (pts[1][0] * pts[0][1] + pts[2][0] * pts[1][1]
           + pts[3][0] * pts[2][1] + pts[0][0] * pts[3][1])
    )
    if area < max_w * max_h * 0.05:
        return False
    return True


# ======================================================================
# 入口
# ======================================================================

def detect_document_edges(rgb, proc_w=600):
    """检测文档四角，返回 (points, ok)。

    points 顺序 TL, TR, BR, BL；ok=False 表示未检出有效四边形（返回全图四角）。
    """
    if not HAS_CV2:
        raise RuntimeError("未安装 opencv（pip install opencv-python==4.5.5.64）")

    src_h, src_w = rgb.shape[:2]

    # 1. 预处理
    if src_w > proc_w:
        ratio = float(src_w) / float(proc_w)
        new_w = proc_w
        new_h = max(1, int(round(src_h / ratio)))
        proc = cv2.resize(rgb, (new_w, new_h), interpolation=cv2.INTER_LANCZOS4)
    else:
        ratio = 1.0
        proc = rgb.copy()

    proc = adjust_sigmoid(proc, 0.5, 5.0)
    proc = sharpen(proc, 1.0)
    proc = cv2.GaussianBlur(proc, (0, 0), 2.0)

    # 2~4. 背景亮度 + RGB 梯度 + 动态阈值
    bg_luma = _background_luma(proc)
    mag, gx, gy = _rgb_gradient(proc)
    threshold = _dynamic_threshold(mag)

    # 5. 四侧雷达扫描
    top = _radar_scan(mag, gx, gy, "top", threshold, bg_luma)
    bot = _radar_scan(mag, gx, gy, "bottom", threshold, bg_luma)
    left = _radar_scan(mag, gx, gy, "left", threshold, bg_luma)
    right = _radar_scan(mag, gx, gy, "right", threshold, bg_luma)

    # 6. RANSAC 拟合，默认线为图像边界
    ph, pw = mag.shape
    l_top = _fit_line_ransac(top, (0.0, 1.0, 0.0))
    l_bot = _fit_line_ransac(bot, (0.0, 1.0, -float(ph)))
    l_left = _fit_line_ransac(left, (1.0, 0.0, 0.0))
    l_right = _fit_line_ransac(right, (1.0, 0.0, -float(pw)))

    # 7. 求角点
    p_tl = _intersect(l_top, l_left)
    p_tr = _intersect(l_top, l_right)
    p_br = _intersect(l_bot, l_right)
    p_bl = _intersect(l_bot, l_left)

    # 8. 坐标还原 + 几何校验
    full = [
        (0.0, 0.0), (float(src_w), 0.0),
        (float(src_w), float(src_h)), (0.0, float(src_h)),
    ]

    quad = []
    for x, y in (p_tl, p_tr, p_br, p_bl):
        quad.append((
            max(0.0, min(float(src_w), x * ratio)),
            max(0.0, min(float(src_h), y * ratio)),
        ))

    if not _is_valid_quad(quad, src_w, src_h):
        return full, False

    return quad, True
