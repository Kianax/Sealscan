# -*- coding: utf-8 -*-
"""透视裁剪后端一致性：cv2（生产）vs numpy（基准对拍）。

要求：
  * 输出尺寸完全一致（几何不能变）；
  * 像素平均差 < 2/255，差 >10 的像素 < 1%（只允许插值取整差异）；
  * numpy 仍是逐像素基准（tools/compare_warp.py 依赖它）。

用法：
    PYTHONPATH=. python tests/test_warp_backend.py
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core.warp import (  # noqa: E402
    HAS_CV2,
    warp_perspective,
    warp_perspective_numpy,
)


def make_image(w=420, h=320):
    """深色桌面 + 白色梯形纸 + 几行字，够跑通重采样即可。"""
    img = np.full((h, w, 3), 52, np.uint8)
    yy, xx = np.mgrid[0:h, 0:w]
    paper = ((xx > 40 + yy * 0.05) & (xx < w - 40) & (yy > 30) & (yy < h - 30))
    img[paper] = (247, 245, 240)
    for y in range(70, h - 60, 22):
        img[y:y + 3, 70:w - 70] = 120
    return img


def main():
    pts = [(55, 40), (380, 55), (365, 285), (45, 270)]
    img = make_image()

    ref = warp_perspective_numpy(img, pts)
    print("numpy 输出:", ref.shape)
    ok = True

    if not HAS_CV2:
        print("未装 opencv，跳过 cv2 后端对照")
        return 0

    out = warp_perspective(img, pts)
    print("cv2   输出:", out.shape)
    if out.shape != ref.shape:
        print("FAIL：尺寸不一致")
        return 1

    d = np.abs(out.astype(np.int16) - ref.astype(np.int16))
    mean = float(d.mean())
    ratio10 = float((d > 10).mean() * 100.0)
    print("平均差 %.3f/255，>10 占 %.2f%%，最大 %d" % (mean, ratio10, d.max()))
    ok &= mean < 2.0
    ok &= ratio10 < 1.0
    ok &= ref.shape[0] > 100 and ref.shape[1] > 100

    # 退化输入：四点重合/空图不能崩
    same = warp_perspective(img, [(10, 10)] * 4)
    print("退化四边形返回:", None if same is None else same.shape)
    ok &= same is not None

    print("通过" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
