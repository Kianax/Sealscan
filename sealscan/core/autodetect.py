# -*- coding: utf-8 -*-
"""自动找边（纯 Python 精确实现）。

与 detect.py（OpenCV 加速版）的分工：
  * 本模块：预处理算子走 imaging_compat，Sobel/RANSAC 全部在 numpy 中完成；
    精度优先，速度较慢，用于测试和精确模式。
  * detect.py：同一套流程，使用 cv2.resize / cv2.GaussianBlur / cv2.Sobel 加速；
    两者差异只在底层算子，实测角点差 0.2~2px。

性能与 `fast` 参数（实测 2304×4096，本机 8 核）：
  * fast=False（默认）：精确模式，检测约 1.0s；测试/对拍使用。
  * fast=True：预处理换 cv2，约 0.2s，正常摆放角点差 ≤2px；GUI 自动框选使用。

约定：输入 numpy uint8 **RGB**（H, W, 3）。"""

import math

import numpy as np

from . import imaging_compat as ic

try:  # 快速模式用；精确模式完全不碰 cv2
    import cv2 as _cv2
except Exception:  # noqa: BLE001
    _cv2 = None

__all__ = [
    "PROC_WIDTH",
    "get_background_luma",
    "compute_rgb_gradient_map",
    "calculate_dynamic_threshold",
    "radar_scan",
    "is_noise",
    "fit_line_ransac",
    "intersect_lines",
    "is_valid_quad",
    "detect_document_edges_fallback",
    "refine_corners",
]

# 参考: const procW = 600（DetectDocumentEdgesFallback 内）
PROC_WIDTH = 600

# 参考: step := 4（radarScan）/ step := 5（calculateDynamicThreshold）
_SCAN_STEP = 4
_THRESHOLD_STEP = 5

# 参考: distThreshold := 4.0 / iterations := 1000（fitLineRANSAC）
_RANSAC_DIST = 4.0
_RANSAC_ITERS = 1000

# 快速模式的扫描深度：0.5 是 基准实现的行为，0.62 能覆盖“纸偏在一侧”的摆放；
# 实测正常场景结果完全不变（边缘在前 50% 就被找到并提前 break）
_FAST_SCAN_DEPTH = 0.62


# ======================================================================
# 基础算子
# ======================================================================

def get_background_luma(rgb):
    """四角 (5,5) 的 luma 均值，对齐 getBackgroundLuma。

    基准实现的 NRGBAAt 越界时返回零值；这里对坐标做钳位，小图（<11px）不会报错。
    """
    h, w = rgb.shape[:2]
    corners = ((5, 5), (w - 5, 5), (5, h - 5), (w - 5, h - 5))
    total = 0.0
    for x, y in corners:
        x = min(max(x, 0), w - 1)
        y = min(max(y, 0), h - 1)
        r, g, b = rgb[y, x][:3]
        total += 0.299 * float(r) + 0.587 * float(g) + 0.114 * float(b)
    return total / 4.0


def _sobel_abs(channel):
    """单通道 3x3 Sobel 的 |Gx| / |Gy|（整数精确，等价 基准实现的 get(dx,dy) 逐点求和）。

    基准实现 只在 1 <= y <= h-2、1 <= x <= w-2 上赋值，最外圈留零值；这里同样把
    结果写进全零数组的 [1:-1, 1:-1]，外圈自然为 0。
    """
    h, w = channel.shape
    gx = np.zeros((h, w), np.int32)
    gy = np.zeros((h, w), np.int32)
    if h < 3 or w < 3:
        return gx, gy

    p = channel.astype(np.int32)
    up, mid, down = p[0:-2, :], p[1:-1, :], p[2:, :]

    # Gx = get(1,-1) + 2*get(1,0) + get(1,1) - get(-1,-1) - 2*get(-1,0) - get(-1,1)
    gx[1:-1, 1:-1] = (
        up[:, 2:] + 2 * mid[:, 2:] + down[:, 2:]
        - up[:, 0:-2] - 2 * mid[:, 0:-2] - down[:, 0:-2]
    )

    # Gy = get(-1,1) + 2*get(0,1) + get(1,1) - get(-1,-1) - 2*get(0,-1) - get(1,-1)
    gy[1:-1, 1:-1] = (
        down[:, 0:-2] + 2 * down[:, 1:-1] + down[:, 2:]
        - up[:, 0:-2] - 2 * up[:, 1:-1] - up[:, 2:]
    )
    return gx, gy


