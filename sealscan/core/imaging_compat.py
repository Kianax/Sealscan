# -*- coding: utf-8 -*-
"""图像处理兼容算子（numpy + opencv）。

实现以下固定语义的算子：
  * clamp：四舍五入后钳到 [0,255]；
  * blur：半径 ceil(3σ)，边界截断后按窗口权重重新归一化；
  * resize：水平/垂直两趟预计算权重，各自取整；
  * 颜色调整、锐化、饱和度等。

约定：所有函数输入输出都是 numpy uint8 **RGB**（H, W, 3），不带 alpha。"""

import math
import threading
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from ._par import cpu_workers

__all__ = [
    "clamp_u8",
    "blur",
    "sharpen",
    "resize",
    "resize_box",
    "resize_linear",
    "resize_lanczos",
    "adjust_contrast",
    "adjust_saturation",
    "adjust_sigmoid",
]


# ======================================================================
# 基础
# ======================================================================

def clamp_u8(x):
    """imaging.clamp：四舍五入后钳到 [0, 255]。

    参考:  v := int64(x + 0.5); if v > 255 -> 255; if v > 0 -> uint8(v); else 0
    注意与旧 docproc 钳位（纯钳位、不取整）不是一回事。
    """
    v = np.floor(np.asarray(x, dtype=np.float64) + 0.5)
    return np.clip(v, 0, 255).astype(np.uint8)


def _gaussian_kernel(sigma):
    """imaging.Blur 的半边高斯核（未归一化，归一化靠窗口内 wsum）。"""
    radius = int(math.ceil(sigma * 3.0))
    i = np.arange(radius + 1, dtype=np.float64)
    return np.exp(-(i * i) / (2.0 * sigma * sigma)) / (sigma * math.sqrt(2.0 * math.pi))


def _blur_pass(img, kernel_1d):
    """一趟可分离模糊，边界按 imaging 的方式"截断 + 重新归一化"。

    分子 = 零填充相关（越界贡献 0）；分母 = 同样核对全 1 图的相关，
    得到每个像素窗口内真实参与加权的权重和。两者相除即 imaging 的
    Σ(k·s)/Σk 语义（常数 alpha 下与 imaging 的 alpha 加权完全等价）。
    """
    num = cv2.filter2D(img, cv2.CV_64F, kernel_1d, borderType=cv2.BORDER_CONSTANT)
    ones = np.ones(img.shape[:2], np.float64)
    den = cv2.filter2D(ones, cv2.CV_64F, kernel_1d, borderType=cv2.BORDER_CONSTANT)
    if num.ndim == 3:
        den = den[:, :, None]
    return num / den


def blur(img, sigma):
    """imaging.Blur：半径 ceil(3σ) 的可分离高斯，两趟之间取整到 uint8。"""
    if sigma <= 0:
        return img.copy()

    half_kernel = _gaussian_kernel(sigma)
    k = np.concatenate([half_kernel[:0:-1], half_kernel])   # 对称核，长度 2r+1
    kh = k.reshape(1, -1)
    kv = k.reshape(-1, 1)

    out = _blur_pass(img.astype(np.float64), kh)   # 水平
    out = clamp_u8(out)                            # imaging 在两趟之间取整
    out = _blur_pass(out.astype(np.float64), kv)   # 垂直
    return clamp_u8(out)


def sharpen(img, sigma):
    """imaging.Sharpen：整数运算 2*src - blur，钳到 [0, 255]（不取整）。"""
    if sigma <= 0:
        return img.copy()
    blurred = blur(img, sigma)
    out = img.astype(np.int16) * 2 - blurred.astype(np.int16)
    return np.clip(out, 0, 255).astype(np.uint8)


# ======================================================================
# Resize（precomputeWeights + 先水平后垂直）
# ======================================================================

def _box_kernel(x):
    x = np.abs(x)
    return np.where(x <= 0.5, 1.0, 0.0)


def _linear_kernel(x):
    x = np.abs(x)
    return np.where(x < 1.0, 1.0 - x, 0.0)


def _lanczos_kernel(x):
    """imaging.Lanczos：3 瓣 Lanczos，sinc(x)*sinc(x/3)，|x|>=3 归零。

    注意与 cv2.INTER_LANCZOS4 不同：OpenCV 是 **4** 瓣。
    参考:  x = math.Abs(x); if x < 3.0 { return sinc(x) * sinc(x/3.0) }; return 0
    """
    x = np.asarray(x, dtype=np.float64)
    out = np.ones_like(x)          # sinc(0) == 1
    nz = x != 0
    xv = x[nz]
    out[nz] = np.sinc(xv) * np.sinc(xv / 3.0)   # np.sinc(t) = sin(pi t)/(pi t)
    return np.where(np.abs(x) < 3.0, out, 0.0)


