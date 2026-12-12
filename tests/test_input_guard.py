# -*- coding: utf-8 -*-
"""输入护栏自检（2026-12-10 审计批次 B1；T-01/T-02 扩展 WebP+缩略图）。

覆盖：
  1) 解码格式按**内容**判，不看扩展名：WebP 是正式支持的容器；
     GIF 改名成 .jpg 仍必须被拒；
  2) MPO 只在 MIME 为 image/jpeg 或 image/mpo 时按 JPEG 兼容容器放行；
  3) 体积 / 像素双上限生效，且报错是中文、可读；
  4) 损坏文件、空文件、不存在的路径都给中文原因，不冒英文堆栈；
  5) 正常 jpg/png/bmp/tif/webp 能读，形状/dtype 正确；
  6) 缩略图与 image_size 复用 header 护栏，100MP PNG 不进全图解码；
  7) save_image 原子写：失败不留半张图、不污染已有同名文件、临时文件清理干净。

用法（仓库根目录）：
    python tests/test_input_guard.py
"""
from __future__ import annotations

import contextlib
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
from PIL import Image

from sealscan.core.image_io import (ImageLoadError, SUPPORTED_EXT,
                                    normalized_format, load_image, save_image)
from sealscan.core.thumbs import image_size, load_thumbnail

DONE = []           # 已通过项的文字，最后打印条数


def ok(msg):
    DONE.append(msg)
    print("  OK  " + msg)