def compute_rgb_gradient_map2(rgb):
    """RGB 梯度图的**平方幅值**版本：返回 (mag2, |Gx|, |Gy|)，全 int32。

    基准实现的 GradientInfo.Mag = sqrt(gx^2+gy^2)（gx/gy 为整数）。平方幅值在单调性
    上与 Mag 完全等价，用它可以做到"零浮点误差"的阈值/极大值比较，且整张
    4000x3000 图只占 48MB（float64 要 96MB×3）。
    """
    h, w = rgb.shape[:2]
    if h < 3 or w < 3:
        zeros = np.zeros((h, w), np.int32)
        return zeros, zeros.copy(), zeros.copy()

    mag2 = None
    best_gx = best_gy = None
    for c in range(3):
        gx, gy = _sobel_abs(rgb[:, :, c])
        ax, ay = np.abs(gx), np.abs(gy)
        m2 = gx * gx + gy * gy          # 单通道最大 2*1020^2 ≈ 2.08e6，int32 不溢出
        if mag2 is None:
            mag2, best_gx, best_gy = m2, ax, ay
        else:
            # 参考: if mG > bestMag { ... }  (严格大于 -> 相等时保留靠前的通道)
            better = m2 > mag2
            mag2 = np.where(better, m2, mag2)
            best_gx = np.where(better, ax, best_gx)
            best_gy = np.where(better, ay, best_gy)
    return mag2, best_gx, best_gy


def compute_rgb_gradient_map(rgb):
    """对齐 computeRGBGradientMap：返回 (Mag, |Gx|, |Gy|) 的 float64 全图数组。

    Mag 由整数平方幅值开方得到，与 基准实现的 math.Sqrt(gx*gx+gy*gy) 逐比特一致。
    """
    mag2, gx, gy = compute_rgb_gradient_map2(rgb)
    mag = np.sqrt(mag2.astype(np.float64))
    return mag, gx.astype(np.float64), gy.astype(np.float64)


def calculate_dynamic_threshold(mag):
    """步长 5 稀疏采样，取 85 分位，下限 25。对齐 calculateDynamicThreshold。"""
    step = _THRESHOLD_STEP
    h, w = mag.shape
    if h <= 2 * step or w <= 2 * step:
        return 30.0

    samples = np.asarray(mag[step:h - step:step, step:w - step:step], np.float64).ravel()
    if samples.size == 0:
        return 30.0

    samples.sort()
    idx = int(float(samples.size) * 0.85)
    if idx >= samples.size:            # 基准实现 在 len 极小时会越界；这里取最后一个
        idx = samples.size - 1
    return max(25.0, float(samples[idx]))


def calculate_dynamic_threshold2(mag2):
    """平方幅值版的动态阈值，返回**阈值平方**，用于全整数比较。"""
    step = _THRESHOLD_STEP
    h, w = mag2.shape
    if h <= 2 * step or w <= 2 * step:
        return 30.0 ** 2

    samples = np.asarray(mag2[step:h - step:step, step:w - step:step], np.int64).ravel()
    if samples.size == 0:
        return 30.0 ** 2

    samples.sort()                      # 平方保序：分位点与 sqrt 后排序一致
    idx = int(float(samples.size) * 0.85)
    if idx >= samples.size:
        idx = samples.size - 1
    val = math.sqrt(float(samples[idx]))
    return max(25.0, val) ** 2


