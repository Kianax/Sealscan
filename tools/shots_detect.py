# -*- coding: utf-8 -*-
"""演示 OpenCV 自动找边：原图（斜放）-> 裁剪结果（拉正）。"""
import os
import sys

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication

from sealscan.gui.main_window import MainWindow

OUT = os.getcwd()
sys.path.insert(0, os.path.join(OUT, "tests"))
from test_detect import make_doc_image  # noqa: E402


def main():
    app = QApplication(sys.argv)
    w = MainWindow()
    w.resize(1240, 860)
    w.show()

    arr, quad = make_doc_image()
    w._original = arr
    w._set_current(arr)
    w.status.showMessage("演示图：深色桌面上斜放的一张纸（透视 + 旋转）", 0)

    def p1():
        w.grab().save(os.path.join(OUT, "shot_detect_before.png"))
        w.on_auto_detect()
        QTimer.singleShot(400, p2)

    def p2():
        w.grab().save(os.path.join(OUT, "shot_detect_after.png"))
        print("cropped:", w._current.shape)
        app.quit()

    QTimer.singleShot(700, p1)
    app.exec_()


if __name__ == "__main__":
    main()
