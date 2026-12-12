# -*- coding: utf-8 -*-
"""Sealscan Python 版 —— 主窗口（Qt5）。

界面结构（2026 桌面工具常见形态）：

    ┌──────────────────────────────────────────────────────────────┐
    │ 应用栏   logo 文件名  ↶ ↷ │ 自动框选▾ 手动框选 旋转 │ 净化扫描 ⋯ 输出 │
    ├───────────────┬──────────────────────────────────────────────┤
    │ 文件侧栏 320  │                                              │
    │  文件 · 计数  │              深色画布（按图片比例适配）          │
    │  缩略图列表   │            左下 缩放胶囊                       │
    │  批量处理     │        （框选时底部浮出 取消 / 完成）           │
    ├───────────────┴──────────────────────────────────────────────┤
    │ 状态栏   当前操作提示                    尺寸 · 方向 · 缩放%   │
    └──────────────────────────────────────────────────────────────┘

界面壳层已拆成独立模块，主窗口只负责"把状态和动作接起来"：
    theme.py        设计令牌 + 全局 QSS
    icons.py        手绘线性图标
    widgets.py      按钮 / 区块标题 / 空态 / Toast / 快捷键表
    file_list.py    文件列表面板（缩略图、右键菜单、拖放、Delete）
    canvas_panel.py 画布容器（缩放胶囊、框选操作条）
    busy.py         忙碌遮罩（不定进度，无取消）
    preview.py      深色视口预览与框选几何（本文件只调用，不改几何）

快捷键全部走 QAction（WindowShortcut），按钮与快捷键共用同一套槽函数：
    Ctrl+O 打开 · Ctrl+S 输出 · Ctrl+Z/Y 撤销重做 · Ctrl+D 自动找边
    C 手动框选 · R 旋转 · Ctrl+0 适应窗口 · Ctrl+1 100% · Ctrl+± 缩放
    Delete 移除 · Ctrl+Tab / PgUp·PgDn 切换 · F1 快捷键表 · Esc 取消框选
"""

import datetime
import os

