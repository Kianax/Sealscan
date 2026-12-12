# -*- coding: utf-8 -*-
"""四边形几何工具。"""

import math


def order_quad(pts):
    """把任意 4 点整理成 TL,TR,BR,BL 顺序。

    排序规则 orderQuad：先绕质心按极角排序，再取 x+y 最小者为左上角起点。
    这样即使用户乱序点选，也能得到正确的四边形顶点顺序。
    """
    if len(pts) != 4:
        return list(pts)

    cx = sum(p[0] for p in pts) / 4.0
    cy = sum(p[1] for p in pts) / 4.0

    seq = sorted(pts, key=lambda p: math.atan2(p[1] - cy, p[0] - cx))
    best = min(range(4), key=lambda i: seq[i][0] + seq[i][1])
    return [seq[(best + i) % 4] for i in range(4)]


def shrink_points(pts, pixels=1.0):
    """四点向质心收缩指定像素。

    内收规则 shrinkPoints：透视采样时四边各内收 1px，避免把边界外的
    半透明/黑边插值进来，减少裁剪后的一圈脏边。
    """
    if len(pts) < 4:
        return list(pts)

    cx = sum(p[0] for p in pts) / 4.0
    cy = sum(p[1] for p in pts) / 4.0

    out = []
    for p in pts:
        dist = math.hypot(p[0] - cx, p[1] - cy)
        if dist == 0:
            out.append((p[0], p[1]))
            continue
        ratio = (dist - pixels) / dist
        if ratio < 0:
            ratio = 0.0
        out.append((cx + (p[0] - cx) * ratio, cy + (p[1] - cy) * ratio))
    return out


def clamp(v, lo, hi):
    if v < lo:
        return lo
    if v > hi:
        return hi
    return v


def clamp_quad_move(pts, max_x, max_y, dx, dy):
    """整体平移四边形时统一收缩位移量。

    边界夹紧 clampQuadMove：整个四边形撞到图像边界就停住，
    而不是各角各自夹紧把框拉变形。
    """
    if not pts:
        return 0.0, 0.0

    min_x = min(p[0] for p in pts)
    max_px = max(p[0] for p in pts)
    min_y = min(p[1] for p in pts)
    max_py = max(p[1] for p in pts)

    lo_x, hi_x = -min_x, max_x - max_px
    lo_y, hi_y = -min_y, max_y - max_py

    if lo_x > hi_x:
        dx = 0.0
    else:
        dx = clamp(dx, lo_x, hi_x)

    if lo_y > hi_y:
        dy = 0.0
    else:
        dy = clamp(dy, lo_y, hi_y)

    return dx, dy


def initial_quad(width, height, ratio=0.04):
    """进入框选时的初始四边形：图像四周内缩 ratio（默认取 4%）。"""
    mx = max(1.0, width * ratio)
    my = max(1.0, height * ratio)
    return [
        (mx, my),
        (width - mx, my),
        (width - mx, height - my),
        (mx, height - my),
    ]


def point_in_quad(px, py, quad):
    """射线法判断点是否在凸四边形内（用于整体拖动）。"""
    inside = False
    n = len(quad)
    for i in range(n):
        x1, y1 = quad[i]
        x2, y2 = quad[(i + 1) % n]
        if (y1 > py) != (y2 > py):
            xi = x1 + (py - y1) / (y2 - y1) * (x2 - x1)
            if px < xi:
                inside = not inside
    return inside


# ======================================================================
# 检测结果的“像不像一张纸”判定
# ======================================================================
# 阈值的选择依据（实测见 tests/test_quad_report.py）：
#   * 正常纸：四边比例 0.4~1.0，四角 80~100°；
#   * 强透视（手机 60° 俯拍）：短边/长边约 0.4~0.6，角度 55~125°；
#   * 40° 旋转时那份错误结果：最短边/最长边 0.03，且有一个 24° 的角。
# 取 0.15 / 35~145° 既不会误杀正常纸和收据（8×30cm 约 0.27），
# 又能拦住“歪成一条边”的退化四边形。
_SIDE_RATIO_MIN = 0.15
_ANGLE_MIN = 35.0
_ANGLE_MAX = 145.0
_FULL_FRAME_COVERAGE = 0.97
_MIN_AREA_COVERAGE = 0.05


def quad_area(quad):
    """鞋带公式算四边形面积（绝对值）。"""
    if len(quad) != 4:
        return 0.0
    s = 0.0
    for i in range(4):
        x1, y1 = quad[i]
        x2, y2 = quad[(i + 1) % 4]
        s += x1 * y2 - x2 * y1
    return abs(s) * 0.5


