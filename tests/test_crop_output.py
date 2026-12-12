# -*- coding: utf-8 -*-
"""透视裁剪输出规格测试：A4 300 DPI 上限 / 原图。

重点：
  * 小于等于 A4@300 时不放大、不压缩；
  * 大于 A4@300 时等比压缩，长宽比不变；
  * 非 A4 比例不会为了凑短边被过度压缩；
  * dst_size 只影响输出画布，不改变 cv2/numpy 的几何约定。
"""
import os
import sys
import tempfile

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core.crop_output import (  # noqa: E402
    MODE_A4_300,
    MODE_ORIGINAL,
    a4_pixel_size,
    cap_size,
    normalize_mode,
    render_crop,
)
from sealscan.core.image_io import save_image  # noqa: E402
from sealscan.core.warp import (  # noqa: E402
    HAS_CV2,
    quad_dst_size,
    warp_perspective,
    warp_perspective_numpy,
)


def check(ok, message):
    print(("OK  " if ok else "FAIL") + " " + message)
    return bool(ok)


def make_page(w, h):
    img = np.full((h, w, 3), 40, np.uint8)
    img[20:h - 20, 20:w - 20] = (246, 245, 241)
    return img


def main():
    ok = True

    ok &= check(a4_pixel_size(300) == (2480, 3508), "A4 竖版 2480×3508")
    ok &= check(a4_pixel_size(300, landscape=True) == (3508, 2480),
                "A4 横版 3508×2480")
    ok &= check(cap_size(2000, 2800) == (2000, 2800, 1.0),
                "小于 A4 不压缩")
    ok &= check(cap_size(2480, 3508) == (2480, 3508, 1.0),
                "刚好 A4 不压缩")
    ok &= check(cap_size(3000, 4000)[:2] == (2480, 3307),
                "竖版超限等比压缩")
    ok &= check(cap_size(4000, 3000)[:2] == (3307, 2480),
                "横版超限等比压缩")
    w_sq, h_sq, s_sq = cap_size(3000, 3000)
    ok &= check(w_sq == h_sq and s_sq < 1.0 and w_sq > 2480,
                "正方形按面积/长边封顶，不被短边过度压缩")
    ok &= check(normalize_mode("original") == MODE_ORIGINAL,
                "模式别名 original")
    ok &= check(normalize_mode("a4_300") == MODE_A4_300,
                "模式别名 a4_300")

    # 小图：两种模式都应保持原始裁剪尺寸
    small = make_page(900, 1200)
    pts = [(50, 50), (850, 50), (850, 1150), (50, 1150)]
    native = quad_dst_size(pts)
    out_a4, info_a4 = render_crop(small, pts, mode=MODE_A4_300)
    out_raw, info_raw = render_crop(small, pts, mode=MODE_ORIGINAL)
    ok &= check(abs(native[0] - 800) < 1 and abs(native[1] - 1100) < 1,
                "quad_dst_size 原始尺寸")
    ok &= check(tuple(out_a4.shape[:2]) == tuple(out_raw.shape[:2]),
                "小图 A4 模式与原图模式尺寸一致")
    ok &= check(info_a4["capped"] is False and info_raw["capped"] is False,
                "小图两种模式都不压缩")

    # 大图：A4 模式压缩，原图模式保持原始裁剪尺寸
    large = make_page(3000, 4000)
    pts_l = [(50, 50), (2950, 50), (2950, 3950), (50, 3950)]
    native_l = quad_dst_size(pts_l)
    out_l, info_l = render_crop(large, pts_l, mode=MODE_A4_300)
    ok &= check(out_l.shape[1] <= 2480 and out_l.shape[0] <= 3508,
                "大图 A4 输出不超过 2480×3508")
    ok &= check(info_l["capped"] is True, "大图 A4 模式标记为压缩")
    ratio_in = native_l[0] / native_l[1]
    ratio_out = out_l.shape[1] / float(out_l.shape[0])
    ok &= check(abs(ratio_in - ratio_out) < 0.01, "压缩后长宽比不变")

    # dst_size 只改画布，不改变 cv2/numpy 的几何约定
    small_pts = [(30, 30), (570, 30), (570, 770), (30, 770)]
    fixed = warp_perspective(small, small_pts, dst_size=(320, 240))
    ok &= check((fixed.shape[1], fixed.shape[0]) == (320, 240),
                "dst_size 输出画布精确")
    ref = warp_perspective_numpy(small, small_pts, dst_size=(320, 240))
    if HAS_CV2:
        diff = np.abs(fixed.astype(np.int16) - ref.astype(np.int16))
        ok &= check(float(diff.mean()) < 2.0 and float((diff > 10).mean()) < 0.01,
                    "dst_size 下 cv2/numpy 几何一致")

    # DPI 元数据确实写入文件
    fd, path = tempfile.mkstemp(suffix=".jpg")
    os.close(fd)
    try:
        save_image(path, small, dpi=300)
        with Image.open(path) as im:
            dpi = im.info.get("dpi", (0, 0))
        ok &= check(abs(float(dpi[0]) - 300) < 1 and abs(float(dpi[1]) - 300) < 1,
                    "JPEG 写入 300 DPI 元数据")
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass

    print("全部通过" if ok else "存在失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