# ======================================================================
# 雷达扫描
# ======================================================================

def is_noise(mag_line, pos, is_horizontal):
    """孤立噪声判定。mag_line 是沿扫描方向抽出来的一维 Mag。

    参考: gradMap[y-1][x].Mag < gradMap[y][x].Mag*0.2 && gradMap[y+1][x]... （横边）
    越界时 基准实现 会 panic，但外圈 Mag 恒为 0，走不到这里；Python 负索引会静默
    绕回，所以显式挡掉。
    """
    n = mag_line.size
    if pos - 1 < 0 or pos + 1 >= n:
        return True
    m = mag_line[pos]
    return bool(mag_line[pos - 1] < m * 0.2 and mag_line[pos + 1] < m * 0.2)


def radar_scan(mag, gx, gy, region, threshold, bg_luma, depth=0.5):
    """由外向内扫描一侧边缘，返回 [(x, y), ...]。对齐 radarScan。

    基准实现 对每条扫描线取"分数最大"的位置，分数 = Mag / (1 + 0.008*距离)；
    越过强峰后信号掉到峰值 30% 以下即提前 break（防止扫到页内文字）。

    depth 默认 0.5（与 基准实现的 ``h//2`` 完全一致）；快速模式传 0.62，
    用于救回"文档偏在一侧、边缘越过画面中线"的场景——实测正常摆放的
    结果一字不差，只有第一遍扫不到边的图才会用到更深的范围。
    """
    h, w = mag.shape
    step = _SCAN_STEP
    is_horizontal = region in ("top", "bottom")

    # 背景越极端，边缘对比越弱 -> 放宽阈值与方向性约束
    if bg_luma >= 240.0:
        adjust_factor = 0.65
    elif bg_luma >= 220.0:
        adjust_factor = 0.80
    elif bg_luma <= 15.0:
        adjust_factor = 0.65
    elif bg_luma <= 35.0:
        adjust_factor = 0.80
    else:
        adjust_factor = 1.0

    local_threshold = threshold * adjust_factor
    dir_factor = 1.6 if adjust_factor < 1.0 else 2.0

    axis_end = w if is_horizontal else h
    margin = int(float(axis_end) * 0.1)
    axis_start = margin
    axis_stop = axis_end - margin

    # 扫描深度：默认一半（基准实现的 h//2）。快速模式 0.62，能覆盖"纸偏在一侧"
    if region == "top":
        scan_start, scan_stop, scan_step = 0, int(h * depth), 1
    elif region == "bottom":
        scan_start, scan_stop, scan_step = h - 1, int(h * (1.0 - depth)), -1
    elif region == "left":
        scan_start, scan_stop, scan_step = 0, int(w * depth), 1
    else:  # right
        scan_start, scan_stop, scan_step = w - 1, int(w * (1.0 - depth)), -1

    scan_positions = list(range(scan_start, scan_stop, scan_step))

    points = []
    for i in range(axis_start, axis_stop, step):
        # 把整条扫描线抽成一维，避免在双层循环里反复算 (y, x) 索引
        if is_horizontal:
            line_mag, line_gx, line_gy = mag[:, i], gx[:, i], gy[:, i]
        else:
            line_mag, line_gx, line_gy = mag[i, :], gx[i, :], gy[i, :]

        best_pos = -1
        max_score = 0.0

        for j in scan_positions:
            m = line_mag[j]
            if m < local_threshold:
                continue

            # 方向性约束：横边看 Gy，竖边看 Gx（物理边缘有明确朝向）
            if is_horizontal:
                if line_gy[j] < line_gx[j] * dir_factor:
                    continue
            else:
                if line_gx[j] < line_gy[j] * dir_factor:
                    continue

            if is_noise(line_mag, j, is_horizontal):
                continue

            dist = abs(j - scan_start)
            score = m / (1.0 + 0.008 * dist)

            if score > max_score:
                max_score = score
                best_pos = j
            elif max_score > 0.0 and score < max_score * 0.3:
                break

        if best_pos != -1:
            if is_horizontal:
                points.append((float(i), float(best_pos)))
            else:
                points.append((float(best_pos), float(i)))
    return points


