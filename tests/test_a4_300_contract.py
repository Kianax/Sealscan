# -*- coding: utf-8 -*-
"""A4@300 输出规格的契约自检（审计批次 C1）。

口径（crop_output.py 的设计约束）：
  * 只缩小、不放大；
  * 判断对象是裁剪后的纸张，不是整张原图；
  * A4 比例（±8%）按横/竖 A4@300 包围盒等比缩；
  * 非 A4 比例（正方形、长条）按 A4 面积 + 最长边双封顶；
  * 不强制补白成精确 A4。

本用例断言：
  1) A4@300 = 2480×3508（横版 3508×2480），600 DPI 翻倍；
  2) 网格输入下：scale≤1、不会放大、输出不超过封顶、宽高比不变；
  3) 600 DPI 的 A4 页正好压到 2480×3508；2481×3508 只缩 1px 但必须 ≤ 上限；
  4) 真跑 render_crop：小图不缩放（capped=False）、大图必封顶，info 字段自洽。

用法：python tests/test_a4_300_contract.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from sealscan.core.crop_output import (
    MODE_A4_300,
    MODE_ORIGINAL,
    a4_pixel_size,
    cap_size,
    render_crop,
)

A4_AREA = 2480 * 3508


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError("%s 失败 %s" % (name, detail))
    print("  OK  %s %s" % (name, detail))


def check_cap(w, h):
    tw, th, scale = cap_size(w, h)
    assert 0 < scale <= 1.0, "scale 越界 %s %s" % ((w, h), scale)
    if scale >= 1.0:
        assert (tw, th) == (w, h), "不该动尺寸：%s -> %s" % ((w, h), (tw, th))
        return
    assert tw <= w and th <= h, "放大/超原图：%s -> %s" % ((w, h), (tw, th))
    # 宽高比：允许 1px 舍入（长条图上 1px 会让比值看起来差很多，按像素差判）
    assert abs(tw - w * scale) <= 1.01 and abs(th - h * scale) <= 1.01, \
        "缩放不一致：%s -> %s scale=%.6f" % ((w, h), (tw, th), scale)
    landscape = w > h
    max_w, max_h = (3508, 2480) if landscape else (2480, 3508)
    a4_aspect = max_w / float(max_h)
    aspect = max(w, h) / float(min(w, h))
    if abs(aspect - a4_aspect) <= 0.08 * a4_aspect:
        assert tw <= max_w and th <= max_h, "A4 包围盒超限：%s -> %s" % ((w, h), (tw, th))
    else:
        assert max(tw, th) <= 3508 + 1, "最长边超限：%s -> %s" % ((w, h), (tw, th))
        assert tw * th <= A4_AREA * 1.005, "面积超限：%s -> %s" % ((w, h), (tw, th))


def unit_checks():
    check("A4@300 竖版", a4_pixel_size(300) == (2480, 3508), str(a4_pixel_size(300)))
    check("A4@300 横版", a4_pixel_size(300, landscape=True) == (3508, 2480))
    check("A4@600 翻倍", a4_pixel_size(600) == (4961, 7016), str(a4_pixel_size(600)))

    check("刚好 A4@300 不动", cap_size(2480, 3508) == (2480, 3508, 1.0))
    check("小于 A4@300 不动", cap_size(2000, 2800)[2] == 1.0)
    check("600dpi 的 A4 压一半", cap_size(4960, 7016) == (2480, 3508, 0.5),
          str(cap_size(4960, 7016)))
    check("超 1px 也只降不升", cap_size(2481, 3508)[2] < 1.0)
    check("正方形不压短边", cap_size(1000, 1000) == (1000, 1000, 1.0))

    w, h, s = cap_size(8000, 1000)
    check("8:1 长条按最长边封顶", max(w, h) <= 3508 and s < 1.0, "%s scale=%.3f" % ((w, h), s))
    w, h, s = cap_size(3000, 4000)
    check("4:3 大图压到 A4 包围盒", (w, h) == (2480, 3307), str((w, h)))
    check("横版大图按横版包围盒", cap_size(4000, 3000)[:2] == (3307, 2480))

    bad = []
    vals = [100, 500, 1000, 2000, 2479, 2480, 2481, 3000, 3507, 3508, 3509, 4000, 4961, 7016]
    for w in vals:
        for h in vals:
            try:
                check_cap(w, h)
            except AssertionError as exc:
                bad.append(str(exc))
    check("网格 %d 组全部满足不变量" % (len(vals) ** 2), not bad, bad[:2])


def render_checks(tmp):
    # 小图（800×600 的四边形）：低于 A4@300，压缩模式也必须原样保留
    small = np.full((600, 800, 3), 240, np.uint8)
    small[40:560, 40:760] = 200
    quad = [(40, 40), (760, 40), (760, 560), (40, 560)]
    out, info = render_crop(small, quad, mode=MODE_A4_300, sharpen=False)
    check("小图压缩模式不缩放",
          (out.shape[1], out.shape[0]) == info["native_size"] and info["capped"] is False,
          "%s info=%s" % (out.shape, info))
    check("info 自洽", info["scale"] == 1.0 and info["dpi"] == 300)

    out2, info2 = render_crop(small, quad, mode=MODE_ORIGINAL, sharpen=False)
    check("原图模式尺寸一致", out2.shape == out.shape, "%s vs %s" % (out2.shape, out.shape))

    # 大图（4000×3000）：压缩模式必须封顶到 A4@300 内
    big = np.full((3000, 4000, 3), 240, np.uint8)
    big[100:2900, 100:3900] = 200
    quad_big = [(100, 100), (3900, 100), (3900, 2900), (100, 2900)]
    out3, info3 = render_crop(big, quad_big, mode=MODE_A4_300, sharpen=False)
    w, h = out3.shape[1], out3.shape[0]
    max_w, max_h = (3508, 2480) if w > h else (2480, 3508)
    check("大图压缩模式封顶", w <= max_w and h <= max_h and info3["capped"] is True,
          "%d×%d scale=%.3f" % (w, h, info3["scale"]))
    check("压缩后仍低于 8.7MP", w * h < 9_000_000, "%.2f MP" % (w * h / 1e6))

    out4, info4 = render_crop(big, quad_big, mode=MODE_ORIGINAL, sharpen=False)
    check("原图模式保留原始像素",
          (out4.shape[1], out4.shape[0]) == info4["native_size"]
          and info4["scale"] == 1.0, str(info4["native_size"]))


def main():
    import tempfile

    print("[1] 尺寸常量与 cap_size 不变量")
    unit_checks()
    print("[2] render_crop 行为")
    render_checks(tempfile.mkdtemp(prefix="xsc_a4_"))
    print("\n全部通过")


if __name__ == "__main__":
    main()
