# -*- coding: utf-8 -*-
"""透视裁剪的输出规格：A4 300 DPI 上限 / 原图尺寸。

设计约束
--------
* 只做“降采样”，不做“放大”。裁剪后的纸张本身已经小于 A4@300 时，保持
  原始像素，避免无意义的插值。
* 判断对象是**透视裁剪后的纸张尺寸**，不是整张原图。原图很大但纸张只占
  一小块时，裁剪结果可能已经低于 A4@300，此时不压缩。
* 真正缩小发生在 ``warpPerspective`` 的目标画布上，不做“先 resize 整图再
  warp”。这样只重采样一次，后续滤镜拿到的就是受限后的小图。
* 输出尺寸只保证“不超过 A4@300 的等比缩放”，不强制补白成精确 A4；需要
  精确 A4 画布时，应在滤镜之后补白，不能让白边参与滤镜计算。
"""

import math

from .crop_modes import (
    A4_LONG_MM,
    A4_SHORT_MM,
    DEFAULT_DPI,
    MODE_A4_300,
    MODE_CHOICES,
    MODE_ORIGINAL,
    mode_label,
    normalize_mode,
)
from .warp import quad_dst_size, warp_perspective


def a4_pixel_size(dpi=DEFAULT_DPI, landscape=False):
    """A4 在指定 DPI 下的像素尺寸；300 DPI 为 2480×3508 / 3508×2480。"""
    dpi = float(dpi)
    short = int(round(A4_SHORT_MM / 25.4 * dpi))
    long = int(round(A4_LONG_MM / 25.4 * dpi))
    return (long, short) if landscape else (short, long)


def cap_size(width, height, dpi=DEFAULT_DPI):
    """返回 ``(target_w, target_h, scale)``，只缩小、不放大。

    * 裁剪结果本身不超过 A4@dpi：原样返回，scale=1.0；
    * 接近 A4 比例（±8%）：按横/竖 A4 包围盒等比缩小；
    * 正方形/长条等非 A4 比例：按 A4 的像素面积和最长边双重封顶，
      避免为了凑短边把某一维压得过狠。
    """
    width = float(width)
    height = float(height)
    if width <= 0 or height <= 0:
        return 1, 1, 1.0
    landscape = width > height
    target_w, target_h = a4_pixel_size(dpi, landscape=landscape)
    long_side = float(max(target_w, target_h))
    area = float(target_w * target_h)

    aspect = max(width, height) / min(width, height)
    a4_aspect = long_side / float(min(target_w, target_h))
    if abs(aspect - a4_aspect) <= 0.08 * a4_aspect:
        scale = min(1.0, target_w / width, target_h / height)
    else:
        scale = min(1.0, long_side / max(width, height),
                    math.sqrt(area / (width * height)))
    if scale >= 1.0:
        return int(round(width)), int(round(height)), 1.0
    return (max(1, int(round(width * scale))),
            max(1, int(round(height * scale))), float(scale))


def render_crop(img, quad, mode=MODE_A4_300, dpi=DEFAULT_DPI,
                sharpen=True, backend="auto"):
    """按模式裁剪：返回 ``(out, info)``。

    ``mode``:
      * ``MODE_A4_300``：裁剪后超过 A4@300 才等比压缩，否则保持原像素；
      * ``MODE_ORIGINAL``：完全保持裁剪后的原始像素。

    ``info`` 里的 ``scale`` 是实际缩放比例（1.0 表示没有压缩），
    ``capped`` 表示是否发生了压缩，便于 UI/日志显示。
    """
    mode = normalize_mode(mode)
    native_w, native_h = quad_dst_size(quad)

    if mode == MODE_ORIGINAL:
        target_w, target_h = int(round(native_w)), int(round(native_h))
        scale = 1.0
    else:
        target_w, target_h, scale = cap_size(native_w, native_h, dpi=dpi)

    out = warp_perspective(
        img, quad, sharpen=sharpen, backend=backend,
        dst_size=(target_w, target_h),
    )
    info = {
        "mode": mode,
        "dpi": int(round(float(dpi))),
        "native_size": (int(round(native_w)), int(round(native_h))),
        "output_size": (out.shape[1], out.shape[0]),
        "target_size": (target_w, target_h),
        "scale": round(scale, 4),
        "capped": scale < 0.9999,
    }
    return out, info


__all__ = [
    "MODE_A4_300",
    "MODE_ORIGINAL",
    "MODE_CHOICES",
    "DEFAULT_DPI",
    "normalize_mode",
    "mode_label",
    "a4_pixel_size",
    "cap_size",
    "render_crop",
]
