# -*- coding: utf-8 -*-
"""自动找边可视化：原图叠加检测框 + 裁剪结果（用于人工核对与回归）。"""
import os
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core.detect import detect_document_edges
from sealscan.core.image_io import load_image
from sealscan.core.warp import warp_perspective

SRC = r"D:/workbuddy tool/docscan/1796207113917.jpg"
OUT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    arr = load_image(SRC)
    pts, ok = detect_document_edges(arr)
    print("ok=%s" % ok)
    for i, (x, y) in enumerate(pts):
        print("P%d: %.1f, %.1f" % (i, x, y))

    # 叠加检测框（缩略到宽 900 便于查看）
    im = Image.fromarray(arr)
    scale = 900.0 / im.width
    small = im.resize((900, int(im.height * scale)), Image.LANCZOS)
    d = ImageDraw.Draw(small)
    q = [(x * scale, y * scale) for x, y in pts]
    d.line(q + [q[0]], fill=(255, 0, 0), width=3)
    for i, (x, y) in enumerate(q):
        r = 7
        d.ellipse([x - r, y - r, x + r, y + r], outline=(255, 0, 0), width=3)
        d.text((x + 9, y - 9), str(i + 1), fill=(255, 0, 0))
    small.save(os.path.join(OUT_DIR, "detect_overlay.jpg"), quality=88)

    # 裁剪结果（缩略）
    out = warp_perspective(arr, pts)
    oi = Image.fromarray(out)
    oi.thumbnail((700, 700), Image.LANCZOS)
    oi.save(os.path.join(OUT_DIR, "detect_cropped.jpg"), quality=88)
    print("saved detect_overlay.jpg / detect_cropped.jpg")
    print("crop size:", out.shape[1], "x", out.shape[0])


if __name__ == "__main__":
    main()
