# -*- coding: utf-8 -*-
"""线性图标：用 QPainter 在 24×24 网格上画出来，不依赖任何图片资源。

为什么不用 SVG / 图标字体：
    - 打包目标包含 Win7，少一个 QtSvg 依赖就少一类"找不到 DLL"的故障；
    - 图标字体（Segoe MDL2 / Fluent Icons）在 Win7 上不存在；
    - 手绘路径在任意 DPI 下都锐利，颜色也能跟主题走。

用法：
    make_icon("save", theme.TEXT_2, 18)   -> QIcon（内部按 2x 渲染，高分屏不虚）
    paint_icon(painter, "scan", rect, "#fff", 1.7)   # 自绘控件里直接用
"""

import math

from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)

from . import theme

# --------------------------------------------------------------------- 基础


def _pen(color_value, width_px, scale):
    pen = QPen(QColor(color_value))
    pen.setWidthF(max(width_px / scale, 0.6))
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def _head(p, tip, direction, size=4.6, spread=32):
    """在 tip 处画实心三角箭头，direction 是箭头指向（度，0=右，顺时针）。

    早期版本用两根细线拼箭头，缩到 16~18px 后基本看不清，改成实心三角形。
    """
    back = math.radians(direction + 180.0)
    pts = [QPointF(tip)]
    for delta in (spread, -spread):
        a = back + math.radians(delta)
        pts.append(QPointF(tip.x() + size * math.cos(a),
                           tip.y() + size * math.sin(a)))
    color = p.pen().color()
    p.save()
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(color))
    p.drawPolygon(QPolygonF(pts))
    p.restore()


def _poly(p, pts):
    p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in pts]))


def _path(cmds):
    path = QPainterPath()
    for cmd in cmds:
        kind = cmd[0]
        if kind == "M":
            path.moveTo(*cmd[1:])
        elif kind == "L":
            path.lineTo(*cmd[1:])
        elif kind == "Q":
            path.quadTo(*cmd[1:])
        elif kind == "C":
            path.cubicTo(*cmd[1:])
        elif kind == "Z":
            path.closeSubpath()
    return path


# --------------------------------------------------------------------- 图标

def _i_open(p):
    p.drawPath(_path([
        ("M", 3.0, 8.4), ("L", 8.8, 8.4), ("L", 10.8, 5.8), ("L", 19.2, 5.8),
        ("Q", 21.0, 5.8, 21.0, 7.6), ("L", 21.0, 17.6),
        ("Q", 21.0, 19.4, 19.2, 19.4), ("L", 4.8, 19.4),
        ("Q", 3.0, 19.4, 3.0, 17.6), ("Z",),
    ]))
    p.drawLine(QPointF(3.4, 11.6), QPointF(20.6, 11.6))


def _i_save(p):
    p.drawLine(QPointF(12, 4.2), QPointF(12, 14.0))
    _poly(p, [(8.3, 10.3), (12, 14.1), (15.7, 10.3)])
    _poly(p, [(5.0, 16.8), (5.0, 19.6), (19.0, 19.6), (19.0, 16.8)])


def _i_export(p):
    p.drawLine(QPointF(12, 15.4), QPointF(12, 4.4))
    _poly(p, [(8.3, 8.2), (12, 4.4), (15.7, 8.2)])
    _poly(p, [(5.0, 16.2), (5.0, 19.6), (19.0, 19.6), (19.0, 16.2)])


def _undo_arrow(p, mirror=False):
    """撤销箭头：左侧一个回钩箭头，右侧一条向下弯的尾巴。"""
    if mirror:
        p.translate(24, 0)
        p.scale(-1, 1)
    p.drawPolyline(QPolygonF([QPointF(9.2, 4.4), QPointF(4.2, 9.4), QPointF(9.2, 14.4)]))
    p.drawPath(_path([
        ("M", 4.2, 9.4), ("L", 13.6, 9.4),
        ("C", 17.2, 9.4, 19.4, 11.8, 19.4, 14.9),
        ("C", 19.4, 18.0, 17.2, 20.2, 13.6, 20.2),
        ("L", 11.2, 20.2),
    ]))


