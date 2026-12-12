# -*- coding: utf-8 -*-
"""设计令牌（design tokens）与全局样式。

只放"长什么样"的定义，不放任何业务逻辑：
    - 颜色、字号、圆角、间距统一从这里取，改主题只动这一个文件；
    - `apply()` 在 QApplication 建好后调用一次，设置字体、调色板与全局 QSS；
    - 其他界面模块通过常量引用颜色（自绘控件要 QColor，不能只靠 QSS）。
"""

from PyQt5.QtGui import QColor, QFont, QPalette
from PyQt5.QtWidgets import QGraphicsDropShadowEffect

# --------------------------------------------------------------------- 颜色

BG = "#F5F7FA"            # 窗口底色
SURFACE = "#FFFFFF"       # 面板 / 卡片
CANVAS = "#32363C"        # 预览画布（深灰，图片直接落在上面）
BORDER = "#E4E8EE"        # 细分隔线
BORDER_STRONG = "#D3D9E2"  # 控件描边
TEXT = "#1F2329"          # 主文字
TEXT_2 = "#5B6472"        # 次要文字
TEXT_3 = "#8B93A1"        # 弱化文字 / 占位
TEXT_DISABLED = "#AEB5C0"

ACCENT = "#2563EB"        # 品牌强调色
ACCENT_HOVER = "#1D4ED8"
ACCENT_PRESS = "#1A44C2"
ACCENT_SOFT = "#EAF0FF"   # 选中底 / 浅色强调
ACCENT_SOFT_2 = "#F3F7FF"

DANGER = "#D92D20"
DANGER_SOFT = "#FEF3F2"
SUCCESS = "#12B76A"
SUCCESS_SOFT = "#ECFDF3"
WARNING = "#F79009"

# --------------------------------------------------------------------- 尺寸

RADIUS = 8
RADIUS_SM = 6
RADIUS_LG = 12

APP_BAR_H = 64
STATUS_H = 30
SIDEBAR_W = 320
ROW_H = 64

SPACE_1 = 4
SPACE_2 = 8
SPACE_3 = 12
SPACE_4 = 16
SPACE_5 = 24

# --------------------------------------------------------------------- 字体

FONT_FAMILY = "Microsoft YaHei"
FONT_SIZE = 14        # 正文 px
FONT_SIZE_SM = 12     # 辅助 px
FONT_SIZE_LG = 14     # 区块标题 px
FONT_SIZE_TITLE = 16  # 应用标题 px


def font(size=FONT_SIZE, bold=False, family=FONT_FAMILY):
    """构造 QFont（自绘控件用；QSS 控件直接用样式表）。"""
    f = QFont(family)
    f.setPixelSize(size)
    f.setBold(bold)
    return f


def color(value, alpha=None):
    """'#RRGGBB' -> QColor，可加透明度（0-255）。"""
    c = QColor(value)
    if alpha is not None:
        c.setAlpha(alpha)
    return c


# --------------------------------------------------------------------- 阴影

def shadow(widget, blur=24, dy=6, alpha=38, color_value="#101828"):
    """给悬浮控件加一层柔和投影（卡片、胶囊、Toast 用）。"""
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, dy)
    effect.setColor(color(color_value, alpha))
    widget.setGraphicsEffect(effect)
    return effect


# --------------------------------------------------------------------- QSS

