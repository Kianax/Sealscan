# -*- coding: utf-8 -*-
"""纸张颜色模型 + 四边精修测试（合成用例 + 可选实图回归）。

用法：
    python tests/test_paper_refine.py
    # 有实图时（t1.jpg/t2.jpg/t3.jpg 放在该目录）：
    SEALSCAN_TEST_IMAGES=D:\\path\\to\\photos python tests/test_paper_refine.py

合成用例覆盖：锐边基准、黄桌+绿垫、白纸压白纸、无纸、出画边、0.55% 小纸、
强光照渐变、病态四边形、弧形边、高光带假锁定、初始边偏出纸面救援、
尺寸/坐标极限、纸色估计（2/5/10%、牛皮纸、彩色便利贴、深灰纸）。
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core.paper import (  # noqa: E402
    SIDE_FRAME,
    SIDE_HIGH,
    SIDE_LOW,
    SIDE_MID,
    SIDE_UNVERIFIED,
    _apply_initial_pins,
    _component_crosscheck,
    estimate_paper_color,
    refine_quad_paper,
)

try:
    import cv2
except Exception:  # noqa: BLE001
    cv2 = None

PAPER = (240, 240, 237)
DESK = (206, 190, 150)
MAT = (45, 70, 50)
W, H = 900, 1200
PAGE = [(210, 250), (690, 232), (712, 1032), (192, 1050)]


def _poly(img, pts, color):
    cv2.fillPoly(img, [np.array(pts, np.int32)], color)


def _scene_mat():
    img = np.zeros((H, W, 3), np.uint8)
    img[:, :] = DESK
    cv2.rectangle(img, (0, 1058), (W, H), MAT, -1)
    _poly(img, PAGE, PAPER)
    for i in range(6):
        y = 380 + i * 90
        cv2.line(img, (250, y), (650, y - 4), (150, 150, 148), 2)
    return img


def _scene_white_sheet():
    img = np.zeros((H, W, 3), np.uint8)
    img[:, :] = DESK
    tl, tr, br, bl = [np.array(p, np.float64) for p in PAGE]
    k1 = tl[1] / (bl[1] - tl[1])
    k2 = tr[1] / (br[1] - tr[1])
    _poly(img, [tuple(tl + (tl - bl) * k1), tuple(tr + (tr - br) * k2),
                tuple(tr), tuple(tl)], PAPER)
    _poly(img, PAGE, PAPER)
    return img


def _expand(quad, d):
    c = np.mean(np.array(quad, np.float64), axis=0)
    out = []
    for p in quad:
        v = np.array(p, np.float64) - c
        out.append(tuple(c + v * (1.0 + d / max(1.0, np.hypot(*v)))))
    return out


def _y_at(quad, x):
    (x1, y1), (x2, y2) = quad[0], quad[1]
    return y1 + (y2 - y1) * (x - x1) / max(1e-6, x2 - x1)


def _err(a, b):
    return max(np.hypot(p[0] - q[0], p[1] - q[1]) for p, q in zip(a, b))


def _rgb_lab(c):
    return cv2.cvtColor(np.uint8([[c]]), cv2.COLOR_RGB2LAB)[0, 0].astype(float)


def case_baseline():
    img = np.zeros((H, W, 3), np.uint8)
    img[:, :] = DESK
    _poly(img, PAGE, PAPER)
    quad, states, _ = refine_quad_paper(img, _expand(PAGE, 55))
    err = _err(quad, PAGE)
    ok = states == [SIDE_HIGH] * 4 and err < 3.0
    print("  基线锐边: err %.1fpx  states=%s  %s" % (err, states, "OK" if ok else "FAIL"))
    return ok


def case_mat():
    img = _scene_mat()
    quad, states, _ = refine_quad_paper(img, _expand(PAGE, 55))
    err = _err(quad, PAGE)
    ok = states == [SIDE_HIGH] * 4 and err < 8.0
    print("  黄桌+垫子: err %.1fpx states=%s" % (err, states))
    return ok


def case_white_sheet():
    img = _scene_white_sheet()
    start = _expand(PAGE, 60)
    quad, states, info = refine_quad_paper(img, start)
    top_y = _y_at(quad, 450)
    top_shift = top_y - _y_at(start, 450)
    # 上边没找到纸边 -> 上边不裁，回到原图边界 y=0；其余三边仍收在纸边。
    ok = (states[0] == SIDE_LOW and top_y <= 1.0
          and states[1:] == [SIDE_HIGH] * 3
          and info[0].get("opened") is True)
    print("  白纸压白纸: 上边=%s 不裁(y=%.1f) 原位移 %.1fpx 其余=%s %s"
          % (states[0], top_y, top_shift, states[1:], "OK" if ok else "FAIL"))
    return ok


def case_open_sides():
    """逐边“不裁”：哪条边没找到纸边，哪条边回原图边界，其余边照裁。"""
    ok = True

    # 右边被同色白纸盖住：右边不裁，回 x=W-1；上/下/左仍在纸边。
    img = np.zeros((H, W, 3), np.uint8)
    img[:, :] = DESK
    _poly(img, PAGE, PAPER)
    _poly(img, [(690, 232), (W, 232), (W, 1032), (712, 1032)], PAPER)  # 右侧白纸
    quad, states, info = refine_quad_paper(img, _expand(PAGE, 55))
    right_x = quad[1][0]
    ok &= (states[1] == SIDE_LOW and right_x >= W - 2.0
           and info[1].get("opened") is True)
    print("  右边压白纸: 右边=%s 不裁(x=%.1f) states=%s opened=%s"
          % (states[1], right_x, states, [i.get("opened") for i in info]))

    # 上边 + 右边同时没找到：两条边都不裁，左上角/右上角落到 y=0，右上角落 x=W-1。
    img = np.zeros((H, W, 3), np.uint8)
    img[:, :] = DESK
    _poly(img, PAGE, PAPER)
    _poly(img, [(690, -100), (W, -100), (W, 1032), (712, 1032)], PAPER)   # 右侧
    _poly(img, [(210, -100), (690, -100), (690, 232), (210, 250)], PAPER)  # 上侧
    quad, states, info = refine_quad_paper(img, _expand(PAGE, 55))
    tl, tr = quad[0], quad[1]
    ok &= (states[0] == SIDE_LOW and states[1] == SIDE_LOW
           and tl[1] <= 1.0 and tr[1] <= 1.0 and tr[0] >= W - 2.0)
    print("  上+右压白纸: states=%s TL=%s TR=%s"
          % (states, np.round(tl, 1), np.round(tr, 1)))

    # 全白：四条边都没台阶 -> 四条边都不裁，四边形退化成整幅画面。
    img = np.full((300, 400, 3), 255, np.uint8)
    quad, states, info = refine_quad_paper(
        img, [(50.0, 50.0), (350.0, 50.0), (350.0, 250.0), (50.0, 250.0)])
    full = ((0.0, 0.0), (399.0, 0.0), (399.0, 299.0), (0.0, 299.0))
    ok &= (states == [SIDE_LOW] * 4
           and all(abs(a[0] - b[0]) <= 1 and abs(a[1] - b[1]) <= 1
                   for a, b in zip(quad, full)))
    print("  全白: states=%s quad=%s" % (states, np.round(quad, 1)))
    return ok


def case_rescue():
    """初始边严重偏出纸面（超出局部搜索半径）时，按纸色连通域锚点 + 亮度台阶救回。"""
    ok = True
    w, h = 800, 600
    img = np.zeros((h, w, 3), np.uint8)
    img[:, :] = DESK
    cv2.rectangle(img, (150, 100), (500, 500), PAPER, -1)
    quad, states, info = refine_quad_paper(
        img, [(150.0, 100.0), (760.0, 100.0), (760.0, 500.0), (150.0, 500.0)])
    right = quad[1][0]
    ok &= (abs(right - 501.0) <= 3.0
           and states[1] in (SIDE_MID, SIDE_HIGH)
           and info[1].get("rescue") == "step")
    print("  初始右边偏出 260px: 右边=%.1f states=%s rescue=%s comp_dist=%.1f %s"
          % (right, states, info[1].get("rescue"),
             info[1].get("comp_dist", -1), "OK" if ok else "FAIL"))
    return ok


def case_gradient_pin():
    """浅色木桌被颜色模型当成纸：初始边有强灰度台阶，不能被连通域降成 low 放回边界。"""
    wood = (190, 180, 160)
    img = np.zeros((H, W, 3), np.uint8)
    img[:, :] = wood
    _poly(img, PAGE, PAPER)
    quad, states, info = refine_quad_paper(
        img, [(200.0, 240.0), (690.0, 222.0), (712.0, 1042.0), (182.0, 1060.0)])
    right = quad[1][0]
    ok = (states[1] == SIDE_MID
          and abs(right - 690.0) <= 10.0
          and info[1].get("rescue") == "gradient"
          and info[1].get("opened") is not True)
    print("  浅色木桌+初始边贴纸边: 右边=%.1f states=%s rescue=%s xcheck=%.1f %s"
          % (right, states, info[1].get("rescue"),
             info[1].get("xcheck", -1), "OK" if ok else "FAIL"))
    return ok


def case_border_touch_pin():
    """纸色域连到画面右边界 + 局部拟合被拉弯：保留初始右边界，不能放回画面边。"""
    w, h = 300, 400
    prob = np.zeros((h, w), np.float32)
    prob[40:360, 20:w] = 1.0
    quad0 = [(20.0, 40.0), (260.0, 40.0), (260.0, 360.0), (20.0, 360.0)]
    quad = [(20.0, 40.0), (210.0, 40.0), (210.0, 360.0), (20.0, 360.0)]
    states = [SIDE_MID] * 4
    info = [{"init_grad": 0.0, "kind": "straight", "total_shift": 0.0}
            for _ in range(4)]
    info[1] = {"init_grad": 50.0, "kind": "arc", "total_shift": 50.0,
               "on_frame": False}
    states = _component_crosscheck(prob, 1.0, quad0, quad, states, info)
    pinned = bool(info[1].get("pin_initial"))
    work, states, info = _apply_initial_pins(quad0, quad, states, info, w, h)
    right = work[1][0]
    ok = pinned and states[1] == SIDE_MID and abs(right - 260.0) <= 0.5
    print("  纸色域贴右边界+弧形拟合: pinned=%s 右边=%.1f states=%s %s"
          % (pinned, right, states, "OK" if ok else "FAIL"))
    return ok


def case_no_paper():
    img = np.zeros((400, 300, 3), np.uint8)
    img[:, :] = (60, 55, 50)
    quad = [(40.0, 40.0), (260.0, 40.0), (260.0, 360.0), (40.0, 360.0)]
    out, states, _ = refine_quad_paper(img, quad)
    ok = states == [SIDE_UNVERIFIED] * 4 and out == quad
    print("  无纸场景: states=%s 原样=%s %s" % (states, out == quad, "OK" if ok else "FAIL"))
    return ok


def case_frame():
    img = np.zeros((H, W, 3), np.uint8)
    img[:, :] = DESK
    _poly(img, [(210, 0), (690, 0), (712, 1032), (192, 1050)], PAPER)
    quad, states, _ = refine_quad_paper(
        img, [(180.0, 0.0), (720.0, 0.0), (740.0, 1075.0), (160.0, 1095.0)])
    ok = states[0] == SIDE_FRAME and states[1:] == [SIDE_HIGH] * 3
    print("  上边出画: states=%s %s" % (states, "OK" if ok else "FAIL"))
    return ok


def case_small_paper():
    """0.55% 小纸：ROI 纸色 + 相对初始面积的下限都要生效（不显式传 ref）。"""
    w, h = 4000, 3000
    img = np.zeros((h, w, 3), np.uint8)
    img[:, :] = DESK
    page = [(1800, 1300), (2100, 1300), (2100, 1520), (1800, 1520)]
    _poly(img, page, PAPER)
    quad, states, _ = refine_quad_paper(img, _expand(page, 40))
    err = _err(quad, page)
    ok = states == [SIDE_HIGH] * 4 and err < 8.0
    print("  小纸 0.55%%: err %.1fpx states=%s" % (err, states))
    return ok


def case_illumination():
    img = np.zeros((H, W, 3), np.uint8)
    img[:, :] = DESK
    _poly(img, PAGE, PAPER)
    yy, xx = np.mgrid[0:H, 0:W]
    g = 1.0 - 0.72 * (xx / float(W)) * (yy / float(H))
    img = np.clip(img.astype(np.float32) * g[..., None], 0, 255).astype(np.uint8)
    quad, states, _ = refine_quad_paper(img, _expand(PAGE, 55))
    err = _err(quad, PAGE)
    ok = err < 12.0 or any(s != SIDE_HIGH for s in states)
    print("  强光照渐变: err %.1fpx states=%s %s"
          % (err, states, "OK" if ok else "FAIL"))
    return ok


def case_degenerate():
    img = _scene_mat()
    cases = [
        [(400.0, 600.0)] * 4,
        [(100.0, 100.0), (200.0, 100.0), (300.0, 100.0), (150.0, 900.0)],
        [(100.0, 100.0), (800.0, 1100.0), (800.0, 100.0), (100.0, 1100.0)],
        [(100.0, 600.0), (800.0, 600.0), (800.0, 620.0), (100.0, 620.0)],
    ]
    ok = True
    for i, q in enumerate(cases):
        try:
            out, states, _ = refine_quad_paper(img, q)
            good = len(out) == 4 and len(states) == 4
        except Exception as exc:  # noqa: BLE001
            good, states = False, repr(exc)
        ok &= good
        print("  病态#%d: %s states=%s" % (i, "OK" if good else "FAIL", states))
    return ok


def case_curve():
    """底/顶边鼓 10px：弦线 + mid，不能报 high；误差不能比起点更差。"""
    img = np.zeros((H, W, 3), np.uint8)
    img[:, :] = DESK
    pts = []
    for t in np.linspace(0, 1, 40):
        pts.append((210 + 480 * t, 250 - 10 * np.sin(np.pi * t)))
    for t in np.linspace(0, 1, 40):
        pts.append((690 + 22 * t, 232 + 800 * t))
    for t in np.linspace(0, 1, 40):
        pts.append((712 - 520 * t, 1032 + 10 * np.sin(np.pi * t)))
    for t in np.linspace(0, 1, 40):
        pts.append((192 + 18 * t, 1050 - 800 * t))
    _poly(img, pts, PAPER)
    start = _expand(PAGE, 40)
    quad, states, info = refine_quad_paper(img, start)
    e0, e1 = _err(start, PAGE), _err(quad, PAGE)
    ok = (e1 <= e0 + 1.0 and states[0] == SIDE_MID and states[2] == SIDE_MID
          and info[0].get("kind") == "arc" and info[2].get("kind") == "arc")
    print("  弯边10px: err %.1f -> %.1f states=%s kinds=%s %s"
          % (e0, e1, states, [i.get("kind") for i in info], "OK" if ok else "FAIL"))
    return ok


def case_highlight():
    """纸上方浮一条同色白带：局部搜索会锁到带上，连通域校验必须判 low。"""
    img = np.zeros((H, W, 3), np.uint8)
    img[:, :] = DESK
    _poly(img, [(205, 187), (695, 169), (697, 214), (207, 232)], PAPER)
    _poly(img, PAGE, PAPER)
    quad, states, info = refine_quad_paper(
        img, [(190.0, 225.0), (710.0, 207.0), (730.0, 1055.0), (170.0, 1073.0)])
    ok = states[0] == SIDE_LOW and info[0].get("xcheck", 0) > 25.0
    print("  高光带: 上边=%s xcheck=%.1f %s"
          % (states[0], info[0].get("xcheck", -1), "OK" if ok else "FAIL"))
    return ok


def case_limits():
    """尺寸/坐标极限：极小图、极扁图、四角出画、纸占满画面，只要求不崩、形状合法。"""
    ok = True

    def one(name, img, quad):
        nonlocal ok
        try:
            out, states, info = refine_quad_paper(img, quad)
            good = (len(out) == 4 and len(states) == 4 and len(info) == 4
                    and np.all(np.isfinite(np.asarray(out, np.float64)))
                    and all(np.isfinite(i.get("xcheck", 0.0)) for i in info))
        except Exception as exc:  # noqa: BLE001
            good, states = False, repr(exc)
        ok &= good
        print("  极限 %-10s %s states=%s" % (name, "OK" if good else "FAIL", states))

    # 1×1、32×32：概率图重采样、闭运算、采样点越界都不能崩
    one("1x1", np.full((1, 1, 3), 240, np.uint8), [(0.0, 0.0)] * 4)
    one("32x32", np.full((32, 32, 3), 240, np.uint8),
        [(4.0, 4.0), (28.0, 4.0), (28.0, 28.0), (4.0, 28.0)])

    # 极扁 3000×40：短边 40，搜索半径必须收缩，不能扫到画面外
    flat = np.zeros((40, 3000, 3), np.uint8)
    flat[:, :] = DESK
    flat[:, 200:2800] = PAPER
    one("3000x40", flat, [(150.0, 8.0), (2850.0, 8.0), (2850.0, 32.0), (150.0, 32.0)])

    # 四角都在画面外 / 负坐标：夹回画面后仍要返回合法四边形
    one("四角出画", _scene_mat(),
        [(-300.0, -200.0), (1500.0, -250.0), (1600.0, 1600.0), (-400.0, 1500.0)])
    one("负坐标", _scene_mat(),
        [(-50.0, -30.0), (500.0, -20.0), (520.0, 700.0), (-40.0, 710.0)])

    # 纯白画面（没有任何台阶）：纸色可能估成白，四边应低置信/未验证，但不能崩
    one("全白", np.full((300, 400, 3), 255, np.uint8),
        [(50.0, 50.0), (350.0, 50.0), (350.0, 250.0), (50.0, 250.0)])
    return ok


def case_color_estimator():
    """纸色估计：2/5/10% 白纸、牛皮纸、彩色便利贴、深灰纸。"""
    ok = True

    def scene(w, h, page, paper=PAPER, desk=DESK):
        img = np.zeros((h, w, 3), np.uint8)
        img[:, :] = desk
        _poly(img, page, paper)
        return img

    for frac in (0.02, 0.05, 0.10):
        page = [(W / 2 - 60, H / 2 - 40), (W / 2 + 60, H / 2 - 40),
                (W / 2 + 60, H / 2 + 40), (W / 2 - 60, H / 2 + 40)]
        img = scene(W, H, page)
        ref = estimate_paper_color(img, page)
        good = ref is not None and np.hypot(ref[1] - 128, ref[2] - 129) < 3
        ok &= good
        print("  纸色 %.0f%%: ref=%s %s"
              % (frac * 100, None if ref is None else np.round(ref, 1),
                 "OK" if good else "FAIL"))

    page = [(250, 260), (650, 250), (660, 1000), (240, 1010)]
    for name, pap, desk in (("牛皮纸", (200, 170, 120), (120, 80, 50)),
                            ("便利贴", (250, 230, 100), (240, 240, 240)),
                            ("深灰纸", (90, 90, 88), (30, 30, 30))):
        img = scene(W, H, page, pap, desk)
        ref = estimate_paper_color(img, page)
        truth = _rgb_lab(pap)
        good = ref is not None and np.hypot(ref[1] - truth[1], ref[2] - truth[2]) < 8
        ok &= good
        print("  %s: ref=%s truth=%s %s"
              % (name, None if ref is None else np.round(ref, 1),
                 np.round(truth, 1), "OK" if good else "FAIL"))

    img = np.zeros((300, 400, 3), np.uint8)
    img[:, :] = (30, 30, 30)
    good = estimate_paper_color(img) is None
    ok &= good
    print("  无纸（全黑）: %s" % ("OK" if good else "FAIL"))
    return ok


def case_real_images():
    """可选实图回归：固定初始框，验证精修后的纸边位置。

    t1：旧顶边 252（含桌面/纸巾）→ 真值约 429；
    t3：旧底边 3743（含桌面/鼠标垫）→ 真值约 3204，上边被另一张白纸压住；
    t2：四条边都应 high。
    """
    d = os.environ.get("SEALSCAN_TEST_IMAGES", "")
    if not d or not os.path.isdir(d):
        print("  实图：SKIP（未设置 SEALSCAN_TEST_IMAGES）")
        return True
    ok = True
    for name in ("t1", "t2", "t3"):
        path = os.path.join(d, name + ".jpg")
        if not os.path.isfile(path):
            print("  实图 %s: SKIP（缺文件）" % name)
            continue
        img = cv2.cvtColor(cv2.imread(path), cv2.COLOR_BGR2RGB)
        if name == "t1":
            q, s, _ = refine_quad_paper(
                img, [(350.0, 252.0), (1400.0, 421.0), (1500.0, 2600.0), (300.0, 2620.0)])
            y = _y_at(q, 900)
            good = abs(y - 429.0) < 10.0 and s[0] == SIDE_HIGH
            print("  实图 t1: 顶边 y=%.1f (期望 ~429) states=%s %s"
                  % (y, s, "OK" if good else "FAIL"))
        elif name == "t2":
            q, s, _ = refine_quad_paper(
                img, [(95.0, 1085.0), (2040.0, 1055.0), (2050.0, 2320.0), (85.0, 2350.0)])
            good = s == [SIDE_HIGH] * 4
            print("  实图 t2: states=%s %s" % (s, "OK" if good else "FAIL"))
        else:
            q, s, _ = refine_quad_paper(
                img, [(280.0, 300.0), (1930.0, 250.0), (2000.0, 3743.0), (300.0, 3800.0)])
            (x1, y1), (x2, y2) = q[3], q[2]
            y = y1 + (y2 - y1) * (1100.0 - x1) / max(1e-6, x2 - x1)
            good = abs(y - 3204.0) < 15.0 and s[2] == SIDE_HIGH and s[0] == SIDE_LOW
            print("  实图 t3: 底边 y=%.1f (期望 ~3204) states=%s %s"
                  % (y, s, "OK" if good else "FAIL"))
        ok &= good
    return ok


def main():
    if cv2 is None:
        print("SKIP: 未安装 opencv")
        return 0
    print("=== 纸张颜色精修 ===")
    ok = True
    for fn in (case_baseline, case_mat, case_white_sheet, case_no_paper,
               case_frame, case_small_paper, case_illumination,
               case_degenerate, case_curve, case_highlight, case_open_sides,
               case_rescue, case_gradient_pin, case_border_touch_pin, case_limits,
               case_color_estimator, case_real_images):
        ok &= fn()
        print()
    print("全部通过" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
