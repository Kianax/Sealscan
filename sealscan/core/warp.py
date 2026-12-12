# -*- coding: utf-8 -*-
"""透视裁剪（四点取正）—— 两套后端，几何完全一致。

为什么有两套：
  * backend="auto"（默认，GUI/批量用）：走 cv2.warpPerspective；
    6.45MP 输出约 10ms，与 numpy 版差异只来自双线性插值取整。
  * backend="numpy"（对拍用）：没有 cv2 时的兜底，也是逐像素基准实现；
    6.45MP 约 4 秒，不要放进生产路径。

两套后端共用约定：
- 四角排序、1px 内缩；
- 输出尺寸取两组对边长度的最大值；
- 越界填白；
- 末尾锐化。"""

import math

import numpy as np

from .geometry import order_quad, shrink_points

try:
    import cv2
    HAS_CV2 = True
except Exception:  # noqa: BLE001  老 CPU 上 cv2 可能 import 即崩，见 check_env.py
    cv2 = None
    HAS_CV2 = False


def solve_homography(pts):
    """求"单位正方形 -> 四边形"的 3x3 矩阵（按行展开 9 个元素）。

    对齐 基准实现 solveHomographyMatrix。注意该矩阵用于**反向采样**：
    把目标图的归一化坐标 (u,v) 映射回源图坐标 (x,y)。
    """
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = pts

    dx1, dy1 = x1 - x2, y1 - y2
    dx2, dy2 = x3 - x2, y3 - y2
    sx, sy = x0 - x1 + x2 - x3, y0 - y1 + y2 - y3

    det = dx1 * dy2 - dy1 * dx2
    if abs(det) < 1e-10:
        return [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0]

    g = (sx * dy2 - sy * dx2) / det
    h = (dx1 * sy - dy1 * sx) / det

    return [
        x1 - x0 + g * x1,
        x3 - x0 + h * x3,
        x0,
        y1 - y0 + g * y1,
        y3 - y0 + h * y3,
        y0,
        g,
        h,
        1.0,
    ]


def _quad_dst_size(quad):
    """输出尺寸：取两组对边长度的最大值（与 基准实现一致）。"""
    width = max(
        math.hypot(quad[1][0] - quad[0][0], quad[1][1] - quad[0][1]),
        math.hypot(quad[2][0] - quad[3][0], quad[2][1] - quad[3][1]),
    )
    height = max(
        math.hypot(quad[3][0] - quad[0][0], quad[3][1] - quad[0][1]),
        math.hypot(quad[2][0] - quad[1][0], quad[2][1] - quad[1][1]),
    )
    return width, height


def quad_dst_size(pts):
    """公开接口：按四角返回不缩放的原始裁剪尺寸 (width, height)。"""
    return _quad_dst_size(order_quad(pts))


def _resolve_dst_size(width, height, dst_size):
    """把调用方传入的目标尺寸归一成两个正整数；None 表示保持原尺寸。

    非法值不抛异常，回退到原始尺寸，避免 UI 传入坏参数时整张图失败。
    """
    if dst_size is None:
        return int(width), int(height)
    try:
        dst_w = int(round(float(dst_size[0])))
        dst_h = int(round(float(dst_size[1])))
    except (TypeError, ValueError, IndexError):
        return int(width), int(height)
    if dst_w < 1 or dst_h < 1:
        return int(width), int(height)
    return dst_w, dst_h


# ======================================================================
# numpy 后端（逐像素对齐 基准实现，慢，用于对拍/兜底）
# ======================================================================

def _gauss_kernel(sigma):
    """一维高斯核。半径取 ceil(3*sigma)，与 imaging.Blur 的取法一致。"""
    radius = int(math.ceil(sigma * 3.0))
    xs = np.arange(-radius, radius + 1, dtype=np.float64)
    k = np.exp(-(xs * xs) / (2.0 * sigma * sigma))
    return k / k.sum()


def _blur_separable(arr, sigma):
    """可分离高斯模糊（边界按 edge 复制，对齐 imaging 的边界处理）。"""
    if sigma <= 0:
        return arr.astype(np.float64)

    k = _gauss_kernel(sigma)
    pad = len(k) // 2
    src = arr.astype(np.float64)
    h, w = src.shape[:2]

    # 纵向
    tmp = np.zeros_like(src)
    padded = np.pad(src, ((pad, pad), (0, 0), (0, 0)), mode="edge")
    for i, wgt in enumerate(k):
        tmp += wgt * padded[i:i + h, :, :]

    # 横向
    out = np.zeros_like(src)
    padded = np.pad(tmp, ((0, 0), (pad, pad), (0, 0)), mode="edge")
    for i, wgt in enumerate(k):
        out += wgt * padded[:, i:i + w, :]

    return out


def _sharpen(arr, sigma=0.5):
    """锐化：clip(2*src - blur)。对齐 imaging.Sharpen 的实现。"""
    if sigma <= 0:
        return arr.copy()
    blur = _blur_separable(arr, sigma)
    out = 2.0 * arr.astype(np.float64) - blur
    return np.clip(out, 0, 255).astype(np.uint8)


