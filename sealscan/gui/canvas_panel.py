# -*- coding: utf-8 -*-
"""画布容器：把 PreviewWidget 包起来，叠一层悬浮控件。

    - 左下角「缩放胶囊」：− / 百分比 / +，点百分比弹出 适应窗口·适应宽度·100%
    - 框选模式下，底部浮出「取消 / 完成」操作条（Enter / Esc 同样有效），可拖动

画布本身仍然是 PreviewWidget（深色视口、缩放、框选都在里面），
这里只负责"悬浮控件的位置与显隐"，不掺业务判断。
"""

from PyQt5.QtCore import QPoint, QRect, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QWidget,
)

from . import icons, theme
from .preview import PreviewWidget
from .widgets import Button, IconButton


class ZoomPill(QFrame):
    """左下角缩放胶囊。"""

    zoomIn = pyqtSignal()
    zoomOut = pyqtSignal()
    fitPage = pyqtSignal()
    fitWidth = pyqtSignal()
    actual = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ZoomPill")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            "QFrame#ZoomPill { background: rgba(255,255,255,0.97);"
            " border: 1px solid #E4E8EE; border-radius: 10px; }"
        )

        h = QHBoxLayout(self)
        h.setContentsMargins(3, 3, 3, 3)
        h.setSpacing(0)

        self.btn_out = IconButton("minus", "缩小（Ctrl+-）", size=36, icon_size=20)
        self.btn_in = IconButton("plus", "放大（Ctrl++）", size=36, icon_size=20)
        self.label = QPushButton("—")
        self.label.setFixedSize(76, 36)
        self.label.setCursor(Qt.PointingHandCursor)
        self.label.setToolTip("缩放比例，点击切换")
        self.label.setStyleSheet(
            "QPushButton { border: none; background: transparent; border-radius: 6px;"
            ' font-family:"Microsoft YaHei"; font-size:14px; font-weight:600;'
            " color:#1F2329; padding:0; }"
            "QPushButton:hover { background:#EFF2F7; }"
            "QPushButton:pressed { background:#E4EAF3; }"
        )

        h.addWidget(self.btn_out)
        h.addWidget(self.label)
        h.addWidget(self.btn_in)

        self.btn_out.clicked.connect(self.zoomOut.emit)
        self.btn_in.clicked.connect(self.zoomIn.emit)
        self.label.clicked.connect(self._menu)

        theme.shadow(self, blur=20, dy=4, alpha=34)

    def set_percent(self, value):
        self.label.setText("%d%%" % round(value) if value > 0 else "—")

    def _menu(self):
        menu = QMenu(self)
        act_fit = menu.addAction(icons.make_icon("fit_page", theme.TEXT_2, 16),
                                 "适应窗口\tCtrl+0")
        act_width = menu.addAction(icons.make_icon("fit_width", theme.TEXT_2, 16),
                                   "适应宽度")
        act_100 = menu.addAction(icons.make_icon("actual", theme.TEXT_2, 16),
                                 "实际像素 100%\tCtrl+1")
        act_fit.triggered.connect(self.fitPage.emit)
        act_width.triggered.connect(self.fitWidth.emit)
        act_100.triggered.connect(self.actual.emit)
        menu.exec_(self.label.mapToGlobal(self.label.rect().bottomLeft()))


class CropBar(QFrame):
    """框选模式底部操作条。

    默认停在画布底部/不挡角点的位置；按住条上的空白处可以拖到任意位置，
    避免它挡住正在拖的角点。按钮区域仍然只响应点击，不会误拖。
    """

    confirmed = pyqtSignal()
    cancelled = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("CropBar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            "QFrame#CropBar { background: #FFFFFF; border: 1px solid #E4E8EE;"
            " border-radius: 12px; }"
            'QLabel { color:#5B6472; font-family:"Microsoft YaHei"; font-size:14px; }'
        )
        self.setCursor(Qt.OpenHandCursor)
        self.setMouseTracking(True)
        self.setToolTip("按住空白处可拖动操作条，避免挡住角点")

        self._drag_off = None
        self._user_moved = False

        h = QHBoxLayout(self)
        h.setContentsMargins(14, 6, 6, 6)
        h.setSpacing(10)

        tip = QLabel("拖四角 · Enter 确认")
        tip.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        h.addWidget(tip)

        self.btn_cancel = Button("取消", variant="ghost", height=42, parent=self)
        self.btn_ok = Button("完成", icon="check", variant="primary", height=42, parent=self)
        # ghost 的透明背景在部分 Windows 主题下会露出黑色原生底板，按下时
        # 在“取消”文字周围形成黑框；这里给它一层与操作条同色的实底，并
        # 关掉焦点，避免原生 focus 框。
        self.btn_cancel.setFocusPolicy(Qt.NoFocus)
        self.btn_cancel.setAutoDefault(False)
        self.btn_cancel.setDefault(False)
        self.btn_cancel.setStyleSheet(
            "QPushButton { background:#FFFFFF; border:1px solid transparent;"
            " border-radius:10px; color:#3C434D; padding:0 8px; }"
            "QPushButton:hover { background:#F0F3F8; }"
            "QPushButton:pressed { background:#E4EAF3; }"
        )
        self.btn_ok.setFocusPolicy(Qt.NoFocus)
        self.btn_ok.setAutoDefault(False)
        self.btn_ok.setDefault(False)
        h.addWidget(self.btn_cancel)
        h.addWidget(self.btn_ok)

        self.btn_cancel.clicked.connect(self.cancelled.emit)
        self.btn_ok.clicked.connect(self.confirmed.emit)

        theme.shadow(self, blur=26, dy=6, alpha=46)

    # -------------------------------------------------- 拖动
    def is_user_positioned(self):
        return self._user_moved

    def reset_position(self):
        """每次进入框选时回到默认位置（底部居中由 CanvasPanel 负责）。"""
        self._user_moved = False
        self._drag_off = None
        self.setCursor(Qt.OpenHandCursor)

    def clamp_into_parent(self):
        parent = self.parentWidget()
        if parent is None:
            return
        x = max(8, min(self.x(), parent.width() - self.width() - 8))
        y = max(8, min(self.y(), parent.height() - self.height() - 8))
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_off = (event.pos().x(), event.pos().y())
            self._user_moved = True
            self.setCursor(Qt.ClosedHandCursor)
            self.raise_()
            event.accept()
            return
        super(CropBar, self).mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_off is None:
            super(CropBar, self).mouseMoveEvent(event)
            return
        parent = self.parentWidget()
        if parent is None:
            return
        target = self.pos() + (event.pos() - QPoint(*self._drag_off))
        target.setX(max(8, min(target.x(), parent.width() - self.width() - 8)))
        target.setY(max(8, min(target.y(), parent.height() - self.height() - 8)))
        self.move(target)
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag_off is not None:
            self._drag_off = None
            self.setCursor(Qt.OpenHandCursor)
            event.accept()
            return
        super(CropBar, self).mouseReleaseEvent(event)


