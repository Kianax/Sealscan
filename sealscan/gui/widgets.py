# -*- coding: utf-8 -*-
"""通用界面控件：按钮、分隔线、区块标题、空态、Toast、快捷键速查表。

这些控件不含任何业务逻辑，只负责"长什么样 + 怎么交互"，
方便整套搬到别的窗口里复用。
"""

from PyQt5.QtCore import QEasingCurve, QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFontMetrics, QIcon, QPainter
from PyQt5.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from . import icons, theme


def with_shortcut(tip, shortcut):
    """把快捷键拼进 tooltip：'打开图片（Ctrl+O）'。"""
    if not shortcut:
        return tip or ""
    return "%s（%s）" % (tip, shortcut) if tip else shortcut


# --------------------------------------------------------------------- 按钮

class Button(QPushButton):
    """统一规格的文字按钮。

    variant: primary（主操作，实心强调色）/ secondary（默认，白底描边）
             ghost（无边框）/ danger（危险）/ list（列表行，左对齐）

    图标和文字由本类自行绘制：Qt 自带的 icon+text 间距只有 4px，中文挤在一起很难看，
    这里统一成 6px，并且把"图标 + 文字"作为整体居中（list 变体则左对齐）。
    """

    GAP = 6

    def __init__(self, text, icon=None, variant="secondary", height=44,
                 parent=None, tooltip=None, icon_size=24):
        super().__init__(text, parent)
        self._icon_name = icon
        self._icon_size = icon_size
        self._variant = variant
        self.setProperty("variant", variant)
        self.setFixedHeight(height)
        self.setCursor(Qt.PointingHandCursor)
        # 鼠标点击不抢焦点：画布始终能收到框选/快捷键相关的按键，
        # Tab 键仍然可以逐个聚焦按钮，键盘可达性不受影响。
        self.setFocusPolicy(Qt.TabFocus)
        if tooltip:
            self.setToolTip(tooltip)

    # -------------------------------------------------- 自绘
    def sizeHint(self):
        size = super().sizeHint()
        # 基类的 hint 只算了文字 + QSS 内边距，图标是自绘的，得自己补上，
        # 否则按钮会被压窄、文字画到框外。
        if self._icon_name:
            size.setWidth(size.width() + self._icon_size + self.GAP)
        return size

    def _colors(self):
        if not self.isEnabled():
            return theme.TEXT_DISABLED, theme.TEXT_DISABLED
        if self._variant == "primary":
            return "#FFFFFF", "#FFFFFF"
        if self._variant == "danger":
            return theme.DANGER, theme.DANGER
        return theme.TEXT_2, theme.TEXT

    def paintEvent(self, event):
        if not self._icon_name:
            super().paintEvent(event)
            return

        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        opt.icon = QIcon()            # 交给下面手绘
        opt.text = ""
        painter = QStylePainter(self)
        painter.drawControl(QStyle.CE_PushButton, opt)

        icon_color, text_color = self._colors()
        fm = self.fontMetrics()
        text_w = fm.horizontalAdvance(self.text()) if hasattr(fm, "horizontalAdvance") \
            else fm.width(self.text())
        icon_px = self._icon_size
        total = icon_px + self.GAP + text_w

        if self._variant == "list":
            x = 10
        else:
            x = max(10, int((self.width() - total) / 2))
        icon_y = int((self.height() - icon_px) / 2)
        icons.paint_icon(painter, self._icon_name,
                         QRectF(x, icon_y, icon_px, icon_px), icon_color, 1.6)

        painter.setPen(QColor(text_color))
        painter.setFont(self.font())
        painter.drawText(QRect(x + icon_px + self.GAP, 0,
                               text_w + 2, self.height()),
                         Qt.AlignVCenter | Qt.AlignLeft, self.text())


class IconButton(QPushButton):
    """纯图标按钮（32×32 或 28×28），必须有 tooltip。"""

    def __init__(self, name, tooltip, size=44, icon_size=24, variant="ghost",
                 parent=None, color_value=None, icon_width=1.6):
        super().__init__("", parent)
        self.setProperty("variant", variant)
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setIcon(icons.make_icon(name, color_value or theme.TEXT_2,
                                     icon_size, width_px=icon_width))
        self.setIconSize(QSize(icon_size, icon_size))
        self.setToolTip(tooltip)


class Separator(QFrame):
    """工具栏里的竖分隔线。"""

    def __init__(self, parent=None, height=28):
        super().__init__(parent)
        self.setFixedSize(1, height)
        self.setStyleSheet("background: %s; border: none;" % theme.BORDER)


# --------------------------------------------------------------------- 区块

