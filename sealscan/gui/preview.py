# -*- coding: utf-8 -*-
"""深色视口预览 + 手动框选交互。

- 图片按自身宽高比 contain 到整个深色视口（四周留 12px 呼吸边）；
- 横图横向铺满、竖图纵向铺满，不再被 A4 竖版纸框限制；
- 没有白纸底：图片之外就是画布深灰，未占用的方向自然留黑边；
- 滚轮缩放 1.0x ~ 动态上限（以光标为锚点）；
- 放大后图片会超出视口，绘制时裁到视口内；
- 放大后可按住左键/中键拖动平移，位移夹在视口范围内；
- 「手动框选」叠加层：框外压暗 42%、四等分虚线网格、屏幕水平/竖直参考线、
  四边白线、四角可拖手柄；
- 角点命中半径 16px，按下时记录抓取偏移，拖动不跳变；
- 拖角点时在旁边浮出 3× 放大镜，中心十字对准角点；
- 框内拖动整体平移，位移统一夹紧，不会把四边形拉变形；
- 入场动画从质心 0.84 → 1.0 展开（easeOutCubic）。"""

import math

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PyQt5.QtWidgets import QSizePolicy, QWidget

from ..core.geometry import clamp, clamp_quad_move, initial_quad, point_in_quad
from . import theme


def _ease_out_cubic(t):
    if t < 0:
        t = 0.0
    elif t > 1:
        t = 1.0
    u = 1.0 - t
    return 1.0 - u * u * u


def _lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def _numpy_to_qimage(arr):
    """(H,W,3) uint8 -> QImage（copy 一份，避免 numpy 释放后悬空）。"""
    h, w = arr.shape[:2]
    data = np.ascontiguousarray(arr)
    img = QImage(data.data, w, h, 3 * w, QImage.Format_RGB888)
    return img.copy()


