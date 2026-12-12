# -*- coding: utf-8 -*-
"""
Sealscan Python 版 —— 目标机环境自检脚本

用途：在 Windows 7（或任意目标机）上验证 Python 及各依赖能否真正运行。
      每个检查项都在独立子进程里执行，因此某一项因 CPU 指令集不兼容而
      崩溃（SIGILL / 0xC000001D）时，不会中断整份报告。

用法：
    python check_env.py

输出：逐项 PASS / FAIL / CRASH，最后给出结论与处置建议。
兼容 Python 3.8（Win7 可用的最后一个版本），无第三方依赖。
"""

import os
import platform
import subprocess
import sys
import time

# Windows 异常退出码（无符号 32 位）
RC_NAMES = {
    0xC000001D: "非法指令（该 wheel 的 CPU 指令集基线高于本机）",
    0xC0000005: "访问冲突",
    0xC0000409: "栈缓冲区溢出",
    0xC0000135: "缺少 DLL（通常是 VC++ 运行库未安装）",
    0xC0000139: "DLL 入口点缺失（运行库版本不匹配）",
}


def describe_rc(rc):
    """把子进程退出码翻译成人话。"""
    if rc == 0:
        return "OK"
    unsigned = rc & 0xFFFFFFFF
    if unsigned in RC_NAMES:
        return RC_NAMES[unsigned]
    if rc < 0:
        return "被信号终止（%d）" % rc
    return "退出码 %d (0x%08X)" % (rc, unsigned)


def cpu_name():
    """从注册表读 CPU 型号（不依赖第三方库）。"""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
        )
        value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
        winreg.CloseKey(key)
        return value.strip()
    except Exception:
        return "（读取失败）"


# 每个检查项：(名称, 子进程里执行的代码, 是否关键)
CHECKS = [
    (
        "Python 解释器",
        "import sys, platform;"
        "print('版本:', sys.version.replace(chr(10), ' '));"
        "print('位数:', platform.architecture()[0]);"
        "print('实现:', platform.python_implementation())",
        True,
    ),
    (
        "numpy 导入",
        "import numpy; print('numpy', numpy.__version__)",
        True,
    ),
    (
        "numpy 实际运算（验证 SIMD 代码路径）",
        "import numpy as np;"
        "a = np.random.rand(300, 300);"
        "b = a.dot(a);"
        "print('矩阵乘法 OK, 校验和 %.4f' % float(b.sum()))",
        True,
    ),
    (
        "OpenCV 导入",
        "import cv2; print('opencv', cv2.__version__)",
        True,
    ),
    (
        "OpenCV 透视变换（核心功能）",
        "import cv2, numpy as np;"
        "src = np.float32([[0,0],[100,0],[100,80],[0,80]]);"
        "dst = np.float32([[0,0],[120,0],[120,90],[0,90]]);"
        "M = cv2.getPerspectiveTransform(src, dst);"
        "img = np.zeros((80,100,3), np.uint8);"
        "out = cv2.warpPerspective(img, M, (120,90));"
        "print('warpPerspective OK, 输出', out.shape)",
        True,
    ),
    (
        "Pillow 导入与 EXIF 转正",
        "import PIL; from PIL import Image, ImageOps;"
        "print('Pillow', PIL.__version__);"
        "print('exif_transpose 可用:', hasattr(ImageOps, 'exif_transpose'))",
        True,
    ),
    (
        "PyQt5 导入",
        "from PyQt5.QtCore import QT_VERSION_STR, PYQT_VERSION_STR;"
        "print('Qt', QT_VERSION_STR, '/ PyQt5', PYQT_VERSION_STR)",
        False,
    ),
    (
        "PyQt5 创建窗口",
        "from PyQt5.QtWidgets import QApplication, QLabel;"
        "app = QApplication([]);"
        "w = QLabel('test'); w.resize(120, 40); w.show();"
        "app.processEvents(); w.close();"
        "print('窗口创建成功')",
        False,
    ),
    (
        "临时目录写权限",
        "import tempfile, os;"
        "p = os.path.join(tempfile.gettempdir(), 'sealscan_write_test.txt');"
        "open(p, 'w').write('ok');"
        "os.remove(p);"
        "print('可写:', tempfile.gettempdir())",
        False,
    ),
]


def run_one(code, timeout=180):
    """在子进程里执行一段代码，返回 (退出码, 标准输出, 标准错误)。"""
    try:
        proc = subprocess.Popen(
            [sys.executable, "-c", code],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err
    except subprocess.TimeoutExpired:
        proc.kill()
        return -1, b"", b"TIMEOUT"


def decode(data):
    """兼容不同控制台编码的输出解码。"""
    if not data:
        return ""
    for enc in ("utf-8", "gbk", "cp936", "latin-1"):
        try:
            return data.decode(enc).strip()
        except Exception:
            continue
    return repr(data)


def main():
    print("=" * 62)
    print(" Sealscan Python 版 —— 环境自检")
    print("=" * 62)
    print(" 操作系统 : %s %s" % (platform.system(), platform.release()))
    print(" 系统架构 : %s" % platform.machine())
    print(" CPU 型号 : %s" % cpu_name())
    print(" 脚本路径 : %s" % os.path.abspath(__file__))
    print("-" * 62)

    results = []
    for name, code, critical in CHECKS:
        started = time.time()
        rc, out, err = run_one(code)
        elapsed = time.time() - started

        if rc == 0:
            status = "PASS"
            detail = decode(out).replace("\n", " | ")
        elif rc == -1:
            status = "TIMEOUT"
            detail = "执行超时"
        else:
            status = "CRASH" if (rc & 0xFFFFFFFF) in RC_NAMES else "FAIL"
            detail = describe_rc(rc)
            stderr_text = decode(err)
            if stderr_text:
                detail += " | " + stderr_text.splitlines()[-1][:120]

        results.append((name, status, elapsed, detail, critical))
        print("[%-7s] %-32s %5.1fs" % (status, name, elapsed))
        if detail:
            print("          %s" % detail)

    print("-" * 62)

    # 汇总结论
    failed_critical = [r for r in results if r[1] in ("FAIL", "CRASH", "TIMEOUT") and r[4]]
    failed_optional = [r for r in results if r[1] in ("FAIL", "CRASH", "TIMEOUT") and not r[4]]

    if not failed_critical and not failed_optional:
        print(" 结论：全部通过，可以在本机运行 Python 版 Sealscan。")
    elif not failed_critical and failed_optional:
        print(" 结论：核心依赖可用，但可选组件有问题：")
        for r in failed_optional:
            print("   - %s：%s" % (r[0], r[1]))
        print("   处置：PyQt5 不可用时改用 tkinter（Python 内置，无指令集风险）。")
    else:
        print(" 结论：核心依赖不可用，Python 路线在本机不成立。")
        print(" 失败项：")
        for r in failed_critical:
            print("   - %s：%s" % (r[0], r[1]))
        print("")
        print(" 建议处置顺序：")
        print("   1) 若 numpy 崩溃：降级 numpy==1.22.4，再试 1.21.6；仍崩溃则终止 Python 路线")
        print("   2) 若 cv2 崩溃：降级 opencv-python==4.5.4.60，再试 4.2.0.34")
        print("   3) 若提示缺 DLL：安装 VC++ 2015-2022 运行库 (x64)")
        print("   4) 若 PyQt5 崩溃：改用 tkinter 重做界面")

    print("=" * 62)
    print(" 提示：本脚本只做只读检测，不修改系统任何配置。")
    input(" 按回车键退出...")


if __name__ == "__main__":
    main()
