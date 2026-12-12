# -*- coding: utf-8 -*-
"""输出 DPI 元数据的口径：读来源 DPI、决定导出该写多少 DPI。

为什么单独一个模块：
    ``image_io`` 管像素的读/写，DPI 是"像素换算成物理尺寸"的元数据，
    两者生命周期不同（读图时的 DPI 要跟着 DocState 走到导出）。放在这里
    也避免和输入护栏的改动互相牵扯。

口径（与「压缩裁剪 / 裁剪原图」两个模式对应）：
    * 压缩裁剪（a4_300）：像素被等比缩小了 ``scale``，物理尺寸不变，
      所以导出 DPI = 来源 DPI × scale；来源 DPI 未知时按产品约定写 300。
      例：600 DPI 的 A4 页被压到 2480×3508（scale 0.5）→ 300 DPI；
      600 DPI 的小票（未触发压缩，scale 1）→ 仍是 600 DPI。
    * 裁剪原图（original）：像素没动，导出就写来源 DPI；未知则不写，
      不能凭空标 300（那会把 A4 印成 A4 的 1.x 倍）。
    * 只旋转/只滤镜没裁剪：同理保留来源 DPI。
"""

import warnings

from PIL import Image

#: 来源 DPI 的合理范围；超出按"不可信"处理（有些文件写 1×1 或 0）
MIN_DPI = 50
MAX_DPI = 2400


def _rational(value):
    """把 EXIF 的 IFDRational / (分子,分母) / 数字统一成 float；失败返回 0。"""
    try:
        if isinstance(value, tuple) and len(value) == 2:
            den = float(value[1])
            return float(value[0]) / den if den else 0.0
        return float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def _plausible(value):
    value = _rational(value)
    if value < MIN_DPI or value > MAX_DPI:
        return None
    return int(round(value))


def read_source_dpi(path):
    """读文件的打印分辨率（每英寸点数）；读不到/不可信返回 None。

    只读文件头，不解码像素。支持 JPEG 的 JFIF 密度、PNG 的 pHYs、
    TIFF 的 Resolution，以及 EXIF 里的 XResolution/YResolution（含厘米单位）。
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with Image.open(path) as im:
                dpi = im.info.get("dpi")
                if dpi:
                    x = _plausible(dpi[0])
                    y = _plausible(dpi[1])
                    if x and y:
                        # 扫描仪常写 300×299 这种，取均值；差太多则认为不可信
                        if abs(x - y) <= max(1, int(0.01 * max(x, y))):
                            return int(round((x + y) / 2.0))
                    elif x or y:
                        return x or y

                exif = im.getexif()
                if not exif:
                    return None
                x = _plausible(exif.get(282))     # XResolution
                y = _plausible(exif.get(283))     # YResolution
                unit = exif.get(296)              # 1=英寸 2=英寸 3=厘米
                if unit == 3:
                    x = int(round(x * 2.54)) if x else None
                    y = int(round(y * 2.54)) if y else None
                if x and y and abs(x - y) <= max(1, int(0.01 * max(x, y))):
                    return int(round((x + y) / 2.0))
                return x or y
    except Exception:                          # noqa: BLE001  读不到就当未知
        return None


def output_dpi(source_dpi, crop_mode, crop_info, default_dpi=300):
    """按裁剪模式算出导出该写的 DPI（None 表示不写）。"""
    mode = str(crop_mode or "").strip().lower()
    if crop_info is None:                      # 没裁剪：只可能旋转/滤镜
        return source_dpi
    if mode in ("original", "raw", "none", "原图", "原图尺寸"):
        return source_dpi
    if source_dpi:
        try:
            scale = float(crop_info.get("scale", 1.0))
        except (TypeError, ValueError):
            scale = 1.0
        return max(1, int(round(source_dpi * max(0.0, scale))))
    return int(default_dpi)


__all__ = ["MIN_DPI", "MAX_DPI", "read_source_dpi", "output_dpi"]
