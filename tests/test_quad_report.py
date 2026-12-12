# -*- coding: utf-8 -*-
"""quad_report：检测结果“像不像一张纸”的判定。

守住两件事：
  1. 正常摆放（含小票、强透视、30° 旋转）必须判 ok，不能误杀；
  2. 整图回退、歪四边形必须能被拦下，避免静默裁出一张歪图。

用法：
    PYTHONPATH=. python tests/test_quad_report.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core.geometry import quad_report  # noqa: E402

W, H = 1200, 900


def check(name, quad, expect, width=W, height=H, allow=False):
    verdict, detail = quad_report(quad, width, height,
                                  allow_border_crop=allow)
    ok = verdict == expect
    print("  %-18s -> %-11s %-40s %s" % (name, verdict, detail, "OK" if ok else "FAIL"))
    return ok


def main():
    ok = True
    print("=== 应当判 ok 的真实摆放 ===")
    ok &= check("A4 竖放", [(370, 120), (830, 120), (830, 780), (370, 780)], "ok")
    ok &= check("A4 横放", [(280, 220), (920, 220), (920, 680), (280, 680)], "ok")
    ok &= check("30° 旋转", [(320, 200), (770, 60), (930, 640), (480, 780)], "ok")
    ok &= check("小票 8×30cm", [(550, 130), (650, 130), (650, 770), (550, 770)], "ok")
    ok &= check("强透视(远边 0.3)",
                [(450, 150), (750, 150), (900, 750), (300, 750)], "ok")
    ok &= check("占画面 10%", [(410, 310), (790, 310), (790, 590), (410, 590)], "ok")

    print()
    print("=== 应当被拦下的坏结果 ===")
    ok &= check("整图回退", [(0, 0), (W, 0), (W, H), (0, H)], "full_frame")
    ok &= check("满页文字(左右贴边)", [(0, 57), (W, 57), (W, 640), (0, 640)],
                "full_frame")
    # 精修后：贴边的两条边是“弱边不裁”主动放回画面边界的，其余边仍要裁。
    ok &= check("满页文字(精修后)", [(0, 57), (W, 57), (W, 640), (0, 640)],
                "ok", allow=True)
    ok &= check("真·整图(精修后)", [(0, 0), (W, 0), (W, H), (0, H)],
                "full_frame", allow=True)
    ok &= check("纯色图回退(400x300)", [(0, 0), (400, 0), (400, 300), (0, 300)],
                "full_frame", width=400, height=300)
    # 40° 旋转时的真实错误输出：最短边 51px / 最长边 1487px，还有一个 24° 的角
    ok &= check("40° 错误四边形", [(243, 474), (1200, 0), (1200, 51), (0, 900)],
                "unreliable")
    ok &= check("细长条(误锁文字行)", [(100, 300), (1100, 300), (1100, 340), (100, 340)],
                "unreliable")
    ok &= check("四点重合", [(10, 10)] * 4, "unreliable")
    ok &= check("点数不对", [(0, 0), (1, 1)], "unreliable")

    print()
    print("全部通过" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
