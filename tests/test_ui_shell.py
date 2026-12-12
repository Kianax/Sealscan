# -*- coding: utf-8 -*-
"""界面壳层集成自检（2026 重做版）。

守的是"壳层与业务是否接对了"，不测算法、不测像素：

1. theme.apply() 真的生效（字体 / 全局 QSS / 图标）；
2. 应用栏按钮文案与 tooltip（旧测试断言的文案不能被改掉）；
3. 应用栏主操作按钮由 filters.all_filters() 动态生成（当前只有「净化扫描」1 个）；
4. 快捷键 QAction 齐全（Ctrl+O/S/E、Ctrl+Shift+B、Z/Y/D/R、C、R、F1、Delete、Esc…）；
5. 忙碌遮罩按产品要求**没有取消按钮**，且能正常显示/隐藏；
6. 文件列表增删、计数、空态；
7. 缩放胶囊与状态栏文字联动；
8. 手动框选先自动识别预置选框，再切换"操作条 ↔ 缩放胶囊"；
9. 原图对比已移除（UI、Space 键与 preview 临时图接口都不在）；
10. 窗口最小尺寸放得下 1024×768 老屏。
"""

import os
import re
import sys
import tempfile
import time

import numpy as np
from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QApplication, QPushButton

from sealscan.core import filters as filter_registry
from sealscan.core.crop_output import MODE_A4_300, MODE_ORIGINAL
from sealscan.gui import icons, theme
from sealscan.gui.main_window import MainWindow

app = QApplication.instance() or QApplication(sys.argv)
theme.apply(app)

TMP = tempfile.mkdtemp(prefix="sealscan_uishell_")


def make_png(name, w=900, h=1200):
    from PIL import Image

    arr = np.full((h, w, 3), 245, dtype=np.uint8)
    arr[80:200, 80:520] = 40
    path = os.path.join(TMP, name)
    Image.fromarray(arr).save(path)
    return path


def check(label, ok, detail=""):
    print("  %-46s %s %s" % (label, "OK" if ok else "FAIL", detail))
    assert ok, label