def quad_coverage(quad, width, height):
    """四边形面积占整幅画面的比例。"""
    if width <= 0 or height <= 0:
        return 0.0
    return quad_area(quad) / float(width * height)


def _side_lengths(quad):
    return [
        math.hypot(quad[(i + 1) % 4][0] - quad[i][0], quad[(i + 1) % 4][1] - quad[i][1])
        for i in range(4)
    ]


def _corner_angle(prev, cur, nxt):
    """cur 处的内角（度）。"""
    v1 = (prev[0] - cur[0], prev[1] - cur[1])
    v2 = (nxt[0] - cur[0], nxt[1] - cur[1])
    n1 = math.hypot(v1[0], v1[1])
    n2 = math.hypot(v2[0], v2[1])
    if n1 == 0.0 or n2 == 0.0:
        return 0.0
    cos = (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)
    cos = max(-1.0, min(1.0, cos))
    return math.degrees(math.acos(cos))


def _sides_on_frame(quad, width, height):
    """统计有几条边贴在画面边界上（上下左右任一）。

    用途：区分“真的找到纸边”与“纸已经超出画面、检测只能拿画面当边”。
    一条边算“贴边”，要求两个端点都在同一条边界的容差内，避免把
    “角刚好碰到边界”误判成整条边。
    """
    tol = max(2.0, min(width, height) * 0.004)
    count = 0
    for i in range(4):
        x1, y1 = quad[i]
        x2, y2 = quad[(i + 1) % 4]
        if abs(x1) <= tol and abs(x2) <= tol:
            count += 1
        elif abs(x1 - width) <= tol and abs(x2 - width) <= tol:
            count += 1
        elif abs(y1) <= tol and abs(y2) <= tol:
            count += 1
        elif abs(y1 - height) <= tol and abs(y2 - height) <= tol:
            count += 1
    return count


def quad_report(quad, width, height, allow_border_crop=False):
    """判断检测出的四边形是否像“一张平放的纸”。

    返回 (verdict, detail)：

    ``"ok"``
        形状合理，可以裁剪。
    ``"full_frame"``
        四条边基本就是画面边界，或两条以上的边贴在画面边界上——文档已占满
        / 超出画面，或根本没找到边。这种情况再跑一次透视裁剪纯属浪费
        （整图重采样 + 锐化），还可能把页边距切掉。

        ``allow_border_crop=True`` 时例外：精修层已经把“没找到纸边”的那几条
        边放回画面边界（这条边不裁），剩下的边是确定纸边，仍应裁剪；此时只有
        覆盖率 >= 97% 的真·整图才判 full_frame。
    ``"unreliable"``
        形状不像一张纸：多张纸叠放、强反光把边切断、歪到 40° 以上等。
        宁可不裁，也不要给用户一张歪的成品。

    这个判定只看几何，不看内容，因此不会误判“白纸上没字”这类情况。
    """
    if quad is None or len(quad) != 4:
        return "unreliable", "点数不是 4"

    coverage = quad_coverage(quad, width, height)
    if coverage >= _FULL_FRAME_COVERAGE:
        return "full_frame", "边界与画面重合（覆盖 %.0f%%）" % (coverage * 100.0)

    # 两条边以上贴在画面边界：纸已经超出取景框，或本来就是整页扫描图。
    # 这时再裁只会把页边距切掉（实测满页文字的扫描图会被切掉上 57px / 下 60px）。
    # 精修后的 allow_border_crop=True：贴边是“弱边不裁”主动造成的，不能据此
    # 放弃其余边的裁剪。
    border_sides = _sides_on_frame(quad, width, height)
    if border_sides >= 2 and not allow_border_crop:
        return "full_frame", "%d 条边与画面边界重合（文档超出画面）" % border_sides

    if coverage < _MIN_AREA_COVERAGE:
        return "unreliable", "面积过小（%.1f%%）" % (coverage * 100.0)

    sides = _side_lengths(quad)
    longest, shortest = max(sides), min(sides)
    if longest <= 0.0 or shortest / longest < _SIDE_RATIO_MIN:
        return "unreliable", "边长比例异常（短边/长边 = %.2f）" % (
            shortest / longest if longest > 0 else 0.0)

    diagonal = math.hypot(width, height)
    if shortest < max(8.0, diagonal * 0.02):
        return "unreliable", "短边过短（%.0fpx）" % shortest

    angles = [
        _corner_angle(quad[i - 1], quad[i], quad[(i + 1) % 4]) for i in range(4)
    ]
    if min(angles) < _ANGLE_MIN or max(angles) > _ANGLE_MAX:
        return "unreliable", "内角异常（%.0f°~%.0f°）" % (min(angles), max(angles))

    return "ok", "覆盖 %.0f%%，边长比 %.2f" % (coverage * 100.0, shortest / longest)
