# -*- coding: utf-8 -*-
"""裁剪规格的轻量定义（不依赖 numpy / OpenCV）。

主窗口启动时只需要菜单里的两个规格常量和显示名；真正做透视裁剪的
``crop_output.render_crop`` 会 import warp（进而 import cv2），这条重依赖
不应该拖慢首帧。因此把规格常量与纯字符串函数单独放在这里，主窗口只 import
本模块；需要真正裁剪时再按需加载 crop_output。
"""

MODE_A4_300 = "a4_300"
MODE_ORIGINAL = "original"

#: UI 菜单顺序：默认项必须排第一
MODE_CHOICES = (
    (MODE_A4_300, "压缩裁剪"),
    (MODE_ORIGINAL, "裁剪原图"),
)

A4_SHORT_MM = 210.0
A4_LONG_MM = 297.0
DEFAULT_DPI = 300


def normalize_mode(mode):
    """把 UI/配置里的别名归一成两个常量；未知值按默认 A4 上限处理。"""
    value = str(mode or "").strip().lower()
    if value in ("original", "raw", "none", "原图", "原图尺寸"):
        return MODE_ORIGINAL
    return MODE_A4_300


def mode_label(mode):
    mode = normalize_mode(mode)
    for key, label in MODE_CHOICES:
        if key == mode:
            return label
    return MODE_CHOICES[0][1]
