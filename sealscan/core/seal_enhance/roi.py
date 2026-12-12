"""印章 ROI 的裁剪与回贴（只管"切哪一块"和"怎么拼回去"，不含任何滤镜）。

sealscan 集成契约
----------------
* 纯函数，不读写文件、不持有状态，可直接塞进现有处理链；
* 输入输出统一 BGR ``uint8`` ``ndarray``（H,W,3），坐标一律用整页图坐标系；
* 滤镜只接收一块 ``contiguous`` 的 patch，返回同尺寸 patch（或 ``(patch, alpha)``）；
* 所有几何信息放在 :class:`CropPlan` 里，滤镜不该感知裁剪切点。

为什么值得单独成模块
--------------------
"切哪儿"和"怎么贴回去"是几何问题，"切出来怎么增强"是图像问题。两者解耦后，
滤镜可以随便换（颜色增强、二值化、超分、去背），回贴永远像素级对齐；同时
"不切断文字"这条硬约束可以在几何层被测量、被单元测试锁住。

三条设计约束
------------
1. **印章必须完整**：ROI 内接印章圆（含 2% 余量），边界永不侵入；
2. **四条边尽量落在文字缝隙里**：候选边界 = 附近所有列/行 + 连通域左右边缘 ±1px，
   按"穿字数 → 墨量 → 偏移"打分择优，宁可 ROI 大一点也不从字中间下刀；
3. **回贴不能有缝**：像素级对齐，羽化只发生在纸面上；文字像素一个都不动。
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Callable

import cv2
import numpy as np

from . import color

__all__ = [
    "CropParams",
    "CropPlan",
    "SealCircle",
    "plan_crop",
    "take",
    "put",
    "apply",
    "text_ink_mask",
    "seam_report",
]


# --------------------------------------------------------------------------- #
# 参数
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class CropParams:
    """裁剪与回贴参数（默认值面向 150~300 dpi 扫描件与手机拍照）。"""

    pad_ratio: float = 0.18        # 相对印章半径的外扩比例（章径的 18% 作留白）
    min_pad_px: int = 10           # 小章也至少留这么多白边，供滤镜估背景
    max_scan_ratio: float = 1.20   # 为找"不切字"边界，最多向外搜索 1.2×半径
    seam_ratio: float = 0.06       # 在期望边界 ±6% 边长内逐像素择优
    ink_gray_thr: int = 110        # 灰度低于此值算深色墨（文字、表格线）
    edge_gray_thr: int = 170       # 判断"有没有劈到字"用的宽阈值，连笔画灰边一起算
    seal_red_thr: float = 0.30     # 红度高于此值不当作文字，避免把章体当字
    min_glyph_area: int = 6        # 小于此面积的连通域视为噪点，不参与避让
    feather_px: int = 6            # 回贴羽化宽度（像素）
    scale: float = 1.0             # 送给滤镜的放大倍数（<1 为降采样）
    disk_margin_ratio: float = 0.02  # 印章圆外再留的余量，防止环被裁到
    snap_margin: bool = True       # True: 把四边推到整条边零墨处，框内不再有半个字（ROI 会明显变大）
    max_area_ratio: float = 0.35   # snap_margin 允许的最大面积占比，超了就放弃推边


@dataclass(frozen=True)
class SealCircle:
    """印章的几何描述：圆心 + 半径（像素，整页坐标系）。"""

    cx: float
    cy: float
    r: float

    @classmethod
    def from_anything(cls, seal) -> "SealCircle":
        """接受 SealCircle / SealCandidate / (cx,cy,r) / (x,y,w,h) 四种写法。"""
        if isinstance(seal, cls):
            return seal
        if hasattr(seal, "center") and hasattr(seal, "radius"):
            return cls(float(seal.center[0]), float(seal.center[1]), float(seal.radius))
        seq = tuple(seal)
        if len(seq) == 3:
            return cls(float(seq[0]), float(seq[1]), float(seq[2]))
        if len(seq) == 4:
            x, y, w, h = (float(v) for v in seq)
            return cls(x + w / 2.0, y + h / 2.0, max(w, h) / 2.0)
        raise ValueError(f"无法解析印章几何信息: {seal!r}")


# --------------------------------------------------------------------------- #
# 裁剪计划
# --------------------------------------------------------------------------- #
@dataclass
class CropPlan:
    """一块 ROI 的完整几何描述，滤镜与回贴都以它为准。"""

    x0: int
    y0: int
    x1: int
    y1: int
    seal: SealCircle
    scale: float = 1.0
    feather_px: int = 6
    edges: dict[str, dict] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()

    @property
    def width(self) -> int:
        return self.x1 - self.x0

    @property
    def height(self) -> int:
        return self.y1 - self.y0

    @property
    def rect(self) -> tuple[int, int, int, int]:
        """(x, y, w, h)，与 OpenCV 习惯一致。"""
        return self.x0, self.y0, self.width, self.height

    def patch_size(self) -> tuple[int, int]:
        """滤镜实际收到的 (w, h)。"""
        return (max(1, int(round(self.width * self.scale))),
                max(1, int(round(self.height * self.scale))))

    def to_meta(self) -> dict:
        """可序列化的元数据，便于写日志 / 存 JSON。"""
        return {
            "rect": list(self.rect),
            "seal": {"cx": self.seal.cx, "cy": self.seal.cy, "r": self.seal.r},
            "scale": self.scale,
            "edges": self.edges,
            "warnings": list(self.warnings),
        }

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        x, y, w, h = self.rect
        return (f"CropPlan(x={x}, y={y}, w={w}, h={h}, scale={self.scale:g}, "
                f"warnings={list(self.warnings)})")


def text_ink_mask(bgr: np.ndarray, params: CropParams | None = None,
                  wide: bool = False,
                  red: np.ndarray | None = None) -> np.ndarray:
    """文字墨掩膜：深色 **且** 不红。只用来判断"边界有没有切到字"。

    刻意不做形态学清理——细笔画（宋体的横、印章外的签名）正是最怕被切断的东西，
    开运算会先把它们抹掉，掩膜就失去意义了。

    阈值跟着纸色走：同一张图可能是 240 的白扫描件，也可能是 130 的欠曝手机照，
    固定 110 在暗图上会把整页都判成墨。以纸色的 72%（``wide`` 时 85%）与绝对值
    取更严的那个。

    ``red``：调用方已算好的红度图（:func:`color.redness_map` 的输出），传入即复用，
    省掉一次全图 LAB 转换；不给则内部自己算。
    """
    p = params or CropParams()
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    if red is None:
        red = color.redness_map(bgr)
    if wide:
        # 宽判据用局部自适应：欠曝手机照里印上去的浅灰表格字（灰度 145 左右）
        # 用任何全局阈值都会漏，漏了就等于"边界劈字却看不见"。
        loc = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_MEAN_C,
                                    cv2.THRESH_BINARY_INV, 31, 10)
        return ((loc > 0) & (red < p.seal_red_thr)).astype(np.uint8)
    paper = float(np.percentile(gray, 85))
    thr = int(min(p.ink_gray_thr, max(30.0, paper * 0.72)))
    return ((gray < thr) & (red < p.seal_red_thr)).astype(np.uint8)


def glyph_ink_mask(ink: np.ndarray) -> np.ndarray:
    """从墨掩膜里剔掉表格线/下划线这类长直线，只留"字"。

    判断边界会不会劈字时，一条横穿的表格线在任意竖切位置都"内外两侧都有墨"，
    会把所有候选都染成切字，逼得选线器无路可走；而表格线被竖切一刀在观感上
    完全无害。这里用长核开运算提直线再减掉（连通域过滤不行：表格线常和贴在
    线上的字连成一片，按外框判"细长"会漏）。
    """
    H, W = ink.shape
    kx = max(25, W // 12)
    ky = max(25, H // 12)
    horiz = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, kx), np.uint8))
    vert = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((ky, 1), np.uint8))
    lines = cv2.dilate(horiz | vert, np.ones((3, 3), np.uint8))
    return (ink & (1 - lines)).astype(np.uint8)


def _line_ink(ink: np.ndarray, side: str, pos: int, lo: int, hi: int) -> float:
    """某条候选边界线上的墨水占比（0 = 整条线都是纸）。"""
    if side in ("left", "right"):
        seg = ink[lo:hi, pos]
    else:
        seg = ink[pos, lo:hi]
    return float(seg.mean()) if seg.size else 1.0


def _line_cross(ink: np.ndarray, side: str, pos: int, lo: int, hi: int) -> float:
    """边界线"劈开笔画"的程度：内外两侧同时着墨的行（列）占整条边的比例。

    只看边界那一列有没有墨是不够的（笔画可能刚好停在边界上，字是完整的）；
    只看连通域外框又太粗（一行字常被白纸/表格线连成一个大块，整幅都在"跨界"）。
    所以取两者之间：**同一位置内外两侧都有墨**才算这一刀真的劈下去，返回占比。
    """
    H, W = ink.shape
    if side in ("left", "right"):
        out_x = pos - 1 if side == "left" else pos + 1
        in_x = pos
        if not (0 <= out_x < W and 0 <= in_x < W):
            return 0.0
        a = ink[lo:hi, out_x]
        b = ink[lo:hi, in_x]
    else:
        out_y = pos - 1 if side == "top" else pos + 1
        in_y = pos
        if not (0 <= out_y < H and 0 <= in_y < H):
            return 0.0
        a = ink[out_y, lo:hi]
        b = ink[in_y, lo:hi]
    if a.size == 0:
        return 0.0
    return float(np.count_nonzero(a & b)) / float(a.size)


def _score(cross: float, frac: float, shift: int, span: int, outward: int) -> float:
    """边界打分：劈开笔画（权重 10）> 贴着墨（0.5）> 偏移量。

    偏移惩罚不对称：向外扩（远离印章）只罚 0.15，向内收罚 0.60——外扩只是 ROI
    大一点，内收却可能把印章环裁掉，两者代价不该一样。超出搜索窗后改为很缓的
    线性罚分，让"为了不劈字多走几十像素"永远划算。
    """
    d = abs(shift)
    if d <= span:
        w = 0.15 if shift * outward > 0 else 0.60
        pen = w * (d / max(1, span)) ** 2
    else:
        pen = 0.15 + 0.002 * (d - span)
    return 10.0 * cross + 0.5 * frac + pen


def _candidates(side: str, base: int, span: int, limit: tuple[int, int],
                ink: np.ndarray, comps, lo: int, hi: int, reach: int) -> list[int]:
    """某条边的候选位置：近处逐像素 + 远处首个零劈字点 + 每个连通域左右边缘 ±1。"""
    out = set()
    for d in range(-span, span + 1):
        pos = base + d
        if limit[0] <= pos <= limit[1]:
            out.add(pos)

    outward = -1 if side in ("left", "top") else 1
    for step in range(span + 1, reach + 1):
        pos = base + outward * step
        if pos < limit[0] or pos > limit[1]:
            break
        if _line_cross(ink, side, pos, lo, hi) < 1e-6:
            out.add(pos)
            break

    for bx, by, bw, bh, _a in comps:
        if side in ("left", "right"):
            if not (by < hi and by + bh > lo):
                continue
            edges_ = (bx - 1, bx + bw + 1)
        else:
            if not (bx < hi and bx + bw > lo):
                continue
            edges_ = (by - 1, by + bh + 1)
        for pos in edges_:
            if limit[0] <= pos <= limit[1]:
                out.add(pos)
    return sorted(out)


def _pick_edge(side: str, base: int, span: int, limit: tuple[int, int],
               ink: np.ndarray, comps, lo: int, hi: int,
               reach: int) -> tuple[int, float, int, float]:
    """在候选位置里选最优边界，返回 (位置, 墨量, 位移, 劈字占比)。"""
    outward = -1 if side in ("left", "top") else 1
    best = None
    for pos in _candidates(side, base, span, limit, ink, comps, lo, hi, reach):
        c = _line_cross(ink, side, pos, lo, hi)
        f = _line_ink(ink, side, pos, lo, hi)
        s = _score(c, f, pos - base, span, outward)
        key = (s, abs(pos - base))
        if best is None or key < best[0]:
            best = (key, pos, f, pos - base, c)
    if best is None:
        return base, 1.0, 0, 0.0
    _k, pos, f, shift, c = best
    return pos, f, shift, c


def _clear_glyphs(side: str, pos: int, limit: tuple[int, int], comps,
                  lo: int, hi: int, max_move: int) -> int:
    """收尾：把还压在边界上的字整体让出去（往外挪到它外侧 1px）。

    打分选线看的是"整条边界上被劈开的比例"，一两个小字被切只占很小比例，
    打分未必为它多挪几十像素；但从观感上"半个字"就是瑕疵。所以选完线再做一次
    定向清理：只针对真正跨界的连通域，把这条边挪到它外侧，反复几轮直到干净。
    挪不动（超过 ``max_move`` 或撞到印章保护线）就保留，交给
    :func:`edge_fragments` 擦掉、回贴时用原页像素盖回。
    """
    moved = 0
    for _ in range(8):
        if side in ("left", "right"):
            cross = [c for c in comps
                     if (c[0] < pos < c[0] + c[2]) and c[1] < hi and c[1] + c[3] > lo]
        else:
            cross = [c for c in comps
                     if (c[1] < pos < c[1] + c[3]) and c[0] < hi and c[0] + c[2] > lo]
        if not cross:
            break
        if side == "left":
            want = min(c[0] for c in cross) - 1
        elif side == "right":
            want = max(c[0] + c[2] for c in cross) + 1
        elif side == "top":
            want = min(c[1] for c in cross) - 1
        else:
            want = max(c[1] + c[3] for c in cross) + 1
        if want < limit[0] or want > limit[1]:
            break
        if abs(want - pos) > max_move:
            break
        moved += want - pos
        pos = want
    return pos


def _snap_out(side: str, pos: int, ink: np.ndarray, lo: int, hi: int,
              limit: tuple[int, int]) -> int | None:
    """从 pos 往外走，返回第一条"整条边零墨"的位置（走不到返回 None）。"""
    step = -1 if side in ("left", "top") else 1
    q = pos
    while True:
        q += step
        if q < limit[0] or q > limit[1]:
            return None
        if _line_ink(ink, side, q, lo, hi) == 0.0:
            return q


def _snap_to_margin(x0: int, y0: int, x1: int, y1: int, ink: np.ndarray,
                    lims, H: int, W: int, p: "CropParams"):
    """把四条边推到最近的"整条边零墨"处：矩形里不会再出现半个字。

    代价是 ROI 变大（常常要推到版心边距）。所以用 ``max_area_ratio`` 卡住：
    超了就不动，退回"最小切字 + 擦残片"的方案。
    """
    cap = p.max_area_ratio * W * H
    ox0, oy0, ox1, oy1 = x0, y0, x1, y1
    c = _snap_out("left", x0, ink, y0, y1, lims[0])
    if c is not None:
        x0 = c
    c = _snap_out("right", x1 - 1, ink, y0, y1, lims[1])
    if c is not None:
        x1 = c + 1
    if (x1 - x0) * (y1 - y0) > cap:
        return ox0, oy0, ox1, oy1
    c = _snap_out("top", y0, ink, x0, x1, lims[2])
    if c is not None:
        y0 = c
    c = _snap_out("bottom", y1 - 1, ink, x0, x1, lims[3])
    if c is not None:
        y1 = c + 1
    if (x1 - x0) * (y1 - y0) > cap:
        return ox0, oy0, ox1, oy1
    return x0, y0, x1, y1


def plan_crop(bgr: np.ndarray, seal, params: CropParams | None = None,
              ink: np.ndarray | None = None,
              gink: np.ndarray | None = None,
              red: np.ndarray | None = None) -> CropPlan:
    """算出印章 ROI：印章完整 + 四边落在字缝里。

    流程：按半径定基准框 → 生成候选边界并打分择优 → 校验印章圆完整。

    ``ink`` / ``gink`` / ``red``：调用方预先算好的墨掩膜、字形掩膜、红度图。整页
    多枚章时它们**只算一次**（每张图原本要各算 N 次全图 redness + 自适应阈值）。
    """
    p = params or CropParams()
    H, W = bgr.shape[:2]
    s = SealCircle.from_anything(seal)
    if s.r < 2:
        raise ValueError("印章半径过小，无法规划 ROI")

    pad = max(p.min_pad_px, int(round(s.r * p.pad_ratio)))
    half = s.r * (1.0 + p.disk_margin_ratio) + pad
    x0 = max(0, int(np.floor(s.cx - half)))
    y0 = max(0, int(np.floor(s.cy - half)))
    x1 = min(W, int(np.ceil(s.cx + half)))
    y1 = min(H, int(np.ceil(s.cy + half)))

    if ink is None:
        ink = text_ink_mask(bgr, p, red=red)
    if gink is None:
        gink = glyph_ink_mask(text_ink_mask(bgr, p, wide=True, red=red))

    span_x = max(3, int(round((x1 - x0) * p.seam_ratio)))
    span_y = max(3, int(round((y1 - y0) * p.seam_ratio)))
    reach = int(round(p.max_scan_ratio * s.r)) + 2

    # 连通域只算一次（分析窗要覆盖"向外搜零切字"的最远距离）
    margin = max(span_x, span_y, reach) + 4
    wx0, wy0 = max(0, x0 - margin), max(0, y0 - margin)
    wx1, wy1 = min(W, x1 + margin), min(H, y1 + margin)
    n_lab, labels, stats, _ = cv2.connectedComponentsWithStats(
        gink[wy0:wy1, wx0:wx1], connectivity=8)
    comps = []
    for i in range(1, n_lab):
        bx, by, bw, bh, a = (int(v) for v in stats[i])
        if a < p.min_glyph_area:      # 纸纹噪点不参与避让
            continue
        comps.append((wx0 + bx, wy0 + by, bw, bh, a))

    # 边界永不侵入印章圆：搜索上下限直接写成硬约束，避免"先收进来再被印章顶回去"
    keep_out = s.r * (1.0 + p.disk_margin_ratio)
    lim_l = (0, max(0, int(np.floor(s.cx - keep_out)) - 1))
    lim_r = (min(W - 1, int(np.ceil(s.cx + keep_out)) + 1), W - 2)
    lim_t = (0, max(0, int(np.floor(s.cy - keep_out)) - 1))
    lim_b = (min(H - 1, int(np.ceil(s.cy + keep_out)) + 1), H - 2)

    nx0, f_l, d_l, c_l = _pick_edge("left", x0, span_x, lim_l, gink, comps, y0, y1, reach)
    nx1, f_r, d_r, c_r = _pick_edge("right", x1 - 1, span_x, lim_r, gink, comps, y0, y1, reach)
    nx1 += 1                                     # right 用闭区间修正成开区间
    ny0, f_t, d_t, c_t = _pick_edge("top", y0, span_y, lim_t, gink, comps, nx0, nx1, reach)
    ny1, f_b, d_b, c_b = _pick_edge("bottom", y1 - 1, span_y, lim_b, gink, comps, nx0, nx1, reach)
    ny1 += 1

    # 收尾：把还压在边上的字整体让出去（最多再走 1.5×半径，再多就不如擦掉残片）
    if p.snap_margin:
        nx0, ny0, nx1, ny1 = _snap_to_margin(nx0, ny0, nx1, ny1, gink,
                                             (lim_l, lim_r, lim_t, lim_b), H, W, p)

    warnings: list[str] = []
    edges = {
        "left": {"pos": nx0, "ink_frac": round(f_l, 4), "shift": d_l, "cut": round(c_l, 4)},
        "right": {"pos": nx1 - 1, "ink_frac": round(f_r, 4), "shift": d_r, "cut": round(c_r, 4)},
        "top": {"pos": ny0, "ink_frac": round(f_t, 4), "shift": d_t, "cut": round(c_t, 4)},
        "bottom": {"pos": ny1 - 1, "ink_frac": round(f_b, 4), "shift": d_b, "cut": round(c_b, 4)},
    }
    for side in ("left", "right", "top", "bottom"):
        pos = edges[side]["pos"]
        seg_lo, seg_hi = (ny0, ny1) if side in ("left", "right") else (nx0, nx1)
        f = _line_ink(gink, side, pos, seg_lo, seg_hi)
        c = _line_cross(gink, side, pos, seg_lo, seg_hi)
        edges[side]["ink_frac"] = round(f, 4)
        edges[side]["cut"] = round(c, 4)
        edges[side]["glyphs"] = int(round(c * (seg_hi - seg_lo)))
        at_edge = (side == "left" and pos <= 0) or (side == "right" and pos >= W - 1) \
            or (side == "top" and pos <= 0) or (side == "bottom" and pos >= H - 1)
        edges[side]["reason"] = "image_edge" if at_edge else ("seam" if c < 0.02 else "glyph_cut")
        if c >= 0.02 and not at_edge:
            warnings.append(f"glyph_cut:{side}")

    # 兜底：印章圆必须完整
    need_x0 = int(np.floor(s.cx - keep_out))
    need_x1 = int(np.ceil(s.cx + keep_out))
    need_y0 = int(np.floor(s.cy - keep_out))
    need_y1 = int(np.ceil(s.cy + keep_out))
    if nx0 > need_x0 or ny0 > need_y0 or nx1 < need_x1 or ny1 < need_y1:
        nx0, ny0 = min(nx0, need_x0), min(ny0, need_y0)
        nx1, ny1 = max(nx1, need_x1), max(ny1, need_y1)
        warnings.append("rect_expanded_to_fit_seal")

    nx0, ny0 = max(0, nx0), max(0, ny0)
    nx1, ny1 = min(W, nx1), min(H, ny1)
    if nx1 - nx0 < 16 or ny1 - ny0 < 16:
        raise ValueError(f"ROI 过小: {(nx0, ny0, nx1 - nx0, ny1 - ny0)}")

    edges["left"]["pos"], edges["right"]["pos"] = nx0, nx1 - 1
    edges["top"]["pos"], edges["bottom"]["pos"] = ny0, ny1 - 1
    return CropPlan(x0=nx0, y0=ny0, x1=nx1, y1=ny1, seal=s, scale=p.scale,
                    feather_px=p.feather_px, edges=edges,
                    warnings=tuple(dict.fromkeys(warnings)))


# --------------------------------------------------------------------------- #
# 裁剪 / 回贴
# --------------------------------------------------------------------------- #
def edge_fragments(bgr: np.ndarray, plan: CropPlan,
                   params: CropParams | None = None,
                   gink: np.ndarray | None = None) -> np.ndarray:
    """标出 patch 内"被边界劈开的半个字"（bool 掩膜，patch 尺寸）。

    矩形边界穿过成段正文时，几何上无法保证每个字都完整落在框内（汉字行距、
    字距不对齐，且左右边界横跨整段行高）。能做的只有两件事：
    1. 把框尽量挪到笔画少的位置（:func:`plan_crop` 负责）；
    2. 把真的被劈开的残片标出来，裁出来的图先擦干净，回贴时再用原页像素盖回去
       （:func:`put` 的 ``text_guard``）。这样"图里没有半个字"和"页面上一个字
       都不被改"可以同时成立。

    ``gink``：同一张 ``bgr`` 的 :func:`glyph_ink_mask` 结果。流水线里 take/put
    对同一张整页反复调用本函数，每次重算全图宽掩膜（自适应阈值 + 长核开运算）
    是纯浪费；传进来就只跑连通域这一步，数值完全不变。
    """
    p = params or CropParams()
    h, w = plan.height, plan.width
    frag = np.zeros((h, w), bool)
    ink = glyph_ink_mask(text_ink_mask(bgr, p, wide=True)) if gink is None else gink
    n, lab, st, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    for i in range(1, n):
        bx, by, bw, bh, a = (int(v) for v in st[i])
        if a < p.min_glyph_area:
            continue
        cut = bx < plan.x0 or by < plan.y0 or bx + bw > plan.x1 or by + bh > plan.y1
        overlap = bx < plan.x1 and bx + bw > plan.x0 and by < plan.y1 and by + bh > plan.y0
        if not (cut and overlap):
            continue
        sx, sy = max(bx, plan.x0), max(by, plan.y0)
        ex, ey = min(bx + bw, plan.x1), min(by + bh, plan.y1)
        sub = lab[sy:ey, sx:ex] == i
        frag[sy - plan.y0:ey - plan.y0, sx - plan.x0:ex - plan.x0] |= sub
    if frag.any():
        # 字边缘还有一圈抗锯齿灰，只擦芯会留下淡淡的"鬼影"
        frag = cv2.dilate(frag.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    return frag


def _paper_color(patch: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    sel = gray > max(150, int(np.percentile(gray, 60)))
    if not sel.any():
        return np.array([255, 255, 255], np.uint8)
    return np.median(patch[sel].reshape(-1, 3), axis=0).astype(np.uint8)


def take(bgr: np.ndarray, plan: CropPlan, clean_edges: bool = True,
         params: CropParams | None = None, gink: np.ndarray | None = None) -> np.ndarray:
    """按计划裁出 patch；``plan.scale`` 不为 1 时顺带缩放（供超分类滤镜）。

    ``clean_edges=True``（默认）会把被边界劈开的残片擦成纸色，交给滤镜的是一块
    干净的矩形——滤镜不会把"半个字"当成印章笔迹去强化。这些位置回贴时由
    ``text_guard`` 用原页像素覆盖，页面上的字不受影响。

    ``gink``：同一张 ``bgr`` 的字形掩膜，见 :func:`edge_fragments`。
    """
    patch = bgr[plan.y0:plan.y1, plan.x0:plan.x1]
    if patch.size == 0:
        raise ValueError("裁剪区域为空，检查 CropPlan 坐标")
    patch = patch.copy()
    if clean_edges:
        frag = edge_fragments(bgr, plan, params, gink=gink)
        if frag.any():
            # 用周围纸色修补，而不是刷一块纯色——扫描件有渐晕，纯色补丁比残片还显眼
            patch = cv2.inpaint(patch, frag.astype(np.uint8) * 255, 3, cv2.INPAINT_TELEA)
    if abs(plan.scale - 1.0) > 1e-6:
        tw, th = plan.patch_size()
        interp = cv2.INTER_AREA if plan.scale < 1.0 else cv2.INTER_CUBIC
        patch = cv2.resize(patch, (tw, th), interpolation=interp)
    return np.ascontiguousarray(patch)


def _feather_alpha(h: int, w: int, f: int, plan: CropPlan) -> np.ndarray:
    """边界羽化权重：贴页边的一侧不羽化（那边没有接缝）。"""
    if f <= 0:
        return np.ones((h, w), np.float32)
    yy = np.arange(h, dtype=np.float32)[:, None]
    xx = np.arange(w, dtype=np.float32)[None, :]
    d = np.full((h, w), np.inf, np.float32)
    if plan.edges.get("left", {}).get("reason") != "image_edge":
        d = np.minimum(d, xx + 0.5)
    if plan.edges.get("right", {}).get("reason") != "image_edge":
        d = np.minimum(d, w - xx - 0.5)
    if plan.edges.get("top", {}).get("reason") != "image_edge":
        d = np.minimum(d, yy + 0.5)
    if plan.edges.get("bottom", {}).get("reason") != "image_edge":
        d = np.minimum(d, h - yy - 0.5)
    a = np.clip(d / float(f), 0.0, 1.0)
    return (a * a * (3.0 - 2.0 * a)).astype(np.float32)   # smoothstep，斜率连续


def _to_bgr_u8(patch: np.ndarray) -> tuple[np.ndarray, np.ndarray | None]:
    """统一 patch 类型：支持 float / 灰度 / 4 通道（第 4 通道当 alpha）。"""
    out = patch
    alpha = None
    if out.ndim == 2:
        out = cv2.cvtColor(out, cv2.COLOR_GRAY2BGR)
    if out.shape[2] == 4:
        alpha = out[..., 3].astype(np.float32) / 255.0
        out = out[..., :3]
    if out.dtype != np.uint8:
        out = np.clip(out, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(out), alpha


def put(bgr: np.ndarray, patch: np.ndarray, plan: CropPlan,
        alpha: np.ndarray | None = None, mode: str = "ink_safe",
        params: CropParams | None = None, gink: np.ndarray | None = None) -> np.ndarray:
    """把滤镜处理后的 patch 贴回整页，返回新图（不修改入参）。

    mode:
        ``text_guard`` **印章增强首选**：只让"纸"参与混合，文字、表格线、被裁边
                     劈开后又擦掉的残片一律保留原页像素。效果是整页文字零改动，
                     ROI 变大、边界穿过正文都不再有风险。
        ``ink_safe`` 羽化贴回，接缝带内的文字墨像素不参与混合；
                     ROI 内部（章压字区）整块替换，适合色差小的滤镜。
        ``replace``  整块替换（滤镜保证背景一致时最快）
        ``feather``  纯 smoothstep 羽化，适合"只动章、纸色略有变化"的滤镜
        ``masked``   只贴 alpha>0 的部分，**推荐给会返回印泥掩膜的滤镜**，
                     章外文字整块都不受影响
    """
    if mode not in ("replace", "feather", "masked", "ink_safe", "text_guard"):
        raise ValueError(f"未知回贴模式: {mode}")

    p = params or CropParams()
    h, w = plan.height, plan.width
    fixed, inline_alpha = _to_bgr_u8(patch)
    if inline_alpha is not None and alpha is None:
        alpha = inline_alpha
    if fixed.shape[0] != h or fixed.shape[1] != w:
        interp = cv2.INTER_AREA if fixed.shape[0] * fixed.shape[1] > h * w else cv2.INTER_CUBIC
        fixed = cv2.resize(fixed, (w, h), interpolation=interp)

    frag = edge_fragments(bgr, plan, p, gink=gink) if plan.edges else np.zeros((h, w), bool)

    if mode == "replace":
        a = np.ones((h, w), np.float32)
    elif mode == "text_guard":
        # 只让"纸上没有字"的地方参与混合：文字、表格线、被擦掉的残片全部保留原像素。
        # 这是印章增强最稳的语义——章只盖在纸和字上，字本来就不该被滤镜改。
        a = _feather_alpha(h, w, plan.feather_px, plan)
        wide = text_ink_mask(bgr[plan.y0:plan.y1, plan.x0:plan.x1], p, wide=True)
        a = np.where((wide > 0) | frag, 0.0, a).astype(np.float32)
    elif mode in ("feather", "ink_safe"):
        a = _feather_alpha(h, w, plan.feather_px, plan)
        if mode == "ink_safe":
            # 羽化带内保护文字；ROI 内部（a==1）整块替换，
            # 这样章压字区域的增强效果不受影响。残片一律不写回（take 时擦掉了，
            # 写回就等于把字抹掉）。
            ink = text_ink_mask(bgr[plan.y0:plan.y1, plan.x0:plan.x1], p)
            band = a < 0.999
            a = np.where((band & (ink > 0)) | frag, 0.0, a).astype(np.float32)
    else:
        if alpha is None:
            raise ValueError("mode='masked' 需要 alpha（滤镜输出的印泥掩膜）")
        a = alpha
        if a.shape[:2] != (h, w):
            a = cv2.resize(a, (w, h), interpolation=cv2.INTER_LINEAR)
        a = np.clip(a.astype(np.float32), 0.0, 1.0)

    out = bgr.copy()
    roi = out[plan.y0:plan.y1, plan.x0:plan.x1].astype(np.float32)
    a3 = a[..., None]
    blended = roi * (1.0 - a3) + fixed.astype(np.float32) * a3
    out[plan.y0:plan.y1, plan.x0:plan.x1] = np.clip(blended, 0, 255).astype(np.uint8)
    return out


def apply(bgr: np.ndarray, plan: CropPlan,
          enhancer: Callable[[np.ndarray], np.ndarray | tuple[np.ndarray, np.ndarray]],
          mode: str = "text_guard", params: CropParams | None = None,
          clean_edges: bool = True) -> np.ndarray:
    """裁剪 → 滤镜 → 回贴的一条龙；滤镜签名 ``f(patch) -> patch | (patch, alpha)``。

    默认 ``text_guard``：滤镜只管把章染干净，字一个像素都不会被它带走。
    """
    patch = take(bgr, plan, clean_edges=clean_edges, params=params)
    result = enhancer(patch)
    if isinstance(result, tuple):
        return put(bgr, result[0], plan, alpha=result[1], mode=mode, params=params)
    return put(bgr, result, plan, mode=mode, params=params)


# --------------------------------------------------------------------------- #
# 质量评估（几何层可测的部分）
# --------------------------------------------------------------------------- #
def seam_report(bgr: np.ndarray, plan: CropPlan,
                params: CropParams | None = None,
                ink: np.ndarray | None = None) -> dict:
    """边界质量：四条边劈开笔画的比例 + 残片像素 + 印章是否完整。

    ``cut_ratio`` = 四条边上"内外都有墨"的像素占比（判据与 :func:`plan_crop` 一致，
    已排除表格线）；理想值 0。``fragment_px`` = 被劈开、会在 patch 里被擦掉的
    文字像素数，回贴时这部分的原页像素由 ``text_guard`` 保留。
    """
    p = params or CropParams()
    if ink is None:
        ink = glyph_ink_mask(text_ink_mask(bgr, p))
    H, W = bgr.shape[:2]
    sides = {
        "left": (ink[plan.y0:plan.y1, plan.x0] if 0 <= plan.x0 < W else np.zeros(1, np.uint8), "v"),
        "right": (ink[plan.y0:plan.y1, plan.x1 - 1] if 0 <= plan.x1 - 1 < W else np.zeros(1, np.uint8), "v"),
        "top": (ink[plan.y0, plan.x0:plan.x1] if 0 <= plan.y0 < H else np.zeros(1, np.uint8), "h"),
        "bottom": (ink[plan.y1 - 1, plan.x0:plan.x1] if 0 <= plan.y1 - 1 < H else np.zeros(1, np.uint8), "h"),
    }
    per_side = {k: round(float(v.mean()), 4) for k, (v, _) in sides.items()}
    cross = {
        "left": _line_cross(ink, "left", plan.x0, plan.y0, plan.y1),
        "right": _line_cross(ink, "right", plan.x1 - 1, plan.y0, plan.y1),
        "top": _line_cross(ink, "top", plan.y0, plan.x0, plan.x1),
        "bottom": _line_cross(ink, "bottom", plan.y1 - 1, plan.x0, plan.x1),
    }
    frag = edge_fragments(bgr, plan, p)
    s = plan.seal
    inside = (plan.x0 <= s.cx - s.r) and (plan.x1 >= s.cx + s.r) and \
             (plan.y0 <= s.cy - s.r) and (plan.y1 >= s.cy + s.r)
    return {
        "cut_ratio": round(float(np.mean(list(cross.values()))), 4),
        "per_side": per_side,
        "cross": {k: round(v, 4) for k, v in cross.items()},
        "fragment_px": int(frag.sum()),
        "seal_inside": bool(inside),
        "area_ratio": round(plan.width * plan.height / float(bgr.shape[0] * bgr.shape[1]), 4),
        "warnings": list(plan.warnings),
    }
