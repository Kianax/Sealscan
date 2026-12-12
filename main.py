# -*- coding: utf-8 -*-
"""Sealscan 文档扫描工具 Python 版入口。

用法：
    python main.py                     正常启动
    python main.py --demo              启动并加载一张演示文档（便于看界面效果）
    python main.py --screenshot a.png  启动后自动截图并退出（验证 UI 用）
    python main.py --selftest a.txt    不开窗口，跑一次算法自检并写日志（验证打包是否带全依赖）
"""

import argparse
import importlib
import os
import sys
import threading

# 便携 Python 的 python38._pth 可能没有本目录；先把自己的根目录放进 sys.path，
# 保证从任意工作目录双击/命令行运行都能 import sealscan。
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QApplication, QMessageBox

from sealscan import __version__
from sealscan.gui import icons, theme

# 主界面只依赖 Qt + numpy/Pillow 先画出来；OpenCV、找边、纸张精修、批量处理
# 这些重模块放到窗口显示后的后台线程里预热。用户打开/拖入文件时，文件读取和
# 缩略图路径已经可用，等真正点「自动框选」等按钮时通常也已加载完成。
_BACKGROUND_MODULES = ("sealscan.core.batch",)


def _install_excepthook():
    """把未捕获异常追加写到程序目录的 error.log。

    打包成 --windowed 后没有控制台，崩溃只弹一个"Unhandled exception"框，
    用户无法提供有效信息。写日志后用户可以把 error.log 发回来定位。
    """
    import datetime
    import traceback

    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    log_path = os.path.join(base, "error.log")

    def hook(exc_type, exc_value, exc_tb):
        try:
            text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(
                    "\n[%s] python=%s\n%s\n"
                    % (
                        datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        sys.version.split()[0],
                        text,
                    )
                )
        except Exception:
            pass
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = hook


