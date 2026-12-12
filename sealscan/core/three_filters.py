# -*- coding: utf-8 -*-
"""魔法增强引擎（ModeMagicColor）。

只保留「魔法增强」单滤镜，作为印章增强·纯白版流水线里的 enhancer
（见 seal_enhance/magic_stitch.load_magic_filter），不再作为独立滤镜按钮。

约定：
  * 输入输出都是 numpy uint8 **RGB**（H, W, 3），不是 BGR，也不带 alpha。
  * 算子全部走 imaging_compat。
  * 支持 ModeMagicColor(1)：去阴影 flatten → 饱和度 +20 → 对比度 +15。"""

from dataclasses import dataclass

import numpy as np

from . import imaging_compat as ic

__all__ = [
    "ModeMagicColor",
    "ProcessOptions", "default_options",
    "process", "flatten_image",
]


# ======================================================================
# 模式常量（基准实现:17-64，仅保留在用的）
# ======================================================================

ModeMagicColor = 1        # 增亮/彩色增强（魔法增强）


# ======================================================================
# 参数结构（基准实现:66-94，裁剪为在用字段）
# ======================================================================

@dataclass
class ProcessOptions:
    """魔法增强用到的参数（字段语义与 基准实现的 ProcessOptions 一致）。"""

    filter_mode: int = ModeMagicColor       # FilterMode（仅支持 ModeMagicColor）
    shadow_removal_strength: int = 0        # ShadowRemovalStrength 0-100（去阴影微调）
    contrast_enhance: int = 0               # ContrastEnhance 0-100（对比度微调）


def default_options():
    """对应 基准实现的 DefaultOptions() 的在用子集。"""
    return ProcessOptions()


# ======================================================================
# 像素辅助
# ======================================================================

def _clamp(v):
    """只钳位，不取整（uint8() 转换时再截断）。"""
    return np.clip(v, 0.0, 255.0)


# ======================================================================
# 背景光斑归一化 flatten_image（基准实现:887-922，魔法增强第 1 步）
# ======================================================================

def flatten_image(src, strength):
    """对应 FlattenImage：除法归一化去阴影，保留原色。

    ① 缩到宽 400（imaging.Box，只缩不放）
    ② imaging.Blur σ=25 估背景光斑
    ③ imaging.Linear 放大回原尺寸
    ④ 逐通道 val = (src / bg) * 255，bg < 1 时取 1
    ⑤ 按 strength 与原图线性混合：val*s + src*(1-s)，uint8(clamp()) 截断取整
    """
    h, w = src.shape[:2]

    scale = 400.0 / float(w)
    if scale > 1.0:
        scale = 1.0
    small_w = int(float(w) * scale)
    small_h = int(float(h) * scale)

    small = ic.resize_box(src, small_w, small_h)
    bg_small = ic.blur(small, 25.0)
    bg = ic.resize_linear(bg_small, w, h)

    s = src.astype(np.float64)
    # bg 是 uint8，直接与 1.0 比较会一次性提升成 float64；先 astype 再 maximum
    # 会多占一整张 float64（6.4MP 约 147MB），两者数值完全相同。
    b = np.maximum(bg, 1.0).astype(np.float64)
    # 下面全用原地运算：逐步 out= 只保留一份 float64 中间量，
    # 与 (s/b)*255*strength + s*(1-strength) 的逐元素运算顺序一致，结果逐位相同（审计 B4）。
    val = np.divide(s, b)
    val *= 255.0
    val *= float(strength)
    val += s * (1.0 - float(strength))
    del s, b
    np.clip(val, 0.0, 255.0, out=val)      # 原地钳位，省掉 np.clip 的整张副本
    return val.astype(np.uint8)


# ======================================================================
# 主入口（基准实现:79-241，仅保留 ModeMagicColor 分支）
# ======================================================================

def process(src, opts=None):
    """魔法增强：去阴影 → 饱和度 +20 → 对比度 +15 + 微调。

    src: numpy uint8 RGB (H, W, 3)；返回同形状的 uint8 RGB。
    """
    if opts is None:
        opts = default_options()
    if opts.filter_mode != ModeMagicColor:
        raise NotImplementedError(
            "本引擎仅保留 ModeMagicColor(1)（魔法增强），收到模式 %d"
            % opts.filter_mode
        )

    # 1. 光照均衡化（去阴影）：基线 0.5 + 微调，上限 1.5
    strength = 0.5 + float(opts.shadow_removal_strength) / 100.0
    if strength > 1.5:
        strength = 1.5
    res = flatten_image(src, strength)

    # 2. 彩色增强
    res = ic.adjust_saturation(res, 20)
    res = ic.adjust_contrast(res, 15 + float(opts.contrast_enhance) * 0.5)
    return res