# ======================================================================
# RANSAC 直线拟合
# ======================================================================

def fit_line_ransac(pts, width, height, default_line, rng=None, iterations=_RANSAC_ITERS):
    """鲁棒直线拟合，返回归一化的 (A, B, C)。对齐 fitLineRANSAC。

    内点判据：点线距 < 4px；计分为高斯核 exp(-d^2/32) 求和（比单纯计数更稳）。
    内点得分总和 < 点数*0.15 时回退 default_line。
    """
    n = len(pts)
    if n < 10:
        return default_line

    arr = np.asarray(pts, dtype=np.float64)
    px, py = arr[:, 0], arr[:, 1]
    if rng is None:
        rng = np.random.default_rng()

    best = default_line
    best_score = -1.0
    two_var = 2.0 * _RANSAC_DIST * _RANSAC_DIST

    # 基准实现 每轮抽两个下标（rand.Intn）。这里一次抽完，分布相同、可复现。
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
        inside = d < _RANSAC_DIST
        score = float(np.exp(-(d[inside] ** 2) / two_var).sum())

        if score > best_score:
            best_score = score
            best = (a, b, c)

    if best_score < float(n) * 0.15:
        return default_line
    return best


def intersect_lines(l1, l2):
    """Ax+By+C=0 两直线求交。对齐 intersectLines（平行时返回 (0,0)）。"""
    a1, b1, c1 = l1
    a2, b2, c2 = l2
    det = a1 * b2 - a2 * b1
    if abs(det) < 1e-9:
        return (0.0, 0.0)
    x = (b1 * c2 - b2 * c1) / det
    y = (a2 * c1 - a1 * c2) / det
    return (x, y)


def is_valid_quad(pts, max_w, max_h):
    """四边形合法性：边界、凸性、面积 >= 5%。对齐 isValidQuad。"""
    if len(pts) != 4:
        return False

    # 允许稍微出界；注意 基准实现的 margin 只用宽度算（高度也用它）
    margin = float(max_w) * 0.5
    for x, y in pts:
        if x < -margin or x > float(max_w) + margin:
            return False
        if y < -margin or y > float(max_h) + margin:
            return False

    def _cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    cp1 = _cross(pts[0], pts[1], pts[2])
    cp2 = _cross(pts[1], pts[2], pts[3])
    cp3 = _cross(pts[2], pts[3], pts[0])
    cp4 = _cross(pts[3], pts[0], pts[1])

    all_pos = cp1 > 0 and cp2 > 0 and cp3 > 0 and cp4 > 0
    all_neg = cp1 < 0 and cp2 < 0 and cp3 < 0 and cp4 < 0
    if not (all_pos or all_neg):
        return False

    area = 0.5 * abs(
        pts[0][0] * pts[1][1] + pts[1][0] * pts[2][1]
        + pts[2][0] * pts[3][1] + pts[3][0] * pts[0][1]
        - (pts[1][0] * pts[0][1] + pts[2][0] * pts[1][1]
           + pts[3][0] * pts[2][1] + pts[0][0] * pts[3][1])
    )
    if area < float(max_w * max_h) * 0.05:
        return False
    return True


# ======================================================================
# 入口
# ======================================================================

def _preprocess(rgb, proc_w):
    """DetectDocumentEdgesFallback 的 1. 预处理段（精确模式）。"""
    src_h, src_w = rgb.shape[:2]
    if src_w > proc_w:
        ratio = float(src_w) / float(proc_w)
        process = ic.resize_lanczos(rgb, proc_w, 0)
    else:
        ratio = 1.0
        process = rgb.copy()

    # 基准实现 注释：先 sigmoid 拉开中间调对比度，再锐化，最后模糊压掉木纹/桌垫纹理
    process = ic.adjust_sigmoid(process, 0.5, 5.0)
    process = ic.sharpen(process, 1.0)
    process = ic.blur(process, 2.0)
    return process, ratio, src_w, src_h


