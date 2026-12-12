"""印章定位、提取、去晕墨与极坐标展开。"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from . import color


@dataclass
class SealParams:
    """印章提取参数（默认值面向 150~300dpi 扫描件）。"""

    coarse_thr: float = 0.12          # 红度粗分割阈值（原 0.28，淡章会整体消失）
    min_area_ratio: float = 6e-4      # 候选连通域最小面积占比
    max_area_ratio: float = 0.30      # 候选连通域最大面积占比
    pale_pass: bool = True            # 顶帽增强兜底通道，专治极淡章
    pale_thr: float = 0.02            # 顶帽通道阈值（0 表示按全图红度自适应）
    min_arc: float = 0.48             # 外环 360° 覆盖的扇区比例下限
    max_rstd: float = 0.16            # 外环像素径向距离相对标准差上限
    max_center_ink: float = 0.40      # 圆心区墨水占比上限
                                      # 真章圆心是星/空白，实测 8 样本 ≤0.23；
                                      # 木纹/布纹里被误当成"环"的块，圆心常被填满（0.3~0.8）。
                                      # 旧值 0.90 对真章不设防，批次里会混进假章 → 白化后留下方块。
    max_fill: float = 0.85            # 圆内墨水填充率上限（实心红块通常 >0.9）
    edge_margin: float = 0.0          # 章的圆离画面边缘的最小余量（单位：半径）。
                                      # <0 表示圆已越出画面：这类候选无法完整处理，
                                      # 且多为背景纹理/边缘暗角误检，直接丢弃。
    aspect_min: float = 0.55
    aspect_max: float = 1.80
    pale_p99: float = 0.45           # ROI 99 分位红度低于此值判为极淡章，走顶帽归一化
    core_t0: float | None = None       # 去晕墨下阈值；None=按 p90 自适应
    core_t1: float | None = None       # 去晕墨上阈值；None=按 t0+0.37 自适应
    sharpen: float = 1.2              # alpha 边缘 unsharp 强度
    sharpen_sigma: float = 1.2
    keep_edge: float = 0.55           # 边缘抗锯齿回贴比例
    gamma: float = 1.0                # 输出 alpha 的 gamma（>1 更淡，<1 更浓）
    render_color: tuple = (40, 32, 200)   # 统一印泥色（BGR），None 表示保留原色
    pad_ratio: float = 0.10           # 裁剪外扩

    # ---- 以下为「识别鲁棒性」新增参数，默认值不改变基准场景的行为 ----
    merge_gap: float = 0.22           # 碎片合并的 bbox 间距（相对最大边长），0=不合并
    merge_max_ratio: float = 2.30     # 合并后尺寸/原尺寸上限，超过视为两枚独立章
    ellipse_tol: float = 1.18         # 长短轴比超过此值按椭圆（透视倾斜）处理
    max_axes_ratio: float = 2.10      # 椭圆长短轴比上限，超过视为非圆形章


@dataclass
class SealCandidate:
    bbox: tuple[int, int, int, int]   # x, y, w, h
    center: tuple[float, float]
    radius: float
    area: int
    score: float
    extras: dict = field(default_factory=dict)


_NARC = 36   # 环带按 10° 分扇区统计


def _box_gap(a: tuple, b: tuple) -> float:
    """两个 bbox 的最近距离（切比雪夫，重叠时为 0）。a/b = (x, y, w, h)。"""
    ax2, ay2 = a[0] + a[2], a[1] + a[3]
    bx2, by2 = b[0] + b[2], b[1] + b[3]
    gx = max(0, max(a[0], b[0]) - min(ax2, bx2))
    gy = max(0, max(a[1], b[1]) - min(ay2, by2))
    return float(max(gx, gy))


def _fit_circle_kasa_svd(xs: np.ndarray, ys: np.ndarray):
    """原始 SVD 路径，供病态正规方程回退。"""
    if xs.size < 8:
        return None
    mx = float(xs.mean()); my = float(ys.mean())
    x = xs - mx; y = ys - my
    A = np.column_stack([x, y, np.ones_like(x)])
    b = -(x * x + y * y)
    try:
        sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    except np.linalg.LinAlgError:
        return None
    cx = -float(sol[0]) / 2.0; cy = -float(sol[1]) / 2.0
    r2 = cx * cx + cy * cy - float(sol[2])
    if not np.isfinite(r2) or r2 <= 0:
        return None
    return mx + cx, my + cy, float(np.sqrt(r2))


def _fit_circle_kasa(xs: np.ndarray, ys: np.ndarray):
    """Kasa 的 3x3 正规方程解析解；病态时回退原始 SVD。"""
    if xs.size < 8:
        return None
    mx = float(xs.mean()); my = float(ys.mean())
    x = xs - mx; y = ys - my
    xx = x*x; yy = y*y; xy = x*y; q = xx+yy
    sx = float(x.sum()); sy = float(y.sum())
    g = np.array([[float(xx.sum()), float(xy.sum()), sx],
                  [float(xy.sum()), float(yy.sum()), sy],
                  [sx, sy, float(xs.size)]], dtype=np.float64)
    rhs = -np.array([float(x @ q), float(y @ q), float(q.sum())], dtype=np.float64)
    try:
        if not np.all(np.isfinite(g)) or np.linalg.cond(g) > 1e12:
            return _fit_circle_kasa_svd(xs, ys)
        sol = np.linalg.solve(g, rhs)
    except np.linalg.LinAlgError:
        return _fit_circle_kasa_svd(xs, ys)
    cx = -float(sol[0]) / 2.0; cy = -float(sol[1]) / 2.0
    r2 = cx * cx + cy * cy - float(sol[2])
    if not np.isfinite(r2) or r2 <= 0:
        return None
    return mx + cx, my + cy, float(np.sqrt(r2))


def _radial_center(xs: np.ndarray, ys: np.ndarray, cx: float, cy: float,
                   r: float, iters: int = 3) -> tuple[float, float, float]:
    """圆心/半径的最小二乘迭代：只用外环带点拟合，避免锁到内环。

    双圈章在距离直方图上有两个峰（内环 0.66R、外环 1.0R），按峰值取半径会
    一半概率锁到内环（实测顶帽通道 r 从 188 掉到 116）。这里以"外接框半宽"
    作为外径初值，每轮只取 [0.80R, 1.18R] 的外环带点做 Kasa 拟合，
    因此始终贴着外环收敛。
    """
    for _ in range(iters):
        d = np.hypot(xs - cx, ys - cy)
        sel = (d > 0.80 * r) & (d < 1.18 * r)
        if int(sel.sum()) < 24:
            break
        fit = _fit_circle_kasa(xs[sel], ys[sel])
        if fit is None:
            break
        nx, ny, nr = fit
        moved = abs(nr - r) + abs(nx - cx) + abs(ny - cy)
        cx, cy, r = nx, ny, nr
        if moved < 0.5:
            break
    return cx, cy, r


def _ellipse_axes(xs: np.ndarray, ys: np.ndarray, cx: float, cy: float,
                  r: float) -> tuple[float, float]:
    """由环带点的二阶矩估计长短轴（均匀圆环上 var = r²/2）。"""
    d = np.hypot(xs - cx, ys - cy)
    sel = (d > 0.80 * r) & (d < 1.15 * r)
    if int(sel.sum()) < 24:
        return r, r
    dx = xs[sel] - cx
    dy = ys[sel] - cy
    vx = float((dx * dx).mean())
    vy = float((dy * dy).mean())
    vxy = float((dx * dy).mean())
    tr = vx + vy
    det = vx * vy - vxy * vxy
    disc = max(0.0, tr * tr / 4.0 - det)
    l1 = tr / 2.0 + np.sqrt(disc)
    l2 = tr / 2.0 - np.sqrt(disc)
    a = float(np.sqrt(max(l1, 0.0) * 2.0))
    b = float(np.sqrt(max(l2, 0.0) * 2.0))
    if a < 6 or b < 6:
        return r, r
    return a, b


def _ring_stats(sub: np.ndarray, p: SealParams | None = None):
    """连通域（或合并后的碎片集合）的形状统计。

    返回 (cx, cy, r_eq, arc, center, rstd, fill, axes_ratio)。

    半径用"到拟合圆心的距离 p98"而不是最小二乘半径：实测 Kasa 拟合在双圈章上
    会被内环/环上文字拉小 11%（163.6 vs 真值 175），而 p98 稳定落在真实外径上
    （181.6）。圆心仍用 Kasa 迭代（半弧也能解出真实圆心）。
    """
    p = p or SealParams()
    ys, xs = np.nonzero(sub)
    if xs.size < 60:
        return None

    xs_f = xs.astype(np.float64)
    ys_f = ys.astype(np.float64)

    # 初值：像素质心 + 外接框半宽
    cx = float(xs_f.mean())
    cy = float(ys_f.mean())
    r0 = 0.5 * float(max(xs.max() - xs.min(), ys.max() - ys.min()))
    r_init = max(8.0, r0)

    # 圆心：以 r_init 为锚点、只用外环带点做 Kasa 迭代（不会锁到内环）
    fx, fy, r_fit = _radial_center(xs_f, ys_f, cx, cy, r_init)
    if not (0.45 * r_init <= r_fit <= 1.35 * r_init):
        fx, fy = cx, cy

    # 半径：到圆心的距离 p98（抗噪点，且不受内环/文字拖累）
    d = np.hypot(xs_f - fx, ys_f - fy)
    r_out = float(np.percentile(d, 98))
    a, b = _ellipse_axes(xs_f, ys_f, fx, fy, max(r_out, 1.0))
    axes = float(a / max(b, 1e-6))
    if axes < 1.0:
        axes = 1.0 / max(axes, 1e-6)
    if axes > p.max_axes_ratio:
        axes = 1.0                        # 形状太离谱，按正圆处理
    r_eq = r_out / np.sqrt(max(axes, 1.0))

    if r_eq < 8:
        return None

    # 归一化椭圆距离：倾斜（透视）章的环带在 d=1 附近也能收拢
    dx = xs_f - fx
    dy = ys_f - fy
    d_norm = np.sqrt((dx / max(a, 1e-6)) ** 2 + (dy / max(b, 1e-6)) ** 2)
    if axes <= 1.0001:
        d_norm = d / max(r_eq, 1e-6)

    th = (np.arctan2(dy, dx) + np.pi) / (2 * np.pi)
    ring = (d_norm > 0.66) & (d_norm <= 1.06)
    if int(ring.sum()) < 30:
        return None

    sec = (th[ring] * _NARC).astype(int) % _NARC
    per_sec = np.bincount(sec, minlength=_NARC)
    expect = np.pi * (1.06 ** 2 - 0.66 ** 2) * r_eq * r_eq / _NARC
    arc = float((per_sec / max(expect, 1e-6) > 0.10).mean())   # 有墨扇区占比
    rstd = float(d_norm[ring].std())                           # 归一化径向离散度
    center = float((d_norm < 0.32).sum() / (np.pi * (0.32 * r_eq) ** 2 + 1e-6))
    fill = float(sub.sum() / (np.pi * a * b + 1e-6))
    return fx, fy, r_eq, arc, center, rstd, fill, axes



def detect_seals(bgr: np.ndarray, params: SealParams | None = None) -> list[SealCandidate]:
    """双通道定位：常规红度阈值 + 顶帽增强（淡章兜底），按环带弧连续性判别。

    判别依据：真章外环在 360° 上连续着色、且环上像素到圆心距离一致；
    红头文字/单字的"环"只覆盖一两段弧，径向距离也更散，两者都能被 arc/rstd 分开。
    """
    p = params or SealParams()
    h, w = bgr.shape[:2]
    page = float(h * w)
    short = min(h, w)
    red = color.redness_map(bgr)

    passes = [(red, p.coarse_thr, 7, p.min_area_ratio, 0.020 * short)]
    if p.pale_pass:
        # 顶帽抑制大片纸底/红头背景，只留细的印泥笔画，阈值降低两个数量级仍不炸
        top = cv2.morphologyEx(red, cv2.MORPH_TOPHAT,
                               cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
        top = cv2.GaussianBlur(top, (0, 0), 1.0)
        passes.append((top, p.pale_thr, 5, p.min_area_ratio * 0.5, 0.030 * short))

    cands: list[SealCandidate] = []
    for src, thr, close_k, amin, rmin in passes:
        cands += _scan(src, thr, close_k, amin, rmin, page, p)
    cands.sort(key=lambda c: c.score, reverse=True)
    return _dedupe(cands)


def _group_comps(comps: list[tuple], p: SealParams) -> list[list[tuple]]:
    """把同一枚章的碎片（外环、环上文字、中心星）聚成一组。

    同一枚章在阈值化后常被切成多个连通域：外环断成几段、环上文字各自独立、
    中心星单独一块。逐个连通域做形状统计会把"半段弧"或"星"当成完整章
    （实测遮挡 40% 时半径从 184 塌到 42）。这里先按 bbox 邻近合并，再统一统计。

    合并条件：bbox 间距 <= merge_gap × 最大边长，且合并后外接框尺寸不超过
    merge_max_ratio × 原尺寸（防止把相邻的两枚章链式并成一枚）。
    """
    n = len(comps)
    if n <= 1:
        return [comps] if comps else []
    if p.merge_gap <= 0:
        return [[c] for c in comps]

    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    boxes = [tuple(c[1:5]) for c in comps]        # (x, y, w, h)
    for i in range(n):
        for j in range(i + 1, n):
            bi, bj = boxes[i], boxes[j]
            scale = float(max(bi[2], bi[3], bj[2], bj[3]))
            if scale <= 0 or _box_gap(bi, bj) > p.merge_gap * scale:
                continue
            mx = (max(bi[0] + bi[2], bj[0] + bj[2]) - min(bi[0], bj[0]))
            my = (max(bi[1] + bi[3], bj[1] + bj[3]) - min(bi[1], bj[1]))
            if max(mx, my) > p.merge_max_ratio * scale:
                continue                          # 并起来太大，应是两枚独立的章
            union(i, j)

    groups: dict[int, list[tuple]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(comps[i])
    return list(groups.values())


def _margin_ok(cand: SealCandidate, shape, min_margin: float) -> bool:
    """章的圆是否完整落在画面内（余量单位为半径）。

    越出画面的候选：要么是真章被裁掉（本来就补不回来），要么是背景纹理/暗角
    误检——两者都不该进入增强与白化，否则会留下一块方形的"补丁"。
    """
    if min_margin < 0:
        return True
    h, w = shape[:2]
    cx, cy = cand.center
    r = max(cand.radius, 1e-6)
    m = min(cx - r, cy - r, w - cx - r, h - cy - r) / r
    return m >= min_margin


def _eval_sub(sub: np.ndarray, x0: int, y0: int, p: SealParams,
              page: float, rmin: float):
    """对一张候选掩膜做全部形状判定，通过则返回 SealCandidate。"""
    st = _ring_stats(sub, p)
    if st is None:
        return None
    cx, cy, r, arc, center, rstd, fill, axes = st
    bh, bw = sub.shape[:2]
    if bw < 8 or bh < 8:
        return None
    area = int(sub.sum())
    ratio = area / page
    aspect = bw / float(bh + 1e-6)

    if r < rmin or not (p.aspect_min < aspect < p.aspect_max):
        return None
    if arc < p.min_arc or rstd > p.max_rstd or center > p.max_center_ink:
        return None
    if fill > p.max_fill:
        return None                              # 实心红块（红头标题、实心章块）

    score = arc * (1.0 - 0.6 * center) * max(0.0, 1.0 - rstd / 0.25) * min(1.0, ratio / 0.01)
    return SealCandidate(
        bbox=(x0, y0, bw, bh),
        center=(x0 + cx, y0 + cy),
        radius=float(r),
        area=area,
        score=float(score),
        extras={"arc": round(arc, 3), "center": round(center, 3),
                "rstd": round(rstd, 3), "fill": round(fill, 3),
                "aspect": round(aspect, 2), "axes": round(axes, 2)},
    )


def _scan(src: np.ndarray, thr: float, close_k: int, min_ratio: float,
          rmin: float, page: float, p: SealParams) -> list[SealCandidate]:
    """两阶段扫描：先按单个连通域判定，判定失败的再尝试碎片合并。

    这样"完整章"走的是与旧版完全相同的路径（真实样本指标不变），
    只有"被遮挡/断成几块"的章才进入合并分支（实测遮挡 40% 时，
    单块路径半径从 184 塌到 42，合并路径能恢复到 174/175）。
    """
    mask = (src > thr).astype(np.uint8) * 255
    k3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    kc = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (close_k, close_k))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k3, iterations=1)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kc, iterations=2)

    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)

    comps: list[tuple] = []
    for i in range(1, n):
        area = int(stats[i, cv2.CC_STAT_AREA])
        ratio = area / page
        if ratio < min_ratio * 0.35 or ratio > p.max_area_ratio:
            continue
        x, y, bw, bh = (int(stats[i, cv2.CC_STAT_LEFT]), int(stats[i, cv2.CC_STAT_TOP]),
                        int(stats[i, cv2.CC_STAT_WIDTH]), int(stats[i, cv2.CC_STAT_HEIGHT]))
        comps.append((i, x, y, bw, bh, area))

    out: list[SealCandidate] = []
    failed: list[tuple] = []

    # ---- 阶段 1：单个连通域 ----
    for comp in comps:
        i, x, y, bw, bh, _a = comp
        sub = (labels[y:y + bh, x:x + bw] == i).astype(np.uint8)
        cand = _eval_sub(sub, x, y, p, page, rmin)
        if cand is not None:
            if _margin_ok(cand, src.shape, p.edge_margin):
                out.append(cand)
            # 越出画面的候选直接丢弃，不进入合并分支（合并只会把它拼得更大）
        else:
            failed.append(comp)

    # ---- 阶段 2：判定失败的碎片，合并后重试 ----
    if len(failed) >= 2 and p.merge_gap > 0:
        for grp in _group_comps(failed, p):
            if len(grp) < 2:
                continue
            gx0 = min(c[1] for c in grp)
            gy0 = min(c[2] for c in grp)
            gx1 = max(c[1] + c[3] for c in grp)
            gy1 = max(c[2] + c[4] for c in grp)
            bw, bh = gx1 - gx0, gy1 - gy0
            if bw < 8 or bh < 8:
                continue
            sub = np.zeros((bh, bw), np.uint8)
            for c in grp:
                i, x, y, w_, h_, _a = c
                sub[y - gy0:y - gy0 + h_, x - gx0:x - gx0 + w_] |= \
                    (labels[y:y + h_, x:x + w_] == i).astype(np.uint8)
            cand = _eval_sub(sub, gx0, gy0, p, page, rmin)
            if cand is not None and _margin_ok(cand, src.shape, p.edge_margin):
                cand.extras["parts"] = len(grp)
                out.append(cand)

    return out


def _dedupe(cands: list[SealCandidate]) -> list[SealCandidate]:
    """同一枚章常被拆成环、字、星多个连通域，这里按框重叠/圆心距离合并去重。

    去重时若新候选半径明显更大（>1.15 倍），用它替换已保留的：
    同一枚章在"红线粗分割"和"顶帽细笔画"两条通道里可能一条检到外环、
    另一条只检到内环（0.66R），评分公式反而更偏好内容更少的内环候选
    （center 低、rstd 小）。保留外径更大的那个才不会把章裁小。
    """
    keep: list[SealCandidate] = []
    for c in cands:
        hit = -1
        for idx, k in enumerate(keep):
            ix = max(0, min(c.bbox[0] + c.bbox[2], k.bbox[0] + k.bbox[2]) - max(c.bbox[0], k.bbox[0]))
            iy = max(0, min(c.bbox[1] + c.bbox[3], k.bbox[1] + k.bbox[3]) - max(c.bbox[1], k.bbox[1]))
            inter = ix * iy
            union = c.bbox[2] * c.bbox[3] + k.bbox[2] * k.bbox[3] - inter
            iou_box = inter / union if union else 0.0
            dist = float(np.hypot(c.center[0] - k.center[0], c.center[1] - k.center[1]))
            if iou_box > 0.25 or dist < 0.6 * max(c.radius, k.radius):
                hit = idx
                break
        if hit < 0:
            keep.append(c)
        elif c.radius > keep[hit].radius * 1.15:
            keep[hit] = c
    return keep


def extract_seal(
    bgr: np.ndarray,
    cand: SealCandidate | None = None,
    params: SealParams | None = None,
    return_roi: bool = True,
) -> dict:
    """提取单枚印章，返回 alpha 全图/ROI、合成图、透明底图等。"""
    p = params or SealParams()
    h, w = bgr.shape[:2]

    if cand is None:
        cands = detect_seals(bgr, p)
        if not cands:
            raise ValueError("未检测到印章候选区域")
        cand = cands[0]

    x, y, bw, bh = cand.bbox
    pad = int(round(max(bw, bh) * p.pad_ratio)) + 2
    x0, y0 = max(0, x - pad), max(0, y - pad)
    x1, y1 = min(w, x + bw + pad), min(h, y + bh + pad)
    roi = bgr[y0:y1, x0:x1]

    paper = color.estimate_paper(roi)
    red = color.redness_map(roi)
    solid = (red > 0.55).astype(np.uint8)
    solid = cv2.morphologyEx(solid, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    ink = color.estimate_ink(roi, solid)

    pale = float(np.percentile(red, 99)) < p.pale_p99
    if pale:
        # 极淡章：绝对阈值反演会把整枚章抹掉，改走顶帽归一化通道
        alpha_raw = color.pale_alpha(roi)
        alpha = alpha_raw
        if abs(p.gamma - 1.0) > 1e-3:
            alpha = np.power(alpha, p.gamma).astype(np.float32)
    else:
        alpha_raw, paper, ink = color.alpha_map(roi, paper, ink, gate=True)
        # 自动增益：暗光/低对比照片反演出的 alpha 整体偏低，先按 ROI 内 p90 拉回
        # （上限 2 倍，避免把背景噪声一起放大），再送去晕，阈值也跟着自适应
        p90 = float(np.percentile(alpha_raw, 90))
        if 1e-3 < p90 < 0.55:
            alpha_raw = np.clip(alpha_raw * min(2.0, 1.0 / max(p90, 0.5)), 0.0, 1.0).astype(np.float32)
        alpha = color.suppress_veil(
            alpha_raw,
            t0=p.core_t0, t1=p.core_t1,
            sharpen=p.sharpen, sigma=p.sharpen_sigma, keep_edge=p.keep_edge,
        )
        if abs(p.gamma - 1.0) > 1e-3:
            alpha = np.power(alpha, p.gamma).astype(np.float32)

    out_ink = np.array(p.render_color, np.float32) if p.render_color else ink

    full_alpha = np.zeros((h, w), np.float32)
    full_alpha[y0:y1, x0:x1] = alpha
    # 原始 alpha（未去晕整形）保持物理覆盖度含义，压章反解要用它
    full_alpha_raw = np.zeros((h, w), np.float32)
    full_alpha_raw[y0:y1, x0:x1] = alpha_raw

    res = {
        "candidate": cand,
        "bbox": (x0, y0, x1 - x0, y1 - y0),
        "roi": roi,
        "alpha_raw": alpha_raw,
        "alpha": alpha,
        "full_alpha": full_alpha,
        "full_alpha_raw": full_alpha_raw,
        "paper": paper,
        "ink": ink,
        "pale": pale,
        "white_bg": color.composite(alpha, out_ink, 255),
        "rgba": color.to_rgba(alpha, out_ink),
    }
    if not return_roi:
        res.pop("roi", None)
    return res


def unwrap_polar(img: np.ndarray, center: tuple[float, float], radius: float,
                 r_inner_ratio: float = 0.55, theta0: float = np.pi, span: float = 2 * np.pi,
                 out_w: int | None = None) -> np.ndarray:
    """极坐标展开：环形文字拉直成横排，供 OCR / 人工核对。

    与 cv2.warpPolar 的区别：这里显式控制角度起点与方向，输出满足
    "上半弧文字从左到右、字头朝外"，不会出现镜像或倒序，便于直接送 OCR。
    输出尺寸：宽=弧长（角度方向），高=径向厚度；y 增大表示往圆心走。
    """
    cx, cy = float(center[0]), float(center[1])
    r_out = float(radius)
    r_in = r_out * float(r_inner_ratio)
    h = max(8, int(round(r_out - r_in)))
    w = int(out_w or round(2 * np.pi * (r_out + r_in) / 2))

    xs = np.arange(w, dtype=np.float32)
    ys = np.arange(h, dtype=np.float32)
    theta = theta0 + span * xs / w          # 角度：从左端逆时针增至整圈
    rho = r_out - ys                                # 半径：从外向内
    tt, rr = np.meshgrid(theta, rho)

    map_x = (cx + rr * np.cos(tt)).astype(np.float32)
    map_y = (cy + rr * np.sin(tt)).astype(np.float32)
    return cv2.remap(img, map_x, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def seal_suppress_for_ocr(bgr: np.ndarray, alpha: np.ndarray, thr: float = 0.45,
                          ink: np.ndarray | None = None,
                          paper: np.ndarray | None = None,
                          mode: str = "deink", alpha_boost: float = 1.2) -> np.ndarray:
    """压章保字：默认按混合模型反解（deink），可选 inpaint 兜底。

    deink 能还原被半透明章体盖住的笔画；inpaint 只能"猜"，粗笔画会被涂成
    一片红。遮挡率 >85% 的位置两者都无能为力，应改用学习式分离
    （StampGAN / SERGAN）或直接对红色通道做 OCR。
    """
    if mode == "inpaint":
        mask = (alpha > thr).astype(np.uint8) * 255
        mask = cv2.dilate(mask, np.ones((3, 3), np.uint8), iterations=1)
        return cv2.inpaint(bgr, mask, 3, cv2.INPAINT_TELEA)

    if ink is None:
        roi_sel = alpha > 0.5
        ink = color.estimate_ink(bgr, roi_sel.astype(np.uint8)) if roi_sel.any() else color.DEFAULT_SEAL_INK
    return color.deink(bgr, np.clip(alpha * alpha_boost, 0.0, 1.0), ink, paper)