_FILTERS = {
    "box": (0.5, _box_kernel),        # imaging.Box    Support=0.5
    "linear": (1.0, _linear_kernel),  # imaging.Linear Support=1.0
    "lanczos": (3.0, _lanczos_kernel),  # imaging.Lanczos Support=3.0
}


def _precompute_weights(dst_size, src_size, support, kernel_fn):
    """imaging.precomputeWeights：返回 (dst_size, src_size) 的稠密权重矩阵。

    参考:  du = srcSize/dstSize; scale = max(du, 1); ru = ceil(scale*Support)
         fu = (v+0.5)*du - 0.5
         begin = max(0, ceil(fu-ru)); end = min(srcSize-1, floor(fu+ru))
         w = Kernel((u-fu)/scale)，丢弃 0 权重，再按窗口内总和归一化
    """
    du = float(src_size) / float(dst_size)
    scale = du if du >= 1.0 else 1.0
    ru = int(math.ceil(scale * support))

    w_mat = np.zeros((dst_size, src_size), np.float64)
    for v in range(dst_size):
        fu = (v + 0.5) * du - 0.5
        begin = max(0, int(math.ceil(fu - ru)))
        end = min(src_size - 1, int(math.floor(fu + ru)))
        if end < begin:
            continue
        us = np.arange(begin, end + 1, dtype=np.int64)
        ws = kernel_fn((us - fu) / scale)
        keep = ws != 0
        us, ws = us[keep], ws[keep]
        total = ws.sum()
        if total != 0:
            ws = ws / total
        w_mat[v, us] = ws
    return w_mat


def _resize_axis(img, dst_size, support, kernel_fn, axis):
    """沿 axis 方向做一次带权重的一维重采样，并按 imaging 的方式取整。"""
    src_size = img.shape[axis]
    if src_size == dst_size:
        return img
    w_mat = _precompute_weights(dst_size, src_size, support, kernel_fn)

    if axis == 1:  # 水平：dst[v, y, c] = Σ_u W[v, u] * src[y, u, c]
        h, w, c = img.shape
        flat = img.transpose(1, 0, 2).reshape(w, h * c)
        out = w_mat @ flat
        out = out.reshape(dst_size, h, c).transpose(1, 0, 2)
    else:          # 垂直：dst[y, v, c] = Σ_u W[v, u] * src[u, x, c]
        h, w, c = img.shape
        out = (w_mat @ img.reshape(h, w * c)).reshape(dst_size, w, c)

    return clamp_u8(out)


def resize(img, width, height, filter_name="box"):
    """imaging.Resize：先水平后垂直，两趟各自四舍五入到 uint8。

    filter_name: 'box'（imaging.Box）/ 'linear'（imaging.Linear）。
    width/height 传 0 表示按比例保持（对齐 基准实现的 dstW==0 / dstH==0 分支）。
    """
    src_h, src_w = img.shape[:2]
    dst_w, dst_h = int(width), int(height)
    if dst_w < 0 or dst_h < 0:
        raise ValueError("imaging.Resize: 宽高不能为负")
    if dst_w == 0 and dst_h == 0:
        raise ValueError("imaging.Resize: 宽高不能同时为 0")
    if src_w <= 0 or src_h <= 0:
        raise ValueError("imaging.Resize: 源图为空")

    if dst_w == 0:
        dst_w = max(1, int(math.floor(float(dst_h) * src_w / src_h + 0.5)))
    if dst_h == 0:
        dst_h = max(1, int(math.floor(float(dst_w) * src_h / src_w + 0.5)))

    if filter_name not in _FILTERS:
        raise ValueError("只实现了 box / linear 两种核，收到：%s" % filter_name)
    support, kernel_fn = _FILTERS[filter_name]

    out = img
    if src_w != dst_w and src_h != dst_h:
        out = _resize_axis(out, dst_w, support, kernel_fn, axis=1)
        out = _resize_axis(out, dst_h, support, kernel_fn, axis=0)
    elif src_w != dst_w:
        out = _resize_axis(out, dst_w, support, kernel_fn, axis=1)
    elif src_h != dst_h:
        out = _resize_axis(out, dst_h, support, kernel_fn, axis=0)
    else:
        return out.copy()
    return np.ascontiguousarray(out)


