# -*- coding: utf-8 -*-
"""找边按钮端到端自检（单按钮版）。

「自动框选」一个按钮内部优先 OpenCV、失败退回 numpy，所以界面只应有一个入口：
  * 界面上有「自动框选」，且没有独立的「OpenCV找边」按钮；
  * 点击后确实裁剪摆正（尺寸变化）；
  * 结果压进撤销栈，撤销能回到处理前。

用法：
    PYTHONPATH=. python tests/test_detect_buttons.py
"""
import os
import sys

import numpy as np
from PyQt5.QtWidgets import QApplication, QPushButton

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_detect import make_doc_image             # noqa: E402
from test_filter_buttons import wait_task          # noqa: E402
from sealscan.gui.main_window import MainWindow    # noqa: E402


def main():
    app = QApplication(sys.argv)
    win = MainWindow()
    win.show()
    app.processEvents()

    failures = []

    def check(cond, msg, detail=""):
        print("  %-56s %s %s" % (msg, "OK" if cond else "FAIL", detail))
        if not cond:
            failures.append(msg)

    print("=== 1) 只有一个找边按钮 ===")
    buttons = {b.text(): b for b in win.findChildren(QPushButton)}
    check("界面上有按钮「自动框选」", "自动框选" in buttons)
    check("没有独立的「OpenCV找边」按钮", "OpenCV找边" not in buttons)
    check("「自动框选」有悬停说明", bool(buttons["自动框选"].toolTip()),
          buttons["自动框选"].toolTip())

    print()
    print("=== 2) 点击按钮 ===")
    rgb, _truth = make_doc_image()
    win._set_current(rgb.copy())
    win._undo = []
    win._redo = []
    app.processEvents()

    buttons["自动框选"].click()
    ok = wait_task(win, app)
    out = win._current
    check(ok and out is not None, "点击「自动框选」→ 任务完成")
    check(out is not None and out.shape != rgb.shape,
          "确实裁剪了：%s -> %s" % (rgb.shape, None if out is None else out.shape))

    before = rgb.copy()
    win.on_undo()
    app.processEvents()
    check(win._current is not None and np.array_equal(win._current, before),
          "可撤销回原状")

    print()
    print("=== 3) 未打开图片时的保护 ===")
    win._current = None
    win.on_auto_detect()
    app.processEvents()
    check(True, "没有图片时点击不崩溃")

    print()
    if failures:
        print("FAIL：%d 项" % len(failures))
        for f in failures:
            print("  - " + f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
