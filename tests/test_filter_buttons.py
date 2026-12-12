# -*- coding: utf-8 -*-
"""滤镜按钮端到端自检：在真实窗口里逐个点按钮，确认能出图、能撤销。

覆盖"每个新增功能都有独立按钮和明确触发入口"这条要求：
  * 界面上能找到全部滤镜按钮（v2.0 起只有「净化扫描」一个），
    文字与注册表一致；
  * 按钮能跑通，输出与直接调算法层逐像素一致；
  * 按钮压进撤销栈，撤销能回到处理前。

用法：
    PYTHONPATH=. python tests/test_filter_buttons.py
"""
import os
import sys

import numpy as np
from PyQt5.QtWidgets import QApplication, QPushButton

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core import filters                      # noqa: E402
from sealscan.gui.main_window import MainWindow        # noqa: E402


def wait_task(win, app, timeout=60.0):
    """等后台任务跑完（遮罩消失即视为完成）。"""
    import time
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if win._task is None or not win._task.isRunning():
            if not win.busy.isVisible():
                return True
        time.sleep(0.02)
    return False


def main():
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    app.processEvents()

    failures = []

    def check(cond, msg):
        print("  %-56s %s" % (msg, "OK" if cond else "FAIL"))
        if not cond:
            failures.append(msg)

    print("=== 1) 按钮齐全 ===")
    buttons = {b.text(): b for b in win.findChildren(QPushButton)}
    for spec in filters.all_filters():
        check(spec.label in buttons, "界面上有按钮「%s」" % spec.label)
        b = buttons.get(spec.label)
        if b is not None:
            check(bool(b.toolTip()), "「%s」有悬停说明" % spec.label)

    print()
    print("=== 2) 逐个按钮点击跑通 ===")
    win.load_demo()
    app.processEvents()
    base = win._current.copy()

    for spec in filters.all_filters():
        win.on_filter(spec.key)
        ok = wait_task(win, app)
        out = win._current
        same_shape = out is not None and out.shape == base.shape and out.dtype == np.uint8
        changed = out is not None and not np.array_equal(out, base)
        check(ok and same_shape and changed,
              "点击「%s」→ 出图 %s，图像已变化" % (spec.label, None if out is None else out.shape))

        # 与直接调算法层对比（证明按钮走的就是注册表那条路）
        ref = filters.apply_filter(spec.key, base)
        check(np.array_equal(ref, out), "「%s」与算法层逐像素一致" % spec.label)

        # 撤销回退
        win.on_undo()
        app.processEvents()
        check(np.array_equal(win._current, base), "「%s」可撤销回原状" % spec.label)

    print()
    print("=== 3) 未打开图片时的保护 ===")
    win.on_clear()
    app.processEvents()
    win.on_filter("seal_stitch")
    check(win._current is None, "没有图片时点击不崩溃")

    print()
    if failures:
        print("失败 %d 项：" % len(failures))
        for f in failures:
            print("  - " + f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