class SectionHeader(QWidget):
    """区块标题行：标题 + 计数 + 右侧图标按钮。"""

    def __init__(self, title, count=None, buttons=(), parent=None):
        super().__init__(parent)
        h = QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)

        self.title = QLabel(title)
        self.title.setObjectName("SectionTitle")
        h.addWidget(self.title)

        self.count = QLabel("" if count is None else str(count))
        self.count.setObjectName("SectionCount")
        h.addWidget(self.count)
        h.addStretch(1)

        self.buttons = []
        for btn in buttons:
            h.addWidget(btn)
            self.buttons.append(btn)

    def set_count(self, n):
        self.count.setText(str(n))


class EmptyState(QWidget):
    """空态：图标 + 主文案 + 次文案，居中（列表为空时用）。"""

    def __init__(self, icon="image", title="", hint="", parent=None):
        super().__init__(parent)
        self._icon = icon
        self._title = title
        self._hint = hint
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def set_text(self, title, hint=""):
        self._title = title
        self._hint = hint
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        w, h = self.width(), self.height()
        top = max(16.0, h / 2.0 - 56)

        icons.paint_icon(p, self._icon, QRectF(w / 2.0 - 14, top, 28, 28),
                         theme.TEXT_DISABLED, 1.6)

        p.setPen(QColor(theme.TEXT_2))
        p.setFont(theme.font(theme.FONT_SIZE))
        p.drawText(QRectF(0, top + 42, w, 20), Qt.AlignHCenter, self._title)

        if self._hint:
            p.setPen(QColor(theme.TEXT_3))
            p.setFont(theme.font(theme.FONT_SIZE_SM))
            p.drawText(QRectF(12, top + 66, w - 24, 40),
                       Qt.AlignHCenter | Qt.TextWordWrap, self._hint)


# --------------------------------------------------------------------- Toast

class Toast(QWidget):
    """窗口内浮层提示：顶部居中，2.4 秒后淡出。不抢焦点、不吃鼠标。"""

    KIND_COLOR = {"info": "#1F2329", "success": "#067647", "error": "#B42318"}
    KIND_ICON = {"info": "check", "success": "check", "error": "alert"}

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)

        self._bg = QColor(self.KIND_COLOR["info"])
        self._icon_label = QLabel(self)
        self._icon_label.setFixedSize(16, 16)
        self._text = QLabel(self)
        self._text.setWordWrap(False)
        self._text.setStyleSheet(
            'color:#FFFFFF; font-family:"Microsoft YaHei"; font-size:14px;'
        )

        # 可选的动作按钮（如"打开位置"）：没有动作时整个 Toast 不吃鼠标。
        self._action = QPushButton(self)
        self._action.setObjectName("ToastAction")
        self._action.setCursor(Qt.PointingHandCursor)
        self._action.setFocusPolicy(Qt.NoFocus)
        self._action.setFixedHeight(38)
        self._action.setStyleSheet(
            'QPushButton#ToastAction { color:#FFFFFF;'
            ' font-family:"Microsoft YaHei"; font-size:14px; font-weight:600;'
            ' background:rgba(255,255,255,0.18); border:none; border-radius:8px;'
            ' padding:0 12px; }'
            'QPushButton#ToastAction:hover { background:rgba(255,255,255,0.32); }'
        )
        self._action.hide()
        self._action.clicked.connect(self._run_action)
        self._action_cb = None

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 9, 12, 9)
        lay.setSpacing(8)
        lay.addWidget(self._icon_label, 0, Qt.AlignVCenter)
        lay.addWidget(self._text, 1)
        lay.addWidget(self._action, 0, Qt.AlignVCenter)

        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)

        self._anim = QPropertyAnimation(self._effect, b"opacity", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)

        self.hide()
        if parent is not None:
            parent.installEventFilter(self)

    # -------------------------------------------------- 外观
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(self._bg)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)

    # -------------------------------------------------- 行为
    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == event.Resize and self.isVisible():
            self._reposition()
        return super().eventFilter(obj, event)

    def show_message(self, text, kind="info", msec=2400, action_text=None, action=None):
        self._bg = QColor(self.KIND_COLOR.get(kind, self.KIND_COLOR["info"]))
        self._icon_label.setPixmap(
            icons.make_icon(self.KIND_ICON.get(kind, "check"), "#FFFFFF", 16).pixmap(16, 16)
        )
        self._text.setText(text)

        has_action = bool(action_text and action)
        self._action_cb = action if has_action else None
        if has_action:
            self._action.setText(action_text)
            self._action.show()
        else:
            self._action.hide()
        # 有按钮时必须能接收鼠标；没有按钮就完全透明，不挡画布操作。
        self.setAttribute(Qt.WA_TransparentForMouseEvents, not has_action)

        fm = QFontMetrics(self._text.font())
        action_w = (self._action.sizeHint().width() + 8) if has_action else 0
        width = min(max(fm.boundingRect(text).width() + 64 + action_w, 220), 620)
        self._text.setWordWrap(width >= 560)
        self.setFixedWidth(width)
        self.adjustSize()

        self._reposition()
        self.raise_()
        self.show()

        self._anim.stop()
        try:
            self._anim.finished.disconnect()
        except TypeError:
            pass
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.start()
        self._timer.start(msec)

    def _run_action(self):
        callback = self._action_cb
        self._action_cb = None
        self._timer.stop()
        self._fade_out()
        if callback is not None:
            callback()

    def _reposition(self):
        parent = self.parentWidget()
        if parent is None:
            return
        x = int((parent.width() - self.width()) / 2)
        self.move(max(12, x), 68)

    def _fade_out(self):
        self._anim.stop()
        try:
            self._anim.finished.disconnect()
        except TypeError:
            pass
        self._anim.finished.connect(self.hide)
        self._anim.setStartValue(self._effect.opacity())
        self._anim.setEndValue(0.0)
        self._anim.start()