def _preprocess_fast(rgb, proc_w):
    """同一段预处理，算子换 cv2（快 ~5 倍，与精确版角点差 ≤2px）。

    差异来源与 `detect.py` 相同：cv2 的 Lanczos 是 4 瓣（imaging 是 3 瓣），
    高斯模糊边界用 BORDER_REFLECT_101（imaging 是截断后重归一化），
    Sobel 走 float32。这些都是亚像素级差异，不影响“纸上还是纸上”。
    """
    src_h, src_w = rgb.shape[:2]
    if src_w > proc_w:
        ratio = float(src_w) / float(proc_w)
        new_h = max(1, int(round(src_h / ratio)))
        process = _cv2.resize(rgb, (proc_w, new_h),
                              interpolation=_cv2.INTER_LANCZOS4)
    else:
        ratio = 1.0
        process = rgb.copy()

    # sigmoid 只占 6ms，保留 imaging 的实现，让快速模式尽量贴近精确版
    process = ic.adjust_sigmoid(process, 0.5, 5.0)

    # imaging.Sharpen(1.0)：clip(2*src - blur(1.0))
    blur = _cv2.GaussianBlur(process, (0, 0), 1.0)
    process = _cv2.addWeighted(process, 2.0, blur, -1.0, 0.0)

    # imaging.Blur(2.0)
    process = _cv2.GaussianBlur(process, (0, 0), 2.0)
    return process, ratio, src_w, src_h


def detect_document_edges_fallback(rgb, proc_w=PROC_WIDTH, seed=12345, fast=False):
    """参考: DetectDocumentEdgesFallback。返回 (points, ok)。

    points 顺序 TL, TR, BR, BL；ok=False 表示几何校验失败（基准实现 此时回退整张图）。
    基准实现 RANSAC 用时间种子，每次结果略有抖动；这里默认固定种子，同一张图
    结果稳定，需要抖动时传 seed=None。

    fast=True：预处理走 cv2 算子（GUI 用），检测从 ~1.0s 降到 ~0.2s，
    与 fast=False 的角点差 ≤2px。测试与 tools/verify_autodetect.py 必须用
    默认的 fast=False，才能和 基准实现 逐像素对拍。
    """
    if fast and _cv2 is not None:
        process, ratio, src_w, src_h = _preprocess_fast(rgb, proc_w)
    else:
        process, ratio, src_w, src_h = _preprocess(rgb, proc_w)

    bg_luma = get_background_luma(process)
    mag, gx, gy = compute_rgb_gradient_map(process)
    threshold = calculate_dynamic_threshold(mag)

    rng = np.random.default_rng(seed)

    def _fit(pts, default_line):
        return fit_line_ransac(pts, process.shape[1], process.shape[0],
                               default_line, rng=rng)

    ph, pw = mag.shape
    # 精确模式严格 50%（与 基准实现 一致）；快速模式放深到 62%
    scan_depth = _FAST_SCAN_DEPTH if (fast and _cv2 is not None) else 0.5
    l_top = _fit(
        radar_scan(mag, gx, gy, "top", threshold, bg_luma, depth=scan_depth),
        (0.0, 1.0, 0.0),
    )
    l_bot = _fit(
        radar_scan(mag, gx, gy, "bottom", threshold, bg_luma, depth=scan_depth),
        (0.0, 1.0, -float(ph)),
    )
    l_left = _fit(
        radar_scan(mag, gx, gy, "left", threshold, bg_luma, depth=scan_depth),
        (1.0, 0.0, 0.0),
    )
    l_right = _fit(
        radar_scan(mag, gx, gy, "right", threshold, bg_luma, depth=scan_depth),
        (1.0, 0.0, -float(pw)),
    )

    corners = [
        intersect_lines(l_top, l_left),    # TL
        intersect_lines(l_top, l_right),   # TR
        intersect_lines(l_bot, l_right),   # BR
        intersect_lines(l_bot, l_left),    # BL
    ]

    # 坐标还原到原图，并夹在画面内（参考: Max(0, Min(边长, p*ratio))）
    quad = [
        (max(0.0, min(float(src_w), x * ratio)), max(0.0, min(float(src_h), y * ratio)))
        for x, y in corners
    ]

    if not is_valid_quad(quad, src_w, src_h):
        return [
            (0.0, 0.0),
            (float(src_w), 0.0),
            (float(src_w), float(src_h)),
            (0.0, float(src_h)),
        ], False

    return quad, True


