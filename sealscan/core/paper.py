# -*- coding: utf-8 -*-
"""纸张颜色模型 + 基于颜色的四边精修。

背景
----
原来的找边只看梯度幅值（RGB Sobel + 雷达扫描），不知道"纸是什么颜色"。
实拍里桌面的木纹、深绿鼠标垫、上方另一张白纸都可能产生比纸边更强的梯度，
于是雷达会把它们当成纸边：裁出来的图顶部带一条桌面，底部带一条鼠标垫。

思路（三层，逐层只做自己最有把握的事）
--------------------------------------
1. **颜色层**：在检测四边形内部（内缩 3%）估计纸色——明亮中性簇 + ROI 主导
   色簇双候选，按"纯度 × 亮度"择优。纸只占画面 2%~10% 时，全图最亮 20%
   一定是桌面，所以不能再用全图统计。
2. **逐边层**：沿每条边在法线方向搜索"里面是纸、外面不是纸"的台阶。一条边
   必须同时满足内侧 6/14px 都是纸、外侧 6/14/22px 都不是纸。位置由全分辨率
   灰度梯度钉在台阶中心（±3px 内找峰），颜色只负责"是不是纸"。
3. **校验层**：颜色概率图的全局连通域作为第二路证据——精修边必须落在这个域
   的边界上，否则降级（只降级、不移动线：强反光下分割本身也会错）。

每条边返回一个状态，而不是简单的 True/False——"没验证"和"验证通过"必须分开，
否则界面会把一条没修过的桌沿当成可信纸边：

    high        支持率 ≥85%，边是直的、拟合残差正常，连通域也吻合
    mid         支持率 35%~85%，或残差偏大，或弧边/双峰边/连通域分歧 8~25px：
                采用新线，但界面提示复核
    low         支持率 <35%，或连通域分歧 >25px：没有"纸→非纸"台阶。该边回到
                原图边界（这条边不裁），其余边照裁，界面提示复核
    frame       边贴在画面边界（纸伸出画面），同样该边不裁
    unverified  估不出纸色/精修被拒，四条边都没验证过

为什么用色度而不是 Lab 全距离
------------------------------
同一张纸在阴影里 L 会掉 40~60，但 a/b 基本不变；木桌的 b 比纸高 20 左右，
绿垫的 L 很低。用"色度距离 + 亮度地板"既不受纸面阴影影响，又能把木桌/绿垫
分出去。全 Lab 距离会把阴影里的纸判成非纸（实测 t2 左边、t3 下边都因此失效）。

已知边界
--------
* 两张同色白纸叠在一起、中间没有可见接缝时，颜色和梯度都没有信息量，
  上边缘无法判断——此时只报低置信，不猜。第三档评估过"A4 比例推断"：
  t1 的纸在画面里 1.8:1、A4 是 1.414:1（透视+俯仰），按 A4 推右边会错 300px，
  所以不做自动推断，宁可交手动。
* 白纸放在纯白桌面/白墙上同理。
* 弧形边只能取弦（直线裁剪的物理上限），所以弧边一律 mid，不报 high。
"""

import math

import numpy as np

try:
    import cv2
except Exception:  # noqa: BLE001
    cv2 = None

from .geometry import order_quad

__all__ = [
    "SIDE_NAMES",
    "SIDE_HIGH",
    "SIDE_MID",
    "SIDE_LOW",
    "SIDE_FRAME",
    "SIDE_UNVERIFIED",
    "estimate_paper_color",
    "paper_probability",
    "refine_quad_paper",
]

SIDE_NAMES = ("上", "右", "下", "左")

SIDE_HIGH = "high"
SIDE_MID = "mid"
SIDE_LOW = "low"
SIDE_FRAME = "frame"
SIDE_UNVERIFIED = "unverified"

# 颜色模型：色度距离（a/b 平面）与亮度地板
_CHROMA_FULL = 10.0     # <=10 视为纯纸色
_CHROMA_ZERO = 16.0     # >=16 视为非纸
_LUMA_FLOOR = 55.0      # 太暗的像素（绿垫/黑裤）直接排除
_LUMA_SPAN = 35.0
_PROB_MAX_DIM = 1200    # 概率图最长边（约 1/2 分辨率，精修用全分辨率灰度）

# 纸色估计
_COLOR_SAMPLE = 400     # 颜色统计的降采样最长边
_COLOR_MIN_LUMA = 90.0  # 参考色 L 下限（8bit Lab；深灰纸约 97，黑桌 30）
_COLOR_MIN_PURITY = 0.30

# 边搜索
_SEARCH_RATIO = 0.26    # 法线搜索半径 <= min(w,h) * 0.26 且 <= 0.55 * 短边
_SAMPLES = 28
_IN_OFFSETS = (6.0, 14.0)
_OUT_OFFSETS = (6.0, 14.0, 22.0)
_MIN_IN = 0.60
_MAX_OUT = 0.40
_MIN_SUPPORT = 0.35     # 低于此比例：这条边判"低置信"
_TRUST_SUPPORT = 0.85   # 高于此比例才算"高置信"
_MIN_SCORE = 0.55
_RMS_MAX = 6.0          # 拟合残差超过它：点集里可能混了两条边，降级为 mid
# 双峰回退只看"离谱残差"：n03 顶边在 100~150 之间是被桌面/阴影拉出的第二簇，
# 候选线本身贴着纸边；门限定 100 会把这条路也回退到初始框（初始框在桌面上），
# 再被连通域校验降成 low，OpenCV 按钮输出的顶边就跑到 y=0。
_REVERT_RMS = 150.0
_FRAME_TOL = 4.0        # 边中点到画面边界的容差下限（实际取 max(4, 0.4%·短边)）

# 形态判别
_SAG_STRAIGHT = 6.0     # 残差 5%~95% 跨度的绝对下限
_SAG_RATIO = 0.012      # 相对边长的下限（t1 顶边 1000px 抖 6px 仍是直的）

# 连通域交叉校验（全分辨率像素）
_XCHECK_MID = 8.0       # 分歧 >8px：high 降 mid
_XCHECK_LOW = 25.0      # 分歧 >25px：直接 low，交手动


def _roi_mask(shape, quad):
    """四边形内部掩膜，内缩 3%（检测框边缘一圈常压到桌面）。"""
    h, w = shape[:2]
    mask = np.zeros((h, w), np.uint8)
    cv2.fillPoly(mask, [np.round(np.asarray(quad)).astype(np.int32)], 255)
    k = max(3, int(round(min(w, h) * 0.03)) | 1)
    return cv2.erode(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))