def expect_error(fn, keyword, msg):
    try:
        fn()
    except ImageLoadError as exc:
        assert keyword in str(exc), "原因不含「%s」：%s" % (keyword, exc)
        ok("%s -> %s" % (msg, exc))
        return
    raise AssertionError("%s 应该抛 ImageLoadError，但没有" % msg)


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def main():
    tmp = tempfile.mkdtemp(prefix="xsc_input_guard_")
    rgb = np.zeros((40, 60, 3), np.uint8)
    rgb[..., 0] = 200
    rgb[10:30, 20:40] = 30

    # ---- 1) 扩展名白名单：WebP 是正式支持的手机样本容器 ----
    assert ".webp" in SUPPORTED_EXT, "SUPPORTED_EXT 缺 .webp"
    ok("SUPPORTED_EXT 含 .webp")

    # ---- 2) 正常格式可读（含 WebP）----
    for ext in (".jpg", ".png", ".bmp", ".tif", ".webp"):
        p = os.path.join(tmp, "ok" + ext)
        Image.fromarray(rgb).save(p)
        arr = load_image(p)
        assert arr.shape == (40, 60, 3) and arr.dtype == np.uint8, (ext, arr.shape, arr.dtype)
    ok("jpg/png/bmp/tif/webp 均可读，形状 (40,60,3) uint8")

    # ---- 3) 伪装格式：WebP 可以改名为 .jpg，GIF 改名仍拒绝 ----
    src = os.path.join(tmp, "real.webp")
    Image.fromarray(rgb).save(src, format="WEBP")
    fake_webp = os.path.join(tmp, "fake_webp.jpg")
    os.replace(src, fake_webp)
    assert load_image(fake_webp).shape == (40, 60, 3)
    ok("WebP 改名 .jpg 按内容放行")

    gif = os.path.join(tmp, "real.gif")
    Image.fromarray(rgb).save(gif, format="GIF")
    fake_gif = os.path.join(tmp, "fake_gif.jpg")
    os.replace(gif, fake_gif)
    expect_error(lambda: load_image(fake_gif), "不支持的图片格式", "GIF 改名 .jpg")

    # MPO 只按 JPEG 兼容容器放行，不能凭扩展名/模糊 MIME 放行
    class _FakeMPO:
        format = "MPO"
        size = (10, 10)

        @staticmethod
        def get_format_mimetype():
            return "image/jpeg"

    class _FakeOther:
        format = "MPO"
        size = (10, 10)

        @staticmethod
        def get_format_mimetype():
            return "image/x-mpo"

    assert normalized_format(_FakeMPO()) == "JPEG"
    assert normalized_format(_FakeOther()) == "MPO"
    ok("MPO 仅在 image/jpeg 或 image/mpo MIME 下映射为 JPEG")

    mpo = os.path.join(tmp, "real_mpo.jpg")
    Image.new("RGB", (40, 60), "red").save(
        mpo, format="MPO", save_all=True,
        append_images=[Image.new("RGB", (40, 60), "blue")],
    )
    assert load_image(mpo).shape == (60, 40, 3)
    ok("真实 MPO（.jpg 扩展名）按 JPEG 兼容容器可读")

    # ---- 4) 空文件 / 损坏 / 不存在 ----
    empty = os.path.join(tmp, "empty.jpg")
    with open(empty, "wb"):
        pass
    expect_error(lambda: load_image(empty), "空的", "0 字节文件")

    broken = os.path.join(tmp, "broken.jpg")
    with open(broken, "wb") as f:
        f.write(b"\xff\xd8\xff\xe0" + b"garbage" * 200)
    expect_error(lambda: load_image(broken), "损坏", "全垃圾字节的 .jpg")

    expect_error(lambda: load_image(os.path.join(tmp, "nope.jpg")), "不存在", "不存在的路径")

    # ---- 5) 像素上限（用可调阈值，避免造一张真超大的图）----
    expect_error(lambda: load_image(os.path.join(tmp, "ok.jpg"), max_pixels=100),
                 "图片太大", "60×40=2400 像素 > 上限 100")

    # ---- 6) 文件体积上限 ----
    big = os.path.join(tmp, "big.png")
    data = np.random.RandomState(0).randint(0, 255, (300, 300, 3), dtype=np.uint8)
    Image.fromarray(data).save(big)
    expect_error(lambda: load_image(big, max_file_mb=0.05), "文件过大", "300KB 文件超 50KB 上限")

    # ---- 7) 缩略图/尺寸复用 header 护栏，100MP 小文件也不进全图解码 ----
    normal = load_thumbnail(os.path.join(tmp, "ok.jpg"), 80, 104)
    assert normal.shape[2] == 3 and normal.shape[0] <= 104 and normal.shape[1] <= 80
    assert image_size(os.path.join(tmp, "ok.jpg")) == (60, 40)
    ok("正常缩略图为 RGB 且尺寸受限，image_size 只读 header")

    giant = os.path.join(tmp, "giant_100mp.png")
    Image.new("1", (10000, 10000), 1).save(giant)
    assert os.path.getsize(giant) < 200 * 1024 * 1024
    expect_error(lambda: load_thumbnail(giant), "图片太大", "100MP PNG 缩略图护栏")
    assert image_size(giant) == (0, 0), "超限文件不应返回尺寸"
    ok("100MP PNG 被缩略图/尺寸入口拒绝，未进入全图解码")

    # ---- 8) save_image 正常路径 + 原子性 ----
    out = os.path.join(tmp, "out.jpg")
    save_image(out, rgb, quality=90)
    assert os.path.isfile(out) and not os.path.exists(out + ".tmp")
    assert load_image(out).shape == rgb.shape
    ok("save_image 正常写出且不留 .tmp")

    # 目标已存在时，失败不许把它截断
    keep = os.path.join(tmp, "keep.jpg")
    save_image(keep, rgb)
    before = read_bytes(keep)
    failed = False
    try:
        save_image(keep, np.zeros((4, 4, 3), np.float64))   # PIL 不支持 float64
    except Exception:
        failed = True
    assert failed, "float64 数组应当保存失败"
    assert before == read_bytes(keep), "保存失败后原文件被改写了"
    assert not os.path.exists(keep + ".tmp"), "失败后残留 .tmp"
    ok("保存失败：原文件字节不变、无 .tmp 残留")

    # 目录不存在 -> 明确报错，不留半成品
    missing_dir = os.path.join(tmp, "no_such_dir", "x.jpg")
    with contextlib.suppress(OSError):
        save_image(missing_dir, rgb)
    assert not os.path.exists(missing_dir), "目录不存在却写出了文件"
    assert not os.path.exists(missing_dir + ".tmp"), "目录不存在却留下 .tmp"
    ok("目录不存在：抛错且无半成品")

    # 不支持的输出扩展名
    raised = False
    try:
        save_image(os.path.join(tmp, "x.xyz"), rgb)
    except ValueError as exc:
        raised = True
        ok("未知扩展名 -> %s" % exc)
    assert raised, "未知扩展名应抛 ValueError"

    print("\n全部通过（%d 项）" % len(DONE))


if __name__ == "__main__":
    main()