# --------------------------------------------------------------------- 快捷键表

class ShortcutSheet(QDialog):
    """F1：快捷键速查。"""

    GROUPS = [
        ("文件", [
            ("Ctrl + O", "打开图片"),
            ("Ctrl + S", "输出当前图片"),
            ("Ctrl + Shift + B", "批量处理"),
            ("Delete", "移除当前文件"),
        ]),
        ("处理", [
            ("Ctrl + E", "净化扫描"),
            ("Ctrl + D", "自动框选"),
            ("C", "手动框选 / 完成裁剪"),
            ("Enter", "完成框选"),
            ("Esc", "取消框选"),
        ]),
        ("编辑", [
            ("Ctrl + Z", "撤销"),
            ("Ctrl + Y", "重做"),
            ("Ctrl + R", "还原为原图"),
            ("R", "顺时针旋转 90°"),
        ]),
        ("视图", [
            ("Ctrl + 0", "适应窗口"),
            ("Ctrl + 1", "实际像素 100%"),
            ("Ctrl + + / -", "放大 / 缩小"),
            ("双击画布", "适应窗口 ↔ 铺满整页"),
        ]),
        ("浏览", [
            ("Ctrl + Tab", "下一张"),
            ("Ctrl + Shift + Tab", "上一张"),
            ("PageDown / PageUp", "下一张 / 上一张"),
            ("F1", "打开这张快捷键表"),
        ]),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("快捷键")
        self.setModal(True)
        self.setStyleSheet("QDialog { background: #FFFFFF; }")

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 16)
        root.setSpacing(10)

        head = QHBoxLayout()
        icon = QLabel(self)
        icon.setPixmap(icons.make_icon("keyboard", theme.TEXT, 20).pixmap(20, 20))
        head.addWidget(icon)
        title = QLabel("快捷键", self)
        title.setStyleSheet(
            'font-family:"Microsoft YaHei"; font-size:17px; font-weight:600; color:%s;'
            % theme.TEXT
        )
        head.addWidget(title)
        head.addStretch(1)
        root.addLayout(head)

        cols = QHBoxLayout()
        cols.setSpacing(36)
        cols.addWidget(self._column(self.GROUPS[:3]), 1)
        cols.addWidget(self._column(self.GROUPS[3:]), 1)
        root.addLayout(cols)
        root.addStretch(1)

        foot = QHBoxLayout()
        foot.addStretch(1)
        ok = Button("知道了", variant="primary", parent=self)
        ok.clicked.connect(self.accept)
        foot.addWidget(ok)
        root.addLayout(foot)

        self.adjustSize()

    def _column(self, groups):
        box = QWidget(self)
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(2)

        for group, rows in groups:
            label = QLabel(group, box)
            label.setStyleSheet(
                'font-family:"Microsoft YaHei"; font-size:12px; font-weight:600;'
                "color:%s; padding:10px 0 4px 0;" % theme.TEXT_3
            )
            v.addWidget(label)

            grid = QGridLayout()
            grid.setHorizontalSpacing(10)
            grid.setVerticalSpacing(6)
            grid.setColumnMinimumWidth(0, 132)
            for i, (key, desc) in enumerate(rows):
                grid.addWidget(self._key_chip(key, box), i, 0, Qt.AlignLeft)
                grid.addWidget(self._desc(desc, box), i, 1)
            v.addLayout(grid)
        v.addStretch(1)
        return box

    def _key_chip(self, text, parent):
        label = QLabel(text, parent)
        label.setStyleSheet(
            'font-family:"Microsoft YaHei"; font-size:12px; color:%s;'
            "background:#F3F5F9; border:1px solid #E6EAF0; border-radius:6px;"
            "padding:2px 8px;" % theme.TEXT_2
        )
        label.setAlignment(Qt.AlignCenter)
        return label

    def _desc(self, text, parent):
        label = QLabel(text, parent)
        label.setStyleSheet(
            'font-family:"Microsoft YaHei"; font-size:13px; color:%s;' % theme.TEXT
        )
        return label
