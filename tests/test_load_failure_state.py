# -*- coding: utf-8 -*-
"""读图失败后的状态一致性自检（审计 B2）。

背景：`on_select` 先把 `_current_row` 指到被点的那一行，再后台读盘；
读失败时原来只弹提示，没有把这个指针退回去。结果列表高亮在坏图上、
`_current` / `_state` 还是上一张——之后按滤镜、裁剪、输出，作用的是上一张，
用户却以为在处理高亮的那张。

本用例断言：
  1) 好图 -> 坏图：失败后 `_current_row` 退回好图所在行，`_current_path` 不变；
  2) 坏图行出现「无法读取」提示；
  3) 一开始就点坏图（没有上一张）：行号为 -1，不崩、不显示假图。

用法：QT_QPA_PLATFORM=offscreen python tests/test_load_failure_state.py
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from PyQt5.QtWidgets import QApplication

from sealscan.gui.main_window import MainWindow

try:
    from sealscan.gui.file_list import META_ROLE
except ImportError:                      # 常量改名时退化为不校验文案
    META_ROLE = None

app = QApplication(sys.argv)


def wait_task(w, timeout=15.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if w._task is None:
            return True
        time.sleep(0.01)
    return False


def make_inputs():
    tmp = tempfile.mkdtemp(prefix="xsc_load_fail_")
    good = os.path.join(tmp, "good.png")
    import cv2
    arr = np.full((300, 400, 3), 245, np.uint8)
    arr[80:220, 60:340] = 40
    cv2.imencode(".png", arr)[1].tofile(good)

    bad = os.path.join(tmp, "bad.jpg")
    with open(bad, "wb") as f:
        f.write(b"\xff\xd8\xff\xe0" + b"\x00junk" * 400)
    return good, bad


def main():
    good, bad = make_inputs()
    w = MainWindow()
    w.resize(1100, 720)
    w.show()
    w.add_files([good, bad])
    app.processEvents()
    assert w._current_row == 0, "首张应被自动选中，实际 %s" % w._current_row
    assert wait_task(w), "首张加载超时"
    assert w._current is not None and w._current_path == good
    print("  OK  首张已加载，行=0")

    # 1) 点坏图：失败后指针必须退回好图
    w.on_select(1)
    assert wait_task(w), "坏图加载任务未结束"
    app.processEvents()
    assert w._current_row == 0, "失败后当前行没退回，_current_row=%s" % w._current_row
    assert w._current_path == good, "失败后当前路径被改：%s" % w._current_path
    assert w._current is not None, "失败后画布被清空了"
    assert w.file_panel.list.currentRow() == 0, \
        "列表高亮停在坏图行：%s" % w.file_panel.list.currentRow()
    if META_ROLE is not None:
        meta = w.file_panel.list.item(1).data(META_ROLE) or ""
        assert "无法读取" in meta, "坏图行没有可读失败提示：%r" % meta
        print("  OK  失败提示：%s" % meta)
    print("  OK  坏图失败后 行/路径/画面 三者一致")

    # 2) 再点好图仍正常（信号被 block 过，别把选择弄坏）
    w.on_select(0)
    app.processEvents()
    assert w._current_row == 0 and w._current_path == good
    print("  OK  失败后仍可正常切回好图")

    # 3) 全新窗口直接点坏图：没有上一张，行号应为 -1
    w2 = MainWindow()
    w2.resize(1100, 720)
    w2.show()
    w2.add_files([bad])
    app.processEvents()
    w2.on_select(0)
    assert wait_task(w2), "空白窗口加载坏图未结束"
    app.processEvents()
    assert w2._current_row == -1, "没有可退回的图时应为 -1，实际 %s" % w2._current_row
    assert w2._current is None
    print("  OK  无上一张时失败：行=-1、画面为空、不崩")

    # 4) 后台任务的失败消息不能是空白（MemoryError 的 str() 为空）
    from PyQt5.QtTest import QSignalSpy

    from sealscan.gui.busy import Task

    def boom(exc):
        def fn():
            raise exc
        return fn

    for exc, must in ((ValueError(), "ValueError"), (MemoryError(), "内存不足")):
        t = Task(boom(exc))
        spy = QSignalSpy(t.failed)
        t.start()
        assert t.wait(5000), "Task 未结束"
        app.processEvents()
        assert len(spy) == 1, "failed 信号没发出"
        msg = spy[0][0]
        assert msg and must in msg, "失败消息不合格：%r" % msg
        print("  OK  %s -> %s" % (exc.__class__.__name__, msg))

    print("\n全部通过")


if __name__ == "__main__":
    main()