class PreviewWidget(QWidget):
    """深色视口预览 + 缩放手势 + 手动框选。"""

    quadChanged = pyqtSignal()
    manualFinished = pyqtSignal()   # 右键取消框选
    manualStarted = pyqtSignal()    # 进入手动框选
    manualEnded = pyqtSignal()      # 退出手动框选（不论是否取消）
    manualConfirmed = pyqtSignal()  # Enter 完成框选
    zoomChanged = pyqtSignal(float)  # 当前实际像素缩放百分比（100 = 1:1）

    OUTER_MARGIN = 12

    ZOOM_MIN = 1.0
    ZOOM_MAX = 8.0
    HANDLE_HIT = 16.0
    MAG_RADIUS = 58.0
    MAG_GAP = 18.0
    MAG_FACTOR = 3.0

    def __init__(self, parent=None):
        super().__init__(parent)

        self._image = None          # np.ndarray (H,W,3)
        self._qimage = None         # 供绘制
        self._zoom = 1.0
        self._off_x = 0.0
        self._off_y = 0.0

        self._manual = False
        self._pts = []              # [(x, y)] x4，图像坐标
        self._drag_idx = -1         # -1 无 / 0..3 角点 / 4 整体
        self._drag_start = (0.0, 0.0)
        self._drag_orig = []
        self._grab_dx = 0.0
        self._grab_dy = 0.0

        self._anim = 0.0
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._tick_anim)

        self._panning = False
        self._pan_img = (0.0, 0.0)
        self._mouse_pos = (0.0, 0.0)

        self._show_label = True      # 兼容旧接口，当前画布不绘制尺寸标注

        self.setMinimumSize(360, 480)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.ArrowCursor)

    # ------------------------------------------------------------------ 数据

    def set_image(self, arr):
        """设置当前图片（numpy RGB 数组）。"""
        self._image = arr
        self._qimage = _numpy_to_qimage(arr) if arr is not None else None
        self._zoom = 1.0
        self._off_x = 0.0
        self._off_y = 0.0
        self.update()
        self.zoomChanged.emit(self.zoom_percent())

    def clear(self):
        self._image = None
        self._qimage = None
        self._zoom = 1.0
        self._off_x = 0.0
        self._off_y = 0.0
        self.end_manual(silent=True)
        self.update()
        self.zoomChanged.emit(0.0)

    def set_page_label_visible(self, visible):
        """兼容旧接口：画布不再绘制纸张下方标注。"""
        self._show_label = bool(visible)
        self.update()

    def has_image(self):
        return self._image is not None

    def source_image(self):
        return self._image

    # ------------------------------------------------------------------ 框选状态

    def is_manual(self):
        return self._manual

    def manual_points(self):
        return list(self._pts)

    def begin_manual(self, points=None):
        """进入手动框选。

        points: 可选的初始四边形（图像坐标，TL/TR/BR/BL）。传了就用它
        （比如自动识别出的纸边，让用户在此基础上微调）；不传/无效则给
        内缩 4% 的默认四边形。
        """
        if self._image is None:
            return
        h, w = self._image.shape[:2]
        self._manual = True
        self._pts = self._normalize_manual_points(points, w, h)
        self._drag_idx = -1
        self._anim = 0.0
        self.setCursor(Qt.CrossCursor)
        self._start_anim()
        self.update()
        self.manualStarted.emit()

    @staticmethod
    def _normalize_manual_points(points, width, height):
        """把外部传入的四点夹进图像范围；不合法就回退默认内缩框。"""
        if points is None or len(points) != 4:
            return initial_quad(float(width), float(height), 0.04)
        try:
            pts = [(min(max(float(p[0]), 0.0), width - 1.0),
                    min(max(float(p[1]), 0.0), height - 1.0)) for p in points]
        except (TypeError, ValueError, IndexError):
            return initial_quad(float(width), float(height), 0.04)
        # 四点挤成一条线/退化成点时没有可拖拽的意义，回退默认框
        if (max(p[0] for p in pts) - min(p[0] for p in pts) < 8.0
                or max(p[1] for p in pts) - min(p[1] for p in pts) < 8.0):
            return initial_quad(float(width), float(height), 0.04)
        return pts

    def end_manual(self, silent=False):
        was = self._manual
        self._manual = False
        self._pts = []
        self._drag_idx = -1
        self._anim = 0.0
        self._anim_timer.stop()
        self.setCursor(Qt.ArrowCursor)
        if was:
            self.manualEnded.emit()
        if was and not silent:
            self.manualFinished.emit()
        self.update()

    def set_manual_points(self, pts):
        if len(pts) == 4:
            self._pts = [(float(p[0]), float(p[1])) for p in pts]
            self.update()

    def _start_anim(self):
        self._anim = 0.0
        self._anim_timer.start()

    def _tick_anim(self):
        self._anim = min(1.0, self._anim + 0.10)
        if self._anim >= 1.0:
            self._anim_timer.stop()
        self.update()

    # ------------------------------------------------------------------ 几何

    def content_rect(self):
        """可用视口：深色画布去掉一圈呼吸边，图片在这里按自身比例适配。"""
        m = float(self.OUTER_MARGIN)
        return QRectF(
            m, m,
            max(1.0, float(self.width()) - 2.0 * m),
            max(1.0, float(self.height()) - 2.0 * m),
        )

    def resizeEvent(self, event):
        """窗口尺寸变了，fit 基准同步变；通知缩放胶囊和状态栏重算百分比。"""
        super(PreviewWidget, self).resizeEvent(event)
        if self._image is not None:
            self._clamp_off()
            self.zoomChanged.emit(self.zoom_percent())

    def paper_rect(self):
        """兼容旧接口：第四轮起纸张概念已移除，等同于 content_rect()。"""
        return self.content_rect()

    def fit_rect(self):
        """图片在视口内按自身宽高比等比适配后的矩形（zoom = 1，contain）。"""
        if self._image is None:
            return QRectF()
        cr = self.content_rect()
        ih, iw = self._image.shape[:2]
        if iw <= 0 or ih <= 0:
            return QRectF()
        s = min(cr.width() / float(iw), cr.height() / float(ih))
        w = iw * s
        h = ih * s
        return QRectF(
            cr.x() + (cr.width() - w) / 2.0,
            cr.y() + (cr.height() - h) / 2.0,
            w,
            h,
        )

    def _scale0(self):
        """源图 -> 屏幕的基准缩放比（zoom = 1，即适配矩形处）。"""
        if self._image is None:
            return 0.0
        fit = self.fit_rect()
        iw = float(self._image.shape[1])
        return fit.width() / iw if iw > 0 else 0.0

    def _scale(self):
        """源图 -> 屏幕的当前缩放比（含 zoom）。"""
        return self._scale0() * self._zoom

    def disp_rect(self):
        """当前缩放下的显示矩形：以视口中心为基准整体放大，再叠加平移偏移。

        zoom = 1 时与 fit_rect() 完全重合；zoom > 1 时宽高同步变大，
        超出视口的部分在绘制时被裁掉。
        """
        fit = self.fit_rect()
        if fit.isEmpty():
            return QRectF()
        pr = self.content_rect()
        w = fit.width() * self._zoom
        h = fit.height() * self._zoom
        return QRectF(
            pr.x() + (pr.width() - w) / 2.0 + self._off_x,
            pr.y() + (pr.height() - h) / 2.0 + self._off_y,
            w,
            h,
        )

    def cover_zoom(self):
        """刚好铺满整个视口所需的缩放倍数（横图按高度算，竖图按宽度算）。"""
        fit = self.fit_rect()
        pr = self.content_rect()
        if fit.isEmpty() or fit.width() <= 0 or fit.height() <= 0:
            return self.ZOOM_MIN
        return max(pr.width() / fit.width(), pr.height() / fit.height())

    def max_zoom(self):
        """缩放上限：要能到"铺满 + 再放大一半"，也要能到 1:1 实际像素。"""
        limit = max(self.ZOOM_MAX, self.cover_zoom() * 1.6)
        s0 = self._scale0()
        if s0 > 0:
            limit = max(limit, 1.0 / s0)
        return limit

    def zoom_percent(self):
        """当前显示比例（100% = 图片 1 像素对屏幕 1 像素）。"""
        return self._scale() * 100.0

    def _center_anchor(self):
        pr = self.content_rect()
        return QPointF(pr.center())

    def zoom_to_fit(self):
        """适应窗口：整张图可见。"""
        self._set_zoom(self.ZOOM_MIN, self._center_anchor())

    def zoom_to_width(self):
        """适应宽度：图片宽度铺满视口。"""
        fit = self.fit_rect()
        pr = self.content_rect()
        if fit.width() > 0:
            self._set_zoom(pr.width() / fit.width(), self._center_anchor())

    def zoom_to_actual(self):
        """100%：图片原像素。"""
        s0 = self._scale0()
        if s0 > 0:
            self._set_zoom(1.0 / s0, self._center_anchor())

    def zoom_by(self, factor):
        self._set_zoom(self._zoom * factor, self._center_anchor())

    def img_to_view(self, ix, iy):
        """图像坐标 -> 控件坐标。"""
        d = self.disp_rect()
        if d.isEmpty() or self._image is None:
            return 0.0, 0.0
        s = self._scale()
        return d.x() + ix * s, d.y() + iy * s

    def view_to_img(self, vx, vy):
        """控件坐标 -> 图像坐标。"""
        d = self.disp_rect()
        if d.isEmpty() or self._image is None:
            return 0.0, 0.0
        s = self._scale()
        if s <= 0:
            return 0.0, 0.0
        return (vx - d.x()) / s, (vy - d.y()) / s

    def _clamp_off(self):
        """把平移夹在视口内：图比视口大的方向可以拖到边，比视口小的方向居中。"""
        fit = self.fit_rect()
        if fit.isEmpty():
            self._off_x = self._off_y = 0.0
            return
        pr = self.content_rect()
        max_x = max(0.0, (fit.width() * self._zoom - pr.width()) / 2.0)
        max_y = max(0.0, (fit.height() * self._zoom - pr.height()) / 2.0)
        self._off_x = clamp(self._off_x, -max_x, max_x)
        self._off_y = clamp(self._off_y, -max_y, max_y)

    def _set_zoom(self, nz, anchor):
        if self._image is None:
            return
        nz = clamp(nz, self.ZOOM_MIN, self.max_zoom())
        if abs(nz - self._zoom) < 1e-6:
            return

        fit = self.fit_rect()
        if fit.isEmpty():
            return

        # 锚点下的图像坐标（缩放前）
        ix, iy = self.view_to_img(anchor.x(), anchor.y())

        self._zoom = nz
        pr = self.content_rect()
        s = self._scale()
        w = fit.width() * nz
        h = fit.height() * nz

        # 反算平移量，让同一图像点仍落在锚点下
        self._off_x = anchor.x() - pr.x() - (pr.width() - w) / 2.0 - ix * s
        self._off_y = anchor.y() - pr.y() - (pr.height() - h) / 2.0 - iy * s
        self._clamp_off()
        self.update()
        self.zoomChanged.emit(self.zoom_percent())

    def reset_zoom(self):
        self._zoom = 1.0
        self._off_x = 0.0
        self._off_y = 0.0
        self.update()
        self.zoomChanged.emit(self.zoom_percent())

    # ------------------------------------------------------------------ 绘制

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)

        p.fillRect(self.rect(), QColor(theme.CANVAS))

        if self._image is not None:
            self._paint_image(p)
            if self._manual:
                self._paint_quad(p)
        # 空态保持整块深色画布，不画白纸；侧栏已有打开/拖入提示

    def _paper_label(self):
        """兼容旧接口：第四轮起画布不再绘制纸张下方尺寸标注。"""
        return ""

    def _paint_image(self, p):
        """按当前缩放整体绘制图片，并裁到深色视口内。

        目标矩形是 disp_rect()（随 zoom 变大的显示矩形），源图取整张；
        放大后溢出视口的部分被裁掉，未占用的方向露出深色画布。
        """
        d = self.disp_rect()
        if d.isEmpty():
            return
        image = self._qimage
        if image is None:
            return
        p.save()
        p.setClipRect(self.content_rect())
        # 图片背后的柔和投影，让文档在深色画布上有"浮起来"的层次
        p.setPen(Qt.NoPen)
        for i in range(5, 0, -1):
            p.setBrush(QColor(0, 0, 0, 10))
            p.drawRect(d.adjusted(-i, -i + 2, i, i + 4))
        p.drawImage(d, image)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 26), 1))
        p.drawRect(d)
        p.restore()

    def _paint_quad(self, p):
        if len(self._pts) != 4:
            return

        # 放大后角点可能落到视口外，叠加层一律裁在视口内
        p.save()
        p.setClipRect(self.content_rect())

        e = _ease_out_cubic(self._anim)
        q = [self.img_to_view(pt[0], pt[1]) for pt in self._pts]

        # 入场动画：从质心展开
        cx = sum(v[0] for v in q) / 4.0
        cy = sum(v[1] for v in q) / 4.0
        k = 0.84 + 0.16 * e
        qa = [(cx + (v[0] - cx) * k, cy + (v[1] - cy) * k) for v in q]

        # 框外压暗（以整个视口为界，图片溢出后压暗不跑到视口外）
        path = QPainterPath()
        path.addRect(self.content_rect())
        poly = QPolygonF([QPointF(v[0], v[1]) for v in qa])
        path.addPolygon(poly)
        path.setFillRule(Qt.OddEvenFill)
        p.fillPath(path, QColor(0, 0, 0, int(255 * 0.42 * e)))

        # 四等分虚线网格：既看透视，也能借线的走向判断纸有没有歪
        if e > 0.01:
            grid_pen = QPen(QColor(38, 48, 64, int(150 * e)), 1)
            grid_pen.setStyle(Qt.DashLine)
            grid_pen.setDashPattern([4.0, 5.0])
            p.setPen(grid_pen)
            for t in (0.25, 0.5, 0.75):
                a = _lerp(qa[0], qa[1], t)
                b = _lerp(qa[3], qa[2], t)
                p.drawLine(QPointF(a[0], a[1]), QPointF(b[0], b[1]))
                c = _lerp(qa[0], qa[3], t)
                d = _lerp(qa[1], qa[2], t)
                p.drawLine(QPointF(c[0], c[1]), QPointF(d[0], d[1]))

            # 屏幕水平/竖直参考线：过四边形中心，用来直观判断纸边是否水平。
            # 这两条线不跟随四边形，是真正的"水平/竖直"基准。
            ccx = sum(v[0] for v in qa) / 4.0
            ccy = sum(v[1] for v in qa) / 4.0
            axis_pen = QPen(QColor(96, 165, 250, int(220 * e)), 1)
            axis_pen.setStyle(Qt.DashLine)
            axis_pen.setDashPattern([7.0, 6.0])
            p.setPen(axis_pen)
            cr = self.content_rect()
            p.drawLine(QPointF(cr.left(), ccy), QPointF(cr.right(), ccy))
            p.drawLine(QPointF(ccx, cr.top()), QPointF(ccx, cr.bottom()))

            # 中心十字标记
            p.setPen(QPen(QColor(147, 197, 253, int(230 * e)), 1.2))
            p.drawLine(QPointF(ccx - 7, ccy), QPointF(ccx + 7, ccy))
            p.drawLine(QPointF(ccx, ccy - 7), QPointF(ccx, ccy + 7))

        # 四边白线
        p.setPen(QPen(QColor(255, 255, 255, int(255 * e)), 1.8))
        for i in range(4):
            j = (i + 1) % 4
            p.drawLine(QPointF(qa[i][0], qa[i][1]), QPointF(qa[j][0], qa[j][1]))

        # 四角手柄
        for i in range(4):
            sz = 15.0 if i == self._drag_idx else 11.0
            p.setPen(QPen(QColor(25, 25, 25), 1.2))
            p.setBrush(QColor(255, 255, 255, int(255 * e)))
            p.drawRect(
                QRectF(qa[i][0] - sz / 2.0, qa[i][1] - sz / 2.0, sz, sz)
            )

        # 拖角点时在旁边浮出放大镜；最后画，保证不被网格/手柄压住
        self._paint_magnifier(p)

        p.restore()

    def _paint_magnifier(self, p):
        """拖角点时显示 3× 局部放大镜，中心对准正在拖的角点。

        放大镜位置按角点在画面的哪一侧自动放到对角方向，并夹在视口内；
        圆内画屏幕水平/竖直细线，方便把角点对到纸边。
        """
        if not self._manual or not (0 <= self._drag_idx < 4):
            return
        if self._qimage is None or len(self._pts) != 4:
            return
        s = self._scale()
        if s <= 0:
            return

        ix, iy = self._pts[self._drag_idx]
        qx, qy = self.img_to_view(ix, iy)
        iw = float(self._image.shape[1])
        ih = float(self._image.shape[0])

        # 源图取样半径：放大 3 倍当前显示比例，最小保证 8 个源像素
        src_r = max(8.0, self.MAG_RADIUS / (s * self.MAG_FACTOR))
        if src_r * 2.0 >= iw:
            src_r = iw / 2.0
        if src_r * 2.0 >= ih:
            src_r = ih / 2.0
        x0 = min(max(ix - src_r, 0.0), max(0.0, iw - 2.0 * src_r))
        y0 = min(max(iy - src_r, 0.0), max(0.0, ih - 2.0 * src_r))
        src = QRectF(x0, y0, 2.0 * src_r, 2.0 * src_r)

        pr = self.content_rect()
        r = self.MAG_RADIUS
        # 角点在左半边就把放大镜放右边，反之放左边；上下同理
        side_x = 1.0 if qx < pr.center().x() else -1.0
        side_y = 1.0 if qy < pr.center().y() else -1.0
        cx = qx + side_x * (r + self.MAG_GAP)
        cy = qy + side_y * (r + self.MAG_GAP)
        cx = max(pr.left() + r + 2.0, min(cx, pr.right() - r - 2.0))
        cy = max(pr.top() + r + 2.0, min(cy, pr.bottom() - r - 2.0))

        # 圆内先铺深色底，防止源图边缘透明处露出画布纹理
        clip = QPainterPath()
        clip.addEllipse(QPointF(cx, cy), r, r)
        p.save()
        p.setClipPath(clip)
        p.fillRect(QRectF(cx - r, cy - r, 2 * r, 2 * r), QColor(24, 26, 30))
        p.drawImage(QRectF(cx - r, cy - r, 2 * r, 2 * r), self._qimage, src)

        # 圆内十字线：帮助把角点对到纸边/文字基线
        cross = QPen(QColor(30, 40, 56, 185), 1)
        cross.setStyle(Qt.DashLine)
        cross.setDashPattern([3.0, 3.0])
        p.setPen(cross)
        p.drawLine(QPointF(cx - r, cy), QPointF(cx + r, cy))
        p.drawLine(QPointF(cx, cy - r), QPointF(cx, cy + r))
        p.restore()

        # 外圈 + 中心点
        p.setPen(QPen(QColor(255, 255, 255, 235), 2.0))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(cx, cy), r, r)
        p.setPen(QPen(QColor(37, 99, 235, 255), 1.6))
        p.drawEllipse(QPointF(cx, cy), 4.5, 4.5)

        # 底部 3× 标签
        label = QRectF(cx - 22, cy + r - 18, 44, 16)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(20, 22, 26, 190))
        p.drawRoundedRect(label, 8, 8)
        p.setPen(QColor(255, 255, 255, 235))
        f = p.font()
        f.setPixelSize(10)
        p.setFont(f)
        p.drawText(label, Qt.AlignCenter, "3×")

    # ------------------------------------------------------------------ 命中

    def _hit_handle(self, pos):
        best, bd = -1, self.HANDLE_HIT
        for i, pt in enumerate(self._pts):
            vx, vy = self.img_to_view(pt[0], pt[1])
            d = math.hypot(vx - pos.x(), vy - pos.y())
            if d < bd:
                bd, best = d, i
        return best

    def _inside_quad(self, pos):
        if len(self._pts) != 4:
            return False
        view_quad = [self.img_to_view(p[0], p[1]) for p in self._pts]
        return point_in_quad(pos.x(), pos.y(), view_quad)

    # ------------------------------------------------------------------ 事件

    def wheelEvent(self, event):
        if self._image is None:
            return
        steps = event.angleDelta().y() / 120.0
        if steps == 0:
            return
        self._set_zoom(self._zoom * math.pow(1.22, steps), event.pos())

    def mousePressEvent(self, event):
        if self._image is None:
            return

        if event.button() == Qt.RightButton:
            if self._manual:
                self.end_manual()
            return

        if event.button() == Qt.MiddleButton:
            self._start_pan(event.pos())
            return

        if event.button() == Qt.LeftButton:
            if self._manual and len(self._pts) == 4:
                idx = self._hit_handle(event.pos())
                if idx < 0 and self._inside_quad(event.pos()):
                    idx = 4
                if idx >= 0:
                    self._drag_idx = idx
                    self._drag_start = (event.pos().x(), event.pos().y())
                    self._drag_orig = list(self._pts)
                    self._grab_dx = self._grab_dy = 0.0
                    if idx < 4:
                        ix, iy = self.view_to_img(event.pos().x(), event.pos().y())
                        # 记录按下点与角点的偏移，避免"抓哪儿角就跳到哪儿"
                        self._grab_dx = self._pts[idx][0] - ix
                        self._grab_dy = self._pts[idx][1] - iy
                    self.update()
                    return
            if self._can_pan():
                self._start_pan(event.pos())

    def _can_pan(self):
        """显示矩形在任一方向超出视口时才可以拖动平移。"""
        d = self.disp_rect()
        if d.isEmpty():
            return False
        pr = self.content_rect()
        return d.width() > pr.width() + 0.5 or d.height() > pr.height() + 0.5

    def mouseMoveEvent(self, event):
        if self._image is None:
            return

        if self._panning:
            pr = self.content_rect()
            d = self.disp_rect()
            if d.isEmpty():
                return
            s = self._scale()
            ix, iy = self._pan_img
            # 反算平移量，让按下时抓住的那个图像点一直跟着光标
            self._off_x = event.pos().x() - pr.x() - (pr.width() - d.width()) / 2.0 - ix * s
            self._off_y = event.pos().y() - pr.y() - (pr.height() - d.height()) / 2.0 - iy * s
            self._clamp_off()
            self.update()
            return

        if not self._manual or self._drag_idx < 0:
            return

        h, w = self._image.shape[:2]
        max_x, max_y = float(w - 1), float(h - 1)

        if self._drag_idx == 4 and len(self._drag_orig) == 4:
            s = self._scale()
            dx = (event.pos().x() - self._drag_start[0]) / s if s > 0 else 0.0
            dy = (event.pos().y() - self._drag_start[1]) / s if s > 0 else 0.0
            dx, dy = clamp_quad_move(self._drag_orig, max_x, max_y, dx, dy)
            self._pts = [(p[0] + dx, p[1] + dy) for p in self._drag_orig]
        elif self._drag_idx < 4:
            ix, iy = self.view_to_img(event.pos().x(), event.pos().y())
            ix += self._grab_dx
            iy += self._grab_dy
            self._pts[self._drag_idx] = (
                clamp(ix, 0.0, max_x),
                clamp(iy, 0.0, max_y),
            )

        self.quadChanged.emit()
        self.update()

    def mouseReleaseEvent(self, event):
        if self._panning:
            self._panning = False
            return
        if self._drag_idx >= 0:
            self._drag_idx = -1
            self.update()

    def mouseDoubleClickEvent(self, event):
        """双击：在 1x（整页留白）与"铺满整页"之间切换，方便看细部与角点。"""
        if self._image is None:
            return
        if self._zoom > 1.05:
            self.reset_zoom()
        else:
            self._set_zoom(self.cover_zoom(), event.pos())

    def keyPressEvent(self, event):
        if self._manual:
            if event.key() == Qt.Key_Escape:
                self.end_manual()
                return
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.manualConfirmed.emit()
                return
        super().keyPressEvent(event)

    def _start_pan(self, pos):
        if self._image is None:
            return
        self._panning = True
        self._pan_img = self.view_to_img(pos.x(), pos.y())