STYLE = """
QWidget {
    font-family: "Microsoft YaHei";
    font-size: 14px;
    color: #1F2329;
}
QMainWindow, QWidget#Root { background: #F5F7FA; }

/* ---------------------------------------------------------- 应用栏 */
QFrame#AppBar {
    background: #FFFFFF;
    border-bottom: 1px solid #E4E8EE;
}
QLabel#AppTitle {
    font-size: 16px;
    font-weight: 600;
    color: #1F2329;
}
QLabel#AppMeta {
    font-size: 13px;
    color: #8B93A1;
}
QLabel#AppFile {
    font-size: 14px;
    color: #5B6472;
}

/* ---------------------------------------------------------- 侧栏 */
QFrame#Sidebar {
    background: #FFFFFF;
    border-right: 1px solid #E4E8EE;
}
QFrame#SideSection {
    background: #FFFFFF;
    border-top: 1px solid #EEF1F5;
}
QLabel#SectionTitle {
    font-size: 14px;
    font-weight: 600;
    color: #1F2329;
}
QLabel#SectionCount {
    font-size: 12px;
    color: #8B93A1;
}
QLabel#SectionHint {
    font-size: 12px;
    color: #8B93A1;
}
/* 自动框选 + 裁剪规格箭头：视觉上拼成一个 split button */
QPushButton#CropMain {
    border-top-right-radius: 0;
    border-bottom-right-radius: 0;
    border-right: none;
}
QPushButton#CropMain:disabled {
    background: #F7F8FA;
    border-color: #E7EBF0;
    color: #AEB5C0;
}
QPushButton#CropModeArrow {
    background: #FFFFFF;
    border: 1px solid #D3D9E2;
    border-top-left-radius: 0;
    border-bottom-left-radius: 0;
    border-top-right-radius: 10px;
    border-bottom-right-radius: 10px;
    padding: 0;
}
QPushButton#CropModeArrow:hover {
    background: #F4F7FC;
    border-color: #B9C6DC;
}
QPushButton#CropModeArrow:pressed {
    background: #EAF0FF;
    border-color: #2563EB;
}
QPushButton#CropModeArrow:focus {
    border-color: #93B4F5;
}

/* ---------------------------------------------------------- 按钮 */
QPushButton {
    font-family: "Microsoft YaHei";
    font-size: 14px;
    border-radius: 10px;
    padding: 0 8px;
    background: transparent;
    border: 1px solid transparent;
    color: #1F2329;
}
QPushButton[variant="secondary"] {
    background: #FFFFFF;
    border: 1px solid #D3D9E2;
    color: #1F2329;
}
QPushButton[variant="secondary"]:hover {
    background: #F4F7FC;
    border-color: #B9C6DC;
}
QPushButton[variant="secondary"]:pressed {
    background: #EAF0FF;
    border-color: #2563EB;
}
QPushButton[variant="secondary"]:disabled {
    background: #F7F8FA;
    border-color: #E7EBF0;
    color: #AEB5C0;
}
QPushButton[variant="primary"] {
    background: #2563EB;
    border: 1px solid #2563EB;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton[variant="primary"]:hover { background: #1D4ED8; border-color: #1D4ED8; }
QPushButton[variant="primary"]:pressed { background: #1A44C2; border-color: #1A44C2; }
QPushButton[variant="primary"]:disabled {
    background: #E7EDF9;
    border-color: #DCE4F3;
    color: #A9B4C7;
}
QPushButton[variant="ghost"] {
    background: transparent;
    border: 1px solid transparent;
    color: #3C434D;
}
QPushButton[variant="ghost"]:hover { background: #F0F3F8; }
QPushButton[variant="ghost"]:pressed { background: #E4EAF3; }
QPushButton[variant="ghost"]:disabled { color: #C1C7D0; background: transparent; }
QPushButton[variant="danger"] {
    background: transparent;
    border: 1px solid transparent;
    color: #D92D20;
}
QPushButton[variant="danger"]:hover { background: #FEF3F2; }
QPushButton[variant="list"] {
    background: transparent;
    border: 1px solid transparent;
    color: #3C434D;
    text-align: left;
    padding: 0 10px;
    border-radius: 8px;
}
QPushButton[variant="list"]:hover { background: #F1F4F9; }
QPushButton[variant="list"]:pressed { background: #E7EDF8; }
/* 键盘焦点：不能像旧版那样直接抹掉，否则纯键盘操作完全看不到位置 */
QPushButton:focus { border-color: #93B4F5; }
QPushButton[variant="primary"]:focus { border-color: #1A44C2; }

/* ---------------------------------------------------------- 列表 */
QListWidget {
    background: transparent;
    border: none;
    outline: none;
}
QListWidget::item { border: none; }

/* ---------------------------------------------------------- 滚动条 */
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px 2px 2px 0;
}
QScrollBar::handle:vertical {
    background: #C9D1DC;
    border-radius: 3px;
    min-height: 32px;
}
QScrollBar::handle:vertical:hover { background: #AEB9C8; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 0 2px 2px 2px;
}
QScrollBar::handle:horizontal {
    background: #C9D1DC;
    border-radius: 3px;
    min-width: 32px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }

/* ---------------------------------------------------------- 状态栏 */
QStatusBar#StatusBar {
    background: #FFFFFF;
    border-top: 1px solid #E4E8EE;
    color: #5B6472;
    font-size: 12px;
}
QStatusBar#StatusBar::item { border: none; }
QLabel#StatusInfo {
    color: #8B93A1;
    font-size: 12px;
    padding-right: 12px;
}

/* ---------------------------------------------------------- 菜单 / 提示 */
QMenu {
    background: #FFFFFF;
    border: 1px solid #E4E8EE;
    border-radius: 10px;
    padding: 6px;
}
QMenu::item {
    padding: 8px 22px 8px 12px;
    border-radius: 6px;
    color: #1F2329;
}
QMenu::item:selected { background: #EAF0FF; color: #1D4ED8; }
QMenu::item:disabled { color: #AEB5C0; }
QMenu::separator { height: 1px; background: #EEF1F5; margin: 6px 8px; }

QToolTip {
    background: #1F2329;
    color: #FFFFFF;
    border: none;
    padding: 6px 9px;
    font-size: 12px;
}
"""


def apply(app):
    """全局应用主题（字体 / 调色板 / QSS）。"""
    app.setFont(font(FONT_SIZE))

    pal = QPalette()
    pal.setColor(QPalette.Window, color(BG))
    pal.setColor(QPalette.Base, color(SURFACE))
    pal.setColor(QPalette.AlternateBase, color(BG))
    pal.setColor(QPalette.Text, color(TEXT))
    pal.setColor(QPalette.WindowText, color(TEXT))
    pal.setColor(QPalette.Button, color(SURFACE))
    pal.setColor(QPalette.ButtonText, color(TEXT))
    pal.setColor(QPalette.Highlight, color(ACCENT))
    pal.setColor(QPalette.HighlightedText, color("#FFFFFF"))
    pal.setColor(QPalette.Disabled, QPalette.Text, color(TEXT_DISABLED))
    pal.setColor(QPalette.Disabled, QPalette.ButtonText, color(TEXT_DISABLED))
    app.setPalette(pal)

    app.setStyleSheet(STYLE)
