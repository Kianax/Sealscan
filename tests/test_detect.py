# -*- coding: utf-8 -*-
"""自动找边精度测试：用合成图（四角真值已知）验证检测误差。

合成图的构造尽量接近真实拍摄：
- 深灰桌面背景 + 白色纸面 + 透视倾斜
- 轻微高斯模糊（模拟镜头/对焦）
- 纸张上画几条灰色横线（模拟文字行，用于确认不会被误当成边缘）
"""

import math
import os
import sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core.detect import detect_document_edges


def make_doc_image(w=900, h=700, quad=None, blur=0.8):
    """生成"深色桌面上斜放一张纸"的合成图，返回 (rgb, quad)。

    关键：纸面内容必须跟着**一起做透视投影**（模拟相机拍摄），
    否则裁剪还原后线条不会变水平，会造成"算法没拉正"的错觉。
    """
    if quad is None:
        quad = [(120, 90), (760, 140), (700, 620), (90, 560)]

    # 1) 先在"正对"的纸面上画内容（横平竖直）
    paper_w, paper_h = 620, 820
    paper = Image.new("RGB", (paper_w, paper_h), (247, 245, 240))
    pd = ImageDraw.Draw(paper)
    pd.rectangle([70, 70, 420, 104], fill=(55, 55, 55))
    for y in range(150, paper_h - 80, 36):
        pd.line([(60, y), (paper_w - 60, y)], fill=(125, 125, 125), width=4)

    # 2) 透视投影到目标四边形
    src = np.float32([[0, 0], [paper_w, 0], [paper_w, paper_h], [0, paper_h]])
    dst = np.float32(quad)
    m = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(np.asarray(paper), m, (w, h))
    mask = cv2.warpPerspective(
        np.full((paper_h, paper_w), 255, np.uint8), m, (w, h)
    )

    # 3) 贴到深色背景，轻微模糊模拟拍摄
    out = np.full((h, w, 3), 52, np.uint8)
    msk = mask > 127
    out[msk] = warped[msk]
    if blur > 0:
        out = np.asarray(Image.fromarray(out).filter(ImageFilter.GaussianBlur(blur)))
    return out, quad


def corner_errors(pts, truth):
    return [math.hypot(pts[i][0] - truth[i][0], pts[i][1] - truth[i][1]) for i in range(4)]


def main():
    cases = [
        ("轻微倾斜", [(120, 90), (760, 140), (700, 620), (90, 560)]),
        ("明显透视", [(200, 70), (820, 180), (700, 640), (110, 520)]),
        ("小幅旋转", [(160, 140), (730, 80), (800, 560), (230, 630)]),
        # 纸张左边越过画面中线：基准实现的 50% 扫描深度会漏掉这条边（误差 400px+），
        # detect.py 的 62% 深度必须能找回来。这条用例守住那个改动。
        ("文档偏右", [(500, 80), (880, 110), (870, 620), (490, 590)]),
    ]

    worst = 0.0
    for name, quad in cases:
        rgb, truth = make_doc_image(quad=quad)
        pts, ok = detect_document_edges(rgb)
        errs = corner_errors(pts, truth)
        worst = max(worst, max(errs))
        print("【%s】ok=%s" % (name, ok))
        print("  真值: " + "  ".join("(%.0f,%.0f)" % p for p in truth))
        print("  检测: " + "  ".join("(%.0f,%.0f)" % p for p in pts))
        print("  误差: " + "  ".join("%.1fpx" % e for e in errs) + "   max=%.1f" % max(errs))
        assert ok, "应检出有效四边形"
        assert max(errs) < 10.0, "角点误差过大：%.1fpx" % max(errs)
        print()

    print("全部用例通过，最大误差 %.1fpx" % worst)


if __name__ == "__main__":
    main()
