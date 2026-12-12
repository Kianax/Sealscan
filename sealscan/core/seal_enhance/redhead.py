# -*- coding: utf-8 -*-
"""红头（红色标题 / 红线 / 红色文字）识别——与印章识别**完全分开**的独立模块。

为什么要分开
------------
红头文件里有两种"红"，是两种东西：

* **印章**：圆形、环带 360° 连续、印泥色深——识别已稳定
  （``seal.detect_seals``，本模块**不改动、不调用、不影响**它）；
* **红头**：页面顶部的红色标题（大字）+ 标题下红线/文号，是**文本行**结构，
  不是环；它的红度经常比印章还高。

分开识别的三个收益：

1. **纯白化保护**：白点吸附按"不红才拉白"工作，但红头字形的抗锯齿边缘红度
   落在门槛过渡带里会被啃掉（字变细）；显式红头掩膜可以整段保护。
2. **浓淡分级不被污染**：红头红度常高于印章，``seal_strength`` 的全图兜底
   （p99.5）会把"淡章 + 大红标题"的页面误判成浓章档，反而降低对淡章的保护；
   有了红头掩膜可将其排除后再分级。
3. **集成方可以分别处置**：各自输出掩膜/框，供渲染、检索、盖章避让分别使用。

识别思路（与印章检测同构，判据换成"文本行"）
--------------------------------------------
红度双通道（常规阈值 + 顶帽兜底褪色红头，与印章检测相同的两段式）→
印章圆盘整块排除（互不干扰）→ 行投影找红色横带 → 逐带判定：

* **文本行**：带高度 ≤14% 页高、横向跨度够宽、带内有 ≥2 个列簇（字形分开）；
* **红线**：带极细（≤2.5% 页高）且细长、填充率高；
* 红头 = 页面上部（top_ratio 内）高度最大的文本行；其下各带一并保护。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import cv2
import numpy as np

from . import color
from . import roi


def _clear_disk(mask: np.ndarray, c: "roi.SealCircle", pad: float) -> None:
    """把圆盘（半径 r×pad）内的 mask 清零。原地修改。

    只在圆的外接矩形里算距离，不建全图坐标网格——6MP 图上全图 mgrid 要
    0.15 s/次，而章的外接矩形只占页面的 1~2%。
    """
    h, w = mask.shape[:2]
    R = c.r * pad
    x0, x1 = max(0, int(np.floor(c.cx - R))), min(w, int(np.ceil(c.cx + R)) + 1)
    y0, y1 = max(0, int(np.floor(c.cy - R))), min(h, int(np.ceil(c.cy + R)) + 1)
    if x1 <= x0 or y1 <= y0:
        return
    xs = np.arange(x0, x1, dtype=np.float32) - c.cx
    ys = np.arange(y0, y1, dtype=np.float32) - c.cy
    inside = (ys[:, None] ** 2 + xs[None, :] ** 2) <= R * R
    mask[y0:y1, x0:x1] &= ~inside

__all__ = ["RedHeadParams", "RedHeadResult", "detect_red_header"]


@dataclass(frozen=True)
class RedHeadParams:
    """红头识别参数（默认值面向 150~300dpi 扫描件与手机拍照）。"""

    red_thr: float = 0.10         # 红度阈值（红头比印泥淡，比印章的 0.12 略低）
    pale_pass: bool = True        # 顶帽通道兜底（褪色/浅印红头），与印章检测同构
    pale_thr: float = 0.02
    top_ratio: float = 0.45       # 红头标题只在页面上部出现（判定"标题"用）
    row_min_frac: float = 0.002   # 行投影激活阈值（每行至少这么多红像素，相对页宽）
    merge_row_gap: int = 2        # 行带合并：间隙 ≤ 此值的带并成一条（字内行距）
    band_min_px: int = 80         # 一条带最少红像素（滤红噪点）
    band_min_rows: int = 2        # 一条带最少行数（滤横向噪线）
    min_span_ratio: float = 0.12  # 文本行横向跨度 / 页宽 下限
    max_fill: float = 0.92        # 文本行填充率上限（实心红块≈1.0 拒掉；粗黑体标题实测 0.70）
    max_h_ratio: float = 0.14     # 文本行高度 / 页高 上限（防整块红色图被当字）
    rule_max_h_ratio: float = 0.025   # 红线判据：高度/页高上限
    rule_min_w_ratio: float = 0.25    # 红线判据：跨度/页宽下限
    rule_fill: float = 0.40       # 红线判据：带内填充率下限（压缩/JPEG 洇边会拉低，实测 0.54）
    band_red_min: float = 0.20    # 带内红度 p90 下限——真红头 0.7~1.0，黑字洇边 0.05~0.13，
                                  # 按带整体红度一刀切掉顶帽通道带来的黑字误检
    seal_pad: float = 1.25        # 印章排除圈放大系数（环上文字/晕圈会略超出拟合圆半径）
    vert_close: int = 3           # 纵向闭运算核（桥接字形内部的行空隙）


@dataclass
class RedHeadResult:
    """红头识别结果。``mask`` 是全部应保护的红字/红线像素。"""

    mask: np.ndarray                             # (H,W) uint8，标题+红线+红字
    lines: List[dict] = field(default_factory=list)   # 每条红带的 box/kind/height
    title_box: Optional[Tuple[int, int, int, int]] = None   # (x0,y0,x1,y1)
    rule_box: Optional[Tuple[int, int, int, int]] = None
    redness_p90: float = 0.0                     # 红头像素红度 p90（报告用）

    @property
    def detected(self) -> bool:
        return bool(self.lines)


def _glyph_comps(seg: np.ndarray) -> int:
    """带内的"字形"个数：连通域计数，只算高度 ≥35% 带高、面积 ≥20 的块。

    为什么不用列投影数簇：红头标题笔画密、字距小（压缩后字间只剩 2~4 列），
    列投影在整条带上几乎连续（实测 cl=1），会被误判成"实心红条"丢掉。
    连通域按字形边界天然分开，14 个字至少拿到十几个块；实心红线永远只有 1 块。
    """
    n, lab, stats, _ = cv2.connectedComponentsWithStats(seg.astype(np.uint8), 8)
    if n <= 1:
        return 0
    bh = seg.shape[0]
    cnt = 0
    for i in range(1, n):
        x, y, w, h, a = stats[i]
        if h >= 0.35 * bh and a >= 20:
            cnt += 1
    return cnt


def detect_red_header(bgr: np.ndarray, seals: Optional[Sequence] = None,
                      params: Optional[RedHeadParams] = None,
                      red: Optional[np.ndarray] = None) -> RedHeadResult:
    """识别页面上的红头（红色标题/红线/红字），返回保护掩膜与逐带信息。

    * ``seals``：印章几何（SealCircle / (cx,cy,r) / (x,y,w,h) 均可），
      传入即把印章圆盘从红头候选中整块排除——**印章识别结果不受任何影响**，
      这里只是消费它的几何；不传则不排除（章会被当普通红色区域，无害）；
    * 无红头时返回空掩膜（``detected=False``），对普通文档零副作用；
    * ``red``：调用方已算好的红度图（:func:`color.redness_map` 的输出），传入即
      复用，省掉一次全图 LAB 转换；不给则内部自己算。
    """
    p = params or RedHeadParams()
    h, w = bgr.shape[:2]
    if red is None:
        red = color.redness_map(bgr)

    # ---- 红度双通道（与印章检测同构：常规阈值 + 顶帽兜底）----------------
    mask = red > p.red_thr
    if p.pale_pass:
        top = cv2.morphologyEx(red, cv2.MORPH_TOPHAT,
                               cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
        top = cv2.GaussianBlur(top, (0, 0), 1.0)
        mask |= top > p.pale_thr

    # ---- 印章圆盘整块排除（消费几何，不改动印章识别本身）----------------
    if seals:
        for s in seals:
            c = roi.SealCircle.from_anything(s)
            _clear_disk(mask, c, p.seal_pad)

    # ---- 行投影找红色横带 ------------------------------------------------
    m8 = (mask.astype(np.uint8)) * 255
    if p.vert_close > 1:
        k = cv2.getStructuringElement(cv2.MORPH_RECT, (1, p.vert_close | 1))
        m8 = cv2.morphologyEx(m8, cv2.MORPH_CLOSE, k)
    rows = (m8 > 0).sum(axis=1)
    active = rows >= max(2, int(p.row_min_frac * w))

    bands: list[tuple[int, int]] = []
    y = 0
    while y < h:
        if active[y]:
            y1 = y
            while y1 + 1 < h and (active[y1 + 1] or
                                  (y1 + 1 + p.merge_row_gap < h and
                                   active[y1 + 1:y1 + 2 + p.merge_row_gap].any())):
                y1 += 1
            bands.append((y, min(y1 + 1, h)))
            y = y1 + 1
        else:
            y += 1

    # ---- 逐带判定：文本行 / 红线 ----------------------------------------
    out_mask = np.zeros((h, w), np.uint8)
    lines: List[dict] = []
    title_box, rule_box = None, None
    best_h = 0
    for y0, y1 in bands:
        seg = m8[y0:y1] > 0
        px = int(seg.sum())
        if px < p.band_min_px or (y1 - y0) < p.band_min_rows:
            continue
        cols = seg.sum(axis=0)
        xs = np.nonzero(cols)[0]
        if xs.size == 0:
            continue
        x0, x1c = int(xs[0]), int(xs[-1]) + 1
        span = x1c - x0
        bh = y1 - y0
        fill = px / float(bh * max(span, 1))
        clusters = _glyph_comps(seg)

        # 带级红度门槛：顶帽通道会把黑色文字的洇边也圈进来（实测误检带红度
        # p90 仅 0.05~0.13），真红头带 p90 0.7~1.0，一刀切干净
        band_red = float(np.percentile(red[y0:y1][seg], 90)) if px else 0.0
        if band_red < p.band_red_min:
            continue

        # 判定顺序：细长密 → 红线；矮胖密 → 文本行（红头粗黑体标题笔画会互相
        # 粘连（实测整带只有 1 个连通域、无空列），不能按"字形个数"判，改按
        # 高度 + 填充率：实心红块 fill≈1.0 被 max_fill 拒掉，粗体标题 fill≈0.7 放行）
        kind = None
        if bh <= p.rule_max_h_ratio * h and span >= p.rule_min_w_ratio * w and fill >= p.rule_fill:
            kind = "rule"
        elif (bh <= p.max_h_ratio * h and span >= p.min_span_ratio * w
              and fill <= p.max_fill):
            kind = "text"
        if kind is None:
            continue

        out_mask[y0:y1] |= seg.astype(np.uint8)
        lines.append({"box": (x0, y0, x1c, y1), "kind": kind,
                      "height": bh, "clusters": clusters,
                      "redness": round(band_red, 4), "title": False})
        if kind == "rule" and rule_box is None:
            rule_box = (x0, y0, x1c, y1)
        if kind == "text" and (y0 + y1) / 2.0 < p.top_ratio * h and bh > best_h:
            best_h = bh
            title_box = (x0, y0, x1c, y1)

    if title_box is not None:
        for it in lines:
            if it["box"] == title_box:
                it["title"] = True

    red_p90 = 0.0
    if out_mask.any():
        red_p90 = float(np.percentile(red[out_mask > 0], 90))

    return RedHeadResult(mask=out_mask, lines=lines, title_box=title_box,
                         rule_box=rule_box, redness_p90=round(red_p90, 4))
