# -*- coding: utf-8 -*-
"""文件列表面板：缩略图 + 文件名 + 元信息 + 右键菜单 + 拖放导入 + Delete 删除。

对外只暴露语义化信号，不碰 MainWindow 的内部状态：
    currentChanged(row)   选中某一行
    removeRequested(row)  请求移除某一行（真正删不删由上层决定）
    clearRequested()      请求清空
    addRequested()        点击了"添加"
    filesDropped(paths)   拖进来的一批文件

缩略图在后台线程池里解码（core.thumbs），完成后回主线程转 QPixmap。
"""

import os
import subprocess
import sys

import numpy as np
from PyQt5.QtCore import QObject, QRect, QRectF, QRunnable, QSize, Qt, QThreadPool, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QListWidget,
    QListWidgetItem,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from ..core.image_io import FORMAT_LABEL
from ..core.thumbs import image_size, load_thumbnail
from . import icons, theme
from .widgets import EmptyState, IconButton, SectionHeader

PATH_ROLE = Qt.UserRole + 1
THUMB_ROLE = Qt.UserRole + 2
META_ROLE = Qt.UserRole + 3
STATE_ROLE = Qt.UserRole + 4        # "" / "error"
PROCESSED_ROLE = Qt.UserRole + 5    # 是否已裁剪/滤镜（缩略图角标）

THUMB_W, THUMB_H = 40, 48
ROW_H = theme.ROW_H


def _human_size(path):
    try:
        size = os.path.getsize(path)
    except OSError:
        return ""
    if size < 1024:
        return "%d B" % size
    if size < 1024 * 1024:
        return "%.0f KB" % (size / 1024.0)
    return "%.1f MB" % (size / 1048576.0)


def _file_meta(path):
    ext = os.path.splitext(path)[1].lower().lstrip(".").upper()
    size = _human_size(path)
    return " · ".join(x for x in (ext, size) if x)


# --------------------------------------------------------------------- 缩略图

class _ThumbSignals(QObject):
    done = pyqtSignal(str, object)


class _ThumbTask(QRunnable):
    def __init__(self, path, signals):
        super().__init__()
        self.path = path
        self.signals = signals
        self.setAutoDelete(True)

    def run(self):
        try:
            arr = load_thumbnail(self.path, THUMB_W * 2, THUMB_H * 2)
        except Exception:  # noqa: BLE001  坏图直接给空，列表照常显示
            arr = None
        self.signals.done.emit(self.path, arr)


# --------------------------------------------------------------------- 委托

