# -*- coding: utf-8 -*-
"""缩略图解码（文件列表用）。

为什么单独一个模块：
    - 列表里要显示几十张小图，绝不能每张都 `load_image()` 解全尺寸；
    - JPEG 用 `Image.draft()` 让解码器直接按 1/2、1/4、1/8 降采样输出，
      4000×3000 的图取 80px 缩略图能快一个数量级；
    - 仍然走 `exif_transpose`，竖拍照片在列表里方向是对的。
"""

import contextlib

import numpy as np
from PIL import Image, ImageOps

from .image_io import ImageLoadError, PIL_FORMATS, inspect_image


def load_thumbnail(path, max_w=80, max_h=104,
                   max_pixels=None, max_file_mb=None):
    """读成缩略图 -> (h, w, 3) uint8 RGB；失败抛异常由调用方兜。

    max_w/max_h 建议传显示尺寸的 2 倍（高分屏），这里不做 DPR 判断。
    解码前先走 ``inspect_image`` 的 header 护栏：100MP 的 PNG 再小也不能
    进入 Pillow 的全图解码，避免列表缩略图把内存打穿。
    """
    kwargs = {}
    if max_pixels is not None:
        kwargs["max_pixels"] = max_pixels
    if max_file_mb is not None:
        kwargs["max_file_mb"] = max_file_mb
    inspect_image(path, **kwargs)

    with Image.open(path, formats=PIL_FORMATS) as src:
        im = ImageOps.exif_transpose(src)
        # 只有 JPEG 支持 draft；非 JPEG 会抛异常或用不上，直接忽略
        with contextlib.suppress(Exception):
            im.draft("RGB", (int(max_w * 2), int(max_h * 2)))
        rgb = im.convert("RGB")
        rgb.thumbnail((int(max_w), int(max_h)), Image.Resampling.LANCZOS)
        return np.asarray(rgb, dtype=np.uint8)


def image_size(path, max_pixels=None, max_file_mb=None):
    """只读文件头拿原始像素尺寸 -> (w, h)；失败返回 (0, 0)。

    与 load_image/load_thumbnail 共用 format/体积/像素策略；超限文件不会
    为了拿尺寸而解码。失败统一返回 (0, 0)，由主加载流程展示中文原因。
    """
    kwargs = {}
    if max_pixels is not None:
        kwargs["max_pixels"] = max_pixels
    if max_file_mb is not None:
        kwargs["max_file_mb"] = max_file_mb
    try:
        _, w, h = inspect_image(path, **kwargs)
    except (ImageLoadError, OSError, ValueError):
        return 0, 0
    else:
        return w, h