def warp_perspective_numpy(img, pts, sharpen=True, dst_size=None):
    """numpy 版透视裁剪（与 基准实现逐像素对齐的基准实现）。"""
    if img is None or len(pts) != 4:
        return img

    quad = order_quad(pts)
    h, w = img.shape[:2]

    width, height = _quad_dst_size(quad)
    dst_w, dst_h = _resolve_dst_size(width, height, dst_size)
    if dst_w < 10 or dst_h < 10:
        return img.copy()

    # 四角各内收 1px（对齐 基准实现 shrinkPoints(points, 1.0)）
    shrunk = shrink_points(quad, 1.0)
    m = solve_homography(shrunk)

    # 目标归一化网格（注意 基准实现用的是 x/dstW 而不是 x/(dstW-1)）
    ux = (np.arange(dst_w, dtype=np.float64) / float(dst_w))[None, :]
    uy = (np.arange(dst_h, dtype=np.float64) / float(dst_h))[:, None]
    ux = np.broadcast_to(ux, (dst_h, dst_w))
    uy = np.broadcast_to(uy, (dst_h, dst_w))

    den = m[6] * ux + m[7] * uy + m[8]
    # 退化保护：分母接近 0 时置一个极小量，后续会被 valid 掩码剔除
    den = np.where(np.abs(den) < 1e-12, 1e-12, den)

    src_x = (m[0] * ux + m[1] * uy + m[2]) / den
    src_y = (m[3] * ux + m[4] * uy + m[5]) / den

    # 基准实现的判据：0 <= x < w-1 且 0 <= y < h-1 才采样，否则填白
    valid = (src_x >= 0) & (src_x < w - 1) & (src_y >= 0) & (src_y < h - 1)

    out = np.full((dst_h, dst_w, 3), 255, dtype=np.uint8)
    if not np.any(valid):
        return out

    sx = np.clip(src_x, 0.0, w - 1.000001)
    sy = np.clip(src_y, 0.0, h - 1.000001)

    x0 = np.floor(sx).astype(np.int32)
    y0 = np.floor(sy).astype(np.int32)
    x0 = np.clip(x0, 0, w - 2)
    y0 = np.clip(y0, 0, h - 2)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)

    fx = (sx - x0)[..., None]
    fy = (sy - y0)[..., None]

    src = img.astype(np.float32)
    c00 = src[y0, x0]
    c10 = src[y0, x1]
    c01 = src[y1, x0]
    c11 = src[y1, x1]

    res = (
        c00 * (1 - fx) * (1 - fy)
        + c10 * fx * (1 - fy)
        + c01 * (1 - fx) * fy
        + c11 * fx * fy
    )

    res_u8 = np.clip(res, 0, 255).astype(np.uint8)
    out[valid] = res_u8[valid]

    if sharpen:
        out = _sharpen(out, 0.5)
    return out


# ======================================================================
# cv2 后端（生产路径）
# ======================================================================

def _sharpen_cv2(arr, sigma=0.5):
    """clip(2*src - GaussianBlur)。与 imaging.Sharpen(dst, 0.5) 同式。

    用 cv2.addWeighted 走 saturate_cast（16ms / 6.45MP），
    与 ``np.clip(2*int16 - blur)`` 逐像素完全一致，但快 7 倍。
    """
    if sigma <= 0:
        return arr
    blur = cv2.GaussianBlur(arr, (0, 0), sigma)
    return cv2.addWeighted(arr, 2.0, blur, -1.0, 0.0)


def warp_perspective_cv2(img, pts, sharpen=True, dst_size=None):
    """cv2 版透视裁剪。

    目标坐标取 (0,0) / (dstW,0) / (dstW,dstH) / (0,dstH)，与 numpy 版的
    归一化 ``u = x/dstW`` 是同一个约定，因此几何逐像素对齐；差异只在
    双线性插值的定点取整（平均 1.4/255）。
    """
    if img is None or len(pts) != 4:
        return img

    quad = order_quad(pts)

    width, height = _quad_dst_size(quad)
    dst_w, dst_h = _resolve_dst_size(width, height, dst_size)
    if dst_w < 10 or dst_h < 10:
        return img.copy()

    shrunk = shrink_points(quad, 1.0)
    src_pts = np.asarray(shrunk, dtype=np.float32).reshape(4, 2)
    dst_pts = np.asarray(
        [[0.0, 0.0], [dst_w, 0.0], [dst_w, dst_h], [0.0, dst_h]],
        dtype=np.float32,
    )
    m = cv2.getPerspectiveTransform(src_pts, dst_pts)
    out = cv2.warpPerspective(
        img,
        m,
        (dst_w, dst_h),
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(255, 255, 255),
    )

    if sharpen:
        out = _sharpen_cv2(out, 0.5)
    return out


# ======================================================================
# 入口
# ======================================================================

def warp_perspective(img, pts, sharpen=True, backend="auto", dst_size=None):
    """按四角 pts 把四边形区域重采样成矩形。

    参数
    ----
    img : (H, W, 3) uint8，RGB
    pts : 4 个 (x, y)，顺序任意（内部会 order_quad 规范化）
    sharpen : 是否锐化（对齐 基准实现末尾的 imaging.Sharpen(0.5)）
    backend : "auto"（默认，有 cv2 走 cv2）/ "cv2" / "numpy"（逐像素对拍）
    dst_size : 可选 (width, height)。None 保持“对边最大值”的原始行为；
               传入正整数时直接按目标画布重采样，裁剪 + 缩放一次完成。

    返回
    ----
    (dstH, dstW, 3) uint8；四点退化或尺寸过小则返回原图副本。
    """
    if backend == "numpy" or (backend == "auto" and not HAS_CV2):
        return warp_perspective_numpy(img, pts, sharpen=sharpen, dst_size=dst_size)
    if backend == "cv2" and not HAS_CV2:
        raise RuntimeError("未安装 opencv，无法使用 cv2 裁剪后端")
    return warp_perspective_cv2(img, pts, sharpen=sharpen, dst_size=dst_size)
