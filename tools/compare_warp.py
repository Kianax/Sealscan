# -*- coding: utf-8 -*-
"""对比 Python 实现与参考输出的透视裁剪结果。"""
import argparse

import numpy as np
from PIL import Image

from sealscan.core.image_io import load_image
from sealscan.core.warp import warp_perspective

PTS = [(200, 300), (2200, 260), (2250, 3100), (180, 3050)]


def main():
    ap = argparse.ArgumentParser(description="透视裁剪输出对拍")
    ap.add_argument("src", help="输入图片路径")
    ap.add_argument("--reference", default="_ref_warp.png",
                    help="参考输出图，默认 _ref_warp.png")
    args = ap.parse_args()

    arr = load_image(args.src)
    print("src:", arr.shape)
    # 对拍必须用 numpy 后端：默认的 cv2 后端是生产路径，插值取整不同。
    out = warp_perspective(arr, PTS, backend="numpy")
    Image.fromarray(out).save("_py_warp.png")
    print("py output:", out.shape)

    ref = np.asarray(Image.open(args.reference).convert("RGB"), dtype=np.int16)
    py = np.asarray(Image.open("_py_warp.png").convert("RGB"), dtype=np.int16)
    print("ref:", ref.shape, " py:", py.shape)

    if ref.shape != py.shape:
        print("!! 尺寸不一致，无法逐像素比较")
    else:
        d = np.abs(ref - py)
        print("mean abs diff: %.4f" % d.mean())
        print("max  abs diff: %d" % d.max())
        print("ratio >3: %.4f%%" % (100.0 * (d > 3).mean()))
        print("ratio >10: %.4f%%" % (100.0 * (d > 10).mean()))


if __name__ == "__main__":
    main()
