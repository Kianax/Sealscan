# -*- coding: utf-8 -*-
"""忙碌遮罩 + 后台任务。

为什么需要：
OpenCV 找边、透视裁剪、4000×3000 大图解码都是纯 CPU 计算。如果在 UI 线程
同步执行，Windows 会在 5 秒左右把窗口标记为"未响应"——标题栏变灰、点一下就
白屏，观感很差。

做法：
- 耗时任务放进 QThread，UI 线程只负责显示；
- 整窗盖一层半透明遮罩，中央一张卡片：标题 + 自动换行的说明 + 不定进度条；
- 遮罩吞掉所有鼠标/键盘事件，避免计算途中重复点击；
- 按产品要求**不提供取消**：卡片上不放"取消"按钮，任务一路跑完；
- 计算结果通过信号回到 UI 线程再更新界面（Qt 跨线程信号是排队执行的，安全）。
"""

from __future__ import annotations

import math

from PyQt5.QtCore import QRectF, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPen
from PyQt5.QtWidgets import QWidget

from . import theme


class Task(QThread):
    """把任意无参/带回调函数放到后台线程执行。

    with_progress=True 时函数收到 ``progress(text)``；
    with_item=True 时再追加 ``item(object)``，用于批量逐页回传结果，
    主线程收到一项就落状态，避免整批结果图堆在 worker 里。
    """

    done = pyqtSignal(object)
    failed = pyqtSignal(str)
    progress = pyqtSignal(str)
    item = pyqtSignal(object)

    def __init__(self, fn, parent=None, with_progress=False, with_item=False):
        super().__init__(parent)
        self._fn = fn
        self._with_progress = with_progress
        self._with_item = with_item

    def run(self):
        try:
            args = []
            if self._with_progress:
                args.append(self.progress.emit)
            if self._with_item:
                args.append(self.item.emit)
            result = self._fn(*args)
            self.done.emit(result)
        except MemoryError:
            # MemoryError 的 str() 是空的，界面上会出现"处理失败："后面没内容
            self.failed.emit("内存不足，处理失败（可先关闭其他程序或分批处理）")
        except Exception as exc:  # noqa: BLE001  后台线程不能抛出去
            # 空消息（raise ValueError() 这类）退回类型名，避免弹一条空白错误
            self.failed.emit(str(exc) or ("处理失败（%s）" % exc.__class__.__name__))


class BusyOverlay(QWidget):
    """覆盖父窗口的半透明遮罩：卡片 + 不定进度条。"""

    CARD_W = 400
    CARD_H = 150
    TITLE = "正在处理"

    def __init__(self, parent):
        super().__init__(parent)
        self._text = "请稍候…"
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(33)  # ~30fps
        self._timer.timeout.connect(self._tick)
        self.setCursor(Qt.WaitCursor)
        self.hide()

    # ------------------------------------------------------------------

    def show_busy(self, text="正在处理…"):
        self._text = text
        self._phase = 0.0
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
        self.raise_()
        self.show()
        self._timer.start()
        self.setFocus()

    def hide_busy(self):
        self._timer.stop()
        self.hide()

    def set_text(self, text):
        """批量处理这类有阶段的活儿，可以中途更新说明文字。"""
        self._text = text
        self.update()

    def _tick(self):
        self._phase = (self._phase + 0.010) % 1.0
        self.update()

    # ------------------------------------------------------------------

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)

        # 整体压暗（比旧版更轻一点，不完全遮死背景）
        p.fillRect(self.rect(), QColor(17, 20, 26, 110))

        w = min(self.CARD_W, max(280, self.width() - 80))
        h = self.CARD_H
        x = (self.width() - w) / 2.0
        y = (self.height() - h) / 2.0
        card = QRectF(x, y, w, h)

        # 投影 + 卡片
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(10, 14, 20, 60))
        p.drawRoundedRect(card.adjusted(-1, 5, 1, 7), 14, 14)
        p.setBrush(QColor(255, 255, 255))
        p.drawRoundedRect(card, 13, 13)

        # 标题
        p.setPen(QColor(theme.TEXT))
        f = QFont(theme.FONT_FAMILY)
        f.setPixelSize(16)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(x + 24, y + 20, w - 48, 22), Qt.AlignLeft | Qt.AlignVCenter,
                   self.TITLE)

        # 说明文字（自动换行，最多两行）
        p.setPen(QColor(theme.TEXT_2))
        f2 = QFont(theme.FONT_FAMILY)
        f2.setPixelSize(14)
        p.setFont(f2)
        p.drawText(QRectF(x + 24, y + 48, w - 48, 42),
                   Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, self._text)

        # 进度轨道 + 往返滑块（不定进度）
        track = QRectF(x + 24, y + h - 34, w - 48, 4)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#EDF0F5"))
        p.drawRoundedRect(track, 2, 2)

        # 左右往返（乒乓）而不是走到头再从左边重来：相位 0→1→0
        # 用余弦做缓入缓出，到右端时自然"弹"回来，而不是硬折返
        span = 0.34
        tri = 0.5 - 0.5 * math.cos(self._phase * 2.0 * math.pi)
        left = tri * (1.0 - span)
        seg = QRectF(track.x() + track.width() * left, track.y(),
                     track.width() * span, track.height())
        p.setBrush(QColor(theme.ACCENT))
        p.drawRoundedRect(seg, 2, 2)

        # 底部小字
        p.setPen(QColor(theme.TEXT_3))
        f3 = QFont(theme.FONT_FAMILY)
        f3.setPixelSize(12)
        p.setFont(f3)
        p.drawText(QRectF(x + 24, y + h - 24, w - 48, 16),
                   Qt.AlignRight | Qt.AlignVCenter, "处理完成后自动返回")

    # 吞掉事件，防止处理途中重复点击
    def mousePressEvent(self, event):
        event.accept()

    def mouseReleaseEvent(self, event):
        event.accept()

    def mouseDoubleClickEvent(self, event):
        event.accept()

    def wheelEvent(self, event):
        event.accept()

    def keyPressEvent(self, event):
        event.accept()

    def resizeEvent(self, event):
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
        super().resizeEvent(event)