def run_selftest(log_path):
    """不开窗口跑一遍核心算法，把结果写进日志。

    用途：确认打包后的 exe 真的带上了 numpy / opencv，而不只是"窗口能开"。
    """
    lines = ["python=%s" % sys.version.split()[0]]
    try:
        import numpy as np

        from sealscan.core.detect import HAS_CV2, detect_document_edges
        from sealscan.core.warp import warp_perspective

        lines.append("numpy=%s" % np.__version__)
        lines.append("HAS_CV2=%s" % HAS_CV2)
        try:
            import PIL
            lines.append("Pillow=%s" % PIL.__version__)
        except Exception as exc:              # noqa: BLE001  版本读不到不影响自检
            lines.append("Pillow=ERROR %r" % (exc,))

        # 自动框选（纯 Python 实现）单独验证一遍：它是最"重"的一条算法路径，
        # 预处理走 imaging_compat，Sobel/RANSAC 全在 numpy 里跑。
        # 注意：imaging_compat 仍会 import cv2，所以它并不是"opencv 坏了也能用"
        # 的兜底路径；真正判断 cv2 是否可用看下面的 HAS_CV2。
        try:
            from sealscan.core.autodetect import detect_document_edges_fallback

            img_a = np.full((300, 400, 3), 50, np.uint8)
            img_a[60:240, 80:320] = 245
            pts_a, ok_a = detect_document_edges_fallback(img_a)
            lines.append("autodetect_ok=%s" % ok_a)
            lines.append("autodetect_points=%s"
                         % ",".join("%.1f:%.1f" % (p[0], p[1]) for p in pts_a))
        except Exception as exc:  # noqa: BLE001
            lines.append("ERROR: autodetect %r" % (exc,))

        if HAS_CV2:
            import cv2
            lines.append("cv2=%s" % cv2.__version__)

            # 深色背景上一张白纸，检测四角
            img = np.full((300, 400, 3), 50, np.uint8)
            img[60:240, 80:320] = 245
            pts, ok = detect_document_edges(img)
            lines.append("detect_ok=%s" % ok)
            lines.append("points=%s" % ",".join("%.1f:%.1f" % (p[0], p[1]) for p in pts))

            out = warp_perspective(img, pts)
            lines.append("warp=%dx%d" % (out.shape[1], out.shape[0]))

            try:
                from sealscan.core.crop_output import render_crop

                crop, crop_info = render_crop(img, pts)
                lines.append("crop_a4=%dx%d" % (crop.shape[1], crop.shape[0]))
                lines.append("crop_mode=%s" % crop_info.get("mode"))
            except Exception as exc:  # noqa: BLE001
                lines.append("ERROR: crop_output %r" % (exc,))

            # 滤镜注册表与印章增强·纯白版（seal_enhance 懒加载包 + 内部
            # three_filters 魔法增强引擎）同样是"点按钮时才 import"的模块，
            # 必须单独验证它们被打进包里
            try:
                from sealscan.core import filters as _filters

                doc2 = np.full((300, 420, 3), 245, np.uint8)
                doc2[40:200, 40:340] = 35                 # 黑字块
                doc2[220:260, 300:340] = (200, 40, 40)   # 红章块
                for _spec in _filters.all_filters():
                    _out = _filters.apply_filter(_spec.key, doc2)
                    lines.append("filter_%s=%dx%d"
                                 % (_spec.key, _out.shape[1], _out.shape[0]))
                lines.append("filters_ok=True")
            except Exception as exc:  # noqa: BLE001
                lines.append("ERROR: filters %r" % (exc,))

            # 纸张颜色精修（paper.py）：找边之后的颜色约束层，只在点
            # 「自动框选 / 批量处理」时才 import；漏打进包里
            # 会在用户点按钮那一刻才崩，所以自检必须覆盖。
            try:
                from sealscan.core.paper import refine_quad_paper

                desk = np.zeros((300, 400, 3), np.uint8)
                desk[:, :] = (168, 138, 108)              # 木桌（RGB）
                desk[60:240, 80:320] = (246, 246, 244)    # 白纸
                q0 = [(80.0, 60.0), (319.0, 60.0),
                      (319.0, 239.0), (80.0, 239.0)]
                q1, st1, _info1 = refine_quad_paper(desk, q0)
                lines.append("paper_ok=%s" % (len(q1) == 4))
                lines.append("paper_states=%s" % "".join(st1))
            except Exception as exc:  # noqa: BLE001
                lines.append("ERROR: paper %r" % (exc,))

            try:
                from sealscan.core.batch import batch_process  # noqa: F401

                lines.append("batch_ok=True")
            except Exception as exc:  # noqa: BLE001
                lines.append("ERROR: batch %r" % (exc,))
        else:
            lines.append("ERROR: opencv 未随包打进 exe")
    except Exception as exc:  # noqa: BLE001
        lines.append("ERROR: %r" % (exc,))

    try:
        with open(log_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
    except Exception:
        pass

    return 0 if not any(l.startswith("ERROR") for l in lines) else 1


def _warm_image_core():
    """后台预热重模块，不碰 Qt 窗口对象。

    主窗口已经显示、文件打开/拖放链路已可用；这里只做 import。失败不弹窗，
    真正用到对应功能时仍会走原有异常处理，并把 traceback 留给 error.log。
    """
    try:
        for module_name in _BACKGROUND_MODULES:
            importlib.import_module(module_name)
    except Exception:  # noqa: BLE001
        import traceback

        traceback.print_exc()


def main():
    parser = argparse.ArgumentParser(description="Sealscan 文档扫描工具（Qt5 界面）")
    parser.add_argument("--screenshot", metavar="PATH", help="启动后截图保存并退出")
    parser.add_argument("--demo", action="store_true", help="加载演示文档")
    parser.add_argument("--selftest", metavar="LOG", help="不开窗口跑算法自检并写日志")
    args, _ = parser.parse_known_args()

    _install_excepthook()

    if args.selftest:
        sys.exit(run_selftest(args.selftest))

    # 高分屏适配：必须在 QApplication 创建之前设置（Qt 5.15 / Win7 同样有效）
    if hasattr(Qt, "AA_EnableHighDpiScaling"):
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    if hasattr(Qt, "AA_UseHighDpiPixmaps"):
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setApplicationName("Sealscan")
    app.setApplicationDisplayName("Sealscan 文档扫描工具")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(icons.app_icon())
    theme.apply(app)

    # 不再创建启动卡片/进度窗。直接建主窗口，把重模块留给后台线程。
    def boot():
        try:
            from sealscan.gui.main_window import MainWindow

            win = MainWindow()
            # 保住 Python 引用，避免 boot() 返回后被回收
            app._sealscan_main_window = win
            win.show()

            # 主界面已经可交互；文件打开/拖入优先，重模块在后台慢慢加载。
            threading.Thread(
                target=_warm_image_core,
                name="sealscan-core-warmup",
                daemon=True,
            ).start()

            if args.demo:
                win.load_demo()

            if args.screenshot:
                def shoot():
                    ok = win.grab().save(args.screenshot)
                    print("screenshot saved: %s (%s)"
                          % (args.screenshot, "ok" if ok else "failed"))
                    app.quit()

                # 等布局稳定后再截图
                QTimer.singleShot(900, shoot)
        except Exception as exc:  # noqa: BLE001
            import traceback

            traceback.print_exc()
            QMessageBox.critical(
                None,
                "Sealscan 启动失败",
                "启动时发生错误：\n%s\n\n详细信息已写入 error.log。" % exc,
            )
            app.quit()

    QTimer.singleShot(0, boot)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()