def _i_undo(p):
    _undo_arrow(p, mirror=False)


def _i_redo(p):
    _undo_arrow(p, mirror=True)


def _i_scan(p):
    p.drawPath(_path([
        ("M", 3.2, 8.0), ("L", 3.2, 4.8), ("Q", 3.2, 3.6, 4.4, 3.6), ("L", 8.0, 3.6),
    ]))
    p.drawPath(_path([
        ("M", 16.0, 3.6), ("L", 19.6, 3.6), ("Q", 20.8, 3.6, 20.8, 4.8), ("L", 20.8, 8.0),
    ]))
    p.drawPath(_path([
        ("M", 20.8, 16.0), ("L", 20.8, 19.2), ("Q", 20.8, 20.4, 19.6, 20.4), ("L", 16.0, 20.4),
    ]))
    p.drawPath(_path([
        ("M", 8.0, 20.4), ("L", 4.4, 20.4), ("Q", 3.2, 20.4, 3.2, 19.2), ("L", 3.2, 16.0),
    ]))
    for x0, x1 in ((5.2, 8.6), (10.4, 13.6), (15.4, 18.8)):
        p.drawLine(QPointF(x0, 12), QPointF(x1, 12))


def _i_crop(p):
    _poly(p, [(7.0, 2.6), (7.0, 17.0), (21.4, 17.0)])
    _poly(p, [(2.6, 7.0), (17.0, 7.0), (17.0, 21.4)])


def _i_rotate(p):
    """顺时针旋转：圆环 + 顶部向右的实心箭头。"""
    rect = QRectF(4.6, 4.6, 14.8, 14.8)
    p.drawArc(rect, 40 * 16, -300 * 16)
    cx, cy, r = 12.0, 12.0, 7.4
    a = math.radians(100)
    tip = QPointF(cx + r * math.cos(a), cy - r * math.sin(a))
    _head(p, tip, 10, size=4.2)


def _i_wand(p):
    star = QPolygonF([
        QPointF(10.5, 3.4), QPointF(12.1, 9.1), QPointF(17.8, 10.7),
        QPointF(12.1, 12.3), QPointF(10.5, 18.0), QPointF(8.9, 12.3),
        QPointF(3.2, 10.7), QPointF(8.9, 9.1),
    ])
    p.drawPolygon(star)
    p.drawLine(QPointF(17.4, 15.6), QPointF(20.6, 18.8))
    p.drawLine(QPointF(18.2, 2.8), QPointF(18.2, 5.4))
    p.drawLine(QPointF(16.9, 4.1), QPointF(19.5, 4.1))


def _i_zoom_in(p):
    p.drawEllipse(QPointF(10.6, 10.6), 6.2, 6.2)
    p.drawLine(QPointF(15.2, 15.2), QPointF(20.6, 20.6))
    p.drawLine(QPointF(10.6, 7.6), QPointF(10.6, 13.6))
    p.drawLine(QPointF(7.6, 10.6), QPointF(13.6, 10.6))


def _i_zoom_out(p):
    p.drawEllipse(QPointF(10.6, 10.6), 6.2, 6.2)
    p.drawLine(QPointF(15.2, 15.2), QPointF(20.6, 20.6))
    p.drawLine(QPointF(7.6, 10.6), QPointF(13.6, 10.6))


def _i_fit_page(p):
    p.drawRoundedRect(QRectF(5.6, 3.6, 12.8, 16.8), 2.0, 2.0)
    p.drawLine(QPointF(8.8, 12), QPointF(15.2, 12))
    _poly(p, [(10.6, 9.8), (8.4, 12), (10.6, 14.2)])
    _poly(p, [(13.4, 9.8), (15.6, 12), (13.4, 14.2)])