def wait_idle(win, app, timeout=20.0):
    """等后台任务收尾（打开图片/找边都是 QThread）。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        task = getattr(win, "_task", None)
        if task is None or not task.isRunning():
            return True
        time.sleep(0.02)
    return False


print("--- 1) 主题与图标 ---")
check("全局 QSS 已装载", bool(app.styleSheet()))
check("字体为 Microsoft YaHei", app.font().family() == theme.FONT_FAMILY,
      app.font().family())
check("应用图标非空", not icons.app_icon().isNull())

win = MainWindow()
win.resize(1240, 860)
win.show()
app.processEvents()

print("--- 2) 应用栏 ---")
check("应用栏高度 64", win.app_bar.height() == theme.APP_BAR_H,
      "%d" % win.app_bar.height())
expect_bar = {
    "自动框选": win.btn_auto,
    "手动框选": win.btn_manual, "旋转": win.btn_rotate,
    "净化扫描": win.btn_purify, "输出": win.btn_export,
}
for text, btn in expect_bar.items():
    check("按钮「%s」文案/可点" % text,
          btn.text() == text and btn.cursor().shape() == 13,  # 13 = PointingHandCursor
          btn.text())
    check("按钮「%s」有 tooltip" % text, bool(btn.toolTip()), btn.toolTip()[:24])
check("保存按钮已移除（保存=输出）", not hasattr(win, "btn_save"))
check("顶栏「打开」已移除（只留左侧加号）", not hasattr(win, "btn_open"))
check("侧栏加号仍在且可点",
      win.file_panel.add_button.isVisible() and win.file_panel.add_button.isEnabled())
check("OpenCV 独立按钮已移除（并入自动框选）",
      not hasattr(win, "btn_opencv"))
check("净化扫描为白色次要按钮", win.btn_purify.property("variant") == "secondary",
      win.btn_purify.property("variant"))
check("输出为主色按钮且在应用栏最右", win.btn_export.property("variant") == "primary",
      win.btn_export.property("variant"))
check("输出按钮右边缘贴住应用栏右侧留白",
      win.btn_export.mapTo(win, QPoint(0, 0)).x() + win.btn_export.width()
      >= win.width() - 24,
      "%d / %d" % (win.btn_export.mapTo(win, QPoint(0, 0)).x()
                   + win.btn_export.width(), win.width()))
bar_buttons = [win.btn_undo, win.btn_redo, win.btn_auto, win.btn_manual,
               win.btn_rotate, win.btn_purify, win.btn_more, win.btn_export]
check("应用栏按钮已放大约 40%",
      all(b.height() >= 42 for b in bar_buttons),
      "min=%d" % min(b.height() for b in bar_buttons))
x_undo = win.btn_undo.mapTo(win, QPoint(0, 0)).x()
check("撤销位于应用栏左起 1/3",
      abs(x_undo - win.width() / 3.0) <= 4,
      "x=%d 1/3=%.0f" % (x_undo, win.width() / 3.0))
check("重做紧跟撤销",
      win.btn_redo.mapTo(win, QPoint(0, 0)).x() > x_undo + 20)
for btn, tip in ((win.btn_undo, "撤销"), (win.btn_redo, "重做"),
                 (win.btn_more, "更多")):
    check("图标按钮 tooltip 含「%s」" % tip, tip in btn.toolTip(), btn.toolTip())
check("默认裁剪规格为压缩裁剪",
      win._crop_mode == MODE_A4_300
      and win._crop_actions[MODE_A4_300].isChecked(),
      str(win._crop_mode))
check("箭头 tooltip 显示当前规格",
      "压缩裁剪" in win.btn_crop_mode.toolTip(), win.btn_crop_mode.toolTip())
check("裁剪规格菜单为压缩裁剪/裁剪原图",
      [a.text() for a in win.crop_menu.actions()] == ["压缩裁剪", "裁剪原图"],
      [a.text() for a in win.crop_menu.actions()])
win._crop_actions[MODE_ORIGINAL].trigger()
check("菜单可切到裁剪原图",
      win._crop_mode == MODE_ORIGINAL
      and win._crop_actions[MODE_ORIGINAL].isChecked(),
      str(win._crop_mode))
check("切到裁剪原图后 tooltip 同步",
      "裁剪原图" in win.btn_crop_mode.toolTip(), win.btn_crop_mode.toolTip())
win._crop_actions[MODE_A4_300].trigger()
check("菜单可切回压缩裁剪", win._crop_mode == MODE_A4_300, str(win._crop_mode))
check("裁剪规格箭头贴在自动框选右侧",
      win.crop_split.isAncestorOf(win.btn_crop_mode)
      and win.btn_crop_mode.x() >= win.btn_auto.x() + win.btn_auto.width(),
      "%d + %d -> %d" % (win.btn_auto.x(), win.btn_auto.width(),
                         win.btn_crop_mode.x()))
# 间隔按"视觉控件组"算：自动框选和右侧箭头是一组，箭头宽度不能算进间隔。
bar_groups = [win.btn_undo, win.btn_redo, win.crop_split, win.btn_manual,
              win.btn_rotate, win.btn_purify, win.btn_more, win.btn_export]
bar_x = [b.mapTo(win, QPoint(0, 0)).x() for b in bar_groups]
bar_gaps = [bar_x[i + 1] - (bar_x[i] + bar_groups[i].width())
            for i in range(len(bar_groups) - 1)]
check("应用栏 7 个间隔基本相等",
      max(bar_gaps) - min(bar_gaps) <= 2,
      "gaps=%s" % bar_gaps)
check("原图对比 UI 已删除",
      not hasattr(win.canvas, "compare")
      and not hasattr(win, "on_compare_pressed")
      and not hasattr(win.preview, "set_compare_image"))

print("--- 3) 主操作按钮（滤镜注册表驱动）---")
specs = filter_registry.all_filters()
check("滤镜数量 = 注册表数量", len(win._filter_buttons) == len(specs),
      "%d / %d" % (len(win._filter_buttons), len(specs)))
check("滤镜按钮文案 = spec.label",
      [b.text() for b in win._filter_buttons] == [s.label for s in specs],
      [b.text() for b in win._filter_buttons])
check("唯一滤镜已改名「净化扫描」",
      [s.label for s in specs] == ["净化扫描"],
      [s.label for s in specs])
check("滤镜按钮都有 tooltip", all(b.toolTip() for b in win._filter_buttons))
check("文件区计数初始为 0", win.file_panel.header.count.text() == "0")
check("侧栏宽度 320", win.sidebar.width() == theme.SIDEBAR_W)

print("--- 3b) 侧栏批量处理 ---")
check("批量按钮存在且默认禁用（无图）",
      win.btn_batch.text() == "批量裁剪并增强" and not win.btn_batch.isEnabled(),
      win.btn_batch.text())
check("批量说明只在 tooltip 里（界面无固定说明文字）",
      "Output" in win.btn_batch.toolTip() and not hasattr(win, "lbl_batch_hint"),
      win.btn_batch.toolTip())
check("输出已处理图片按钮在批量按钮下方且默认禁用",
      win.btn_export_all.text() == "输出已处理图片"
      and not win.btn_export_all.isEnabled()
      and win.btn_export_all.y() > win.btn_batch.y(),
      "%s @ y=%d" % (win.btn_export_all.text(), win.btn_export_all.y()))
check("侧栏有打开输出文件夹按钮",
      win.btn_open_output.text() == "打开 Output 文件夹" and win.btn_open_output.isEnabled(),
      win.btn_open_output.text())
check("侧栏加号按钮已放大",
      win.file_panel.add_button.height() >= 38,
      "%d" % win.file_panel.add_button.height())

# 「⋯」菜单：批量处理入口只保留侧栏按钮和快捷键，菜单里不再重复
from PyQt5.QtWidgets import QMenu
captured_menu = {}


def _fake_exec(menu, *args, **kwargs):
    captured_menu["texts"] = [a.text() for a in menu.actions()]
    return None


_orig_exec = QMenu.exec_
QMenu.exec_ = _fake_exec
try:
    win._open_more_menu()
finally:
    QMenu.exec_ = _orig_exec
check("「⋯」菜单已删除「批量处理」",
      all("批量处理" not in t for t in captured_menu.get("texts", [])),
      " / ".join(captured_menu.get("texts", [])))
check("「⋯」菜单显示版本号",
      any(("关于 Sealscan %s" % win.APP_VERSION) == t
          for t in captured_menu.get("texts", [])),
      " / ".join(captured_menu.get("texts", [])))

print("--- 4) 快捷键体系 ---")
pairs = {}
for act in win.actions():
    for ks in act.shortcuts():
        # toString() 在中文 Windows 上会把 Delete/PageDown 本地化成 Del/PgDown，
        # 这里统一按 Qt 的标准记号归一，免得断言被系统语言带偏。
        pairs[QKeySequence(ks).toString(QKeySequence.PortableText)] = act.text()
need = ["Ctrl+O", "Ctrl+S", "Ctrl+Z", "Ctrl+Shift+Z", "Ctrl+Y", "Ctrl+D",
        "C", "R", "Ctrl+R", "Ctrl+0", "Ctrl+1", "Del",
        "Esc", "F1", "Ctrl+Tab", "Ctrl+Shift+Tab", "PgDown", "PgUp",
        "Ctrl+E", "Ctrl+Shift+B", "Ctrl+Shift+S"]
missing = [k for k in need if k not in pairs]
check("快捷键齐全", not missing, "缺 %s" % missing if missing else "%d 条" % len(pairs))
for label, act in (("移除文件", win.act_remove), ("下一张", win.act_next),
                   ("上一张", win.act_prev), ("取消框选", win.act_escape)):
    check("QAction「%s」已挂快捷键" % label, len(act.shortcuts()) > 0,
          ", ".join(k.toString() for k in act.shortcuts()))

print("--- 5) 忙碌遮罩（无取消按钮）---")
cancel_like = [b.text() for b in win.busy.findChildren(QPushButton)
               if "取消" in b.text()]
check("遮罩内没有取消按钮", not cancel_like, cancel_like)
win.busy.show_busy("正在测试…")
app.processEvents()
check("遮罩可显示且盖满窗口", win.busy.isVisible() and win.busy.size() == win.size())
win.busy.hide_busy()
app.processEvents()
check("遮罩可隐藏", not win.busy.isVisible())

clicked = []
win.toast.show_message("已输出 test.jpg", "success", 5000,
                       action_text="打开位置", action=lambda: clicked.append(1))
app.processEvents()
check("成功提示带动作按钮", win.toast._action.isVisible())
check("有动作时提示可点（不吃掉鼠标）",
      not win.toast.testAttribute(Qt.WA_TransparentForMouseEvents))
win.toast._action.click()
check("动作按钮能触发回调", clicked == [1], str(clicked))
win.toast.hide()

print("--- 6) 文件列表 ---")
p1 = make_png("a.png")
p2 = make_png("b.png", 800, 600)
check("缩略图核心模块可读尺寸",
      __import__("sealscan.core.thumbs", fromlist=["x"]).image_size(p1) == (900, 1200))
win.add_files([p1, p2, p1, os.path.join(TMP, "不存在.jpg")])
wait_idle(win, app)
app.processEvents()
check("重复与坏路径被过滤", win.file_panel.count() == 2 and len(win._files) == 2)
check("计数标签同步", win.file_panel.header.count.text() == "2")
check("空态已隐藏", not win.file_panel.empty.isVisible())
check("首张被自动选中", win.file_panel.current_row() == 0)
check("有图后批量按钮可用", win.btn_batch.isEnabled())

win.on_remove_row(0)
app.processEvents()
check("移除后计数为 1", win.file_panel.count() == 1)
win.on_clear()
app.processEvents()
check("清空后回到空态",
      win.file_panel.count() == 0 and win.file_panel.empty.isVisible())
check("清空后批量按钮回到禁用", not win.btn_batch.isEnabled())

print("--- 7) 画布 / 缩放胶囊 / 状态栏 ---")
arr = np.full((1200, 900, 3), 240, dtype=np.uint8)
arr[100:300, 100:500] = 60
win._original = arr
win._set_current(arr)
app.processEvents()
pct = win.preview.zoom_percent()
check("缩放胶囊显示百分比",
      win.canvas.zoom.label.text() == "%d%%" % round(pct), win.canvas.zoom.label.text())
check("状态栏格式 宽 × 高 · 方向 · 缩放%",
      re.match(r"^900 × 1200 px\s+·\s+竖版\s+·\s+\d+%$", win.lbl_info.text()) is not None,
      win.lbl_info.text())
check("有图时滤镜按钮可用", all(b.isEnabled() for b in win._filter_buttons))
check("无图时撤销不可用", not win.btn_undo.isEnabled())

print("--- 8) 手动框选显隐 ---")
win.on_perspective_crop()
entered = False
t0 = time.time()
while time.time() - t0 < 20.0:
    app.processEvents()
    if win.preview.is_manual():
        entered = True
        break
    time.sleep(0.02)
check("点击手动框选：自动识别后进入框选", entered)
check("进入框选：操作条出现", win.canvas.crop_bar.isVisible())
check("进入框选：缩放胶囊让位", not win.canvas.zoom.isVisible())
win.on_escape()
app.processEvents()
check("Esc 退出框选：操作条隐藏", not win.canvas.crop_bar.isVisible())
check("Esc 退出框选：缩放胶囊回来", win.canvas.zoom.isVisible())
check("Esc 退出框选：画布退出手动态", not win.preview.is_manual())

print("--- 9) 旋转按钮 ---")
h0, w0 = win._current.shape[:2]
win.btn_rotate.click()
app.processEvents()
check("旋转按钮每次顺时针 90°", win._current.shape[:2] == (w0, h0),
      "%dx%d -> %dx%d" % (w0, h0, win._current.shape[1], win._current.shape[0]))
win.on_undo()
app.processEvents()
check("旋转可撤销", win._current.shape[:2] == (h0, w0))

print("--- 10) 老屏尺寸 ---")
check("最小尺寸 ≤ 1000×620 之外仍可用",
      win.minimumWidth() == 1000 and win.minimumHeight() == 620,
      "%d×%d" % (win.minimumWidth(), win.minimumHeight()))

print("\n界面壳层集成自检全部通过")
app.quit()