import numpy as np
from PyQt5.QtCore import QPoint, QStandardPaths, Qt, QTimer, QUrl
from PyQt5.QtGui import QDesktopServices, QFontMetrics, QKeySequence
from PyQt5.QtWidgets import (
    QAction,
    QActionGroup,
    QApplication,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QSpacerItem,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..core import filters as filter_registry
from ..core.crop_modes import (
    MODE_A4_300,
    MODE_CHOICES,
    MODE_ORIGINAL,
    mode_label,
    normalize_mode,
)
from ..core.dpi_meta import output_dpi, read_source_dpi
from ..core.image_io import SUPPORTED_EXT, load_image, save_image, suggest_output_name
from . import icons, theme
from .busy import BusyOverlay, Task
from .canvas_panel import CanvasPanel
from .doc_state import DocState
from .file_list import FileListPanel
from .widgets import Button, IconButton, SectionHeader, ShortcutSheet, Toast


def _batch_api():
    """按需加载批量/找边 API，避免主窗口一 import 就把 OpenCV 拖进来。

    主窗口首帧只需要 Qt + numpy/Pillow（文件列表缩略图）；找边、纸张精修、
    批量处理这些重模块由 main.py 在窗口显示后放到后台线程预热。用户真的点
    「自动框选」或打开批量时，这里再拿一次模块引用，通常已在 sys.modules 里。
    """
    from ..core import batch

    return batch


# 保留模块级函数名：测试会 monkeypatch default_output_dir 到临时目录，
# 所以方法里统一走这两个包装函数，而不是直接调 _batch_api()。
def default_output_dir():
    return _batch_api().default_output_dir()


def output_path(*args, **kwargs):
    return _batch_api().output_path(*args, **kwargs)


class MainWindow(QMainWindow):
    APP_TITLE = "Sealscan 文档扫描工具"
    APP_VERSION = __version__
    MAX_HISTORY = 6
    #: 单次批量上限：按 n11 单页峰值 1.5GB 估算，超过 20 张需要用户分批，
    #: 否则即使逐页释放也会把 Win7 4GB 机器顶到换页。
    MAX_BATCH_PAGES = 20

    def __init__(self, parent=None):
        super().__init__(parent)

        self._files = []          # 已打开的文件路径
        self._current_row = -1    # 当前列表行
        self._current_path = None
        self._doc_name = ""       # 应用栏/标题显示的名字（演示文档没有真实路径）
        self._states = {}         # 规范化路径 -> DocState（每张图独立状态）
        self._state = None        # 当前激活的 DocState
        self._current = None      # 当前图像（numpy RGB）
        self._original = None     # 当前打开时的原图（用于"还原原图"/对比）
        self._undo = []           # 兼容旧接口：当前 state 的撤销栈引用
        self._redo = []           # 兼容旧接口：当前 state 的重做栈引用
        self._task = None         # 当前后台任务
        self._closing = False     # 正在等后台任务结束的"挂起关闭"
        self._close_timer = QTimer(self)   # 轮询任务是否结束，结束后补一次 close()
        self._close_timer.setInterval(150)
        self._last_dir = ""       # 本次运行内记住的目录（不做持久化）
        self._zoom_percent = 0.0
        self._filter_buttons = []
        self._crop_mode = MODE_A4_300   # 透视裁剪输出规格

        self.setWindowTitle(self.APP_TITLE)
        self.setWindowIcon(icons.app_icon())
        self._close_timer.timeout.connect(self._on_close_timer)
        self.setAcceptDrops(True)
        self._apply_window_size()

        self._build_ui()
        self._build_actions()

        # 忙碌遮罩：盖在整窗上，处理大图时不出现"未响应"
        self.busy = BusyOverlay(self)
        self.toast = Toast(self.centralWidget())

        self._sync_ui()
        self.status.showMessage("就绪 —— 打开图片，或直接把文件拖进窗口")

        # 初始焦点给画布：否则第一个按钮一直挂着焦点描边，像是被选中了
        self.preview.setFocusPolicy(Qt.StrongFocus)
        self._focus_ready = False

    def showEvent(self, event):
        super().showEvent(event)
        if not self._focus_ready:
            self._focus_ready = True
            # 窗口激活后 Qt 会把焦点塞给第一个按钮，0ms 时机太早，补一次延迟设置
            QTimer.singleShot(0, self._focus_canvas)
            QTimer.singleShot(180, self._focus_canvas)

    def _focus_canvas(self):
        if self.isActiveWindow():
            self.preview.setFocus()

    # ------------------------------------------------------------------ 尺寸

    def _apply_window_size(self):
        """按屏幕可用区域自适应——1024×768 的老机器也要放得下。"""
        try:
            screen = QApplication.primaryScreen()
            avail = screen.availableGeometry() if screen is not None else None
        except Exception:
            avail = None

        if avail is not None and avail.width() > 0:
            w = min(1280, int(avail.width() * 0.94))
            h = min(840, int(avail.height() * 0.94))
        else:
            w, h = 1180, 760

        self.setMinimumSize(1000, 620)
        self.resize(max(1000, w), max(620, h))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "busy", None) is not None:
            self.busy.setGeometry(self.rect())
        if getattr(self, "_bar_gap", None) is not None:
            self._sync_app_bar_gap()
        self._elide_file_label()

    def closeEvent(self, event):
        """关窗前等后台线程收尾，避免"窗口没了线程还在回调"导致进程崩溃。

        线程还在跑时**不能**直接关：QThread 是窗口的子对象，窗口析构会把正在
        运行的线程一起删掉，Qt 直接打印 "QThread: Destroyed while thread is
        still running" 并 abort()——用户看到的是"点关闭就闪退"，而那一批图可能
        只写了一半。这里改成"挂起关闭"：窗口留着、遮罩提示在收尾，任务结束后
        由 150ms 定时器补一次 close()（审计 B3）。
        """
        task = getattr(self, "_task", None)
        if task is not None and task.isRunning():
            self._closing = True
            event.ignore()
            self.busy.show_busy("正在完成当前处理，结束后自动退出…")
            self._close_timer.start()
            return

        try:
            panel = getattr(self, "file_panel", None)
            if panel is not None:
                panel.shutdown()
        except Exception:  # noqa: BLE001  收尾失败也不能挡住关窗
            pass
        super().closeEvent(event)

    def _on_close_timer(self):
        """挂起关闭的轮询：任务一结束就真正关窗。"""
        task = getattr(self, "_task", None)
        if task is not None and task.isRunning():
            return
        self._close_timer.stop()
        self._closing = False
        self.close()

    # ------------------------------------------------------------------ 后台任务

    def _run_task(self, text, fn, on_done, on_error=None, with_progress=False,
                  with_item=False, on_item=None):
        """把耗时计算放到后台线程，主线程只显示遮罩。

        为什么不能直接在 UI 线程做：Windows 在 UI 线程阻塞 5 秒后会把窗口标记为
        "未响应"，标题栏变灰、点击白屏，观感很差。numpy / OpenCV 在后台线程执行
        时会释放 GIL，主线程仍能流畅重绘遮罩动画。

        with_progress=True 时 fn 会收到 progress(text) 回调，用来更新遮罩里的阶段文字。
        with_item=True 时 fn 再收到 item(result) 回调，批量处理每页完成即回主线程。
        """
        if self._task is not None and self._task.isRunning():
            return

        self.busy.show_busy(text)
        task = Task(fn, self, with_progress=with_progress, with_item=with_item)
        if with_progress:
            task.progress.connect(self.busy.set_text)
        if with_item and on_item is not None:
            task.item.connect(on_item)

        def _ok(result):
            self.busy.hide_busy()
            self.preview.setFocus()
            try:
                on_done(result)
            finally:
                self.busy.hide_busy()
                task._fn = None          # 放掉闭包，别让大图跟着线程对象一直留着

        def _err(message):
            self.busy.hide_busy()
            self.preview.setFocus()
            task._fn = None
            if on_error is not None:
                on_error(message)
            else:
                self.status.showMessage("处理失败：%s" % message, 8000)

        def _finished():
            # 线程真正结束后再回收；_task 置空，下一批/下一张才能立刻开始。
            task.deleteLater()
            if self._task is task:
                self._task = None

        task.done.connect(_ok)
        task.failed.connect(_err)
        task.finished.connect(_finished)
        self._task = task
        task.start()

    def _on_batch_item(self, item):
        """批量 worker 逐页回传的落点；必须由主线程执行。"""
        callback = getattr(self, "_batch_item_cb", None)
        if callback is not None:
            callback(item)

    # ------------------------------------------------------------------ 构建

    def _build_ui(self):
        root = QWidget()
        root.setObjectName("Root")
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_app_bar())

        body = QWidget()
        body_lay = QHBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(0)

        self.sidebar = self._build_sidebar()
        self.canvas = CanvasPanel()
        self.preview = self.canvas.preview

        body_lay.addWidget(self.sidebar)
        body_lay.addWidget(self.canvas, 1)
        outer.addWidget(body, 1)

        self.setCentralWidget(root)
        self._build_status_bar()

        # 画布信号
        self.canvas.crop_bar.confirmed.connect(self._confirm_crop)
        self.preview.manualConfirmed.connect(self._confirm_crop)
        self.preview.manualFinished.connect(self.on_manual_cancelled)
        self.preview.zoomChanged.connect(self._on_zoom_changed)

    def _build_app_bar(self):
        bar = QFrame()
        bar.setObjectName("AppBar")
        bar.setFixedHeight(theme.APP_BAR_H)
        self.app_bar = bar

        h = QHBoxLayout(bar)
        h.setContentsMargins(12, 0, 12, 0)
        h.setSpacing(0)

        # 左侧标题区固定在侧栏宽度内；按钮组整体右移到应用栏右侧 2/3，
        # 撤销/重做从左起 1/3 处开始，标题与按钮之间留出呼吸区。
        left = QWidget(bar)
        left.setFixedWidth(theme.SIDEBAR_W - 20)
        lh = QHBoxLayout(left)
        lh.setContentsMargins(0, 0, 0, 0)
        lh.setSpacing(6)

        logo = QLabel(left)
        logo.setFixedSize(32, 32)
        logo.setPixmap(icons.app_pixmap(32))
        lh.addWidget(logo)

        title = QLabel("Sealscan", left)
        title.setObjectName("AppTitle")
        lh.addWidget(title)

        dot = QLabel("·", left)
        dot.setObjectName("AppMeta")
        lh.addWidget(dot)

        self.lbl_file = QLabel("未打开文件", left)
        self.lbl_file.setObjectName("AppFile")
        self.lbl_file.setMinimumWidth(40)
        self._file_label_full = "未打开文件"
        lh.addWidget(self.lbl_file, 1)

        h.addWidget(left)
        h.addSpacing(12)

        # 按钮组占应用栏右侧 2/3：撤销/重做从窗口左起 1/3 处开始，
        # 左侧 1/3 留给标题区。中间的可变占位在窗口缩放时重算。
        self._bar_gap_left = 12 + (theme.SIDEBAR_W - 20) + 12
        self._bar_gap = QSpacerItem(0, 0, QSizePolicy.Fixed, QSizePolicy.Minimum)
        h.addItem(self._bar_gap)

        self.btn_undo = IconButton("undo", "撤销（Ctrl+Z）", parent=bar)
        self.btn_redo = IconButton("redo", "重做（Ctrl+Y）", parent=bar)
        self.btn_auto = Button("自动框选", "scan", variant="secondary",
                               tooltip="自动识别四边并裁剪（Ctrl+D）", parent=bar)
        self.btn_auto.setObjectName("CropMain")
        self.btn_manual = Button("手动框选", "crop", variant="secondary",
                                 tooltip="拖四角框选，Enter 完成（C）", parent=bar)
        self.btn_rotate = Button("旋转", "rotate", variant="secondary",
                                 tooltip="顺时针旋转 90°（R）", parent=bar)
        self.btn_more = IconButton("more", "更多", parent=bar)

        # 裁剪规格：默认「压缩裁剪」，右侧只露一个很窄的下拉箭头；
        # 菜单里再选「裁剪原图」。箭头与自动框选拼成一个 split button，
        # 不再占侧栏一行。作用范围仍是自动/手动/批量三种裁剪。
        self.crop_split = QWidget(bar)
        self.crop_split.setFixedHeight(44)
        crop_h = QHBoxLayout(self.crop_split)
        crop_h.setContentsMargins(0, 0, 0, 0)
        crop_h.setSpacing(0)
        crop_h.addWidget(self.btn_auto)
        self.btn_crop_mode = IconButton(
            "chevron_down", "裁剪规格：压缩裁剪（点击切换）",
            size=22, icon_size=12, variant="ghost",
            parent=self.crop_split, icon_width=1.4)
        self.btn_crop_mode.setObjectName("CropModeArrow")
        self.btn_crop_mode.setFixedSize(20, 44)
        crop_h.addWidget(self.btn_crop_mode)

        self.crop_menu = QMenu(self)
        self.crop_menu.setToolTipsVisible(True)
        self._crop_actions = {}
        self._crop_action_group = QActionGroup(self)
        self._crop_action_group.setExclusive(True)
        for key, label in MODE_CHOICES:
            action = QAction(label, self)
            action.setCheckable(True)
            action.setData(key)
            action.setToolTip(self._crop_mode_hint(key))
            action.triggered.connect(
                lambda _checked=False, mode=key: self._set_crop_mode(mode))
            self._crop_action_group.addAction(action)
            self.crop_menu.addAction(action)
            self._crop_actions[key] = action
        self.btn_crop_mode.clicked.connect(self._show_crop_menu)

        # 净化扫描：白色描边按钮，和裁剪按钮同层级；蓝色只留给最后的「输出」。
        specs = filter_registry.all_filters()
        self._filter_specs = specs
        self._default_filter = specs[0] if specs else None
        if self._default_filter is not None:
            self.btn_purify = Button(self._default_filter.label, "wand",
                                     variant="secondary", parent=bar,
                                     tooltip=self._default_filter.tooltip)
            self.btn_purify.clicked.connect(
                self._filter_slot(self._default_filter.key))
            self._filter_buttons = [self.btn_purify]
        else:
            self.btn_purify = Button("净化扫描", "wand", variant="secondary",
                                     parent=bar, tooltip="暂无可用滤镜")
            self.btn_purify.setEnabled(False)

        # 输出是终点动作：主色实心、固定在最右边。
        self.btn_export = Button("输出", "export", variant="primary",
                                 tooltip="输出当前图片（Ctrl+S）", parent=bar)
        self.btn_export.setMinimumWidth(80)

        # 撤销/重做落在左起 1/3；之后每个按钮之间放一条等宽弹簧，
        # 7 个间隔按右侧 2/3 的剩余宽度均分。
        h.addWidget(self.btn_undo)
        for btn in (self.btn_redo, self.crop_split, self.btn_manual, self.btn_rotate,
                    self.btn_purify, self.btn_more, self.btn_export):
            h.addStretch(1)
            h.addWidget(btn)

        # 按钮 -> 槽
        self.btn_export.clicked.connect(self.on_save)
        self.btn_undo.clicked.connect(self.on_undo)
        self.btn_redo.clicked.connect(self.on_redo)
        self.btn_auto.clicked.connect(self.on_auto_detect)
        self.btn_manual.clicked.connect(self.on_perspective_crop)
        self.btn_rotate.clicked.connect(self.on_rotate)
        self.btn_more.clicked.connect(self._open_more_menu)
        self._refresh_crop_mode_ui()
        self._sync_app_bar_gap()
        return bar

    def _sync_app_bar_gap(self):
        """把撤销按钮推到应用栏左起 1/3，其余按钮在右侧 2/3 等距排开。"""
        gap = getattr(self, "_bar_gap", None)
        if gap is None:
            return
        target = int(round(self.width() / 3.0))
        gap.changeSize(max(0, target - self._bar_gap_left), 0,
                       QSizePolicy.Fixed, QSizePolicy.Minimum)
        layout = self.app_bar.layout()
        if layout is not None:
            layout.invalidate()

    def _build_sidebar(self):
        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(theme.SIDEBAR_W)

        v = QVBoxLayout(side)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self.file_panel = FileListPanel()
        self.list_files = self.file_panel.list          # 兼容旧接口

        self.file_panel.currentChanged.connect(self.on_select)
        self.file_panel.removeRequested.connect(self.on_remove_row)
        self.file_panel.clearRequested.connect(self.on_clear)
        self.file_panel.addRequested.connect(self.on_open_images)
        self.file_panel.filesDropped.connect(self.add_files)

        v.addWidget(self.file_panel, 1)
        v.addWidget(self._build_batch_section())
        return side

    def _build_batch_section(self):
        """侧栏底部：批量处理（只处理到内存）+ 批量输出（写文件）。

        两个动作分开：
          1. 「批量裁剪并增强」把每张图处理成独立状态，留在任务列表里复核；
          2. 「输出已处理图片」只把已经裁剪/加滤镜的当前结果写到 Output。
        这样用户可以在批量之后逐张检查、撤销、重做，再决定输出哪些。
        """
        box = QFrame()
        box.setObjectName("SideSection")
        v = QVBoxLayout(box)
        v.setContentsMargins(12, 10, 12, 12)
        v.setSpacing(6)

        v.addWidget(SectionHeader("批量处理"))

        self.btn_batch = Button("批量裁剪并增强", "copy", variant="secondary",
                                height=46, parent=box,
                                tooltip=("对尚未处理的图片自动裁剪 + 净化扫描，结果留在任务列表，不写文件；"
                                         "单批最多 %d 张，超出请处理完再点一次；"
                                         "需要时用下方「输出已处理图片」写 Output（Ctrl+Shift+B）"
                                         % self.MAX_BATCH_PAGES))
        self.btn_batch.clicked.connect(self.on_batch)
        v.addWidget(self.btn_batch)

        self.btn_export_all = Button("输出已处理图片", "export", variant="primary",
                                     height=46, parent=box,
                                     tooltip="把所有已裁剪/已加滤镜的当前结果写入 Output 文件夹（Ctrl+Shift+S）")
        self.btn_export_all.clicked.connect(self.on_export_all)
        v.addWidget(self.btn_export_all)

        self.btn_open_output = Button("打开 Output 文件夹", "open", variant="ghost",
                                      height=42, parent=box,
                                      tooltip="打开批量输出目录")
        self.btn_open_output.clicked.connect(self.on_open_output)
        v.addWidget(self.btn_open_output)
        return box

    def _crop_mode_hint(self, mode):
        if normalize_mode(mode) == MODE_ORIGINAL:
            return "裁剪原图：不设上限，保留透视裁剪后的全部像素。"
        return ("压缩裁剪：裁剪后超过 A4 300 DPI 才等比压缩，"
                "不超过保持原像素；只降不升。")

    def _refresh_crop_mode_ui(self):
        label = mode_label(self._crop_mode)
        self.btn_auto.setToolTip(
            "自动识别四边并裁剪（Ctrl+D）\n当前裁剪规格：%s" % label)
        self.btn_crop_mode.setToolTip("裁剪规格：%s（点击切换）" % label)
        for key, action in getattr(self, "_crop_actions", {}).items():
            action.setChecked(key == self._crop_mode)

    def _show_crop_menu(self):
        if not hasattr(self, "crop_menu"):
            return
        for key, action in self._crop_actions.items():
            action.setChecked(key == self._crop_mode)
        self.crop_menu.exec_(
            self.btn_crop_mode.mapToGlobal(QPoint(0, self.btn_crop_mode.height())))

    def _set_crop_mode(self, mode, announce=True):
        mode = normalize_mode(mode)
        changed = mode != self._crop_mode
        self._crop_mode = mode
        self._refresh_crop_mode_ui()
        if announce and changed:
            self.status.showMessage(
                "裁剪规格：%s（对之后执行的自动/手动/批量裁剪生效；"
                "已处理图片需先还原再重做）" % mode_label(mode), 8000)

    def _build_status_bar(self):
        bar = QStatusBar()
        bar.setObjectName("StatusBar")
        bar.setSizeGripEnabled(False)
        bar.setFixedHeight(theme.STATUS_H)

        self.lbl_info = QLabel("—")
        self.lbl_info.setObjectName("StatusInfo")
        bar.addPermanentWidget(self.lbl_info)

        self.setStatusBar(bar)
        self.status = bar

    # ------------------------------------------------------------------ 动作与快捷键

    def _action(self, text, slot, shortcuts):
        act = QAction(text, self)
        if isinstance(shortcuts, str):
            shortcuts = [shortcuts]
        act.setShortcuts([QKeySequence(s) for s in shortcuts])
        act.setShortcutContext(Qt.WindowShortcut)
        act.triggered.connect(slot)
        self.addAction(act)
        return act

    def _build_actions(self):
        self.act_open = self._action("打开图片", self.on_open_images, "Ctrl+O")
        self.act_save = self._action("输出图片", self.on_save, "Ctrl+S")
        self.act_undo = self._action("撤销", self.on_undo, "Ctrl+Z")
        self.act_redo = self._action("重做", self.on_redo, ["Ctrl+Y", "Ctrl+Shift+Z"])
        self.act_auto = self._action("自动框选", self.on_auto_detect, "Ctrl+D")
        self.act_manual = self._action("手动框选", self.on_perspective_crop, "C")
        self.act_rotate = self._action("顺时针旋转", self.on_rotate, "R")
        self.act_reset = self._action("还原原图", self.on_reset_original, "Ctrl+R")
        self.act_batch = self._action("批量裁剪并增强", self.on_batch, "Ctrl+Shift+B")
        self.act_export_all = self._action("输出已处理图片", self.on_export_all,
                                           "Ctrl+Shift+S")
        if self._default_filter is not None:
            self.act_purify = self._action(
                "净化扫描", self._filter_slot(self._default_filter.key), "Ctrl+E")
        else:
            self.act_purify = self._action("净化扫描", lambda: None, "Ctrl+E")

        self.act_fit = self._action("适应窗口", self.preview.zoom_to_fit, "Ctrl+0")
        self.act_actual = self._action("实际像素 100%", self.preview.zoom_to_actual, "Ctrl+1")
        self.act_zoom_in = self._action("放大", lambda: self.preview.zoom_by(1.25),
                                        ["Ctrl++", "Ctrl+="])
        self.act_zoom_out = self._action("缩小", lambda: self.preview.zoom_by(1 / 1.25),
                                         ["Ctrl+-", "Ctrl+_"])

        # 注意：QKeySequence 只认 "PgDown"/"PgUp"，写成 "PageDown"/"PageUp" 会解析成
        # 空序列（快捷键静默失效），这里必须用 Qt 的短名。
        self.act_next = self._action("下一张", self.on_next_file,
                                     ["Ctrl+Tab", "PgDown"])
        self.act_prev = self._action("上一张", self.on_prev_file,
                                     ["Ctrl+Shift+Tab", "PgUp"])
        self.act_remove = self._action("移除文件", self.on_remove_current, "Delete")
        self.act_escape = self._action("取消框选", self.on_escape, "Esc")
        self.act_help = self._action("快捷键", self.on_shortcuts, "F1")

    def _open_more_menu(self):
        menu = QMenu(self)
        reset = menu.addAction(icons.make_icon("undo", theme.TEXT_2, 16), "还原原图\tCtrl+R")
        reset.setEnabled(self._original is not None)
        reset.triggered.connect(self.on_reset_original)
        menu.addSeparator()
        # 以后注册表里加第二个滤镜时，主按钮仍给第一个（旗舰），其余收进菜单，
        # 不挤占应用栏，也不会被悄悄丢掉。
        if len(self._filter_specs) > 1:
            more_filters = menu.addMenu("其他滤镜")
            more_filters.setEnabled(self._current is not None)
            for spec in self._filter_specs[1:]:
                act = more_filters.addAction(spec.label)
                act.triggered.connect(self._filter_slot(spec.key))
            menu.addSeparator()
        open_out = menu.addAction(icons.make_icon("open", theme.TEXT_2, 16),
                                  "打开 Output 文件夹")
        open_out.triggered.connect(self.on_open_output)
        pdf = menu.addAction("导出 PDF（暂不支持）")
        pdf.setEnabled(False)
        menu.addSeparator()
        hotkeys = menu.addAction(icons.make_icon("keyboard", theme.TEXT_2, 16),
                                 "快捷键\tF1")
        hotkeys.triggered.connect(self.on_shortcuts)
        menu.addSeparator()
        about = menu.addAction("关于 Sealscan %s" % self.APP_VERSION)
        about.triggered.connect(self.on_about)
        menu.exec_(self.btn_more.mapToGlobal(self.btn_more.rect().bottomLeft()))

    def on_about(self):
        QMessageBox.about(
            self,
            "关于 Sealscan",
            "<h3>Sealscan</h3>"
            "<p>文档扫描与净化工具<br>版本 %s</p>"
            "<p>透视裁剪 · 净化扫描 · 批量输出</p>"
            % self.APP_VERSION,
        )

    # ------------------------------------------------------------------ 状态同步

    def _sync_ui(self):
        has_img = self._current is not None
        if self._state is not None:
            has_undo = self._state.can_undo
            has_redo = self._state.can_redo
        else:
            has_undo = bool(self._undo)
            has_redo = bool(self._redo)
        processed_n = sum(1 for s in self._states.values() if s.output_ready)

        for btn in (self.btn_auto, self.btn_manual, self.btn_rotate, self.btn_export):
            btn.setEnabled(has_img)
        for btn in self._filter_buttons:
            btn.setEnabled(has_img)
        self.btn_undo.setEnabled(has_undo)
        self.btn_redo.setEnabled(has_redo)

        self.act_save.setEnabled(has_img)
        self.act_auto.setEnabled(has_img)
        self.act_manual.setEnabled(has_img)
        self.act_rotate.setEnabled(has_img)
        self.act_undo.setEnabled(has_undo)
        self.act_redo.setEnabled(has_redo)
        self.act_reset.setEnabled(has_img)
        self.act_remove.setEnabled(self.file_panel.count() > 0)
        self.act_next.setEnabled(self.file_panel.count() > 1)
        self.act_prev.setEnabled(self.file_panel.count() > 1)
        self.act_purify.setEnabled(has_img)

        n = self.file_panel.count()
        self.act_batch.setEnabled(n > 0)
        self.btn_batch.setEnabled(n > 0)
        self.act_export_all.setEnabled(processed_n > 0)
        self.btn_export_all.setEnabled(processed_n > 0)

        self.canvas.set_has_image(has_img)
        self.file_panel.clear_button.setEnabled(n > 0)

        self._update_title()
        self._update_info()

    def _update_title(self):
        name = self._doc_name or ""
        if name:
            self.setWindowTitle("%s · %s" % (name, self.APP_TITLE))
            self._file_label_full = name
        else:
            self.setWindowTitle(self.APP_TITLE)
            self._file_label_full = "未打开文件"
        self._elide_file_label()

    def _elide_file_label(self):
        label = getattr(self, "lbl_file", None)
        if label is None:
            return
        fm = QFontMetrics(label.font())
        width = max(label.width() - 4, 40)
        label.setText(fm.elidedText(self._file_label_full, Qt.ElideMiddle, width))

    def _update_info(self):
        if self._current is None:
            self.lbl_info.setText("—")
            return
        h, w = self._current.shape[:2]
        if w > h:
            shape = "横版"
        elif w < h:
            shape = "竖版"
        else:
            shape = "方形"
        self.lbl_info.setText(
            "%d × %d px   ·   %s   ·   %d%%" % (w, h, shape, round(self._zoom_percent))
        )

    def _on_zoom_changed(self, percent):
        self._zoom_percent = percent
        self._update_info()

    # ------------------------------------------------------------------ 通用

    def _todo(self, name):
        self.toast.show_message("%s：算法层待接入" % name, "info")

    @staticmethod
    def _path_key(path):
        return os.path.normcase(os.path.abspath(path)) if path else None

    def _state_for(self, path):
        return self._states.get(self._path_key(path)) if path else None

    def _new_state(self, path, original):
        # loader 让 state 在原图被释放后（批量几十张时省内存）能自己从磁盘读回来
        state = DocState(path, original, load_image)
        # 来源 DPI 只读文件头；读不到就算了，导出时按"未知"处理
        try:
            state.source_dpi = read_source_dpi(path)
        except Exception:                     # noqa: BLE001  元数据坏不该阻止打开
            state.source_dpi = None
        self._states[self._path_key(path)] = state
        return state

    def _mirror_state(self):
        """把当前 state 的栈引用同步给旧接口/测试观察。"""
        if self._state is not None:
            self._undo = self._state.undo
            self._redo = self._state.redo
            self._original = self._state.original
            self._current = self._state.current
        else:
            self._undo = []
            self._redo = []

    def _set_current(self, arr):
        # 切图 / 改图前先退出框选，避免操作条和四边形残留在新图上
        if self.preview.is_manual():
            self.preview.end_manual(silent=True)
            self.canvas.end_crop()
        self._current = arr
        self.preview.set_image(arr)
        self._sync_ui()

    def _commit(self, label, result, before=None, state=None,
                crop_mode=None, crop_info=None):
        """把一步编辑写进对应文件的 state，并刷新当前预览。

        before 默认取当前图；批量/连续操作时可以显式指定，避免共享状态被
        前一步覆盖后记错撤销基准。
        """
        target = state or self._state
        if target is not None:
            target.push(label, result, before=before)
            if crop_mode is not None:
                target.crop_mode = normalize_mode(crop_mode)
                target.crop_info = crop_info
            self._mirror_state()
            if target is self._state:
                self._set_current(result)
            self._refresh_file_status(target)
        else:
            # 演示文档/测试直接塞图时没有 DocState，退回单张临时栈
            self._push_undo(self._current if before is None else before)
            self._current = result
            self._set_current(result)

    def _push_undo(self, arr):
        """兼容旧接口：没有 DocState 时的临时撤销栈（演示/测试用）。"""
        if arr is None:
            return
        self._undo.append(arr)
        if len(self._undo) > self.MAX_HISTORY:
            self._undo.pop(0)
        self._redo = []
        self._sync_ui()

    def _refresh_file_status(self, state):
        if state is None or not state.path:
            return
        meta = state.status_text()
        if not state.applied:
            h, w = state.current.shape[:2]
            meta = "%d × %d px" % (w, h)
        self.file_panel.set_meta_for_path(
            state.path, meta, processed=bool(state.output_ready),
            tooltip="%s\n%s" % (state.path, state.detail_text()),
        )

    def _size_text(self, arr):
        return "%d × %d" % (arr.shape[1], arr.shape[0])

    # ------------------------------------------------------------------ 打开 / 文件

    @staticmethod
    def _desktop_dir():
        """返回当前用户的桌面目录；取不到时退回 home / 当前目录。"""
        path = QStandardPaths.writableLocation(QStandardPaths.DesktopLocation)
        if path and os.path.isdir(path):
            return path
        home = os.path.expanduser("~")
        for candidate in (os.path.join(home, "Desktop"), home):
            if candidate and os.path.isdir(candidate):
                return candidate
        return os.getcwd()

    def _open_start_dir(self):
        """打开图片对话框的起始目录：优先上次目录，首次使用/目录失效则回桌面。"""
        if self._last_dir and os.path.isdir(self._last_dir):
            return self._last_dir
        return self._desktop_dir()

    def on_open_images(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "打开图片", self._open_start_dir(),
            "图片文件 (*.jpg *.jpeg *.png *.bmp *.tif *.tiff *.webp);;所有文件 (*.*)",
        )
        if not paths:
            return
        self._last_dir = os.path.dirname(paths[0])
        self.add_files(paths)

    def add_files(self, paths):
        """统一的"加入文件"入口：对话框、拖放、命令行都走这里。"""
        if not paths:
            return
        existing = {os.path.normcase(os.path.abspath(p)) for p in self._files}
        added = skipped = dup = 0
        first_new = -1

        for p in paths:
            if not os.path.isfile(p):
                skipped += 1
                continue
            if os.path.splitext(p)[1].lower() not in SUPPORTED_EXT:
                skipped += 1
                continue
            key = os.path.normcase(os.path.abspath(p))
            if key in existing:
                dup += 1
                continue
            existing.add(key)
            self._files.append(p)
            row = self.file_panel.add_file(p)
            if first_new < 0:
                first_new = row
            added += 1

        self._sync_ui()

        if added == 0:
            if dup:
                self.toast.show_message("这些图片已经在列表里了", "info")
            elif skipped:
                self.toast.show_message("没有可识别的图片文件", "error")
            return

        if self._current_row < 0 and first_new >= 0:
            self.file_panel.select_row(first_new)

        self.status.showMessage("已加入 %d 张图片%s" % (
            added, "，跳过 %d 个不支持的文件" % skipped if skipped else ""), 5000)

    def on_select(self, row):
        if row < 0 or row >= len(self._files):
            return
        path = self._files[row]
        if path == self._current_path and self._current is not None:
            self._current_row = row
            return

        self.preview.end_manual(silent=True)
        self._current_row = row

        # 已经打开/处理过的图片：直接切回它自己的 state，不再重新读盘，
        # 也不清空撤销栈。这是"A 图切到 B 图后 A 的成果不消失"的关键。
        state = self._state_for(path)
        if state is not None:
            self._activate_state(state)
            self.status.showMessage("已切换到 %s" % os.path.basename(path), 5000)
            return

        def work():
            return load_image(path)

        def done(arr):
            self._current_path = path
            self._doc_name = os.path.basename(path)
            state = self._new_state(path, arr)
            self._activate_state(state)
            self.file_panel.set_meta(
                row, "%d × %d px" % (arr.shape[1], arr.shape[0]),
                tooltip="%s\n未处理" % path,
            )
            self.status.showMessage("已打开 %s" % os.path.basename(path), 6000)

        def fail(msg):
            self.file_panel.set_meta(row, "无法读取：%s" % msg, "error", tooltip=path)
            self.toast.show_message("无法读取 %s" % os.path.basename(path), "error", 3200)
            self.status.showMessage(
                "无法读取：%s（%s）" % (os.path.basename(path), msg), 8000
            )
            # 读失败时把“当前行”退回真正已加载的那一张。否则列表高亮停在坏图上，
            # 而 _current/_state 仍是上一张，后续滤镜、裁剪、输出都会作用在上一张，
            # 用户却以为在处理高亮的那张（审计 B2 发现的状态错位）。
            back = -1
            if self._current_path:
                key = self._path_key(self._current_path)
                for i, p in enumerate(self._files):
                    if self._path_key(p) == key:
                        back = i
                        break
            self._current_row = back
            self.file_panel.list.blockSignals(True)   # 只改高亮，不触发重新加载
            try:
                self.file_panel.select_row(back)
            finally:
                self.file_panel.list.blockSignals(False)
            self._sync_ui()

        self._run_task("正在打开图片…", work, done, fail)

    def _activate_state(self, state):
        """切换到某张图自己的编辑会话。

        进来先确保它的原图在（可能被 release 过，会从磁盘重读一次）；
        再把上一张的原图放掉——只有"当前这张"需要原图常驻。
        """
        prev = self._state
        try:
            state.ensure_original()      # release 过的图在这里从磁盘读回来
        except Exception as exc:         # noqa: BLE001  原图被删/改坏时仍允许看结果
            self.status.showMessage("原图重读失败：%s" % exc, 6000)
        if prev is not None and prev is not state:
            prev.release_original()
        self._state = state
        self._current_path = state.path
        self._doc_name = state.name
        self._mirror_state()
        self._set_current(state.current)
        self._refresh_file_status(state)

    def on_remove_row(self, row):
        if row < 0 or row >= len(self._files):
            return
        path = self._files[row]
        name = os.path.basename(path)
        was_current = (row == self._current_row)
        self._files.pop(row)
        self._states.pop(self._path_key(path), None)

        self.file_panel.list.blockSignals(True)
        self.file_panel.remove_row(row)
        self.file_panel.list.blockSignals(False)

        if not self._files:
            self._current_row = -1
            self._current_path = None
            self._doc_name = ""
            self._state = None
            self._original = None
            self._undo = []
            self._redo = []
            self.preview.clear()
            self._current = None
        elif was_current:
            self._current_row = -1
            self.file_panel.select_row(min(row, len(self._files) - 1))
        elif row < self._current_row:
            self._current_row -= 1
            self.file_panel.list.blockSignals(True)
            self.file_panel.select_row(self._current_row)
            self.file_panel.list.blockSignals(False)

        self._sync_ui()
        self.status.showMessage("已移除 %s" % name, 3000)

    def on_remove_current(self):
        if 0 <= self._current_row < len(self._files):
            self.on_remove_row(self._current_row)

    def on_next_file(self):
        if len(self._files) < 2:
            return
        row = (max(self._current_row, -1) + 1) % len(self._files)
        self.file_panel.select_row(row)

    def on_prev_file(self):
        if len(self._files) < 2:
            return
        row = (self._current_row - 1) % len(self._files)
        self.file_panel.select_row(row)

    # ------------------------------------------------------------------ 裁剪

    def on_perspective_crop(self):
        """首次点击：先自动识别一次，把选框预置到纸边再让用户微调；再次点击执行裁剪。"""
        if self._current is None:
            self.status.showMessage("请先打开图片", 3000)
            return

        if self.preview.is_manual():
            self._confirm_crop()
            return

        if self._task is not None and self._task.isRunning():
            self.status.showMessage("正在处理，请稍候", 2500)
            return

        src = self._current

        def work():
            # 和「自动框选」共用 detect_quad：找边、纸张精修、四边状态完全同源，
            # 否则手动预置框会比自动裁剪框少一层纸色精修，两个框对不上。
            return _batch_api().detect_quad(src)

        def done(result):
            if self._current is not src:
                return  # 识别期间切了图，直接放弃
            pts, reason, states, _info = result
            self.preview.begin_manual(pts)
            self.canvas.begin_crop()
            if pts is not None:
                self.status.showMessage(
                    "已按自动框选预置选框（与自动裁剪同一算法）："
                    "拖四角微调，Enter 完成，Esc 取消", 0)
            else:
                self.status.showMessage(
                    "未识别到纸边，已给默认选框：拖四角调整，Enter 完成，Esc 取消", 0)

        def fail(_message):
            if self._current is not src:
                return
            self.preview.begin_manual()
            self.canvas.begin_crop()
            self.status.showMessage(
                "自动识别失败，已给默认选框：拖四角调整，Enter 完成，Esc 取消", 0)

        self._run_task("正在识别纸张边缘…", work, done, fail)

    def _confirm_crop(self):
        if self._current is None or not self.preview.is_manual():
            return

        pts = self.preview.manual_points()
        src = self._current
        state = self._state
        mode = self._crop_mode
        self.preview.end_manual(silent=True)

        def work():
            from ..core.crop_output import render_crop

            return render_crop(src, pts, mode=mode)

        def done(result):
            if self._current is not src or self._state is not state:
                return  # 任务期间图片已切换，丢弃结果
            out, crop_info = result
            self._commit("裁剪", out, before=src, state=state,
                         crop_mode=mode, crop_info=crop_info)
            self.status.showMessage(
                "裁剪完成：%s（撤销可回退）" % self._size_text(out), 6000
            )

        self._run_task("正在透视裁剪…", work, done)

    def on_manual_cancelled(self):
        self.status.showMessage("已取消手动框选", 3000)

    # ------------------------------------------------------------------ 自动找边
    # 「自动框选」「手动框选预置框」「批量处理」共用 core.batch.detect_quad：
    # 同一条 detect_document_edges -> refine_quad_paper -> quad_report 链。

    def on_auto_detect(self):
        """自动框选：识别四边 -> 精修 -> 透视裁剪。"""
        self.preview.end_manual(silent=True)
        self._detect_and_crop("正在自动框选并裁剪…")

    @staticmethod
    def _crop_warning(states):
        """四边状态 -> 用户可读提示；自动与手动预置共用同一套文案。"""
        from ..core.paper import (
            SIDE_FRAME,
            SIDE_LOW,
            SIDE_MID,
            SIDE_NAMES,
            SIDE_UNVERIFIED,
        )

        if not states:
            return ""
        if SIDE_UNVERIFIED in states:
            return "；未识别到纸张颜色，本次未做颜色校验"
        weak = [SIDE_NAMES[i] for i, st in enumerate(states)
                if st in (SIDE_LOW, SIDE_FRAME)]
        if weak:
            return ("；%s边没有可分辨的纸边，已保留原图边界（这几条边不裁），"
                    "其余边已裁剪，请核对；可撤销后手动框选"
                    % "、".join(weak))
        if SIDE_MID in states:
            mid = "、".join(SIDE_NAMES[i] for i, st in enumerate(states)
                           if st == SIDE_MID)
            return "；%s边证据偏弱，已按检测结果裁剪，请核对" % mid
        return ""

    def _detect_and_crop(self, busy_text):
        """找边 + 裁剪 + 写入当前文件的独立撤销栈。"""
        if self._current is None:
            self.status.showMessage("请先打开图片", 3000)
            return

        src = self._current
        state = self._state
        mode = self._crop_mode

        def work():
            from ..core.crop_output import render_crop

            # 找边 + 精修 + 裁剪放在同一个后台任务里，避免两次遮罩闪烁
            pts, reason, states, _info = _batch_api().detect_quad(src)
            if pts is None:
                return {"status": reason, "states": states}
            out, crop_info = render_crop(src, pts, mode=mode)
            return {
                "status": "ok",
                "image": out,
                "states": states,
                "warn": self._crop_warning(states),
                "crop_mode": mode,
                "crop_info": crop_info,
            }

        def done(result):
            status = result["status"]
            if status == "no_edge":
                self.status.showMessage(
                    "未检测到明显的文档边缘（背景与纸张对比不足）。"
                    "请改用「手动框选」指定四角",
                    10000,
                )
                return
            if status == "full_frame":
                self.status.showMessage(
                    "没有可裁剪的边界：文档几乎占满画面，或背景太干净没有边缘。"
                    "已保持原图；需要时请用手动框选",
                    10000,
                )
                return
            if status == "unreliable":
                self.status.showMessage(
                    "检测到的边界不像一整张纸。可能有多张纸叠放或强反光，"
                    "请用手动框选",
                    10000,
                )
                return
            out = result["image"]
            if self._current is not src or self._state is not state:
                return
            self._commit("裁剪", out, before=src, state=state,
                         crop_mode=result.get("crop_mode"),
                         crop_info=result.get("crop_info"))
            self.status.showMessage(
                "自动框选完成：%s（撤销可回退）%s"
                % (self._size_text(out), result.get("warn", "")), 6000
            )

        self._run_task(busy_text, work, done)

    # ------------------------------------------------------------------ 滤镜

    def _filter_slot(self, key):
        """按钮槽函数工厂：每个滤镜一个独立入口，key 在这里固定，不受闭包晚绑定影响。"""
        return lambda: self.on_filter(key)

    def on_filter(self, key):
        """应用滤镜。界面层只认 key，怎么跑（走哪套算法）由
        sealscan/core/filters.py 的注册表决定。"""
        try:
            spec = filter_registry.get(key)
        except KeyError as exc:
            self.status.showMessage(str(exc), 6000)
            return

        if self._current is None:
            self.status.showMessage("请先打开图片", 3000)
            return

        self.preview.end_manual(silent=True)
        src = self._current.copy()
        state = self._state

        def work():
            return filter_registry.apply_filter(key, src)

        def done(out):
            if self._current is None or self._state is not state:
                return
            self._commit(spec.label, out, before=self._current, state=state)
            self.status.showMessage(
                "已应用「%s」：%s（撤销可回退）" % (spec.label, self._size_text(out)), 6000
            )

        def fail(message):
            self.status.showMessage("「%s」处理失败：%s" % (spec.label, message), 8000)

        self._run_task("正在处理（%s）…" % spec.label, work, done, fail)

    # ------------------------------------------------------------------ 批量处理

    def on_batch(self):
        """批量裁剪并增强：结果写进各图的独立状态，不落盘。

        已经处理过的图片会跳过，避免覆盖用户在单图上做过的微调；
        要重新批处理，先对那张图「还原原图」（Ctrl+R）。
        单批最多 ``MAX_BATCH_PAGES`` 张；结果逐页提交，不在 worker 里攒整批。
        """
        if not self._files:
            self.toast.show_message("先加入图片再批量处理", "info")
            return
        if self._task is not None and self._task.isRunning():
            self.status.showMessage("上一批任务还在处理中", 3000)
            return

        pending_all = []
        for row, path in enumerate(self._files):
            state = self._state_for(path)
            if state is not None and state.processed:
                continue
            pending_all.append((row, path))
        if not pending_all:
            self.toast.show_message(
                "全部图片都已处理；如需重做，请先对图片「还原原图」", "info", 6000)
            return

        # 单批上限：n11 这类 12MP 页处理峰值约 1.5GB，20 张是 Win7 4GB
        # 机器的安全线。超出时只处理队首 20 张，不静默丢掉后面的。
        deferred = max(0, len(pending_all) - self.MAX_BATCH_PAGES)
        pending = pending_all[:self.MAX_BATCH_PAGES]
        if deferred:
            self.toast.show_message(
                "单批最多 %d 张，本次先处理前 %d 张；剩余 %d 张处理完后再点一次"
                % (self.MAX_BATCH_PAGES, len(pending), deferred), "info", 8000)

        filter_key = self._default_filter.key if self._default_filter else None
        mode = self._crop_mode

        # on_item 在主线程逐页更新；这里只统计，不把整批结果图攒起来。
        batch = {"ok": 0, "failed": 0, "weak": 0, "empty": 0,
                 "first_error": None}

        def apply_item(item):
            path = item["path"]
            if "error" in item:
                batch["failed"] += 1
                batch["first_error"] = batch["first_error"] or (
                    os.path.basename(path), item["error"])
                self.file_panel.set_meta_for_path(
                    path, "处理失败：%s" % item["error"], state="error",
                    tooltip=path)
                return

            state = self._state_for(path)
            if state is None:
                # 原图按需重读：新建 state 时不带原图，省一份常驻
                state = self._new_state(path, None)
            state.replace_with_result(item["image"], item["labels"],
                                      item["reason"])
            state.crop_info = item.get("crop_info")
            if state.crop_info is not None:
                state.crop_mode = normalize_mode(item.get("crop_mode"))
            self._refresh_file_status(state)
            if state.applied:
                batch["ok"] += 1
            else:
                batch["empty"] += 1
            if item["reason"] == "weak_edge":
                batch["weak"] += 1
            # 非当前图片的原图不再常驻；需要时（还原/重处理）自动重读
            if state is not self._state:
                state.release_original()
            else:
                # 当前页正在显示，立刻把预览换成本页结果
                self._mirror_state()
                self._set_current(state.current)

        def work(progress, item_ready):
            total = len(pending)
            for index, (row, path) in enumerate(pending, 1):
                progress("正在处理 %d/%d · %s"
                         % (index, total, os.path.basename(path)))
                try:
                    state = self._state_for(path)
                    original = (state.ensure_original() if state is not None
                                else load_image(path))
                    # collect_steps=False：中间态（裁剪图）不随结果带回来，
                    # 处理完这一张就释放，20 张时能省下数百 MB
                    result = _batch_api().process_array(original, filter_key, crop_mode=mode,
                                           collect_steps=False)
                    payload = {"row": row, "path": path,
                               "image": result["image"],
                               "labels": result["labels"],
                               "reason": result["reason"],
                               "crop_info": result.get("crop_info"),
                               "crop_mode": result.get("crop_mode")}
                    # 逐页交给主线程：主线程接住后 worker 不再持有这张图
                    item_ready(payload)
                    del payload, result, original
                except Exception as exc:  # noqa: BLE001  单张失败不中断整批
                    item_ready({"row": row, "path": path, "error": str(exc)})
            return {"total": total}

        def done(_summary):
            self._batch_item_cb = None
            # 当前图片若在本批里，刷新预览；其他图片只更新列表状态。
            if self._state is not None:
                try:
                    self._state.ensure_original()
                except Exception as exc:  # noqa: BLE001  原图被删/改坏：只影响"还原"
                    self.status.showMessage("原图重读失败：%s" % exc, 6000)
                self._mirror_state()
                self._set_current(self._state.current)
            self._sync_ui()

            msg = "已处理 %d 张（结果留在列表，未输出）" % batch["ok"]
            if batch["weak"]:
                msg += "，%d 张弱边按白化处理" % batch["weak"]
            if batch["empty"]:
                msg += "，%d 张未找到纸边未处理" % batch["empty"]
            if batch["failed"]:
                msg += "，%d 张失败" % batch["failed"]
            if deferred:
                msg += "；剩余 %d 张请再点一次批量" % deferred
            self.toast.show_message(
                msg, "success" if not (batch["failed"] or batch["weak"] or batch["empty"])
                else "info", 7000)
            detail = msg
            if batch["failed"] and batch["first_error"]:
                detail += " · 首个失败：%s（%s）" % batch["first_error"]
            self.status.showMessage(detail, 10000)

        def fail(message):
            self._batch_item_cb = None
            self.toast.show_message("批量处理失败：%s" % message, "error", 5000)

        self._batch_item_cb = apply_item
        self._run_task("正在批量裁剪并增强…", work, done, fail,
                       with_progress=True, with_item=True,
                       on_item=self._on_batch_item)

    def on_export_all(self):
        """把所有已处理图片的当前结果输出到 Output（不再重复裁剪/滤镜）。"""
        states = []
        for path in self._files:
            state = self._state_for(path)
            if state is not None and state.output_ready and state.current is not None:
                states.append(state)
        if not states:
            self.toast.show_message("还没有已处理的图片可输出", "info", 5000)
            return
        if self._task is not None and self._task.isRunning():
            self.status.showMessage("上一批任务还在处理中", 3000)
            return

        out_dir = default_output_dir()
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        total = len(states)

        def work():
            os.makedirs(out_dir, exist_ok=True)
            saved, failed = [], []
            for index, state in enumerate(states, 1):
                try:
                    path = output_path(out_dir, stamp, index, total)
                    # 像素被等比缩小过就按 scale 折算来源 DPI，物理尺寸不跑偏；
                    # 没裁剪/原图裁剪则原样保留来源 DPI，未知就不写
                    dpi = output_dpi(state.source_dpi, state.crop_mode,
                                     state.crop_info)
                    save_image(path, state.current, dpi=dpi)
                    state.output_path = path
                    saved.append(path)
                except Exception as exc:  # noqa: BLE001
                    failed.append((state.name, str(exc)))
            return {"out_dir": out_dir, "saved": saved, "failed": failed}

        def done(result):
            saved = len(result["saved"])
            failed = result["failed"]
            # 程序目录不可写时会回退到用户目录，这时必须给出完整路径，
            # 否则用户按"Output"找不到文件
            where = os.path.basename(result["out_dir"])
            if where != "Output":
                where = result["out_dir"]
            msg = "已输出 %d 张到 %s" % (saved, where)
            if failed:
                msg += "，%d 张失败" % len(failed)
            self.toast.show_message(msg, "success" if not failed else "info", 7000,
                                    action_text="打开输出目录", action=self.on_open_output)
            detail = msg
            if failed:
                detail += " · 首个失败：%s（%s）" % failed[0]
            self.status.showMessage(detail, 10000)
            for state in states:
                self._refresh_file_status(state)

        def fail(message):
            self.toast.show_message("输出失败：%s" % message, "error", 5000)

        self._run_task("正在输出已处理图片…", work, done, fail)

    def _open_folder(self, path):
        """用资源管理器打开目录；不存在就先创建。"""
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as exc:
            self.toast.show_message("无法打开输出文件夹：%s" % exc, "error", 4000)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        self.status.showMessage("输出位置：%s" % path, 5000)

    def on_open_output(self):
        """打开批量输出目录（没有就建一个，避免用户找不到 Output）。"""
        self._open_folder(default_output_dir())

    # ------------------------------------------------------------------ 编辑

    def on_rotate(self):
        if self._current is None:
            self.status.showMessage("请先打开图片", 3000)
            return
        self.preview.end_manual(silent=True)
        rotated = np.ascontiguousarray(np.rot90(self._current, k=-1))
        self._commit("旋转", rotated, before=self._current)
        self.status.showMessage("已顺时针旋转 90°：%s（撤销可回退）"
                                % self._size_text(rotated), 4000)

    def on_undo(self):
        if self._state is not None and self._state.can_undo:
            self.preview.end_manual(silent=True)
            out = self._state.undo_step()
            self._mirror_state()
            self._set_current(out)
            self._refresh_file_status(self._state)
            self.status.showMessage("已撤销一步   %s" % self._size_text(out), 3000)
            return
        if not self._undo:
            self.status.showMessage("没有可撤销的操作", 3000)
            return
        self.preview.end_manual(silent=True)
        self._redo.append(self._current)
        self._current = self._undo.pop()
        self._set_current(self._current)
        self.status.showMessage("已撤销   %s" % self._size_text(self._current), 3000)

    def on_redo(self):
        if self._state is not None and self._state.can_redo:
            self.preview.end_manual(silent=True)
            out = self._state.redo_step()
            self._mirror_state()
            self._set_current(out)
            self._refresh_file_status(self._state)
            self.status.showMessage("已重做一步   %s" % self._size_text(out), 3000)
            return
        if not self._redo:
            self.status.showMessage("没有可重做的操作", 3000)
            return
        self.preview.end_manual(silent=True)
        self._undo.append(self._current)
        self._current = self._redo.pop()
        self._set_current(self._current)
        self.status.showMessage("已重做   %s" % self._size_text(self._current), 3000)

    def on_reset_original(self):
        if self._state is not None:
            try:
                original = self._state.ensure_original()   # 可能被 release 过
            except Exception as exc:  # noqa: BLE001  原图文件被删/改坏
                self.status.showMessage("原图重读失败：%s" % exc, 6000)
                return
            if self._current is original:
                self.status.showMessage("当前已是原图", 3000)
                return
            self.preview.end_manual(silent=True)
            out = self._state.reset()
            self._mirror_state()
            self._set_current(out)
            self._refresh_file_status(self._state)
            self.status.showMessage("已还原为原图", 3000)
            return

        if self._original is None:
            self.status.showMessage("尚未打开图片", 3000)
            return
        if self._current is self._original:
            self.status.showMessage("当前已是原图", 3000)
            return
        self.preview.end_manual(silent=True)
        self._push_undo(self._current)
        # 复制一份，避免后续处理改到"原图"本身
        self._set_current(self._original.copy())
        self.status.showMessage("已还原为原图", 3000)

    # ------------------------------------------------------------------ 输出

    def on_save(self):
        if self._current is None:
            self.status.showMessage("当前没有可输出的图片", 3000)
            return

        if self._current_path:
            default = suggest_output_name(self._current_path)
        else:
            default = os.path.join(self._last_dir or os.getcwd(), "output.jpg")

        path, _ = QFileDialog.getSaveFileName(
            self, "输出图片", default, "JPEG (*.jpg);;PNG (*.png);;所有文件 (*.*)"
        )
        if not path:
            return
        if not os.path.splitext(path)[1]:
            path += ".jpg"
        self._last_dir = os.path.dirname(path)

        try:
            if self._state is not None:
                dpi = output_dpi(self._state.source_dpi, self._state.crop_mode,
                                 self._state.crop_info)
            else:                              # 演示图没有来源文件
                dpi = None
            save_image(path, self._current, dpi=dpi)
        except Exception as exc:
            self.toast.show_message("输出失败：%s" % exc, "error", 4000)
            self.status.showMessage("输出失败：%s" % exc, 6000)
            return
        folder = os.path.dirname(path)
        self.toast.show_message("已输出 %s" % os.path.basename(path), "success", 7000,
                                action_text="打开位置",
                                action=lambda p=folder: self._open_folder(p))
        self.status.showMessage("已输出：%s" % path, 6000)

    # ------------------------------------------------------------------ 清空

    def on_clear(self):
        self._files = []
        self._current_row = -1
        self._current_path = None
        self._doc_name = ""
        self._states = {}
        self._state = None
        self._current = None
        self._original = None
        self._undo = []
        self._redo = []
        self.file_panel.clear()
        self.preview.clear()
        self._sync_ui()
        self.status.showMessage("已清空", 3000)

    # ------------------------------------------------------------------ 快捷键表 / 拖放

    def on_shortcuts(self):
        sheet = ShortcutSheet(self)
        sheet.exec_()

    def on_escape(self):
        if self.preview.is_manual():
            self.preview.end_manual()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.add_files(paths)
            event.acceptProposedAction()
        else:
            super().dropEvent(event)

    # ------------------------------------------------------------------ 演示

    def load_demo(self):
        """生成一张 A4 比例的模拟文档，便于看预览与框选效果。"""
        from PIL import Image, ImageDraw, ImageFont

        w, h = 1240, 1754  # A4 比例
        im = Image.new("RGB", (w, h), (252, 251, 248))
        d = ImageDraw.Draw(im)

        # PIL 默认字体不含中文，必须显式加载系统字体（Win7 自带微软雅黑）
        font_title = None
        font_body = None
        for path in (
            r"C:\Windows\Fonts\msyh.ttc",
            r"C:\Windows\Fonts\msyhbd.ttc",
            r"C:\Windows\Fonts\simhei.ttf",
        ):
            if os.path.exists(path):
                try:
                    font_title = ImageFont.truetype(path, 42)
                    font_body = ImageFont.truetype(path, 26)
                    break
                except Exception:
                    font_title = None

        if font_title is not None:
            d.text((90, 80), "采购合同", fill=(30, 30, 30), font=font_title)
            d.text((90, 145), "编号：XC-2026-1203", fill=(110, 110, 110), font=font_body)
        else:
            d.rectangle([90, 90, 480, 132], fill=(40, 40, 40))
            d.rectangle([90, 150, 380, 162], fill=(120, 120, 120))

        # 正文横线
        y = 230
        for i in range(18):
            line_w = 1060 - (i % 4) * 90
            d.rectangle([90, y, 90 + line_w, y + 4], fill=(110, 110, 110))
            y += 38

        # 红色印章
        cx, cy, r = 860, 1380, 118
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=(198, 40, 40), width=5)
        d.ellipse(
            [cx - r + 14, cy - r + 14, cx + r - 14, cy + r - 14],
            outline=(198, 40, 40),
            width=4,
        )
        if font_body is not None:
            d.text((cx - 62, cy - 16), "合同专用章", fill=(198, 40, 40), font=font_body)
        else:
            d.rectangle([cx - 62, cy - 8, cx + 62, cy + 8], fill=(198, 40, 40))

        arr = np.asarray(im, dtype=np.uint8)
        self.preview.end_manual(silent=True)
        self._state = None
        self._original = arr
        self._current_path = None
        self._doc_name = "演示文档"
        self._undo = []
        self._redo = []
        self._set_current(arr)
        self.status.showMessage("演示文档已加载", 6000)