def _i_fit_width(p):
    p.drawLine(QPointF(4.4, 5.2), QPointF(4.4, 18.8))
    p.drawLine(QPointF(19.6, 5.2), QPointF(19.6, 18.8))
    p.drawLine(QPointF(7.6, 12), QPointF(16.4, 12))
    _poly(p, [(9.2, 9.6), (6.8, 12), (9.2, 14.4)])
    _poly(p, [(14.8, 9.6), (17.2, 12), (14.8, 14.4)])


def _i_actual(p):
    f = p.font()
    f.setPixelSize(9)
    f.setBold(True)
    p.setFont(f)
    p.drawText(QRectF(1, 1, 22, 22), Qt.AlignCenter, "1:1")


def _i_trash(p):
    p.drawLine(QPointF(3.8, 6.8), QPointF(20.2, 6.8))
    _poly(p, [(9.4, 6.8), (9.4, 4.2), (14.6, 4.2), (14.6, 6.8)])
    p.drawPath(_path([
        ("M", 6.0, 6.8), ("L", 6.0, 19.2), ("Q", 6.0, 20.6, 7.4, 20.6),
        ("L", 16.6, 20.6), ("Q", 18.0, 20.6, 18.0, 19.2), ("L", 18.0, 6.8),
    ]))
    p.drawLine(QPointF(10.0, 10.4), QPointF(10.0, 17.0))
    p.drawLine(QPointF(14.0, 10.4), QPointF(14.0, 17.0))


def _i_close(p):
    p.drawLine(QPointF(6.2, 6.2), QPointF(17.8, 17.8))
    p.drawLine(QPointF(17.8, 6.2), QPointF(6.2, 17.8))


def _i_check(p):
    _poly(p, [(5.0, 12.6), (10.0, 17.4), (19.2, 6.8)])


def _i_alert(p):
    p.drawPath(_path([
        ("M", 12.0, 3.8), ("L", 21.4, 19.8), ("L", 2.6, 19.8), ("Z",),
    ]))
    p.drawLine(QPointF(12.0, 9.4), QPointF(12.0, 13.8))
    p.setBrush(p.pen().color())
    p.setPen(Qt.NoPen)
    p.drawEllipse(QPointF(12.0, 16.8), 0.9, 0.9)


def _i_keyboard(p):
    p.drawRoundedRect(QRectF(2.6, 6.4, 18.8, 11.2), 2.0, 2.0)
    stroke = QPen(p.pen())
    fill = stroke.color()
    p.setPen(Qt.NoPen)
    p.setBrush(fill)
    for x in (6.4, 9.6, 12.8, 16.0):
        p.drawEllipse(QPointF(x, 10.2), 0.85, 0.85)
    # 空格键用一条短横
    p.setBrush(Qt.NoBrush)
    p.setPen(stroke)
    p.drawLine(QPointF(8.2, 14.4), QPointF(15.8, 14.4))


def _i_chevron_down(p):
    _poly(p, [(7.0, 10.0), (12.0, 15.0), (17.0, 10.0)])


def _i_more(p):
    color = p.pen().color()
    p.save()
    p.setBrush(QBrush(color))
    p.setPen(Qt.NoPen)
    for x in (5.4, 12.0, 18.6):
        p.drawEllipse(QPointF(x, 12.0), 1.9, 1.9)
    p.restore()


def _i_copy(p):
    p.drawRoundedRect(QRectF(8.6, 3.4, 11.6, 14.6), 2.0, 2.0)
    p.drawPath(_path([
        ("M", 6.4, 7.0), ("L", 5.2, 7.0), ("Q", 4.0, 7.0, 4.0, 8.2),
        ("L", 4.0, 19.2), ("Q", 4.0, 20.4, 5.2, 20.4),
        ("L", 14.6, 20.4), ("Q", 15.8, 20.4, 15.8, 19.2), ("L", 15.8, 18.0),
    ]))