def refine_corners(rgb, points, seed=12345):
    """参考: RefineCorners —— 用梯度做像素级微调（±15px 法线搜索 + RANSAC 重拟合）。

    与 基准实现 一致：这条路径**只在有外部来源角点时使用**（原版用于精化 AI 输出），
    自动找边本身不经过它。单点位移超过 30px 视为被噪声带偏，回退原点。

    这里用平方幅值（int32）做比较，避免为整张大图分配 float64 梯度数组。
    """
    points = [(float(p[0]), float(p[1])) for p in points]
    if len(points) != 4:
        return points

    h, w = rgb.shape[:2]
    mag2, _, _ = compute_rgb_gradient_map2(rgb)
    threshold2 = calculate_dynamic_threshold2(mag2)
    gate2 = threshold2 * 0.64          # (threshold*0.8)^2

    samples = 20
    search_range = 15.0
    refined = [(0.0, 0.0, 0.0)] * 4
    edge_indices = ((0, 1), (1, 2), (2, 3), (3, 0))   # Top, Right, Bottom, Left

    for i, (ia, ib) in enumerate(edge_indices):
        p1, p2 = points[ia], points[ib]
        dx, dy = p2[0] - p1[0], p2[1] - p1[1]
        seg = math.hypot(dx, dy)
        if seg < 1.0:
            continue                    # 基准实现 同样跳过后留下零直线

        nx, ny = -dy / seg, dx / seg    # 单位法向量
        edge_pts = []

        for s in range(samples + 1):
            t = float(s) / float(samples)
            cx = p1[0] * (1.0 - t) + p2[0] * t
            cy = p1[1] * (1.0 - t) + p2[1] * t

            best2, best_step = 0, 0.0
            for step in range(-int(search_range), int(search_range) + 1):
                sx = int(cx + nx * step)
                sy = int(cy + ny * step)
                if 0 <= sx < w and 0 <= sy < h:
                    g2 = int(mag2[sy, sx])
                    if g2 > best2:
                        best2, best_step = g2, step

            if best2 > gate2:           # bestG > threshold*0.8
                edge_pts.append((cx + nx * best_step, cy + ny * best_step))

        # 默认线就是原边；RANSAC 拟合不动时才回退到它
        a, b = p1[1] - p2[1], p2[0] - p1[0]
        def_line = (a, b, -(a * p1[0] + b * p1[1]))
        refined[i] = fit_line_ransac(edge_pts, w, h, def_line,
                                     rng=np.random.default_rng(seed))

    res = [
        intersect_lines(refined[0], refined[3]),   # TL
        intersect_lines(refined[0], refined[1]),   # TR
        intersect_lines(refined[2], refined[1]),   # BR
        intersect_lines(refined[2], refined[3]),   # BL
    ]

    out = []
    for i in range(4):
        if math.hypot(res[i][0] - points[i][0], res[i][1] - points[i][1]) > 30.0:
            out.append(points[i])       # 偏得太远 -> 认定被噪声带偏
        else:
            out.append((res[i][0], res[i][1]))
    return out
