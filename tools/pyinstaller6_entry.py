# -*- coding: utf-8 -*-
"""构建脚本的 PyInstaller 6 入口。

项目仍使用便携 Python 3.8，并且全局装的是 PyInstaller 5.13.2（它没有
``--contents-directory``）。为了做出「根目录只有 exe，运行库统一放进
_internal」的发布包，构建时把 PyInstaller 6 放在源码目录之外的构建工具目录，
再通过本入口临时加入 sys.path，避免污染项目运行时依赖。
"""

import os
import sys

_HOME = os.environ.get("SEALSCAN_PYINSTALLER6", "")
if _HOME and os.path.isdir(_HOME):
    sys.path.insert(0, _HOME)

try:
    import PyInstaller  # noqa: F401
    from PyInstaller.__main__ import run
except ImportError:
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _target = os.path.join(_root, "tools", "pyinstaller6")
    raise SystemExit(
        "找不到 PyInstaller 6。请先安装到构建工具目录，例如：\n"
        "  %s -m pip install --target %s pyinstaller==6.14.2"
        % (sys.executable, _target)
    )


if __name__ == "__main__":
    run()
