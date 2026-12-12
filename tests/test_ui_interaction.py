# -*- coding: utf-8 -*-
"""交互逻辑自检：角点拖拽、整体拖动、缩放坐标往返、右键退出。"""
import sys

import numpy as np
from PyQt5.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtWidgets import QApplication

from sealscan.gui.main_window import MainWindow

app = QApplication(sys.argv)
w = MainWindow()
w.resize(1240, 860)
w.show()

# 用合成图（快速、尺寸可控）
h, wd = 1200, 900
arr = np.full((h, wd, 3), 240, dtype=np.uint8)
arr[200:400, 150:700] = 60
w._original = arr
w._set_current(arr)
app.processEvents()


def send(kind, pos, buttons, button):
    ev = QMouseEvent(kind, QPointF(pos), button, buttons, Qt.NoModifier)
    QApplication.sendEvent(w.preview, ev)


print("--- 1) 进入框选 ---")
w.preview.begin_manual()
app.processEvents()
pts0 = w.preview.manual_points()
print("初始四点:", [(round(p[0]), round(p[1])) for p in pts0])
assert len(pts0) == 4

print("--- 2) 拖拽右上角（屏幕 -120, +60）---")
vx, vy = w.preview.img_to_view(*pts0[1])
s0 = w.preview._scale0()
send(QEvent.MouseButtonPress, QPoint(int(vx), int(vy)), Qt.LeftButton, Qt.LeftButton)
send(QEvent.MouseMove, QPoint(int(vx) - 120, int(vy) + 60), Qt.LeftButton, Qt.NoButton)
send(QEvent.MouseButtonRelease, QPoint(int(vx) - 120, int(vy) + 60), Qt.NoButton, Qt.LeftButton)
app.processEvents()
pts1 = w.preview.manual_points()
dx = pts1[1][0] - pts0[1][0]
dy = pts1[1][1] - pts0[1][1]
print("实际位移: %.1f, %.1f   预期: %.1f, %.1f" % (dx, dy, -120 / s0, 60 / s0))
assert abs(dx - (-120 / s0)) < 2, "角点 X 位移不对"
assert abs(dy - (60 / s0)) < 2, "角点 Y 位移不对"
assert pts1[0] == pts0[0], "其他角被误改"

print("--- 3) 框内整体拖动（屏幕 +40, +40）---")
cx = sum(p[0] for p in pts1) / 4.0
cy = sum(p[1] for p in pts1) / 4.0
vcx, vcy = w.preview.img_to_view(cx, cy)
send(QEvent.MouseButtonPress, QPoint(int(vcx), int(vcy)), Qt.LeftButton, Qt.LeftButton)
send(QEvent.MouseMove, QPoint(int(vcx) + 40, int(vcy) + 40), Qt.LeftButton, Qt.NoButton)
send(QEvent.MouseButtonRelease, QPoint(int(vcx) + 40, int(vcy) + 40), Qt.NoButton, Qt.LeftButton)
app.processEvents()
pts2 = w.preview.manual_points()
moves = [(round(p2[0] - p1[0], 1), round(p2[1] - p1[1], 1)) for p1, p2 in zip(pts1, pts2)]
print("四角各自位移:", moves)
assert len(set(moves)) == 1, "整体拖动时四角位移应完全一致"

print("--- 4) 缩放 2x 后坐标往返 ---")
from PyQt5.QtCore import QPoint as QP
w.preview._set_zoom(2.0, QP(w.preview.width() // 2, w.preview.height() // 2))
app.processEvents()
ok = True
for pt in [(0, 0), (450, 600), (899, 1199), (123, 987)]:
    vx, vy = w.preview.img_to_view(pt[0], pt[1])
    ix, iy = w.preview.view_to_img(vx, vy)
    if abs(ix - pt[0]) > 0.5 or abs(iy - pt[1]) > 0.5:
        ok = False
        print("  往返误差过大:", pt, "->", (round(ix, 2), round(iy, 2)))
print("缩放后坐标往返一致:", ok)
assert ok

print("--- 5) 右键退出框选 ---")
send(QEvent.MouseButtonPress, QPoint(400, 400), Qt.RightButton, Qt.RightButton)
app.processEvents()
print("manual mode:", w.preview.is_manual())
assert not w.preview.is_manual()

print("--- 6) 裁剪尺寸校验 ---")
from sealscan.core.warp import warp_perspective
w.preview.reset_zoom()
out = warp_perspective(arr, [(100, 150), (800, 150), (800, 1050), (100, 1050)])
print("裁剪输出:", out.shape)
assert out.shape[0] > 0 and out.shape[1] > 0

print("\n全部交互自检通过")
app.quit()