class CanvasPanel(QWidget):
    """画布 + 悬浮控件。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("CanvasHost")

        self.preview = PreviewWidget(self)
        self.preview.set_page_label_visible(False)

        self.zoom = ZoomPill(self)
        self.zoom.set_percent(0)

        self.crop_bar = CropBar(self)
        self.crop_bar.setVisible(False)

        # 连接
        self.zoom.zoomIn.connect(lambda: self.preview.zoom_by(1.25))
        self.zoom.zoomOut.connect(lambda: self.preview.zoom_by(1 / 1.25))
        self.zoom.fitPage.connect(self.preview.zoom_to_fit)
        self.zoom.fitWidth.connect(self.preview.zoom_to_width)
        self.zoom.actual.connect(self.preview.zoom_to_actual)
        self.preview.zoomChanged.connect(self._on_zoom)

        self.crop_bar.confirmed.connect(self.preview.manualConfirmed.emit)
        self.crop_bar.cancelled.connect(self._cancel_crop)
        self.preview.manualStarted.connect(self.begin_crop)
        self.preview.manualEnded.connect(self.end_crop)
        self.preview.manualFinished.connect(self.end_crop)

    # -------------------------------------------------- 显隐
    def _on_zoom(self, percent):
        self.zoom.set_percent(percent)

    def set_has_image(self, has_image):
        if not self.crop_bar.isVisible():
            self.zoom.setVisible(True)

    def begin_crop(self):
        self.crop_bar.reset_position()
        self.crop_bar.setVisible(True)
        self.crop_bar.raise_()
        self.zoom.setVisible(False)
        self._layout_overlays()

    def end_crop(self):
        self.crop_bar.setVisible(False)
        self.zoom.setVisible(True)
        self._layout_overlays()

    def _cancel_crop(self):
        self.preview.end_manual()

    # -------------------------------------------------- 布局
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.preview.setGeometry(self.rect())
        self._layout_overlays()

    def _place_crop_bar_default(self, margin):
        """默认把操作条放在不挡四角手柄的位置。

        先试底部居中；如果会盖住底角，再试"贴着底角上方"、顶部居中、
        顶角下方，最后试左右侧。常见"纸面顶满画布"的照片不会一进框选
        就挡住下排角点；都不行时仍停在底部，用户可拖走。
        """
        w = self.crop_bar.width()
        h = self.crop_bar.height()
        x = int((self.width() - w) / 2)
        bottom = self.height() - margin - h
        top = margin

        handles = []
        if self.preview.is_manual():
            for px, py in self.preview.manual_points():
                vx, vy = self.preview.img_to_view(px, py)
                handles.append(self.preview.mapTo(self, QPoint(int(round(vx)), int(round(vy)))))

        def clear_of_handles(cx, cy):
            probe = QRect(cx, cy, w, h).adjusted(-10, -10, 10, 10)
            return not any(probe.contains(pt) for pt in handles)

        lower = sorted(pt.y() for pt in handles if pt.y() > self.height() / 2.0)
        upper = sorted(pt.y() for pt in handles if pt.y() <= self.height() / 2.0)
        candidates = [(x, bottom), (x, top)]
        if lower:
            candidates.append((x, lower[0] - h - 14))
        if upper:
            candidates.append((x, upper[-1] + 14))
        candidates += [(x, int((self.height() - h) / 2)),
                       (margin, int((self.height() - h) / 2)),
                       (self.width() - margin - w, int((self.height() - h) / 2))]

        chosen = None
        for cx, cy in candidates:
            cy = max(8, min(cy, self.height() - h - 8))
            if clear_of_handles(cx, cy):
                chosen = (cx, cy)
                break
        if chosen is None:
            chosen = (x, bottom)
        self.crop_bar.move(chosen[0], chosen[1])

    def _layout_overlays(self):
        margin = 20

        self.zoom.adjustSize()
        self.zoom.move(margin, self.height() - margin - self.zoom.height())

        self.crop_bar.adjustSize()
        if self.crop_bar.is_user_positioned():
            self.crop_bar.clamp_into_parent()
        else:
            self._place_crop_bar_default(margin)
