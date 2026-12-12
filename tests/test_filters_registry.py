# -*- coding: utf-8 -*-
"""滤镜注册表契约自检（v2.0 单滤镜版）。

  1) 注册表结构：唯一滤镜 seal_stitch（净化扫描），key 唯一、
     文字/悬停说明齐全、分组正确；旧 key（seal_plus 及 v1.x 各滤镜）已移除；
  2) 执行契约：apply_filter 不改入参、返回新数组、输出同形状同 dtype；
     未知 key 抛 KeyError；缺图抛 ValueError；
  3) 小图可用性：cv2 4.5.5 的 connectedComponentsWithStats(connectivity=4)
     在小图上抛 error 是已知库缺陷，seal_enhance 全部用 8 邻接，不暴露。

用法（目标基线环境 python）：
    python tests/test_filters_registry.py
"""
from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core import filters                      # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print("  %-56s %s %s" % (name, "OK" if cond else "FAIL", detail))
    if not cond:
        FAILS.append(name + (" " + detail if detail else ""))


def main():
    print("=== 1) 注册表结构（单滤镜）===")
    specs = filters.all_filters()
    keys = [s.key for s in specs]
    check("只有一个滤镜（v2.0 精简口径）", len(specs) == 1, "共 %d 个" % len(specs))
    check("key 唯一", len(set(keys)) == len(keys))
    check("唯一滤镜是 seal_stitch（净化扫描）",
          keys == ["seal_stitch"] and specs[0].label == "净化扫描")
    check("每个滤镜都有按钮文字", all(s.label for s in specs))
    check("每个滤镜都有悬停说明", all(s.tooltip for s in specs))
    check("分组顺序：['滤镜']", [g[0] for g in filters.groups()] == ["滤镜"])
    for old in ("seal_plus", "bw", "seal", "seal_refine",
                "flatten", "magic", "seal_v12"):
        try:
            filters.get(old)
            check("旧 key「%s」已从注册表移除" % old, False)
        except KeyError:
            check("旧 key「%s」已从注册表移除" % old, True)
    try:
        filters.get("nope")
        check("未知 key 抛 KeyError", False)
    except KeyError:
        check("未知 key 抛 KeyError", True)

    print()
    print("=== 2) 执行契约（不改入参、返回新数组）===")
    rng = np.random.RandomState(3)
    src = rng.randint(0, 255, (300, 420, 3)).astype(np.uint8)
    base = src.copy()
    out = filters.apply_filter("seal_stitch", src)
    check("输出 (300, 420, 3) uint8，入参未被修改",
          out.shape == src.shape and out.dtype == np.uint8
          and np.array_equal(src, base))
    check("返回值不是入参本身", out is not src)
    try:
        filters.apply_filter("seal_stitch", None)
        check("缺图抛 ValueError", False)
    except ValueError:
        check("缺图抛 ValueError", True)

    print()
    print("=== 3) 小图可用性（cv2 4.5.5 connectivity=4 缺陷不暴露）===")
    try:
        import cv2

        small = np.full((120, 160, 3), 245, np.uint8)
        small[40:80, 50:110] = (40, 40, 200)
        try:
            cv2.connectedComponentsWithStats(
                (small[:, :, 0] > 100).astype(np.uint8), 4)
            print("  （本机 cv2 %s 的 connectivity=4 未复现缺陷，跳过对照）"
                  % cv2.__version__)
        except cv2.error:
            print("  cv2 %s connectivity=4 抛异常（error），8 邻接兜底路径生效"
                  % cv2.__version__)
        out_small = filters.apply_filter("seal_stitch", small)
        check("「净化扫描」在 160x120 小图上可用", out_small.shape == small.shape)
    except ImportError:
        check("cv2 可用", False)

    print()
    if FAILS:
        print("失败 %d 项：" % len(FAILS))
        for f in FAILS:
            print("  - " + f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
