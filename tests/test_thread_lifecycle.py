# -*- coding: utf-8 -*-
"""后台线程生命周期自检（审计 B3）。

覆盖三件事：
  1) 单任务闸门：一个任务在跑时，第二次 _run_task 必须被忽略（不能并行跑两条
     滤镜链，否则内存翻倍、结果互相覆盖）；
  2) 线程回收：任务结束后 QThread 子对象要被 deleteLater 清掉，连续跑 5 个
     任务不能越积越多；
  3) 运行中关窗：close() 必须被挂起（返回 False、窗口还在、_closing=True），
     任务结束后自动关窗（isVisible()=False、_closing=False），进程不 abort。
     —— 修复前这里是"等 3 秒后照关"，实测进程以 0xC0000409 崩溃。

用法：QT_QPA_PLATFORM=offscreen python tests/test_thread_lifecycle.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt5.QtCore import QThread
from PyQt5.QtWidgets import QApplication

from sealscan.gui.main_window import MainWindow

app = QApplication(sys.argv)


def spin(seconds, until=None):
    """转事件循环，直到 until() 为真或超时。"""
    t0 = time.time()
    while time.time() - t0 < seconds:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.01)
    return until() if until is not None else True


def main():
    # 1) 单任务闸门
    w = MainWindow()
    w.show()
    hits = []

    def slow(tag):
        def fn():
            hits.append(tag)
            time.sleep(0.8)
            return tag
        return fn

    w._run_task("任务A", slow("A"), lambda r: None)
    first = w._task
    time.sleep(0.05)
    w._run_task("任务B", slow("B"), lambda r: None)   # 应被忽略
    assert w._task is first, "第二个任务把在跑的任务替换掉了"
    assert spin(5, lambda: w._task is None), "任务A 没结束"
    time.sleep(0.1)
    app.processEvents()
    assert hits == ["A"], "闸门失效，跑了 %s" % hits
    print("  OK  单任务闸门：只跑了 A，B 被忽略")

    # 2) 线程回收（连续 5 个）
    for _ in range(5):
        w._run_task("回收", lambda: 1, lambda r: None)
        assert spin(3, lambda: w._task is None)
    spin(0.3)
    alive = [t for t in w.findChildren(QThread) if t.isRunning()]
    total = len(w.findChildren(QThread))
    assert not alive, "还有线程在跑：%d" % len(alive)
    assert total == 0, "QThread 子对象没回收，剩 %d 个" % total
    print("  OK  连续 5 个任务后 QThread 子对象=0")

    # 3) 运行中关窗：挂起 -> 任务结束后自动关
    w2 = MainWindow()
    w2.show()
    w2._run_task("长任务", slow("long"), lambda r: None)
    time.sleep(0.1)
    assert w2.close() is False, "任务在跑时 close() 不应直接成功"
    assert w2._closing is True, "没有进入挂起关闭状态"
    assert w2.isVisible(), "窗口被提前关掉了"
    print("  OK  运行中 close()：被挂起，窗口保留")

    assert spin(8, lambda: not w2.isVisible()), "任务结束后窗口没有自动关闭"
    assert w2._closing is False, "关闭标记没复位"
    print("  OK  任务结束后自动关窗，_closing 复位")

    print("\n全部通过")


if __name__ == "__main__":
    main()
