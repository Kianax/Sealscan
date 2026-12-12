# -*- coding: utf-8 -*-
"""EXIF 转正与输出 DPI 口径自检（审计批次 C2/C3）。

C3（EXIF 旋转）为什么重要：
    相机/手机竖拍时像素是横着存的，靠 EXIF Orientation 标记方向。裸读像素
    会得到躺倒的图；转正后又不能把 Orientation 原样带进输出，否则看图软件
    会再转一次（双重旋转）。

C2（DPI 元数据）为什么重要：
    输出文件若不带 DPI，Windows 默认按 96/72 DPI 打印，A4 会印成 1.3 倍；
    压缩裁剪把像素等比缩小后，DPI 必须按 scale 折算，物理尺寸才不变。

本用例断言：
  1) Orientation 1–8 八种朝向读进来后与"正立参考图"逐像素一致；
  2) 输出文件不带 Orientation（1 或不存在）；
  3) save_image 写 300 DPI 后 JFIF 密度=300、PIL 读回 300；不传时不写；
  4) read_source_dpi 能读 JPEG/PNG/TIFF，读不到/不可信返回 None；
  5) output_dpi：600→压一半=300，200→不压=200，未知→300（压缩模式），
     原图模式/未裁剪保留来源 DPI。

用法：python tests/test_exif_dpi.py
"""
import os
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from PIL import Image

from sealscan.core.dpi_meta import MIN_DPI, output_dpi, read_source_dpi
from sealscan.core.image_io import load_image, save_image

#: EXIF Orientation -> Pillow 把"raw"转成"正立"用的变换
_ORIENT_METHOD = {
    1: None,
    2: Image.FLIP_LEFT_RIGHT,
    3: Image.ROTATE_180,
    4: Image.FLIP_TOP_BOTTOM,
    5: Image.TRANSPOSE,
    6: Image.ROTATE_270,
    7: Image.TRANSVERSE,
    8: Image.ROTATE_90,
}
_INVERSE = {
    6: Image.ROTATE_90,      # 正立 -> raw：转 90°（读的时候再转 270° 回来）
    8: Image.ROTATE_270,
}


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError("%s 失败 %s" % (name, detail))
    print("  OK  %s %s" % (name, detail))


def upright_scene():
    """四象限 + 顶部绿条，任何旋转/镜像都能唯一识别。"""
    arr = np.zeros((80, 120, 3), np.uint8)
    arr[:40, :60] = (255, 0, 0)       # 左上 红
    arr[:40, 60:] = (0, 255, 0)       # 右上 绿
    arr[40:, :60] = (0, 0, 255)       # 左下 蓝
    arr[40:, 60:] = (255, 255, 0)     # 右下 黄
    arr[:6, :] = (255, 255, 255)      # 顶部白条（镜像时到下面）
    return arr


def make_raw(upright, orientation):
    im = Image.fromarray(upright)
    if orientation == 1:
        return im
    if orientation in _INVERSE:
        return im.transpose(_INVERSE[orientation])
    # 其他变换都是自逆的
    return im.transpose(_ORIENT_METHOD[orientation])


def exif_checks(tmp):
    upright = upright_scene()
    for o in range(1, 9):
        raw = make_raw(upright, o)
        path = os.path.join(tmp, "orient_%d.png" % o)
        exif = Image.Exif()
        exif[274] = o
        raw.save(path, exif=exif.tobytes())

        got = load_image(path)
        check("Orientation %d 转正" % o,
              got.shape == upright.shape and np.array_equal(got, upright),
              "shape=%s diff=%d" % (got.shape, int(np.abs(
                  got.astype(np.int16) - upright.astype(np.int16)).max())))

    # 输出不带 Orientation：先读一张带 tag 的，再存，读回来 tag 必须没了
    src = os.path.join(tmp, "orient_6.png")
    out = os.path.join(tmp, "out.jpg")
    save_image(out, load_image(src), dpi=300)
    tag = Image.open(out).getexif().get(274)
    check("输出不带 Orientation", tag in (None, 1), "tag=%r" % (tag,))


def dpi_checks(tmp):
    arr = np.full((100, 80, 3), 220, np.uint8)

    p300 = os.path.join(tmp, "dpi300.jpg")
    save_image(p300, arr, dpi=300)
    im = Image.open(p300)
    check("JPEG 读回 300 DPI", im.info.get("dpi") == (300, 300), str(im.info.get("dpi")))
    with open(p300, "rb") as f:
        raw = f.read()
    i = raw.find(b"JFIF")
    units, xd, yd = raw[i + 7], struct.unpack(">H", raw[i + 8:i + 10])[0], \
        struct.unpack(">H", raw[i + 10:i + 12])[0]
    check("JFIF 密度 300×300（单位=英寸）", units == 1 and xd == 300 and yd == 300,
          "units=%d %d×%d" % (units, xd, yd))
    check("read_source_dpi 读 JPEG", read_source_dpi(p300) == 300,
          str(read_source_dpi(p300)))

    pnone = os.path.join(tmp, "dpi_none.jpg")
    save_image(pnone, arr)
    check("不传 dpi 时不写密度", read_source_dpi(pnone) is None,
          str(read_source_dpi(pnone)))

    ppng = os.path.join(tmp, "dpi300.png")
    save_image(ppng, arr, dpi=300)
    v = read_source_dpi(ppng)
    check("PNG pHYs 读回 ≈300", v is not None and abs(v - 300) <= 1, str(v))

    ptif = os.path.join(tmp, "dpi300.tif")
    save_image(ptif, arr, dpi=300)
    check("TIFF 读回 300", read_source_dpi(ptif) == 300, str(read_source_dpi(ptif)))

    bad = os.path.join(tmp, "crazy.jpg")
    save_image(bad, arr, dpi=1)          # 写进去但不可信
    check("离谱 DPI 视为未知", read_source_dpi(bad) is None, str(read_source_dpi(bad)))


def policy_checks():
    check("600 压一半 -> 300", output_dpi(600, "a4_300", {"scale": 0.5}) == 300)
    check("600 不压（小票）-> 600", output_dpi(600, "a4_300", {"scale": 1.0}) == 600)
    check("200 不压 -> 200", output_dpi(200, "a4_300", {"scale": 1.0}) == 200)
    check("未知来源压缩模式按 300", output_dpi(None, "a4_300", {"scale": 0.5}) == 300)
    check("原图裁剪保留来源", output_dpi(600, "original", {"scale": 1.0}) == 600)
    check("只旋转保留来源", output_dpi(300, None, None) == 300)
    check("未知来源不写", output_dpi(None, "original", {"scale": 1.0}) is None)
    check("缩放系数缺失按 1.0", output_dpi(300, "a4_300", {}) == 300)
    check("下限不越过 1", output_dpi(MIN_DPI, "a4_300", {"scale": 0.01}) >= 1,
          str(output_dpi(MIN_DPI, "a4_300", {"scale": 0.01})))


def main():
    tmp = tempfile.mkdtemp(prefix="xsc_exif_")
    print("[1] EXIF Orientation 1–8")
    exif_checks(tmp)
    print("[2] 输出 DPI 写入与回读")
    dpi_checks(tmp)
    print("[3] 导出 DPI 策略")
    policy_checks()
    print("\n全部通过")


if __name__ == "__main__":
    main()
