# -*- coding: utf-8 -*-
"""深色视口适配自检：图片按自身比例 contain，不再固定在 A4 纸上。

要守住：
1. 图片适配矩形 = 图片自身宽高比，至少一边贴住视口内容区；
2. 视口里没有白纸底，图片之外是深色画布；
3. 滚轮放大到 cover 时图片盖满整个内容区；
4. 平移夹紧不会把图片拖出视口；
5. 空态是深色画布，不写说明文字。
"""
import sys

import numpy as np
from PyQt5.QtCore import QPoint
from PyQt5.QtWidgets import QApplication

from sealscan.gui import theme
from sealscan.gui.preview import PreviewWidget

app = QApplication(sys.argv)

pw = PreviewWidget()
pw.resize(900, 700)
pw.show()

CANVAS = tuple(int(theme.CANVAS.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))


def sample(p, rect, n=9):
    """在矩形内均匀取点，返回每个点的 RGB。"""
    img = p.grab().toImage()
    out = []
    for i in range(n):
        for j in range(n):
            x = int(rect.left() + (rect.width() - 1) * (i + 0.5) / n)
            y = int(rect.top() + (rect.height() - 1) * (j + 0.5) / n)
            x = min(max(x, 0), img.width() - 1)
            y = min(max(y, 0), img.height() - 1)
            c = img.pixelColor(x, y)
            out.append((c.red(), c.green(), c.blue()))
    return out


def near(c, target, tol=12):
    return all(abs(c[k] - target[k]) < tol for k in range(3))


def check(name, iw, ih):
    # 整张图用一个"既不是画布也不是白色"的颜色，方便判断覆盖范围
    fill = (200, 60, 60) if iw > ih else (60, 120, 60)
    if iw == ih:
        fill = (60, 60, 200)
    arr = np.zeros((ih, iw, 3), dtype=np.uint8)
    arr[:, :] = fill
    pw.set_image(arr)
    app.processEvents()

    cr = pw.content_rect()
    fit = pw.fit_rect()
    print("--- %s（%d × %d）---" % (name, iw, ih))
    print("内容区 %.1f × %.1f  图片适配 %.1f × %.1f" % (
        cr.width(), cr.height(), fit.width(), fit.height()))

    # 1) 图片比例 = 原图比例，且至少一边贴住内容区
    assert abs(fit.width() / fit.height() - float(iw) / ih) < 0.01, "图片没有按自身比例适配"
    assert fit.width() <= cr.width() + 1, "适配宽度超出内容区"
    assert fit.height() <= cr.height() + 1, "适配高度超出内容区"
    assert (abs(fit.width() - cr.width()) < 1.5
            or abs(fit.height() - cr.height()) < 1.5), "图片没有贴住任何一边"

    # 2) 图片外的四角是深色画布，不是白纸
    corners = [
        (cr.left() + 4, cr.top() + 4),
        (cr.right() - 4, cr.top() + 4),
        (cr.left() + 4, cr.bottom() - 4),
        (cr.right() - 4, cr.bottom() - 4),
    ]
    img = pw.grab().toImage()
    for x, y in corners:
        c = img.pixelColor(int(x), int(y))
        got = (c.red(), c.green(), c.blue())
        assert near(got, CANVAS) or near(got, fill), "视口角落既不是画布也不是图片: %s" % (got,)

    # 3) 放大到 cover：内容区应全部被图片盖住
    cover = pw.cover_zoom()
    pw._set_zoom(cover, QPoint(int(cr.center().x()), int(cr.center().y())))
    app.processEvents()
    d = pw.disp_rect()
    print("cover=%.2fx  显示区 %.1f × %.1f" % (cover, d.width(), d.height()))
    assert d.width() >= cr.width() - 1.5 and d.height() >= cr.height() - 1.5, \
        "cover 后仍有方向没铺满视口"
    pts = sample(pw, cr.adjusted(3, 3, -3, -3))
    hit = sum(1 for c in pts if near(c, fill))
    assert hit == len(pts), "cover 后内容区仍有画布露出"

    # 4) 平移夹紧：拖到极限也不能把图拖出视口
    pw._off_x = 1e9
    pw._off_y = 1e9
    pw._clamp_off()
    app.processEvents()
    d2 = pw.disp_rect()
    assert d2.left() <= cr.left() + 1.5, "向右拖到底后左侧露出画布"
    assert d2.top() <= cr.top() + 1.5, "向下拖到底后上方露出画布"

    pw.reset_zoom()
    app.processEvents()


check("横版图片", 2400, 900)
check("A4 竖版文档", 1240, 1754)
check("超宽全景", 3000, 600)
check("方形", 1000, 1000)

# 空态：整块深色画布，没有白纸，也没有说明文字
pw.clear()
app.processEvents()
cr = pw.content_rect()
print("--- 空态 ---")
print("内容区 %.1f × %.1f" % (cr.width(), cr.height()))
assert pw._paper_label() == "", "空态仍输出说明文字"
pts = sample(pw, cr.adjusted(4, 4, -4, -4))
assert all(near(c, CANVAS) for c in pts), "空态画布里仍有白纸/文字"

print("\n全部通过")