def estimate_paper_color(rgb, quad=None, sample_w=_COLOR_SAMPLE,
                         min_luma=_COLOR_MIN_LUMA,
                         min_purity=_COLOR_MIN_PURITY):
    """估计纸张颜色 (L,a,b)；估不出来返回 None。

    只在检测四边形内部找颜色，不再用全图最亮 20%——纸只占画面 2%~10% 时，
    全图最亮的部分一定是桌面，旧版会把木桌色当成纸色。两个候选按
    "纯度 × 亮度"择优：

      * 明亮中性簇：白纸最稳的假设（纸面阴影只掉 L，不动 a/b）；
      * ROI 主导色簇：支持牛皮纸/彩色纸（彩色纸色度 >40，会被中性簇排除）。

    purity 是 ROI 内落在参考色 ±6 色度的像素占比：检测框偏大、框里大半是
    桌面时纯度会掉下去，返回 None 让调用方报 unverified，而不是硬猜。
    """
    if cv2 is None or rgb is None or rgb.ndim != 3:
        return None
    h, w = rgb.shape[:2]
    if h < 20 or w < 20:
        return None
    sw = min(sample_w, w)
    sh = max(1, int(round(h * sw / float(w))))
    small = cv2.resize(rgb, (sw, sh), interpolation=cv2.INTER_AREA)
    lab = cv2.cvtColor(small, cv2.COLOR_RGB2LAB).astype(np.float32)
    l_chan, a_chan, b_chan = lab[:, :, 0], lab[:, :, 1], lab[:, :, 2]
    if quad is not None:
        q = [(x * sw / float(w), y * sh / float(h)) for x, y in quad]
        m = _roi_mask((sh, sw), q).astype(bool)
        if int(m.sum()) < 50:
            m = np.ones((sh, sw), bool)
    else:
        m = np.ones((sh, sw), bool)
    lm, am, bm = l_chan[m], a_chan[m], b_chan[m]
    total = max(1, lm.size)
    chroma = np.hypot(am - 128.0, bm - 128.0)
    cands = []

    base = (chroma < 40.0) & (lm >= 60.0)
    if int(base.sum()) >= 50:
        thr = float(np.percentile(lm[base], 80))
        sel = base & (lm >= max(thr, 60.0))
        if int(sel.sum()) >= 30:
            ref = np.array([np.median(lm[sel]), np.median(am[sel]),
                            np.median(bm[sel])], np.float32)
            near = float((np.hypot(am - ref[1], bm - ref[2]) <= 6.0).sum()) / total
            cands.append((ref, near))

    if lm.size >= 200:
        qa = np.clip((am // 6).astype(np.int32), 0, 42)
        qb = np.clip((bm // 6).astype(np.int32), 0, 42)
        hist = np.bincount(qa * 43 + qb, minlength=43 * 43).reshape(43, 43)
        hist = cv2.boxFilter(hist.astype(np.float32), -1, (3, 3), normalize=False)
        i, j = np.unravel_index(int(np.argmax(hist)), hist.shape)
        ca, cb = i * 6 + 3, j * 6 + 3
        sel = (np.abs(am - ca) <= 5) & (np.abs(bm - cb) <= 5)
        if int(sel.sum()) >= 30:
            ref = np.array([np.median(lm[sel]), np.median(am[sel]),
                            np.median(bm[sel])], np.float32)
            near = float(sel.sum()) / total
            cands.append((ref, near))

    best = None
    for ref, near in cands:
        if near < min_purity or float(ref[0]) < min_luma:
            continue
        score = near * min(1.0, float(ref[0]) / 240.0)
        if best is None or score > best[0]:
            best = (score, ref)
    return None if best is None else best[1]


def paper_probability(rgb, ref):
    """返回 (prob, scale)：0~1 的"像纸"概率，scale 是相对原图的缩小倍数。

    概率图最长边限制在 1200px，精修时按 scale 取整采样；边缘定位精度由
    全分辨率灰度台阶保证，颜色只负责"是不是纸"。
    """
    h, w = rgb.shape[:2]
    scale = max(1.0, max(h, w) / float(_PROB_MAX_DIM))
    if scale > 1.0:
        small = cv2.resize(
            rgb, (int(round(w / scale)), int(round(h / scale))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        small, scale = rgb, 1.0

    lab = cv2.cvtColor(small, cv2.COLOR_RGB2LAB).astype(np.float32)
    d_chroma = np.hypot(lab[:, :, 1] - ref[1], lab[:, :, 2] - ref[2])
    prob = np.clip((_CHROMA_ZERO - d_chroma) / (_CHROMA_ZERO - _CHROMA_FULL), 0.0, 1.0)
    prob *= np.clip((lab[:, :, 0] - _LUMA_FLOOR) / _LUMA_SPAN, 0.0, 1.0)
    # 表格线/文字会把"纸色"打成 0，内缩 6/14px 的采样点正好压到线上时，
    # pin 直接归零、整条边判低置信。3x3 闭运算只填 2px 以内的细线，
    # 不会把桌面的空白缝补上（那需要 >=6px 的结构）。
    if min(prob.shape) >= 200:
        prob = cv2.morphologyEx(prob, cv2.MORPH_CLOSE,
                                np.ones((3, 3), np.uint8))
    return prob.astype(np.float32), scale


def _line_through(p1, p2):
    a = p1[1] - p2[1]
    b = p2[0] - p1[0]
    c = -(a * p1[0] + b * p1[1])
    n = math.hypot(a, b)
    if n == 0:
        return (0.0, 1.0, -float(p1[1]))
    return (a / n, b / n, c / n)


def _mean_gray_grad(gray, p1, p2, samples=28):
    """初始边中点两侧 ±3px 的平均灰度差，用于判断“线虽然弱，但台阶是真的”。"""
    d = np.asarray(p2, np.float64) - np.asarray(p1, np.float64)
    seg = float(np.hypot(*d))
    if seg < 1.0:
        return 0.0
    normal = np.array([d[1], -d[0]]) / seg
    ts = np.linspace(0.08, 0.92, samples)
    centers = np.asarray(p1, np.float64)[None, :] + d[None, :] * ts[:, None]
    qa = centers - normal[None, :] * 3.0
    qb = centers + normal[None, :] * 3.0
    h, w = gray.shape[:2]

    def _at(pt):
        xx = np.clip(np.rint(pt[:, 0]).astype(np.int32), 0, w - 1)
        yy = np.clip(np.rint(pt[:, 1]).astype(np.int32), 0, h - 1)
        return gray[yy, xx].astype(np.float32)

    return float(np.mean(np.abs(_at(qa) - _at(qb))))


def _fit_line_theil_sen(pts):
    """Theil-Sen 拟合（两两斜率取中位，抗 20~30% 离群点），返回 (line, rms)。"""
    if len(pts) < 8:
        return None, 0.0
    arr = np.asarray(pts, np.float64)
    x, y = arr[:, 0], arr[:, 1]
    if float(np.ptp(x)) >= float(np.ptp(y)):
        dx = x[:, None] - x[None, :]
        dy = y[:, None] - y[None, :]
        ok = np.abs(dx) > 10.0
        if not ok.any():
            return None, 0.0
        m = float(np.median(dy[ok] / dx[ok]))
        c = float(np.median(y - m * x))
        a, b, cc = m, -1.0, c
        res = y - (m * x + c)
    else:
        dx = x[:, None] - x[None, :]
        dy = y[:, None] - y[None, :]
        ok = np.abs(dy) > 10.0
        if not ok.any():
            return None, 0.0
        m = float(np.median(dx[ok] / dy[ok]))
        c = float(np.median(x - m * y))
        a, b, cc = 1.0, -m, -c
        res = x - (m * y + c)
    n = math.hypot(a, b)
    return (a / n, b / n, cc / n), float(np.sqrt(np.mean(res * res)))


def _fit_line_lsq(pts):
    """正交最小二乘（PCA）：弧形点集的弦，比 Theil-Sen 的中位斜率更贴近整体。"""
    arr = np.asarray(pts, np.float64)
    c = arr.mean(axis=0)
    cov = np.cov((arr - c).T)
    vals, vecs = np.linalg.eigh(cov)
    n = vecs[:, int(np.argmin(vals))]
    nn = math.hypot(n[0], n[1])
    if nn == 0:
        return None, 0.0
    a, b = n[0] / nn, n[1] / nn
    cc = -(a * c[0] + b * c[1])
    res = a * arr[:, 0] + b * arr[:, 1] + cc
    return (a, b, cc), float(np.sqrt(np.mean(res * res)))


def _edge_shape(pts):
    """判形态再选拟合器，返回 (line, rms, kind, sag, sign_frac)。

    * straight：残差跨度小（按边长归一），Theil-Sen；
    * arc：残差沿边呈单峰抛物线（R² 高、二次项大），用 PCA 弦线。
      直边裁弧边只能取弦，但弦仍会切掉弧顶，所以必须降级；
    * double：残差不是单峰（两条边混在点集里），Theil-Sen 抗离群，
      同样降级。

    对称弓形的残差正负各半，符号一致性分不出"弧"和"双峰"，所以用二次
    拟合的 R² 判弧，而不是只看符号。
    """
    line, rms = _fit_line_theil_sen(pts)
    if line is None:
        return None, 0.0, "none", 0.0, 0.0
    arr = np.asarray(pts, np.float64)
    res = line[0] * arr[:, 0] + line[1] * arr[:, 1] + line[2]
    sag = float(np.percentile(res, 95) - np.percentile(res, 5))
    sign_frac = float(max(np.mean(res > 0), np.mean(res < 0)))
    # 阈值要跟边长走：t1 顶边 1000px、软边采样抖动 6px 是直的；
    # 480px 的边鼓 10px 才是真的弧。固定 6px 会把正常软边全判成弧。
    chord = float(np.hypot(np.ptp(arr[:, 0]), np.ptp(arr[:, 1])))
    if sag <= max(_SAG_STRAIGHT, _SAG_RATIO * chord):
        return line, rms, "straight", sag, sign_frac
    t = np.linspace(0.0, 1.0, len(res))
    mat = np.vstack([t * t, t, np.ones_like(t)]).T
    coef = np.linalg.lstsq(mat, res, rcond=None)[0]
    pred = mat.dot(coef)
    ss = float(np.sum((res - res.mean()) ** 2))
    r2 = 1.0 - float(np.sum((res - pred) ** 2)) / max(ss, 1e-9)
    if r2 >= 0.60 and abs(float(coef[0])) >= 4.0:
        lsq, rms2 = _fit_line_lsq(pts)
        if lsq is not None:
            return lsq, rms2, "arc", sag, sign_frac
    return line, rms, "double", sag, sign_frac


def _intersect(l1, l2):
    a1, b1, c1 = l1
    a2, b2, c2 = l2
    det = a1 * b2 - a2 * b1
    if abs(det) < 1e-9:
        return None
    return ((b1 * c2 - b2 * c1) / det, (a2 * c1 - a1 * c2) / det)


def _is_valid_quad(quad):
    """凸性 + 绝对面积下限。面积是否"比初始框小太多"由调用方按初始面积判断——
    这里若用整幅画面的 1%，小纸（占画面 0.55%）会被误拒。"""
    if len(quad) != 4:
        return False
    signs = []
    for i in range(4):
        x1, y1 = quad[i]
        x2, y2 = quad[(i + 1) % 4]
        x3, y3 = quad[(i + 2) % 4]
        cross = (x2 - x1) * (y3 - y2) - (y2 - y1) * (x3 - x2)
        signs.append(cross > 0)
    if not (all(signs) or not any(signs)):
        return False
    return _quad_area(quad) > 1000.0


def _quad_area(quad):
    s = 0.0
    for i in range(4):
        x1, y1 = quad[i]
        x2, y2 = quad[(i + 1) % 4]
        s += x1 * y2 - x2 * y1
    return abs(s) * 0.5


def _open_weak_sides(quad, states, info, w, h):
    """弱边不裁：把 low/frame 的边换回画面边界，其余边保持精修线。

    用户约定：某条边没有明确找到纸边（low/frame），就不要在这条边上裁，
    保留原图边界；只裁其他确定是纸边的边。返回新的四边形；如果换边后
    几何不合法（相邻线几乎平行等），退回原四边形。
    """
    if not any(st in (SIDE_LOW, SIDE_FRAME) for st in states):
        return quad
    lines = []
    for i in range(4):
        p1 = np.asarray(quad[i], np.float64)
        p2 = np.asarray(quad[(i + 1) % 4], np.float64)
        if states[i] in (SIDE_LOW, SIDE_FRAME):
            if i == 0:       # 上：y = 0
                lines.append((0.0, 1.0, 0.0))
            elif i == 1:     # 右：x = w-1
                lines.append((1.0, 0.0, -(w - 1.0)))
            elif i == 2:     # 下：y = h-1
                lines.append((0.0, 1.0, -(h - 1.0)))
            else:            # 左：x = 0
                lines.append((1.0, 0.0, 0.0))
        else:
            lines.append(_line_through(p1, p2))
    corners = [
        _intersect(lines[0], lines[3]),
        _intersect(lines[0], lines[1]),
        _intersect(lines[2], lines[1]),
        _intersect(lines[2], lines[3]),
    ]
    if any(c is None for c in corners):
        return quad
    corners = [(max(0.0, min(w - 1.0, x)), max(0.0, min(h - 1.0, y)))
               for x, y in corners]
    if not _is_valid_quad(corners):
        return quad
    for i, st in enumerate(states):
        if st in (SIDE_LOW, SIDE_FRAME):
            info[i]["opened"] = True
    return corners


def _component_crosscheck(prob, pscale, quad0, quad, states, info,
                          tol_mid=_XCHECK_MID, tol_low=_XCHECK_LOW,
                          samples=24):
    """第二路校验：颜色概率图的全局连通域。

    逐边搜索只看一条法线上的"纸→非纸"，遇到"白高光带/上方另一张白纸"时，
    两条边都合法，局部证据分不出来。这里把整张概率图二值化、取与初始框
    重叠最大的连通域，再看每条精修边是否落在这个域的边界上：

      * 正常边：边就在域的边界，带符号距离 ~0；
      * 锁到高光带：边在页面域外 30~60px，距离为正；
      * 白纸压白纸：边在合并域内部，距离为负（域一直延伸到画面边）。

    只降级、不移动线——分割本身在强反光下也会错，拿它改几何会把好边带坏。
    """
    if prob is None or min(prob.shape) < 50:
        return states
    h, w = prob.shape
    mask = (prob > 0.5).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, labels, _stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    if n <= 1:
        return states
    qm = np.zeros((h, w), np.uint8)
    cv2.fillPoly(qm, [np.round(np.asarray(quad0) / pscale).astype(np.int32)], 1)
    qarea = int(qm.sum())
    if qarea < 50:
        return states
    best, best_ov = 0, 0
    for lab in range(1, n):
        ov = int(((labels == lab) & (qm == 1)).sum())
        if ov > best_ov:
            best, best_ov = lab, ov
    if best == 0 or best_ov < 0.25 * qarea:
        return states
    comp = (labels == best).astype(np.uint8)
    area = int(comp.sum())
    if area < 0.2 * qarea or area > 6.0 * qarea:
        return states
    # 整幅都是“纸”（白墙/白桌面与纸连成一片）时，这个域没有边界信息：
    # 距离变换会把所有边都判成“离域边界很远”，把好边全部降成 low。
    if area > 0.85 * h * w:
        return states
    dt_in = cv2.distanceTransform(comp, cv2.DIST_L2, 5)
    dt_out = cv2.distanceTransform(1 - comp, cv2.DIST_L2, 5)
    # 整幅都是纸时 distanceTransform 没有零点，会返回 FLT_MAX（3.4e38）；
    # 不裁掉的话 median 会溢出成 inf。距离不可能超过画面尺寸，按尺寸封顶。
    cap = float(max(h, w))
    dt_in = np.minimum(dt_in, cap)
    dt_out = np.minimum(dt_out, cap)
    out = list(states)
    touch = [
        bool(comp[0, :].any()),    # 上
        bool(comp[:, -1].any()),   # 右
        bool(comp[-1, :].any()),   # 下
        bool(comp[:, 0].any()),    # 左
    ]
    for i in range(4):
        p1 = np.asarray(quad[i], np.float64) / pscale
        p2 = np.asarray(quad[(i + 1) % 4], np.float64) / pscale
        ts = np.linspace(0.1, 0.9, samples)[:, None]
        pts = p1[None, :] + (p2 - p1)[None, :] * ts
        xx = np.clip(np.rint(pts[:, 0]).astype(np.int32), 0, w - 1)
        yy = np.clip(np.rint(pts[:, 1]).astype(np.int32), 0, h - 1)
        inside = comp[yy, xx] > 0
        signed = np.where(inside, -dt_in[yy, xx], dt_out[yy, xx]) * pscale
        med = float(np.median(np.abs(signed)))
        info[i]["xcheck"] = round(med, 1)
        info[i]["comp_touch"] = bool(touch[i])
        strong_init = (not info[i].get("on_frame", False)
                       and info[i].get("init_grad", 0.0) >= 30.0)
        bad_fit = (info[i].get("kind") != "straight"
                   or info[i].get("total_shift", 0.0)
                   > max(15.0, 0.005 * min(w, h)))
        # 纸色域已经连到画面边界：这条边的“域边界”不是纸边，距离没有意义。
        # 局部拟合又被拉弯（arc/double）且明显偏离初始边时，保留有清晰灰度
        # 台阶的初始边，否则 low 回退会把整条桌面带进输出。
        if (strong_init and touch[i] and bad_fit
                and out[i] in (SIDE_LOW, SIDE_MID)):
            info[i]["pin_initial"] = True
            out[i] = SIDE_MID
            continue
        # 初始边本身有很强的灰度台阶（gradient 救援），而颜色连通域把浅色
        # 木桌/米色桌垫也算成了纸，导致边落在域外 30~50px。这时不能再用
        # 连通域把它降成 low 后放回画面边界——那会把整条桌面带进来。
        # 只保留初始边、状态封顶 mid，不移动线。
        pinned = (info[i].get("rescue") == "gradient"
                  and not info[i].get("on_frame", False)
                  and info[i].get("init_grad", 0.0) >= 30.0
                  and med <= max(60.0, 0.08 * min(w, h) * pscale))
        if med > tol_low:
            if pinned:
                out[i] = SIDE_MID if out[i] == SIDE_HIGH else out[i]
            else:
                # 分歧比一条纸边还大：分区可能把桌面/另一张纸也算进来了，
                # 这时只提示"复核"不够，直接判低置信、交手动。
                out[i] = SIDE_LOW if out[i] in (SIDE_HIGH, SIDE_MID) else out[i]
        elif med > tol_mid and out[i] == SIDE_HIGH:
            out[i] = SIDE_MID
    return out


def _apply_initial_pins(quad0, work, states, info, w, h):
    """把 crosscheck 标记为 pin_initial 的边换回初始边，并重算四角。"""
    sides = [i for i in range(4) if info[i].get("pin_initial")]
    if not sides:
        return work, states, info
    lines = [_line_through(work[i], work[(i + 1) % 4]) for i in range(4)]
    for i in sides:
        lines[i] = _line_through(quad0[i], quad0[(i + 1) % 4])
    corners = [
        _intersect(lines[0], lines[3]),
        _intersect(lines[0], lines[1]),
        _intersect(lines[2], lines[1]),
        _intersect(lines[2], lines[3]),
    ]
    if any(c is None for c in corners):
        return work, states, info
    corners = [(max(0.0, min(w - 1.0, x)), max(0.0, min(h - 1.0, y)))
               for x, y in corners]
    if not _is_valid_quad(corners) or \
            _quad_area(corners) < max(1000.0, 0.3 * _quad_area(work)):
        return work, states, info
    for i in sides:
        states[i] = SIDE_MID
        info[i]["rescue"] = "gradient"
        info[i]["reverted"] = True
        info[i]["sag"] = 0.0
    return [np.array(p, np.float64) for p in corners], states, info


def _largest_paper_component(prob, quad0, pscale):
    """取与初始框重叠最大的纸色连通域，返回和 prob 同尺寸的 0/1 图。"""
    if prob is None or min(prob.shape) < 50:
        return None
    h, w = prob.shape
    mask = (prob > 0.5).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    n, labels, _stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    if n <= 1:
        return None
    qm = np.zeros((h, w), np.uint8)
    cv2.fillPoly(qm, [np.round(np.asarray(quad0) / pscale).astype(np.int32)], 1)
    qarea = int(qm.sum())
    if qarea < 50:
        return None
    best, best_ov = 0, 0
    for lab in range(1, n):
        ov = int(((labels == lab) & (qm == 1)).sum())
        if ov > best_ov:
            best, best_ov = lab, ov
    if best == 0 or best_ov < 0.25 * qarea:
        return None
    comp = (labels == best).astype(np.uint8)
    area = int(comp.sum())
    if area < 0.2 * qarea or area > 6.0 * qarea:
        return None
    if area > 0.85 * h * w:
        return None
    return comp


def _side_anchor(comp, pscale, side):
    """纸色连通域在该边方向上的最外点（全分辨率坐标）。"""
    ys, xs = np.nonzero(comp)
    if side == 0:
        return float(ys.min()) * pscale
    if side == 1:
        return float(xs.max()) * pscale
    if side == 2:
        return float(ys.max()) * pscale
    return float(xs.min()) * pscale


def _side_probe(gray, prob, pscale, side, t, s):
    """在边坐标 s、沿线位置 t 处取内外纸概率/灰度台阶。

    边顺序：0 上、1 右、2 下、3 左；t 对左右边是 y，对上下边是 x。
    """
    ph, pw = prob.shape
    h, w = gray.shape

    def _clip(v, lo, hi):
        return max(lo, min(hi, int(round(v))))

    def _p(x, y):
        xx = _clip(x / pscale, 0, pw - 1)
        yy = _clip(y / pscale, 0, ph - 1)
        return float(prob[yy, xx])

    def _mean(y0, y1, x0, x1):
        y0 = max(0, min(h - 1, int(y0)))
        y1 = max(y0 + 1, min(h, int(y1)))
        x0 = max(0, min(w - 1, int(x0)))
        x1 = max(x0 + 1, min(w, int(x1)))
        return float(gray[y0:y1, x0:x1].mean())

    if side in (0, 2):
        x = _clip(t, 0, w - 1)
        y = _clip(s, 0, h - 1)
        if side == 0:
            pin = min(_p(x, y + 6), _p(x, y + 14))
            pout = max(_p(x, y - 6), _p(x, y - 14), _p(x, y - 22))
            gin = _mean(y + 4, y + 11, x - 3, x + 4)
            gout = _mean(y - 10, y - 3, x - 3, x + 4)
        else:
            pin = min(_p(x, y - 6), _p(x, y - 14))
            pout = max(_p(x, y + 6), _p(x, y + 14), _p(x, y + 22))
            gin = _mean(y - 10, y - 3, x - 3, x + 4)
            gout = _mean(y + 4, y + 11, x - 3, x + 4)
        ga = float(gray[_clip(y - 2, 0, h - 1), x])
        gb = float(gray[_clip(y + 2, 0, h - 1), x])
    else:
        x = _clip(s, 0, w - 1)
        y = _clip(t, 0, h - 1)
        if side == 1:
            pin = min(_p(x - 6, y), _p(x - 14, y))
            pout = max(_p(x + 6, y), _p(x + 14, y), _p(x + 22, y))
            gin = _mean(y - 3, y + 4, x - 10, x - 3)
            gout = _mean(y - 3, y + 4, x + 4, x + 11)
        else:
            pin = min(_p(x + 6, y), _p(x + 14, y))
            pout = max(_p(x - 6, y), _p(x - 14, y), _p(x - 22, y))
            gin = _mean(y - 3, y + 4, x + 4, x + 11)
            gout = _mean(y - 3, y + 4, x - 10, x - 3)
        ga = float(gray[y, _clip(x - 2, 0, w - 1)])
        gb = float(gray[y, _clip(x + 2, 0, w - 1)])
    step = gin - gout
    grad = abs(ga - gb)
    return pin, pout, float(step), float(grad)


def _side_probe_batch(gray, prob, pscale, side, t, s_arr, box):
    """同一行/列上对多个边坐标批量取内外纸概率/灰度台阶（向量化版 `_side_probe`）。"""
    s_arr = np.asarray(s_arr, np.float64)
    if s_arr.size == 0:
        return (np.zeros(0), np.zeros(0), np.zeros(0), np.zeros(0))
    h, w = gray.shape
    ph, pw = prob.shape

    def _clip_idx(v, lo, hi):
        return np.clip(np.rint(v).astype(np.int32), lo, hi)

    if side in (0, 2):
        x = max(0, min(w - 1, int(round(t))))
        y = _clip_idx(s_arr, 0, h - 1)
        if side == 0:
            pin = np.minimum(prob[_clip_idx((y + 6) / pscale, 0, ph - 1), _clip_idx(x / pscale, 0, pw - 1)],
                             prob[_clip_idx((y + 14) / pscale, 0, ph - 1), _clip_idx(x / pscale, 0, pw - 1)])
            pout = np.maximum(np.maximum(
                prob[_clip_idx((y - 6) / pscale, 0, ph - 1), _clip_idx(x / pscale, 0, pw - 1)],
                prob[_clip_idx((y - 14) / pscale, 0, ph - 1), _clip_idx(x / pscale, 0, pw - 1)]),
                prob[_clip_idx((y - 22) / pscale, 0, ph - 1), _clip_idx(x / pscale, 0, pw - 1)])
            gin = box[_clip_idx(y + 7, 0, h - 1), x]
            gout = box[_clip_idx(y - 7, 0, h - 1), x]
        else:
            pin = np.minimum(prob[_clip_idx((y - 6) / pscale, 0, ph - 1), _clip_idx(x / pscale, 0, pw - 1)],
                             prob[_clip_idx((y - 14) / pscale, 0, ph - 1), _clip_idx(x / pscale, 0, pw - 1)])
            pout = np.maximum(np.maximum(
                prob[_clip_idx((y + 6) / pscale, 0, ph - 1), _clip_idx(x / pscale, 0, pw - 1)],
                prob[_clip_idx((y + 14) / pscale, 0, ph - 1), _clip_idx(x / pscale, 0, pw - 1)]),
                prob[_clip_idx((y + 22) / pscale, 0, ph - 1), _clip_idx(x / pscale, 0, pw - 1)])
            gin = box[_clip_idx(y - 7, 0, h - 1), x]
            gout = box[_clip_idx(y + 7, 0, h - 1), x]
        ga = gray[_clip_idx(y - 2, 0, h - 1), x]
        gb = gray[_clip_idx(y + 2, 0, h - 1), x]
    else:
        y = max(0, min(h - 1, int(round(t))))
        py = max(0, min(ph - 1, int(round(y / pscale))))
        x = _clip_idx(s_arr, 0, w - 1)
        if side == 1:
            pin = np.minimum(prob[py, _clip_idx((x - 6) / pscale, 0, pw - 1)],
                             prob[py, _clip_idx((x - 14) / pscale, 0, pw - 1)])
            pout = np.maximum(np.maximum(
                prob[py, _clip_idx((x + 6) / pscale, 0, pw - 1)],
                prob[py, _clip_idx((x + 14) / pscale, 0, pw - 1)]),
                prob[py, _clip_idx((x + 22) / pscale, 0, pw - 1)])
            gin = box[y, _clip_idx(x - 7, 0, w - 1)]
            gout = box[y, _clip_idx(x + 7, 0, w - 1)]
        else:
            pin = np.minimum(prob[py, _clip_idx((x + 6) / pscale, 0, pw - 1)],
                             prob[py, _clip_idx((x + 14) / pscale, 0, pw - 1)])
            pout = np.maximum(np.maximum(
                prob[py, _clip_idx((x - 6) / pscale, 0, pw - 1)],
                prob[py, _clip_idx((x - 14) / pscale, 0, pw - 1)]),
                prob[py, _clip_idx((x - 22) / pscale, 0, pw - 1)])
            gin = box[y, _clip_idx(x + 7, 0, w - 1)]
            gout = box[y, _clip_idx(x - 7, 0, w - 1)]
        ga = gray[y, _clip_idx(x - 2, 0, w - 1)]
        gb = gray[y, _clip_idx(x + 2, 0, w - 1)]
    step = gin.astype(np.float64) - gout.astype(np.float64)
    grad = np.abs(ga.astype(np.float64) - gb.astype(np.float64))
    return pin, pout, step, grad


def _rescue_side_by_step(gray, prob, pscale, side, anchor, w, h):
    """弱边救援：在纸色连通域外侧做逐行/逐列亮度台阶扫描，再鲁棒拟合直线。

    这条路不沿初始边搜索，而是以纸色连通域的极值为锚点，因此初始边偏出
    700~1200px（n02/n03/n09/n10 的木桌残留）仍能找到真实纸边。
    """
    if side in (1, 3):
        span = h
        start = max(2, int(0.06 * h))
        stop = min(h - 3, int(0.94 * h))
    else:
        span = w
        start = max(2, int(0.06 * w))
        stop = min(w - 3, int(0.94 * w))
    margin = int(max(80.0, 0.14 * max(w, h)))
    frame_tol = max(_FRAME_TOL, 0.004 * min(w, h))

    if side == 0 and anchor <= frame_tol:
        return None
    if side == 2 and anchor >= h - 1 - frame_tol:
        return None
    if side == 1 and anchor >= w - 1 - frame_tol:
        return None
    if side == 3 and anchor <= frame_tol:
        return None

    lo = max(3, int(round(anchor - margin)))
    hi = min((w if side in (1, 3) else h) - 4, int(round(anchor + margin)))
    if hi - lo < 30:
        return None

    pts = []
    s_arr = np.arange(lo, hi, 2, dtype=np.float64)
    box = cv2.boxFilter(gray, cv2.CV_32F, (7, 7), normalize=True,
                        borderType=cv2.BORDER_REPLICATE)
    for t in range(start, stop, 6):
        pin, pout, step, grad = _side_probe_batch(gray, prob, pscale, side, t, s_arr, box)
        score = (0.55 * np.clip(step / 40.0, 0.0, 1.0)
                 + 0.30 * np.clip(pin - pout, 0.0, 1.0)
                 + 0.15 * np.clip(grad / 60.0, 0.0, 1.0)
                 - 0.15 * np.abs(s_arr - anchor) / float(margin))
        k = int(np.argmax(score))
        if score[k] >= 0.30:
            best_s = int(round(float(s_arr[k])))
            if side in (1, 3):
                pts.append((best_s, t))
            else:
                pts.append((t, best_s))

    if len(pts) < 24:
        return None
    arr = np.asarray(pts, np.float64)
    line, rms = _fit_line_theil_sen(arr)
    if line is None:
        return None
    res = np.abs(line[0] * arr[:, 0] + line[1] * arr[:, 1] + line[2])
    keep = res < 12.0
    if int(keep.sum()) < 24:
        return None
    line, rms = _fit_line_theil_sen(arr[keep])
    if line is None:
        return None

    # 在拟合线上重新逐点复评，统计真实覆盖率和中位台阶
    hits = 0
    steps, colors = [], []
    total = 0
    for t in range(start, stop, 6):
        if side in (1, 3):
            if abs(line[0]) < 1e-6:
                continue
            s = -(line[1] * t + line[2]) / line[0]
        else:
            if abs(line[1]) < 1e-6:
                continue
            s = -(line[0] * t + line[2]) / line[1]
        if s < 0 or s > (w - 1 if side in (1, 3) else h - 1):
            continue
        total += 1
        pin, pout, step, _grad = _side_probe(gray, prob, pscale, side, t, s)
        if step > 8.0 and pin >= pout:
            hits += 1
        steps.append(step)
        colors.append(pin - pout)
    if total < 24:
        return None
    support = hits / float(total)
    if support < 0.45:
        return None
    step_med = float(np.median(steps)) if steps else 0.0
    color_med = float(np.median(colors)) if colors else 0.0
    if step_med < 8.0 and color_med < 0.45:
        return None

    # 线不能整条贴在画面边界上（那是 n07 的满幅情况，不是纸边）
    if side in (1, 3):
        mid_s = -(line[1] * (h * 0.5) + line[2]) / line[0] if abs(line[0]) > 1e-6 else -1
        if mid_s <= frame_tol or mid_s >= w - 1 - frame_tol:
            return None
    else:
        mid_s = -(line[0] * (w * 0.5) + line[2]) / line[1] if abs(line[1]) > 1e-6 else -1
        if mid_s <= frame_tol or mid_s >= h - 1 - frame_tol:
            return None

    return line, support, float(rms), step_med, color_med


def _line_component_distance(comp, pscale, line, side, w, h, samples=24):
    """候选边到纸色连通域的有符号距离中位数（像素）。"""
    dt_in = cv2.distanceTransform(comp, cv2.DIST_L2, 5)
    dt_out = cv2.distanceTransform(1 - comp, cv2.DIST_L2, 5)
    cap = float(max(h, w))
    dt_in = np.minimum(dt_in, cap)
    dt_out = np.minimum(dt_out, cap)
    if side in (1, 3):
        ts = np.linspace(0.1, 0.9, samples) * h
        if abs(line[0]) < 1e-6:
            return 1e9
        ss = -(line[1] * ts + line[2]) / line[0]
    else:
        ts = np.linspace(0.1, 0.9, samples) * w
        if abs(line[1]) < 1e-6:
            return 1e9
        ss = -(line[0] * ts + line[2]) / line[1]
    vals = []
    for t, s in zip(ts, ss):
        if side in (1, 3):
            x, y = s, t
        else:
            x, y = t, s
        xx = int(round(x / pscale))
        yy = int(round(y / pscale))
        if xx < 0 or xx >= comp.shape[1] or yy < 0 or yy >= comp.shape[0]:
            continue
        if comp[yy, xx] > 0:
            vals.append(-float(dt_in[yy, xx]) * pscale)
        else:
            vals.append(float(dt_out[yy, xx]) * pscale)
    if not vals:
        return 1e9
    return float(np.median(np.abs(vals)))


def _rescue_weak_sides(gray, prob, pscale, quad0, work, states, info, w, h):
    """对 low 边做“纸色连通域锚点 + 亮度台阶”二次救援，失败则保持 low。"""
    comp = _largest_paper_component(prob, quad0, pscale)
    if comp is None:
        return work, states, info
    anchors = [_side_anchor(comp, pscale, i) for i in range(4)]
    lines = [_line_through(work[i], work[(i + 1) % 4]) for i in range(4)]
    changed = False
    for i in range(4):
        if states[i] != SIDE_LOW:
            continue
        # 颜色模型把浅木桌/米色桌垫也算成纸时，局部搜索会锁到桌纹上，
        # crosscheck 因拟合线离纸色域很远而判 low。此时若“初始边”本身就
        # 贴着纸色域边界、且有清晰灰度台阶，应保留初始边，而不是继续往
        # 外找：再往外就是桌面，弱边回退会把它放进输出。
        init_line = _line_through(quad0[i], quad0[(i + 1) % 4])
        init_dist = _line_component_distance(comp, pscale, init_line, i, w, h)
        if (not info[i].get("on_frame", False)
                and info[i].get("init_grad", 0.0) >= 30.0
                and info[i].get("xcheck", 0.0) > _XCHECK_LOW
                and init_dist <= max(60.0, 0.08 * min(w, h))):
            lines[i] = init_line
            states[i] = SIDE_MID
            info[i].update({
                "comp_dist": round(init_dist, 1),
                "xcheck": round(init_dist, 1),
                "rescue": "gradient",
                "reverted": True,
                "sag": 0.0,
            })
            changed = True
            continue
        cand = _rescue_side_by_step(gray, prob, pscale, i, anchors[i], w, h)
        if cand is None:
            continue
        line, support, rms, step_med, color_med = cand
        comp_dist = _line_component_distance(comp, pscale, line, i, w, h)
        if comp_dist > max(25.0, 0.04 * min(w, h)):
            continue
        p1, p2 = work[i], work[(i + 1) % 4]
        den = math.hypot(line[0], line[1])
        shift = 0.0
        if den > 0:
            d1 = abs(line[0] * p1[0] + line[1] * p1[1] + line[2]) / den
            d2 = abs(line[0] * p2[0] + line[1] * p2[1] + line[2]) / den
            shift = 0.5 * (d1 + d2)
        lines[i] = line
        states[i] = SIDE_HIGH if support >= 0.85 and step_med >= 15.0 else SIDE_MID
        info[i].update({
            "support": round(support, 2),
            "rms": round(rms, 2),
            "kind": "straight",
            "sag": 0.0,
            "shift": round(shift, 1),
            "on_frame": False,
            "color_step": round(color_med, 2),
            "step_luma": round(step_med, 1),
            "comp_dist": round(comp_dist, 1),
            "xcheck": round(comp_dist, 1),
            "rescue": "step",
            "reverted": False,
        })
        changed = True

    if not changed:
        return work, states, info
    corners = [
        _intersect(lines[0], lines[3]),
        _intersect(lines[0], lines[1]),
        _intersect(lines[2], lines[1]),
        _intersect(lines[2], lines[3]),
    ]
    if any(c is None for c in corners):
        return work, states, info
    corners = [(max(0.0, min(w - 1.0, x)), max(0.0, min(h - 1.0, y)))
               for x, y in corners]
    if not _is_valid_quad(corners) or _quad_area(corners) < max(1000.0, 0.3 * _quad_area(work)):
        return work, states, info
    return [np.array(p, np.float64) for p in corners], states, info


def refine_quad_paper(rgb, quad, ref=None, search_ratio=_SEARCH_RATIO,
                      samples=_SAMPLES, iters=2):
    """用纸张颜色精修四边形，返回 ``(quad, states, info)``。

    * ``quad``：精修后的四点（TL, TR, BR, BL），顺序不变；low/frame 的边会
      回到对应画面边界（这条边不裁，保留原图内容），其余边仍在纸边上；
    * ``states``：长度 4 的状态列表（上/右/下/左），取值 high/mid/low/frame/
      unverified；
    * ``info``：每边的 support/rms/kind/sag/xcheck 等，供日志与界面提示。

    任何异常或不可用（没有 cv2、估计不出纸色）时原样返回，states 全
    ``unverified``——绝不能把"没验证"报成"可信"。
    """
    if cv2 is None or rgb is None or quad is None or len(quad) != 4:
        return quad, [SIDE_UNVERIFIED] * 4, [{} for _ in range(4)]

    h, w = rgb.shape[:2]
    if ref is None:
        ref = estimate_paper_color(rgb, quad)
    if ref is None:
        return [tuple(map(float, p)) for p in order_quad(quad)], \
               [SIDE_UNVERIFIED] * 4, [{"note": "纸色不可估"} for _ in range(4)]

    prob, pscale = paper_probability(rgb, ref)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)   # uint8：9.4MP 省 4 倍内存

    ph, pw = prob.shape
    min_side = min(
        float(np.hypot(*(np.array(quad[i]) - np.array(quad[(i + 1) % 4]))))
        for i in range(4)
    )
    # 搜索半径同时受画面和四边形短边约束：小纸（短边 300px）在 ±780px 的
    # 范围里会跨到对边，四条线互相穿插后被判非法、原样返回。
    radius = int(min(min(w, h) * search_ratio, max(24.0, 0.55 * min_side)))
    if radius < 8:
        return [tuple(map(float, p)) for p in order_quad(quad)], \
               [SIDE_UNVERIFIED] * 4, [{} for _ in range(4)]
    offsets = np.arange(-radius, radius + 1, 2, dtype=np.float32)
    ts = np.linspace(0.08, 0.92, samples)
    work = [np.array(p, np.float64) for p in order_quad(quad)]
    orig = [p.copy() for p in work]
    init_area = _quad_area(work)
    init_grads = [_mean_gray_grad(gray, orig[i], orig[(i + 1) % 4], samples)
                  for i in range(4)]
    states = [SIDE_UNVERIFIED] * 4
    info = [{} for _ in range(4)]

    for _ in range(max(1, iters)):
        center = np.mean(np.array(work), axis=0)
        new_lines = []
        states, info = [], []
        max_shift = 0.0
        for i in range(4):
            p1, p2 = work[i], work[(i + 1) % 4]
            d = p2 - p1
            seg = float(np.hypot(*d))
            orig_seg = float(np.hypot(*(orig[(i + 1) % 4] - orig[i])))
            if seg < 30.0:
                new_lines.append(_line_through(p1, p2))
                states.append(SIDE_LOW)
                info.append({"support": 0.0, "note": "边太短"})
                continue

            normal = np.array([d[1], -d[0]]) / seg
            if np.dot(normal, (p1 + p2) / 2.0 - center) < 0:
                normal = -normal

            centers = p1[None, :] + d[None, :] * ts[:, None]          # (S,2)
            base = centers[:, None, :] + normal[None, None, :] * offsets[None, :, None]

            def _sample(dist):
                q = base + normal[None, None, :] * dist
                xx = np.rint(q[..., 0]).astype(np.int32)
                yy = np.rint(q[..., 1]).astype(np.int32)
                valid = (xx >= 0) & (xx < w) & (yy >= 0) & (yy < h)
                pv = prob[
                    np.clip((yy / pscale).astype(np.int32), 0, ph - 1),
                    np.clip((xx / pscale).astype(np.int32), 0, pw - 1),
                ]
                gv = gray[np.clip(yy, 0, h - 1), np.clip(xx, 0, w - 1)].astype(np.float32)
                return pv, gv, valid

            pin = np.ones((samples, offsets.size), np.float32)
            for dist in _IN_OFFSETS:
                pv, _, valid = _sample(-dist)
                pin = np.where(valid, np.minimum(pin, pv), 0.0)

            pout = np.zeros((samples, offsets.size), np.float32)
            for dist in _OUT_OFFSETS:
                pv, _, valid = _sample(dist)
                pout = np.where(valid, np.maximum(pout, pv), 1.0)

            # 台阶强度必须在候选线两侧对称取（±3px）。注意取 gray 而不是
            # prob：早先版本误取概率值，权重被压到 1/60，几乎等于没开，
            # 结果四边形被"偏离惩罚"稳定地拉向初始线（实测偏 5px）。
            _, gin, _ = _sample(-3.0)
            _, gout, _ = _sample(3.0)
            grad = np.abs(gin - gout)

            score = (pin - pout) + 0.25 * np.minimum(grad / 60.0, 1.0) \
                - 0.0004 * np.abs(offsets)[None, :]
            strong = (pin >= _MIN_IN) & (pout <= _MAX_OUT)
            # 阴影里的白纸：色度还对，但 L 掉到 60~75，绝对门限 pin>=0.6 过不了。
            # 只要“内侧明显比外侧更像纸”，仍允许它作为弱候选；最终状态最多 mid。
            weak = ((pin - pout) >= 0.25) & (pin >= 0.15) & (pout <= 0.25)
            score[~(strong | weak)] = -1e9
            score = np.where(weak & ~strong, score * 0.70 - 0.05, score)

            best = np.argmax(score, axis=1)
            best_score = score[np.arange(samples), best]
            good = best_score > _MIN_SCORE
            gi = np.where(good)[0]
            points = []
            if gi.size:
                # 得分在"合法带"里是平台（±6px 内 pin/pout 都满足），单靠
                # -0.0004*|s| 决胜会系统性偏向初始线（实测锐边仍差 5.2px）。
                # 在最佳位置 ±3px 内按全分辨率灰度梯度找峰，把线钉在台阶中心。
                s0 = offsets[best[gi]].astype(np.float32)
                cand = np.arange(-3.0, 3.01, 1.0, dtype=np.float32)
                q = centers[gi][:, None, :] + normal[None, None, :] * (
                    s0[:, None] + cand[None, :])[..., None]
                qa = q - normal[None, None, :] * 1.5
                qb = q + normal[None, None, :] * 1.5

                def _gray_at(pt):
                    xx = np.rint(pt[..., 0]).astype(np.int32)
                    yy = np.rint(pt[..., 1]).astype(np.int32)
                    return gray[np.clip(yy, 0, h - 1),
                                np.clip(xx, 0, w - 1)].astype(np.float32)

                gv = np.abs(_gray_at(qa) - _gray_at(qb))
                pick = cand[np.argmax(gv, axis=1)]
                points = [centers[k] + normal * float(s0[j] + pick[j])
                          for j, k in enumerate(gi)]
            support = len(points) / float(samples)
            color_step = 0.0
            if gi.size:
                color_step = float(np.median(
                    pin[gi, best[gi]] - pout[gi, best[gi]]))
            weak_color = color_step < 0.5

            mid = (p1 + p2) / 2.0
            # 4K 图里纸被截掉 6~9px 很常见，固定 4px 会把它误报成"和背景同色"；
            # 容差跟短边走（0.4%），小图仍保底 4px。
            frame_tol = max(_FRAME_TOL, 0.004 * min(w, h))
            on_frame = (mid[0] <= frame_tol or mid[0] >= w - 1 - frame_tol
                        or mid[1] <= frame_tol or mid[1] >= h - 1 - frame_tol)

            if support >= _MIN_SUPPORT:
                line, rms, kind, sag, sign_frac = _edge_shape(points)
            else:
                line, rms, kind, sag, sign_frac = None, 0.0, "none", 0.0, 0.0

            init_grad = init_grads[i]
            total_shift = 0.0
            if line is not None:
                a, b, c0 = line
                den = math.hypot(a, b)
                if den > 0.0:
                    d1 = abs(a * orig[i][0] + b * orig[i][1] + c0) / den
                    d2 = abs(a * orig[(i + 1) % 4][0] + b * orig[(i + 1) % 4][1] + c0) / den
                    total_shift = 0.5 * (d1 + d2)

            reverted = False
            rescue = ""
            # 双峰 + 巨大残差 + 偏离初始边超过 8%：多半锁到了页内文字/表格线
            # （n11 的红色标题下沿、n10 的表格线），宁可保留初始边并报 mid。
            if line is not None and kind == "double" and rms > _REVERT_RMS \
                    and total_shift > 0.08 * orig_seg:
                line = _line_through(orig[i], orig[(i + 1) % 4])
                reverted = True
            # 颜色模型看不到“白纸压白纸/白墙”的台阶，但初始边如果有很强的
            # 灰度台阶（n11 左边贴着白墙 + 阴影），保留初始边比开到画面边界好。
            if line is None and support < _MIN_SUPPORT and not on_frame \
                    and init_grad >= 30.0:
                line = _line_through(orig[i], orig[(i + 1) % 4])
                reverted = True
                rescue = "gradient"

            if line is None:
                new_lines.append(_line_through(p1, p2))
                states.append(SIDE_FRAME if on_frame else SIDE_LOW)
            else:
                new_lines.append(line)
                if reverted:
                    states.append(SIDE_MID)
                elif kind != "straight":
                    # 弧边/双峰边：线可能还能用，但绝不能报"高置信"。
                    states.append(SIDE_MID)
                elif weak_color:
                    # 阴影里的纸边：相对色差够，但绝对色概率不高，最多 mid。
                    states.append(SIDE_MID)
                elif support >= _TRUST_SUPPORT and rms <= _RMS_MAX:
                    states.append(SIDE_HIGH)
                else:
                    states.append(SIDE_MID)

            shifts = [float(np.dot(np.asarray(p) - centers[k], normal))
                      for k, p in zip(gi, points)]
            if shifts and not reverted:
                max_shift = max(max_shift, abs(float(np.median(shifts))))
            info.append({
                "support": round(support, 2),
                "rms": round(rms, 2),
                "kind": kind,
                "sag": round(sag, 1),
                "shift": round(float(np.median(shifts)), 1) if shifts else 0.0,
                "on_frame": bool(on_frame),
                "init_grad": round(init_grad, 1),
                "color_step": round(color_step, 2),
                "total_shift": round(total_shift, 1),
                "reverted": bool(reverted),
                "rescue": rescue,
            })

        corners = [
            _intersect(new_lines[0], new_lines[3]),
            _intersect(new_lines[0], new_lines[1]),
            _intersect(new_lines[2], new_lines[1]),
            _intersect(new_lines[2], new_lines[3]),
        ]
        if any(c is None for c in corners):
            opened = _open_weak_sides(work, [SIDE_LOW] * 4, info, w, h)
            return ([tuple(map(float, p)) for p in opened],
                    [SIDE_LOW] * 4, info)
        corners = [(max(0.0, min(w - 1.0, x)), max(0.0, min(h - 1.0, y)))
                   for x, y in corners]
        # 面积下限相对初始四边形，而不是相对整幅画面：小纸（占画面 0.55%）
        # 在整幅 1% 的门限下会被误拒，然后"原样返回"却仍标成可信。
        if not _is_valid_quad(corners) or \
                _quad_area(corners) < max(1000.0, 0.3 * init_area):
            opened = _open_weak_sides(work, [SIDE_LOW] * 4, info, w, h)
            return ([tuple(map(float, p)) for p in opened],
                    [SIDE_LOW] * 4, info)

        work = [np.array(p, np.float64) for p in corners]
        if max_shift < 6.0:
            break

    states = _component_crosscheck(prob, pscale, quad, work, states, info)
    work, states, info = _apply_initial_pins(quad, work, states, info, w, h)
    # 初始边偏出纸面 700~1200px 时，逐边小范围搜索永远看不到真实纸边；
    # 用纸色连通域锚点 + 亮度台阶做二次救援，失败仍保持 low。
    work, states, info = _rescue_weak_sides(gray, prob, pscale, quad, work, states, info, w, h)
    work = _open_weak_sides(work, states, info, w, h)
    return [tuple(map(float, p)) for p in work], states, info
