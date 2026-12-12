# -*- coding: utf-8 -*-
"""flatten_image 原地改写的一致性自检（审计 B4）。

`three_filters.flatten_image` 为了降峰值改成了"除法→原地乘→原地钳位"。
这里用旧公式（逐步新建数组）在小图上对拍，要求输出**逐位相同**。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

import sealscan.core.three_filters as tf


def old_formula(src, strength):
    h, w = src.shape[:2]
    scale = min(1.0, 400.0 / float(w))
    small = tf.ic.resize_box(src, int(w * scale), int(h * scale))
    bg = tf.ic.resize_linear(tf.ic.blur(small, 25.0), w, h)
    s = src.astype(np.float64)
    b = np.maximum(bg.astype(np.float64), 1.0)
    val = (s / b) * 255.0
    val = val * float(strength) + s * (1.0 - float(strength))
    return np.clip(val, 0.0, 255.0).astype(np.uint8)


def main():
    # 造一张有渐变阴影 + 黑字 + 红章的"文档"
    h, w = 180, 240
    src = np.full((h, w, 3), 232, np.uint8)
    src = (src.astype(np.int16) - np.linspace(0, 40, w)[None, :, None]).clip(0, 255).astype(np.uint8)
    src[40:150, 40:200] = 30
    src[100:140, 150:190] = (190, 45, 45)

    for strength in (0.5, 0.8, 1.5):
        old = old_formula(src, strength)
        new = tf.flatten_image(src, strength)
        diff = int(np.count_nonzero(old != new))
        assert diff == 0, "strength=%.1f 有 %d 个像素不同" % (strength, diff)
        print("  OK  strength=%.1f 逐位相同（%d×%d）" % (strength, w, h))
    print("\n全部通过")


if __name__ == "__main__":
    main()
