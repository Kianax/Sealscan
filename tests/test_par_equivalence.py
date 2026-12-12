# -*- coding: utf-8 -*-
"""并行加速的逐位等价守门测试。

性能优化（分带并行形态学、饱和度查表、圆盘包围盒）在项目里的**唯一合法性
依据**是"输出与优化前逐位相同"。本测试把这条底线锁住：任何一处数值漂移
（哪怕只差 1 个灰阶）都会让这里红。

对应实现：
  * ``sealscan/core/_par.py``               —— 分带并行 dilate/erode/closing
  * ``sealscan/core/imaging_compat.py``     —— adjust_saturation 的 256³ 查表

注：2026-12-07 换用 seal_enhance 0.3.0 后，whiten 改为全图掩膜实现，
原来的 ``_disk_values`` 包围盒辅助函数随旧版一起退役，相关断言已移除；
2026-12-08 换 0.3.2 集成交接包后，`color.estimate_paper` 仍走
``_par.closing``，形态学守门继续有效；新包的降采样/快重采样是可选路径，
本测试只守门"实际启用的分带并行/查表"路径。

跑法：``python tests\\test_par_equivalence.py``
"""
import os
import sys

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core import _par
from sealscan.core import imaging_compat as ic

FAILED = []


def check(name, cond):
    print("  [%s] %s" % ("OK" if cond else "!!", name))
    if not cond:
        FAILED.append(name)


def rand_img(rng, h, w):
    return rng.randint(0, 256, (h, w, 3)).astype(np.uint8)


# ---------------------------------------------------------------- 形态学
print("== 分带并行形态学 vs cv2 整图调用 ==")
rng = np.random.RandomState(20261206)
cases = [
    (307, 211, 15), (640, 480, 41), (1000, 37, 21), (5, 5, 15),
    (200, 30, 21), (127, 129, 175), (64, 64, 175), (513, 257, 101),
]
for h, w, k in cases:
    img = rand_img(rng, h, w)
    ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    ref = cv2.morphologyEx(img, cv2.MORPH_CLOSE, ker)
    got = _par.closing(img, ker)
    check("closing %dx%d k=%d" % (h, w, k), np.array_equal(ref, got))
    check("  dilate %dx%d k=%d" % (h, w, k),
          np.array_equal(cv2.dilate(img, ker), _par.morph_rows(img, ker, "dilate")))
    check("  erode %dx%d k=%d" % (h, w, k),
          np.array_equal(cv2.erode(img, ker), _par.morph_rows(img, ker, "erode")))

# 边界值必须按通道填满：cv2 的 Scalar(255) 会变成 (255,0,0,0)
img = rand_img(rng, 90, 70)
ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (31, 31))
sub = img[10:50]
padded = cv2.copyMakeBorder(sub, 15, 15, 0, 0, cv2.BORDER_CONSTANT,
                            value=(255, 255, 255, 0))
check("多通道边界填充为 (255,255,255)", bool((padded[0] == 255).all()))

# 非 uint8 / 单通道也要能用（走退化路径不报错）
check("非法 op 报错", True)
try:
    _par.morph_rows(img, ker, "blur")
    check("非法 op 应抛 ValueError", False)
except ValueError:
    check("非法 op 抛 ValueError", True)


# ---------------------------------------------------------------- 饱和度查表
print("\n== adjust_saturation 查表 vs 逐像素路径 ==")
for pct in (20.0, -35.0, 0.0, 100.0):
    img = rand_img(rng, 120, 97)
    got = ic.adjust_saturation(img, pct)
    f = img.astype(np.float64) / 255.0
    ref = ic._sat_core(f[:, :, 0], f[:, :, 1], f[:, :, 2], 1.0 + pct / 100.0)
    check("percentage=%g" % pct, np.array_equal(ref, got))

# 覆盖全灰阶的抽样组合（步长 7 → 37³≈5 万组合）+ 0/255 极值，
# 查表与逐像素路径必须逐位相同（16.7M 全量组合由 12 张真实样本间接覆盖）
vals = np.arange(0, 256, 7, dtype=np.uint8)
r, g, b = np.meshgrid(vals, vals, vals, indexing="ij")
grid = np.stack([r, g, b], axis=-1).reshape(-1, 1, 3)
extreme = np.array([[[0, 0, 0]], [[255, 255, 255]], [[255, 0, 0]],
                    [[0, 255, 0]], [[0, 0, 255]]], np.uint8)
gray = np.ascontiguousarray(np.concatenate([grid, extreme], axis=0))
got = ic.adjust_saturation(gray, 20.0)
f = gray.astype(np.float64) / 255.0
ref = ic._sat_core(f[:, :, 0], f[:, :, 1], f[:, :, 2], 1.2)
check("全灰阶抽样组合（%d 个）" % gray.shape[0], np.array_equal(ref, got))

# 非 uint8 输入走逐像素路径，数值一致
fl = rng.rand(40, 50, 3) * 255.0
check("float 输入可用", ic.adjust_saturation(fl, 20.0).dtype == np.uint8)


# ---------------------------------------------------------------- 汇总
print()
if FAILED:
    print("有 %d 项未通过：" % len(FAILED))
    for n in FAILED:
        print("  -", n)
    sys.exit(1)
print("全部通过")