def resize_box(img, width, height):
    """imaging.Resize(img, w, h, imaging.Box)。"""
    return resize(img, width, height, "box")


def resize_linear(img, width, height):
    """imaging.Resize(img, w, h, imaging.Linear)。"""
    return resize(img, width, height, "linear")


def resize_lanczos(img, width, height):
    """imaging.Resize(img, w, h, imaging.Lanczos)。height=0 表示按比例算。"""
    return resize(img, width, height, "lanczos")


# ======================================================================
# 色彩调整
# ======================================================================

def adjust_contrast(img, percentage):
    """imaging.AdjustContrast：256 项 LUT 三段式映射，clamp 走四舍五入。

    参考:
      v = (100+percentage)/100
      0<=v<=1 : (0.5 + (i/255-0.5)*v) * 255
      1<v<2   : (0.5 + (i/255-0.5)*(1/(2-v))) * 255
      default : uint8(i/255+0.5) * 255          // 相当于 127.5 阈值二值化
    """
    percentage = min(max(float(percentage), -100.0), 100.0)
    v = (100.0 + percentage) / 100.0

    i = np.arange(256, dtype=np.float64)
    if 0.0 <= v <= 1.0:
        out = (0.5 + (i / 255.0 - 0.5) * v) * 255.0
    elif 1.0 < v < 2.0:
        out = (0.5 + (i / 255.0 - 0.5) * (1.0 / (2.0 - v))) * 255.0
    else:
        out = (i / 255.0 + 0.5).astype(np.uint8).astype(np.float64) * 255.0

    lut = clamp_u8(out)
    return lut[img]


def _hue_to_rgb(p, q, t):
    """imaging.hueToRGB。"""
    t = np.where(t < 0.0, t + 1.0, t)
    t = np.where(t > 1.0, t - 1.0, t)
    return np.where(
        t < 1.0 / 6.0, p + (q - p) * 6.0 * t,
        np.where(
            t < 1.0 / 2.0, q,
            np.where(t < 2.0 / 3.0, p + (q - p) * (2.0 / 3.0 - t) * 6.0, p),
        ),
    )


def _sat_core(r, g, b, multiplier):
    """AdjustSaturation 的逐像素核心（HSL 往返），输入为 0~1 的 float64 分量。

    抽出来是为了让"逐像素路径"和"256³ 查表路径"共用**同一份**算式——
    查表只是把同一算式在全部 (r,g,b) 组合上预先算一遍，数值不可能不同。
    """
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    l = (mx + mn) / 2.0
    d = mx - mn

    # s：d==0 时 基准实现 直接返回 (0, 0, l)
    safe = d > 0
    den_hi = 2.0 - mx - mn
    den_lo = mx + mn
    s = np.zeros_like(l)
    np.divide(d, den_hi, out=s, where=safe & (l > 0.5))
    np.divide(d, den_lo, out=s, where=safe & (l <= 0.5))

    # h：基准实现的 switch 按 r -> g -> b 的顺序取第一个命中的 max
    h = np.zeros_like(l)
    d_safe = np.where(safe, d, 1.0)
    is_r = safe & (mx == r)
    is_g = safe & ~is_r & (mx == g)
    is_b = safe & ~is_r & ~is_g
    h = np.where(is_r, (g - b) / d_safe + np.where(g < b, 6.0, 0.0), h)
    h = np.where(is_g, (b - r) / d_safe + 2.0, h)
    h = np.where(is_b, (r - g) / d_safe + 4.0, h)
    h = h / 6.0

    s = np.minimum(s * multiplier, 1.0)

    q = np.where(l < 0.5, l * (1.0 + s), l + s - l * s)
    p = 2.0 * l - q
    rr = _hue_to_rgb(p, q, h + 1.0 / 3.0)
    gg = _hue_to_rgb(p, q, h)
    bb = _hue_to_rgb(p, q, h - 1.0 / 3.0)

    gray = clamp_u8(l * 255.0)
    out = np.empty(r.shape + (3,), np.uint8)
    out[..., 0] = np.where(s == 0.0, gray, clamp_u8(rr * 255.0))
    out[..., 1] = np.where(s == 0.0, gray, clamp_u8(gg * 255.0))
    out[..., 2] = np.where(s == 0.0, gray, clamp_u8(bb * 255.0))
    return out


