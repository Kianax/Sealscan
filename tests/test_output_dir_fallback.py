# -*- coding: utf-8 -*-
"""输出目录可写性回退自检（2026-12-10 审计批次 B 之后）。

背景：过去输出目录固定为「程序目录\\Output」。程序装在 Program Files 或
只读盘时（Windows 上普通用户对 Program Files 没有写权限），批量输出会
整批失败，而且 os.access 在 Windows 上只看只读位，会把 Program Files
误判成可写——所以判断必须靠真实探针文件。

本用例断言：
  1) 程序目录可写 -> 用「程序目录\\Output」，探针文件已清理；
  2) 程序目录"Output"位置被文件占住/不可创建 -> 自动回退到其它可写目录；
  3) 回退目录确实可写（真的写一个文件）；
  4) 不带参数调用有进程内缓存，两次返回同一路径。

用法：python tests/test_output_dir_fallback.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core import batch


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError("%s 失败 %s" % (name, detail))
    print("  OK  %s %s" % (name, detail))


def main():
    tmp = tempfile.mkdtemp(prefix="xsc_outdir_")

    # 1) 可写的程序目录：返回 <base>/Output，且写探针不残留
    base = os.path.join(tmp, "app_ok")
    os.makedirs(base)
    out = batch.default_output_dir(for_test=base)
    check("可写程序目录用 Output",
          os.path.normcase(out) == os.path.normcase(os.path.join(base, "Output")), out)
    leftovers = [n for n in os.listdir(out) if n.startswith(".write_probe_")]
    check("探针文件已清理", not leftovers, str(leftovers))

    # 2) 程序目录不可写：用"Output 这个路径已被一个文件占住"来模拟
    #    （os.makedirs 必失败，等价于没有建目录权限；不依赖 Windows ACL）
    base2 = os.path.join(tmp, "app_bad")
    os.makedirs(base2)
    with open(os.path.join(base2, "Output"), "wb") as f:
        f.write(b"not a dir")
    fb = os.path.join(tmp, "fallback")
    old = batch._fallback_output_dir
    batch._fallback_output_dir = lambda: (os.makedirs(fb, exist_ok=True) or fb)
    try:
        out2 = batch.default_output_dir(for_test=base2)
    finally:
        batch._fallback_output_dir = old
    check("不可写时走回退", os.path.normcase(out2) == os.path.normcase(fb), out2)

    # 3) 回退目录真的能写
    probe = os.path.join(out2, "x.txt")
    with open(probe, "w", encoding="utf-8") as f:
        f.write("ok")
    check("回退目录可写", os.path.getsize(probe) == 2, out2)

    # 4) 真实调用有缓存（不同次调用同一路径；避免每次处理都探一次盘）
    a = batch.default_output_dir()
    b = batch.default_output_dir()
    check("默认目录有缓存", a == b, a)
    check("默认目录存在", os.path.isdir(a), a)

    print("\n全部通过")


if __name__ == "__main__":
    main()