def _i_image(p):
    p.drawPath(_path([
        ("M", 5.6, 3.6), ("L", 14.2, 3.6), ("L", 19.0, 8.4),
        ("L", 19.0, 20.4), ("L", 5.6, 20.4), ("Z",),
    ]))
    _poly(p, [(14.2, 3.6), (14.2, 8.4), (19.0, 8.4)])
    p.drawEllipse(QPointF(9.4, 12.2), 1.2, 1.2)
    _poly(p, [(6.8, 18.4), (10.6, 14.3), (13.0, 16.6), (15.0, 14.6), (18.0, 18.4)])


def _i_plus(p):
    p.drawLine(QPointF(12, 6), QPointF(12, 18))
    p.drawLine(QPointF(6, 12), QPointF(18, 12))


def _i_minus(p):
    p.drawLine(QPointF(6, 12), QPointF(18, 12))


def _i_menu(p):
    for y in (7.0, 12.0, 17.0):
        p.drawLine(QPointF(4.4, y), QPointF(19.6, y))


_ICONS = {
    "open": _i_open,
    "save": _i_save,
    "export": _i_export,
    "undo": _i_undo,
    "redo": _i_redo,
    "scan": _i_scan,
    "crop": _i_crop,
    "rotate": _i_rotate,
    "wand": _i_wand,
    "zoom_in": _i_zoom_in,
    "zoom_out": _i_zoom_out,
    "fit_page": _i_fit_page,
    "fit_width": _i_fit_width,
    "actual": _i_actual,
    "trash": _i_trash,
    "close": _i_close,
    "check": _i_check,
    "alert": _i_alert,
    "keyboard": _i_keyboard,
    "chevron_down": _i_chevron_down,
    "more": _i_more,
    "copy": _i_copy,
    "image": _i_image,
    "plus": _i_plus,
    "minus": _i_minus,
    "menu": _i_menu,
}


# --------------------------------------------------------------------- 对外

def paint_icon(painter, name, rect, color_value=theme.TEXT_2, width_px=1.6):
    """把图标画进 rect（正方形，单位是设备像素）。"""
    fn = _ICONS.get(name)
    if fn is None:
        return
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    scale = max(rect.width(), 1.0) / 24.0
    painter.translate(rect.x(), rect.y())
    painter.scale(scale, scale)
    painter.setPen(_pen(color_value, width_px, scale))
    painter.setBrush(Qt.NoBrush)
    fn(painter)
    painter.restore()


_cache = {}


def make_icon(name, color_value=theme.TEXT_2, size=18, dpr=2, width_px=1.6):
    """生成 QIcon（按 dpr 倍渲染，高分屏不虚）。"""
    key = (name, color_value, size, dpr, width_px)
    if key in _cache:
        return _cache[key]

    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    paint_icon(p, name, QRectF(0, 0, size * dpr, size * dpr), color_value, width_px * dpr)
    p.end()
    pm.setDevicePixelRatio(dpr)

    icon = QIcon(pm)
    _cache[key] = icon
    return icon


def app_pixmap(size=64):
    """应用图标 / 应用栏 logo：圆角蓝底 + 白色扫描取景框。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)

    s = float(size)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(theme.ACCENT))
    p.drawRoundedRect(QRectF(0.5, 0.5, s - 1, s - 1), s * 0.24, s * 0.24)

    pad = s * 0.22
    inner = QRectF(pad, pad, s - 2 * pad, s - 2 * pad)
    p.setPen(_pen("#FFFFFF", s * 0.075, 1.0))
    p.setBrush(Qt.NoBrush)
    p.save()
    p.translate(inner.x(), inner.y())
    k = inner.width() / 24.0
    p.scale(k, k)
    _i_scan(p)
    p.restore()
    p.end()
    return pm


def app_icon():
    icon = QIcon()
    for s in (16, 32, 48, 64, 128):
        icon.addPixmap(app_pixmap(s))
    return icon