#: 饱和度查表缓存：percentage -> (256,256,256,3) uint8，约 50 MB/档
_SAT_LUT_CACHE = {}
#: 构建锁：首图时整页增强与各章裁剪块增强是并发的，避免多个线程各建一遍表
_SAT_LUT_LOCK = threading.Lock()


def _sat_lut(percentage):
    """按 percentage 惰性构建并缓存 256³ 饱和度查找表（uint8 进 uint8 出）。

    为什么值得：单张整页的逐像素 HSL 往返约 2.6s，而同一算式在 256³ 全组合上
    预计算一次只要约 2.9s（16 线程），之后每次整页调用降到约 0.12s。
    印章增强流水线每张图要调 3 次（整页 + 各裁剪块），所以第一张图打平、
    之后每张图省下约 2.9s。逐位等价：查表值由同一份 :func:`_sat_core` 算出。

    并发：流水线里整页增强与各章增强是同时跑的，首图可能有多个线程同时要表；
    加锁 + 二次检查，保证只建一次（否则会白烧几秒 CPU）。
    """
    key = round(float(percentage), 6)
    lut = _SAT_LUT_CACHE.get(key)
    if lut is not None:
        return lut

    with _SAT_LUT_LOCK:
        lut = _SAT_LUT_CACHE.get(key)
        if lut is not None:                     # 二次检查：等锁期间别人已建好
            return lut
        multiplier = 1.0 + key / 100.0
        lut = np.empty((256, 256, 256, 3), np.uint8)
        v = np.arange(256, dtype=np.float64) / 255.0

        def work(ri):
            r = np.full((256, 256), v[ri], np.float64)
            g = np.broadcast_to(v[:, None], (256, 256)).copy()
            b = np.broadcast_to(v[None, :], (256, 256)).copy()
            lut[ri] = _sat_core(r, g, b, multiplier)

        with ThreadPoolExecutor(cpu_workers()) as ex:
            list(ex.map(work, range(256)))
        _SAT_LUT_CACHE[key] = lut
    return lut


def adjust_saturation(img, percentage):
    """imaging.AdjustSaturation：**HSL** 空间 S *= (1 + percentage/100)，S 上限 1。

    注意 imaging 用的是 HSL（不是 HSV，也不是 LAB），且 hslToRGB 的输出
    走 imaging.clamp（四舍五入）。逐行实现 rgbToHSL / hslToRGB。

    uint8 三通道输入走 256³ 查表（见 :func:`_sat_lut`），其余 dtype 走逐像素路径，
    两条路径数值完全一致。
    """
    percentage = min(max(float(percentage), -100.0), 100.0)

    if isinstance(img, np.ndarray) and img.dtype == np.uint8 \
            and img.ndim == 3 and img.shape[2] == 3:
        lut = _sat_lut(percentage)
        return lut[img[..., 0], img[..., 1], img[..., 2]]

    multiplier = 1.0 + percentage / 100.0
    f = img.astype(np.float64) / 255.0
    return _sat_core(f[:, :, 0], f[:, :, 1], f[:, :, 2], multiplier)


# ======================================================================
# AdjustSigmoid（基准实现）
# ======================================================================

def adjust_sigmoid(img, midpoint=0.5, factor=5.0):
    """imaging.AdjustSigmoid：sigmoid 曲线拉开中间调对比度，256 项 LUT。

    参考:
      a = min(max(midpoint,0),1); b = |factor|
      sig0 = sigmoid(a,b,0); sig1 = sigmoid(a,b,1)
      if |sig1-sig0| < 1e-6 { return Clone }          # 退化保护
      lut[i] = clamp((sigmoid(a,b,i/255) - sig0)/(sig1 - sig0) * 255)
      sigmoid(a,b,x) = 1 / (1 + exp(b*(a-x)))

    clamp 走四舍五入，与 detect.py 里的截断版本最多差 1 级。
    """
    if factor == 0:
        return img.copy()

    a = min(max(float(midpoint), 0.0), 1.0)
    b = abs(float(factor))

    def _sigmoid(x):
        return 1.0 / (1.0 + np.exp(b * (a - x)))

    sig0 = _sigmoid(0.0)
    sig1 = _sigmoid(1.0)
    if abs(sig1 - sig0) < 1.0e-6:
        return img.copy()

    i = np.arange(256, dtype=np.float64) / 255.0
    lut = clamp_u8((_sigmoid(i) - sig0) / (sig1 - sig0) * 255.0)
    return lut[img]
