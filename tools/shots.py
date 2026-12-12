# -*- coding: utf-8 -*-
"""生成界面关键状态截图：打开 -> 框选 -> 调整四角 -> 裁剪结果。"""
import os
import sys

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication

from sealscan.core.image_io import load_image
from sealscan.gui.main_window import MainWindow

OUT = os.getcwd()
SRC = r"D:/workbuddy tool/docscan/repos/page-dewarp/example_input/boston_cooking_a.jpg"


def main():
    app = QApplication(sys.argv)
    w = MainWindow()
    w.resize(1240, 860)
    w.show()

    arr = load_image(SRC)
    w._original = arr
    w._set_current(arr)
    w.status.showMessage("boston_cooking_a.jpg   2448 × 3264", 0)

    def p1():
        w.grab().save(os.path.join(OUT, "shot_1_open.png"))
        w.on_perspective_crop()                 # 进入手动框选
        QTimer.singleShot(700, p2)

    def p2():
        w.grab().save(os.path.join(OUT, "shot_2_select.png"))
        # 把四角调成贴合书页的透视四边形（模拟用户拖拽后的状态）
        w.preview.set_manual_points([
            (205, 305), (2215, 258), (2262, 3105), (176, 3042),
        ])
        QApplication.processEvents()
        QTimer.singleShot(250, p3)

    def p3():
        w.grab().save(os.path.join(OUT, "shot_3_dragged.png"))
        w.on_perspective_crop()                 # 执行裁剪（同步）
        QTimer.singleShot(400, p4)

    def p4():
        w.grab().save(os.path.join(OUT, "shot_4_result.png"))
        print("cropped shape:", w._current.shape)
        print("undo depth:", len(w._undo))
        app.quit()

    QTimer.singleShot(700, p1)
    app.exec_()


if __name__ == "__main__":
    main()
