# -*- coding: utf-8 -*-
"""seal_enhance 0.4.1 纯白化契约：色轴参数存在、章内锐化只作用于章盘内。

这是集成层的回归护栏，不依赖真实样本：
  * 模块默认仍保持 seal_sharpen=0（向后兼容），生产参数由 pipeline 显式开 1.0；
  * 新增的 edge_fill / ink_neutral_suppress 默认关闭，不改变现有输出；
  * seal_sharpen 的效果必须严格限制在章盘内，盘外纸面/文字一个像素都不能动；
  * seal_sharpen=0 必须与默认 WhitenParams() 逐像素一致。

用法：python tests\\test_seal_whiten_v04.py
"""
from __future__ import annotations

import os
import sys
from dataclasses import replace

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core.seal_enhance import pipeline, whiten  # noqa: E402


def synthetic_page(w=1400, h=1000):
    """白纸 + 黑字 + 一枚实心红章（BGR，算法包口径）。"""
    img = np.full((h, w, 3), 243, np.uint8)
    rng = np.random.RandomState(11)
    img = np.clip(img.astype(np.int16)
                  + rng.randint(-5, 6, img.shape), 0, 255).astype(np.uint8)
    for row in range(80, h - 70, 58):
        for col in range(70, w - 70, 52):
            if rng.rand() < 0.7:
                img[row:row + 24, col:col + 28] = (35, 35, 35)
    cx, cy, r = w // 2, h // 2, 150
    yy, xx = np.mgrid[0:h, 0:w]
    d2 = (xx - cx) ** 2 + (yy - cy) ** 2
    img[(d2 < (r + 9) ** 2) & (d2 > (r - 5) ** 2)] = (45, 45, 205)
    img[(np.abs(xx - cx) + np.abs(yy - cy)) < 52] = (60, 60, 225)
    return img, (cx, cy, r + 10)


def main():
    page, seal = synthetic_page()
    default = whiten.WhitenParams()
    print("default: ink_gain=%s seal_axis=%s seal_sharpen=%s"
          % (default.ink_gain, default.seal_axis, default.seal_sharpen))
    assert default.ink_gain == 1.45
    assert default.seal_axis is True
    assert default.seal_sharpen == 0.0
    assert default.edge_fill is False
    assert default.ink_neutral_suppress == 0.0
    assert pipeline.SEAL_SHARPEN == 1.0
    assert pipeline._whiten_params().seal_sharpen == 1.0

    base, _ = whiten.whiten(page, default, seals=[seal])
    zero, _ = whiten.whiten(page, replace(default, seal_sharpen=0.0), seals=[seal])
    sharp, _ = whiten.whiten(page, replace(default, seal_sharpen=1.0), seals=[seal])
    print("shapes:", base.shape, sharp.shape, "dtype:", sharp.dtype)
    assert base.shape == page.shape and sharp.dtype == np.uint8
    assert np.array_equal(base, zero), "seal_sharpen=0 必须与默认逐像素一致"

    c = (seal[0], seal[1], int(seal[2] * 1.05))
    disk = np.zeros(page.shape[:2], np.uint8)
    cv2.circle(disk, (c[0], c[1]), c[2], 1, -1)
    disk = disk.astype(bool)
    diff = cv2.absdiff(base, sharp).max(axis=2)
    outside_changed = int(np.count_nonzero(diff[~disk]))
    inside_changed = int(np.count_nonzero(diff[disk]))
    print("sharpen diff: inside=%d outside=%d max=%d"
          % (inside_changed, outside_changed, int(diff.max())))
    assert outside_changed == 0, "章外像素被锐化污染"
    assert inside_changed > 100, "章内锐化没有生效"

    # 无章输入必须完全无副作用（seals=[] 时不会凭空锐化纸面）
    a, _ = whiten.whiten(page, default, seals=[])
    b, _ = whiten.whiten(page, replace(default, seal_sharpen=1.0), seals=[])
    assert np.array_equal(a, b), "无章图被 seal_sharpen 改动"

    # 可复现
    again, _ = whiten.whiten(page, replace(default, seal_sharpen=1.0), seals=[seal])
    assert np.array_equal(sharp, again), "章内锐化不可复现"
    print("全部通过")


if __name__ == "__main__":
    main()
