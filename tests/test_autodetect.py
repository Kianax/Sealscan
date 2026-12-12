# -*- coding: utf-8 -*-
"""自动找边（基准实现逐行实现）的回归测试。

三层断言：
1. 精度：与 test_detect.py 同一批合成图（四角真值已知）比角点误差
2. 契约：不修改入参、同图多次结果稳定、无边缘时返回 ok=False 与全图四角
3. 一致性：与 cv2 加速版（detect.py）的结果偏差在合理范围内

注意：本模块只依赖 numpy，**不依赖 opencv**；第 3 层才 import detect。
"""

import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from sealscan.core.autodetect import (  # noqa: E402
    detect_document_edges_fallback,
    refine_corners,
    is_valid_quad,
    intersect_lines,
)
from test_detect import make_doc_image, corner_errors  # noqa: E402


def test_accuracy():
    print("== 1. 合成图精度（与 cv2 版同一批用例）==")
    cases = [
        ("轻微倾斜", [(120, 90), (760, 140), (700, 620), (90, 560)]),
        ("明显透视", [(200, 70), (820, 180), (700, 640), (110, 520)]),
        ("小幅旋转", [(160, 140), (730, 80), (800, 560), (230, 630)]),
    ]

    worst = 0.0
    for name, quad in cases:
        rgb, truth = make_doc_image(quad=quad)
        pts, ok = detect_document_edges_fallback(rgb)
        errs = corner_errors(pts, truth)
        worst = max(worst, max(errs))
        print("  【%s】ok=%s  误差 %s  max=%.1fpx"
              % (name, ok, " ".join("%.1f" % e for e in errs), max(errs)))
        assert ok, "%s：应检出有效四边形" % name
        assert max(errs) < 10.0, "%s：角点误差过大 %.1fpx" % (name, max(errs))
    print("  最大误差 %.1fpx\n" % worst)


def test_contract():
    print("== 2. 契约：不改入参 / 结果稳定 / 无边缘兜底 ==")
    rgb, _ = make_doc_image()
    before = rgb.copy()
    pts1, ok1 = detect_document_edges_fallback(rgb)
    pts2, ok2 = detect_document_edges_fallback(rgb)
    assert np.array_equal(before, rgb), "入参被修改了"
    assert ok1 and ok2
    assert all(abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9
               for a, b in zip(pts1, pts2)), "同一张图两次结果不一致"
    assert is_valid_quad(pts1, rgb.shape[1], rgb.shape[0])
    print("  入参未被修改，两次结果一致，四边形合法")

    # 纯色图：没有任何梯度 -> 四条边都回退成图像边界，四边形合法
    # （基准实现的 DetectDocumentEdgesFallback 没有"未找到"这个返回值，找不到就回退整图）
    flat = np.full((300, 400, 3), 128, np.uint8)
    pts, ok = detect_document_edges_fallback(flat)
    assert pts == [(0.0, 0.0), (400.0, 0.0), (400.0, 300.0), (0.0, 300.0)], pts
    print("  纯色图回退整图四角（与 基准实现 一致）：ok=%s %s" % (ok, pts))

    # 非凸/退化的四边形必须被拒
    assert not is_valid_quad([(0, 0), (100, 0), (0, 100), (100, 100)], 200, 200)
    assert intersect_lines((1.0, 0.0, 0.0), (1.0, 0.0, -5.0)) == (0.0, 0.0)
    print("  非法四边形被拒、平行线求交返回 (0,0)\n")


def test_consistency():
    print("== 3. 与 cv2 加速版的一致性 ==")
    from sealscan.core.detect import HAS_CV2, detect_document_edges
    if not HAS_CV2:
        print("  未装 opencv，跳过\n")
        return

    rgb, _ = make_doc_image()
    a, a_ok = detect_document_edges_fallback(rgb)
    b, b_ok = detect_document_edges(rgb)
    assert a_ok and b_ok
    dev = max(math.hypot(p[0] - q[0], p[1] - q[1]) for p, q in zip(a, b))
    print("  两版最大偏差 %.2fpx（底层算子不同，允许有差异）" % dev)
    assert dev < 15.0, "两版偏差过大：%.1fpx" % dev
    print()


def test_refine():
    print("== 4. refine_corners（精化外部角点）==")
    rgb, truth = make_doc_image()
    # 故意把真值抖 ±6px：精化应当把它拉回边缘附近，而不是越跑越远
    jitter = [(10, -8), (-12, 9), (11, 10), (-9, -11)]
    noisy = [(truth[i][0] + jitter[i][0], truth[i][1] + jitter[i][1]) for i in range(4)]

    refined = refine_corners(rgb, noisy)
    assert len(refined) == 4
    before = max(corner_errors(noisy, truth))
    after = max(corner_errors(refined, truth))
    moved = max(math.hypot(p[0] - q[0], p[1] - q[1]) for p, q in zip(refined, noisy))
    print("  精化前最大误差 %.1fpx -> 精化后 %.1fpx（最大位移 %.1fpx）"
          % (before, after, moved))
    assert moved <= 30.0, "单点位移超过 30px 保护没生效"
    assert after <= before + 2.0, "精化反而变差了"
    print()


def main():
    test_accuracy()
    test_contract()
    test_consistency()
    test_refine()
    print("自动找边测试全部通过")


if __name__ == "__main__":
    main()
