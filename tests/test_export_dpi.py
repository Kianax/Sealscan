# -*- coding: utf-8 -*-
"""导出 DPI 的端到端自检（审计批次 C2 接线部分）。

单元口径已在 test_exif_dpi.py 里覆盖；这里验证 GUI 真能把"来源 DPI"
带进导出文件，而不是又退回硬编码 300 / 不写。

场景：
  1) 300 DPI 的来源图 + 压缩裁剪（小于 A4@300，不缩放）→ 输出 300 DPI；
  2) 600 DPI 的来源图 + 裁剪原图 → 输出 600 DPI（像素没动，物理尺寸不变）；
  3) 无 DPI 元数据的来源图 + 压缩裁剪 → 按约定写 300 DPI。

用法：QT_QPA_PLATFORM=offscreen python tests/test_export_dpi.py
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from PyQt5.QtWidgets import QApplication

from sealscan.core.crop_output import MODE_A4_300, MODE_ORIGINAL
from sealscan.core.dpi_meta import read_source_dpi
from sealscan.gui import main_window as mw_module
from sealscan.gui.main_window import MainWindow

app = QApplication(sys.argv)


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError("%s 失败 %s" % (name, detail))
    print("  OK  %s %s" % (name, detail))


def make_doc(path, dpi=None):
    """深色桌面 + 斜放白纸（自带一点透视），可选写入 DPI。"""
    w, h = 900, 700
    quad = [(120, 90), (760, 140), (700, 620), (90, 560)]
    pw, ph = 620, 820
    paper = Image.new("RGB", (pw, ph), (247, 245, 240))
    pd = ImageDraw.Draw(paper)
    pd.rectangle([70, 70, 420, 104], fill=(55, 55, 55))
    for y in range(150, ph - 80, 36):
        pd.line([(60, y), (pw - 60, y)], fill=(125, 125, 125), width=4)
    src = np.float32([[0, 0], [pw, 0], [pw, ph], [0, ph]])
    m = cv2.getPerspectiveTransform(src, np.float32(quad))
    warped = cv2.warpPerspective(np.asarray(paper), m, (w, h))
    mask = cv2.warpPerspective(np.full((ph, pw), 255, np.uint8), m, (w, h))
    out = np.full((h, w, 3), 52, np.uint8)
    out[mask > 127] = warped[mask > 127]
    out = np.asarray(Image.fromarray(out).filter(ImageFilter.GaussianBlur(0.8)))
    kwargs = {"dpi": (dpi, dpi)} if dpi else {}
    Image.fromarray(out).save(path, quality=95, **kwargs)
    return path


def wait_task(w, timeout=60.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if w._task is None:
            return True
        time.sleep(0.01)
    return False


def main():
    tmp = tempfile.mkdtemp(prefix="xsc_exportdpi_")
    out_dir = os.path.join(tmp, "out")
    mw_module.default_output_dir = lambda: out_dir   # 不污染真实 Output

    a = make_doc(os.path.join(tmp, "src300.jpg"), dpi=300)
    b = make_doc(os.path.join(tmp, "src600.jpg"), dpi=600)
    c = make_doc(os.path.join(tmp, "src_none.jpg"), dpi=None)
    check("来源 300 可读", read_source_dpi(a) == 300, str(read_source_dpi(a)))
    check("来源 600 可读", read_source_dpi(b) == 600, str(read_source_dpi(b)))
    check("无元数据为未知", read_source_dpi(c) is None, str(read_source_dpi(c)))

    # 1) 300 DPI + 压缩裁剪（图小于 A4@300，不缩放）
    w = MainWindow()
    w.show()
    w.add_files([a])
    assert wait_task(w), "打开超时"
    w._set_crop_mode(MODE_A4_300, announce=False)
    w.on_batch()
    assert wait_task(w), "批量超时"
    state = w._state_for(a)
    check("裁剪未缩放", state.crop_info and state.crop_info["scale"] >= 1.0,
          str(state.crop_info and state.crop_info["scale"]))
    w.on_export_all()
    assert wait_task(w), "输出超时"
    exported = sorted(os.listdir(out_dir))
    check("输出 1 张", len(exported) == 1, str(exported))
    got = read_source_dpi(os.path.join(out_dir, exported[0]))
    check("300 DPI 来源 -> 输出 300", got == 300, str(got))
    w.close()

    # 2) 600 DPI + 裁剪原图 -> 600 DPI
    out_dir2 = os.path.join(tmp, "out2")
    mw_module.default_output_dir = lambda: out_dir2
    w2 = MainWindow()
    w2.show()
    w2.add_files([b])
    assert wait_task(w2), "打开超时"
    w2._set_crop_mode(MODE_ORIGINAL, announce=False)
    w2.on_batch()
    assert wait_task(w2), "批量超时"
    st2 = w2._state_for(b)
    check("原图模式未缩放", st2.crop_info and st2.crop_info["scale"] == 1.0)
    w2.on_export_all()
    assert wait_task(w2), "输出超时"
    exported2 = sorted(os.listdir(out_dir2))
    got2 = read_source_dpi(os.path.join(out_dir2, exported2[0]))
    check("600 DPI 来源 + 原图模式 -> 600", got2 == 600, str(got2))
    w2.close()

    # 3) 无元数据 + 压缩裁剪 -> 按约定 300
    out_dir3 = os.path.join(tmp, "out3")
    mw_module.default_output_dir = lambda: out_dir3
    w3 = MainWindow()
    w3.show()
    w3.add_files([c])
    assert wait_task(w3), "打开超时"
    w3._set_crop_mode(MODE_A4_300, announce=False)
    w3.on_batch()
    assert wait_task(w3), "批量超时"
    w3.on_export_all()
    assert wait_task(w3), "输出超时"
    exported3 = sorted(os.listdir(out_dir3))
    got3 = read_source_dpi(os.path.join(out_dir3, exported3[0]))
    check("未知来源 -> 300", got3 == 300, str(got3))
    w3.close()

    print("\n全部通过")


if __name__ == "__main__":
    main()