class FileItemDelegate(QStyledItemDelegate):
    """一行：缩略图卡片 + 文件名 + 元信息，选中/悬停有圆角底色。"""

    def sizeHint(self, option, index):
        return QSize(0, ROW_H)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)

        rect = option.rect
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)

        bg = QColor(theme.ACCENT_SOFT) if selected else (
            QColor("#F4F6FA") if hovered else QColor(0, 0, 0, 0)
        )
        if bg.alpha() > 0:
            painter.setPen(Qt.NoPen)
            painter.setBrush(bg)
            painter.drawRoundedRect(rect.adjusted(8, 2, -8, -2), 8, 8)

        # 缩略图卡片
        card = rect.adjusted(12, 8, 0, -8)
        card.setWidth(THUMB_W)
        card.setHeight(THUMB_H)
        painter.setPen(QColor(theme.BORDER))
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawRoundedRect(card, 6, 6)

        thumb = index.data(THUMB_ROLE)
        inner = card.adjusted(2, 2, -2, -2)
        if isinstance(thumb, QPixmap) and not thumb.isNull():
            scaled = thumb.scaled(inner.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            x = inner.x() + (inner.width() - scaled.width()) // 2
            y = inner.y() + (inner.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
        else:
            icons.paint_icon(painter, "image",
                             _center_rect(inner, 18), theme.TEXT_DISABLED, 1.5)

        # 已处理角标：批量几十张时，一眼能看出哪些已经裁剪/加过滤镜
        if bool(index.data(PROCESSED_ROLE)):
            badge = QRect(card.right() - 13, card.bottom() - 13, 14, 14)
            painter.setPen(QPen(QColor("#FFFFFF"), 1.5))
            painter.setBrush(QColor(theme.SUCCESS))
            painter.drawEllipse(badge)
            painter.setPen(QPen(QColor("#FFFFFF"), 1.6))
            painter.drawLine(badge.x() + 4, badge.y() + 7,
                             badge.x() + 6, badge.y() + 9)
            painter.drawLine(badge.x() + 6, badge.y() + 9,
                             badge.x() + 10, badge.y() + 5)

        # 文字
        text_left = card.right() + 12
        text_right = rect.right() - 12
        text_w = max(text_right - text_left, 20)

        name = index.data(Qt.DisplayRole) or ""
        f_name = QFont(theme.FONT_FAMILY)
        f_name.setPixelSize(13)
        painter.setFont(f_name)
        painter.setPen(QColor("#1B3A8F" if selected else theme.TEXT))
        fm = QFontMetrics(f_name)
        painter.drawText(
            QRect(text_left, rect.top() + 13, text_w, 18),
            Qt.AlignLeft | Qt.AlignVCenter,
            fm.elidedText(name, Qt.ElideMiddle, text_w),
        )

        meta = index.data(META_ROLE) or ""
        bad = index.data(STATE_ROLE) == "error"
        f_meta = QFont(theme.FONT_FAMILY)
        f_meta.setPixelSize(12)
        painter.setFont(f_meta)
        painter.setPen(QColor(theme.DANGER if bad else theme.TEXT_3))
        painter.drawText(
            QRect(text_left, rect.top() + 34, text_w, 16),
            Qt.AlignLeft | Qt.AlignVCenter,
            QFontMetrics(f_meta).elidedText(meta, Qt.ElideRight, text_w),
        )

        painter.restore()


def _center_rect(rect, size):
    return QRectF(
        rect.x() + (rect.width() - size) / 2.0,
        rect.y() + (rect.height() - size) / 2.0,
        size, size,
    )


# --------------------------------------------------------------------- 列表

class _FileListWidget(QListWidget):
    filesDropped = pyqtSignal(list)
    removeKeyPressed = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setDragDropMode(QListWidget.DropOnly)
        self.setSelectionMode(QListWidget.SingleSelection)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.viewport().setAttribute(Qt.WA_Hover, True)
        self.setAttribute(Qt.WA_Hover, True)
        self.setItemDelegate(FileItemDelegate(self))
        self.setStyleSheet("QListWidget { background: transparent; border: none; }")

    # 拖入
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.filesDropped.emit(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            row = self.currentRow()
            if row >= 0:
                self.removeKeyPressed.emit(row)
                return
        super().keyPressEvent(event)


# --------------------------------------------------------------------- 面板

class FileListPanel(QWidget):
    """左侧文件区：标题 + 列表 + 空态，自带缩略图加载与右键菜单。"""

    currentChanged = pyqtSignal(int)
    removeRequested = pyqtSignal(int)
    clearRequested = pyqtSignal()
    addRequested = pyqtSignal()
    filesDropped = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)

        self._thumbs = {}          # path -> QPixmap
        self._rows = {}            # path -> row
        self._signals = _ThumbSignals(self)
        self._signals.done.connect(self._on_thumb)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(3)

        self.add_button = IconButton("plus", "添加图片（Ctrl+O）", size=40, icon_size=22)
        self.clear_button = IconButton("trash", "清空列表", size=40, icon_size=22)
        self.header = SectionHeader("文件", count=0,
                                    buttons=[self.add_button, self.clear_button])

        self.list = _FileListWidget(self)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.currentRowChanged.connect(self._on_current)
        self.list.removeKeyPressed.connect(self.removeRequested)

        self.empty = EmptyState(
            "image", "拖入图片开始",
            "或按 Ctrl+O 从磁盘选择\n支持 %s" % FORMAT_LABEL.replace("/", " / "),
            self,
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 8)
        lay.setSpacing(10)
        lay.addWidget(self.header)
        lay.addWidget(self.list, 1)

        self.add_button.clicked.connect(self.addRequested.emit)
        self.clear_button.clicked.connect(self.clearRequested.emit)
        self.list.filesDropped.connect(self.filesDropped.emit)

        self._update_empty()

    # -------------------------------------------------- 数据
    def add_file(self, path):
        item = QListWidgetItem(os.path.basename(path))
        item.setData(PATH_ROLE, path)
        w, h = image_size(path)          # 只读文件头，几毫秒，不必等线程
        item.setData(META_ROLE, "%d × %d px" % (w, h) if w and h else _file_meta(path))
        item.setData(PROCESSED_ROLE, False)
        item.setToolTip(path)
        item.setSizeHint(QSize(0, ROW_H))
        self.list.addItem(item)
        row = self.list.count() - 1
        self._rows[path] = row
        self.header.set_count(self.list.count())
        self._update_empty()
        self._request_thumb(path)
        return row

    def remove_row(self, row):
        if row < 0 or row >= self.list.count():
            return
        item = self.list.takeItem(row)
        if item is not None:
            self._rows.pop(item.data(PATH_ROLE), None)
        self._reindex()
        self.header.set_count(self.list.count())
        self._update_empty()

    def clear(self):
        self.list.clear()
        self._rows.clear()
        self.header.set_count(0)
        self._update_empty()

    def set_meta(self, row, text, state="", tooltip=None, processed=None):
        item = self.list.item(row)
        if item is None:
            return
        item.setData(META_ROLE, text)
        item.setData(STATE_ROLE, state)
        if tooltip is not None:
            item.setToolTip(tooltip)
        if processed is not None:
            item.setData(PROCESSED_ROLE, bool(processed))
        self.list.update()

    def set_meta_for_path(self, path, text, state="", tooltip=None, processed=None):
        """按路径更新元信息，避免调用方自己维护 row 索引。"""
        row = self._rows.get(path)
        if row is None or row >= self.list.count():
            # 路径可能因大小写/相对路径不同而没命中，按 item 数据兜底找一次
            target = os.path.normcase(os.path.abspath(path))
            for i in range(self.list.count()):
                item = self.list.item(i)
                if item is not None and os.path.normcase(
                        os.path.abspath(item.data(PATH_ROLE) or "")) == target:
                    row = i
                    break
        if row is not None and row < self.list.count():
            self.set_meta(row, text, state, tooltip, processed)

    def select_row(self, row):
        self.list.setCurrentRow(row)

    def current_row(self):
        return self.list.currentRow()

    def count(self):
        return self.list.count()

    def paths(self):
        return [self.list.item(i).data(PATH_ROLE) for i in range(self.list.count())]

    # -------------------------------------------------- 内部
    def _reindex(self):
        self._rows = {
            self.list.item(i).data(PATH_ROLE): i for i in range(self.list.count())
        }

    def _update_empty(self):
        empty = self.list.count() == 0
        self.empty.setVisible(empty)
        if empty:
            self.empty.setGeometry(self.list.geometry())
            self.empty.raise_()

    def _on_current(self, row):
        self.currentChanged.emit(row)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.empty.setGeometry(self.list.geometry())

    def _request_thumb(self, path):
        if path in self._thumbs:
            self._apply_thumb(path, self._thumbs[path])
            return
        self._pool.start(_ThumbTask(path, self._signals))

    def shutdown(self):
        """关窗时收尾：丢掉还没跑完的缩略图任务，避免线程在析构后回调。"""
        try:
            self._pool.clear()
            self._pool.waitForDone(1500)
        except Exception:  # noqa: BLE001
            pass

    def _on_thumb(self, path, arr):
        if arr is None:
            return
        arr = np.ascontiguousarray(arr)
        h, w = arr.shape[:2]
        image = QImage(arr.data, w, h, 3 * w, QImage.Format_RGB888).copy()
        pix = QPixmap.fromImage(image)
        self._thumbs[path] = pix
        self._apply_thumb(path, pix)

    def _apply_thumb(self, path, pix):
        row = self._rows.get(path)
        if row is None or row >= self.list.count():
            return
        item = self.list.item(row)
        if item is not None:
            item.setData(THUMB_ROLE, pix)
            self.list.update(self.list.indexFromItem(item))

    # -------------------------------------------------- 右键菜单
    def _context_menu(self, pos):
        item = self.list.itemAt(pos)
        if item is None:
            return
        row = self.list.row(item)
        path = item.data(PATH_ROLE)

        menu = QMenu(self)
        act_reveal = menu.addAction(icons.make_icon("open", theme.TEXT_2, 16),
                                    "在资源管理器中显示")
        act_copy = menu.addAction(icons.make_icon("copy", theme.TEXT_2, 16),
                                  "复制文件路径")
        menu.addSeparator()
        act_remove = menu.addAction(icons.make_icon("trash", theme.DANGER, 16), "移除")

        chosen = menu.exec_(self.list.viewport().mapToGlobal(pos))
        if chosen is act_reveal:
            self._reveal(path)
        elif chosen is act_copy:
            from PyQt5.QtWidgets import QApplication
            QApplication.clipboard().setText(path)
        elif chosen is act_remove:
            self.removeRequested.emit(row)

    @staticmethod
    def _reveal(path):
        try:
            if sys.platform.startswith("win"):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", path])
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(path)])
        except Exception:  # noqa: BLE001  打不开就算了，不影响主流程
            pass
