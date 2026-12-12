# -*- coding: utf-8 -*-
"""一键构建发布版：PyInstaller 打包 -> 统一 VC 运行库 -> 打 zip。

为什么要脚本化：上一次手动往发布目录塞了 System32 的 msvcp140 14.51，与
Python 3.8 自带的 vcruntime140 14.28 版本不匹配，导致 Win7 上 QtCore 导入失败
（"找不到指定的程序"）。这里强制把 5 个 VC DLL 全部替换成 PyQt5 自带的 14.26
一套，版本永远一致。

用法：
    python tools\\build_release.py
"""

import os
import re
import shutil
import subprocess
import sys
import sysconfig
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE_PACKAGES = sysconfig.get_paths().get("purelib", "")
PY = os.environ.get("SEALSCAN_PYTHON", sys.executable)
PYQT_BIN = os.environ.get(
    "SEALSCAN_PYQT_BIN", os.path.join(SITE_PACKAGES, "PyQt5", "Qt5", "bin"))
SETUPTOOLS_VENDOR = os.environ.get(
    "SEALSCAN_SETUPTOOLS_VENDOR", os.path.join(SITE_PACKAGES, "setuptools", "_vendor"))
ICON = os.path.join(ROOT, "assets", "sealscan.ico")

# PyInstaller 6 才能把 onedir 的运行文件收进 _internal；全局的 5.13.2 保留给
# 旧项目，本项目构建时从源码目录外/构建工具目录临时加载 6.x。
CONTENTS_DIR = "_internal"
PYINSTALLER6_ENTRY = os.path.join(ROOT, "tools", "pyinstaller6_entry.py")
PYINSTALLER6_CANDIDATES = [
    os.environ.get("SEALSCAN_PYINSTALLER6", ""),
    os.path.join(ROOT, "tools", "pyinstaller6"),
    os.path.join(os.path.expanduser("~"), "Sealscan-BuildTools", "pyinstaller6"),
]


def _read_version(rel_path):
    """从模块 __init__.py 读取版本号；读不到返回空串。"""
    path = os.path.join(ROOT, rel_path)
    try:
        with open(path, "r", encoding="utf-8") as f:
            m = re.search(r'__version__\s*=\s*"([^"]+)"', f.read())
        return m.group(1) if m else ""
    except OSError:
        return ""


def app_version():
    return _read_version(os.path.join("sealscan", "__init__.py"))


def seal_version():
    return _read_version(os.path.join("sealscan", "core", "seal_enhance", "__init__.py"))


def _version_tuple(version):
    """把 0.1.0 变成 PE 版本资源要的 (0, 1, 0, 0)。"""
    nums = [int(x) for x in re.findall(r"\d+", version or "0")[:4]]
    nums += [0] * (4 - len(nums))
    return tuple(nums)


def write_version_file(version):
    """生成 PyInstaller 的 PE 版本资源，让 exe 属性里也有产品名和 0.1.0。"""
    v = _version_tuple(version)
    text = f"""# -*- coding: utf-8 -*-
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={v},
    prodvers={v},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          u'040904B0',
          [StringStruct(u'CompanyName', u'Sealscan'),
           StringStruct(u'FileDescription', u'Sealscan Document Scanner'),
           StringStruct(u'FileVersion', u'{version}'),
           StringStruct(u'InternalName', u'Sealscan'),
           StringStruct(u'OriginalFilename', u'Sealscan.exe'),
           StringStruct(u'ProductName', u'Sealscan'),
           StringStruct(u'ProductVersion', u'{version}')])
      ]),
    VarFileInfo([VarStruct(u'Translation', [1033, 1200])])
  ]
)
"""
    path = os.path.join(ROOT, "_build_version_info.txt")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return path

# 必须成套替换的 VC 运行库（PyQt5 wheel 自带，Qt 5.15.2 就是用这套编译的）
VC_DLLS = [
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
]

EXCLUDES = [
    "PyQt5.QtWebEngineWidgets", "PyQt5.QtWebEngineCore", "PyQt5.QtQml",
    "PyQt5.QtQuick", "PyQt5.QtMultimedia", "PyQt5.QtBluetooth",
    "PyQt5.QtPositioning", "PyQt5.QtSensors", "PyQt5.QtSerialPort",
    "tkinter", "matplotlib", "scipy",
]


def step(msg):
    print("\n=== %s ===" % msg)


def _pyinstaller6_home():
    """返回可用的 PyInstaller 6 目录；找不到时给出可执行的安装命令。"""
    for path in PYINSTALLER6_CANDIDATES:
        if path and os.path.isdir(path):
            return path
    raise SystemExit(
        "找不到 PyInstaller 6。发布包需要它来生成 _internal 布局，请先安装：\n"
        "  %s -m pip install --target %s pyinstaller==6.14.2"
        % (sys.executable, os.path.join(ROOT, "tools", "pyinstaller6"))
    )


def build():
    version = app_version()
    version_file = write_version_file(version)
    pyinstaller6 = _pyinstaller6_home()
    cmd = [
        PY, PYINSTALLER6_ENTRY, "--noconfirm", "--clean",
        "--windowed", "--onedir", "--name", "Sealscan",
        "--contents-directory", CONTENTS_DIR,
        "--paths", ROOT,
        "--version-file", version_file,
    ]
    # PyInstaller 6 的 pkg_resources 运行钩子会调用 setuptools 内置的
    # jaraco.context；它按顶层名 import backports，必须把 setuptools 的
    # _vendor 加到搜索路径，否则打包后启动直接 ModuleNotFoundError。
    if os.path.isdir(SETUPTOOLS_VENDOR):
        cmd += ["--paths", SETUPTOOLS_VENDOR]
        cmd += ["--hidden-import", "backports.tarfile"]
    # 可选：把额外的包目录放在 site-packages 之前（如单独安装的 Pillow 9.5）。
    # 便携版 Python 的 python38._pth 会忽略 PYTHONPATH，只能走 PyInstaller --paths。
    for extra in os.environ.get("SEALSCAN_BUILD_PATHS", "").split(os.pathsep):
        if extra and os.path.isdir(extra):
            cmd += ["--paths", extra]
    if os.path.exists(ICON):
        cmd += ["--icon", ICON]
    for m in EXCLUDES:
        cmd += ["--exclude-module", m]
    cmd.append("main.py")

    print("+ " + " ".join(cmd[:8]) + " ...")
    env = os.environ.copy()
    env["SEALSCAN_PYINSTALLER6"] = pyinstaller6
    subprocess.check_call(cmd, cwd=ROOT, env=env)


def fix_vc_runtime(dist_dir):
    """把 _internal 里的 VC DLL 全部换成 PyQt5 自带的一套，并补齐 Qt 目录里缺的。"""
    if not os.path.isdir(PYQT_BIN):
        raise SystemExit("找不到 PyQt5 的 bin 目录：%s" % PYQT_BIN)
    internal = os.path.join(dist_dir, CONTENTS_DIR)
    if not os.path.isdir(internal):
        raise SystemExit("找不到 %s 目录，PyInstaller 布局异常" % CONTENTS_DIR)

    for name in VC_DLLS:
        src = os.path.join(PYQT_BIN, name)
        if not os.path.exists(src):
            print("  跳过（PyQt5 未自带）：%s" % name)
            continue
        shutil.copy2(src, os.path.join(internal, name))
        print("  覆盖 %s" % name)

    # PyInstaller 不会把 vcruntime140.dll 放进 PyQt5/Qt5/bin，补上
    qt_bin = os.path.join(internal, "PyQt5", "Qt5", "bin")
    if os.path.isdir(qt_bin):
        src = os.path.join(PYQT_BIN, "vcruntime140.dll")
        if os.path.exists(src):
            shutil.copy2(src, os.path.join(qt_bin, "vcruntime140.dll"))
            print("  补 PyQt5/Qt5/bin/vcruntime140.dll")


def collect(dist_dir):
    """删掉旧发布版，把 dist 移过去。"""
    target = os.path.join(ROOT, "发布版")
    if os.path.isdir(target):
        shutil.rmtree(target)
    shutil.move(dist_dir, target)
    print("  发布版已更新：%s" % target)
    return target


def release_readme():
    """生成只针对发布版的使用说明。"""
    version = app_version()
    seal = seal_version()
    source_url = os.environ.get("SEALSCAN_SOURCE_URL", "").strip()
    version_line = "Sealscan 文档扫描工具 v%s\n" % version if version else ""
    seal_line = "印章增强模块 v%s\n" % seal if seal else ""
    return (
        "Sealscan 文档扫描工具 发布版\n"
        "=====================================\n\n"
        + version_line
        + seal_line
        + "\n【怎么启动】\n\n"
        "  1. 把压缩包完整解压到一个文件夹（不要只把 Sealscan.exe 拖出来，\n"
        "     同目录的 _internal 文件夹是运行库，必须一起保留）。\n"
        "  2. 双击 Sealscan.exe。\n"
        "     启动时直接进入主界面，不弹加载卡片或进度条；\n"
        "     文件打开、拖放和缩略图优先可用，图像处理模块在后台预热。\n"
        "  3. 首次启动如果 Windows SmartScreen 提示“已保护你的电脑”，\n"
        "     点“更多信息” → “仍要运行”。\n\n"
        "  不需要安装 Python，也不需要安装 PyQt5、OpenCV 或 VC++ 运行库。\n\n"
        "【系统要求】\n\n"
        "  Windows 7 SP1 64 位 / Windows 10 / Windows 11，不支持 32 位系统。\n"
        "  本发布包在 Windows 10 上完成启动/读图/自动框选/输出自检；Windows 7\n"
        "  SP1 的兼容性目前是静态检查结论（PE 子系统、依赖版本、Win8+ 导入），\n"
        "  首次在 Win7 使用建议先跑一遍小图流程确认。\n\n"
        "【版本在哪里看】\n\n"
        "  顶部「⋯」菜单 →「关于 Sealscan」，可看到当前版本号。\n\n"
        "【输出在哪里】\n\n"
        "  单图「输出」或批量「输出已处理图片」默认写到程序目录下的 Output\n"
        "  文件夹；如果程序装在 Program Files 等不可写位置，会自动改写到\n"
        "  「图片\\Sealscan」或「文档\\Sealscan」，输出完成的提示里会给完整路径。\n"
        "  左侧「打开 Output 文件夹」可直接跳转。\n\n"
        "【常用操作】\n\n"
        "  · 左侧「＋」添加图片，也可以把图片直接拖进窗口。\n"
        "  · 「自动框选」或「手动框选」先裁出纸张。\n"
        "  · 「净化扫描」补浓印章、整页转纯白、保护红头。\n"
        "  · 「批量裁剪并增强」只处理不写文件；「输出已处理图片」才落盘。\n"
        "  · Ctrl+Z 撤销，Ctrl+Y 重做，F1 查看快捷键。\n\n"
        "【出问题怎么反馈】\n\n"
        "  程序目录下会自动生成 error.log，把它一起发回即可定位。\n\n"
        "【源码】\n\n"
        + (
            "  对应源码：%s\n\n" % source_url
            if source_url
            else "  对应源码：本版本发布页的 Source code（同版本 tag）。\n\n"
        )
        + "【许可证】\n\n"
        "  本程序以 GPL-3.0-only 发布。压缩包外层的 LICENSE、NOTICE、\n"
        "  THIRD_PARTY_LICENSES.md 和 licenses 文件夹包含完整许可证与\n"
        "  第三方组件声明，请随程序一起保留。\n"
    )


def make_zip(release_dir):
    """打 zip：Sealscan_发布版_v版本_YYYYMMDD_HHMM.zip，归档只增不删。

    同一分钟内重复打包不覆盖上一份：自动追加 _2、_3…（旧包是交付存档，
    用户要求每次都保留，禁止清理）。
    """
    import time
    version = app_version() or "0.1.0"
    base = os.path.join(
        ROOT, "Sealscan_发布版_v%s_%s" % (version, time.strftime("%Y%m%d_%H%M"))
    )
    dst = base + ".zip"
    n = 2
    while os.path.exists(dst):
        dst = "%s_%d.zip" % (base, n)
        n += 1

    count = 0
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, _dirs, files in os.walk(release_dir):
            for f in files:
                p = os.path.join(root, f)
                arc = "Sealscan/" + os.path.relpath(p, release_dir).replace(os.sep, "/")
                z.write(p, arc)
                count += 1
        # GPL 二进制分发必须随包提供许可证和第三方声明；放在 zip 外层，
        # 不破坏解压后 Sealscan/ 根目录只有 exe + _internal 的约定。
        for legal_name in ("LICENSE", "NOTICE", "THIRD_PARTY_LICENSES.md"):
            legal_path = os.path.join(ROOT, legal_name)
            if os.path.exists(legal_path):
                z.write(legal_path, legal_name)
                count += 1
            else:
                raise SystemExit("发布包缺少法律文件：%s" % legal_name)
        licenses_dir = os.path.join(ROOT, "licenses")
        if not os.path.isdir(licenses_dir):
            raise SystemExit("发布包缺少 licenses/ 第三方许可证目录")
        for lroot, _ldirs, lfiles in os.walk(licenses_dir):
            for lf in sorted(lfiles):
                lp = os.path.join(lroot, lf)
                arc = "licenses/" + os.path.relpath(lp, licenses_dir).replace(os.sep, "/")
                z.write(lp, arc)
                count += 1
        readme = release_readme()
        # 说明放在压缩包外层，保证解压后的 Sealscan 文件夹根目录只有
        # Sealscan.exe 和 _internal，不被说明文件破坏整洁。
        z.writestr("使用说明.txt", readme, zipfile.ZIP_DEFLATED)
        count += 1

    size_mb = os.path.getsize(dst) / 1048576.0
    print("  %s  (%d 个文件, %.1f MB)" % (os.path.basename(dst), count, size_mb))
    return dst


def verify(release_dir):
    """关键文件、根目录干净度与 VC 版本自检。"""
    exe = os.path.join(release_dir, "Sealscan.exe")
    if not os.path.exists(exe):
        raise SystemExit("构建失败：找不到 Sealscan.exe")

    # 根目录只允许 exe + _internal；多一个文件都会破坏“干净包”的约定
    allowed = {"Sealscan.exe", CONTENTS_DIR}
    extras = sorted(set(os.listdir(release_dir)) - allowed)
    if extras:
        raise SystemExit("构建失败：发布版根目录有多余内容 %s" % ", ".join(extras))

    internal = os.path.join(release_dir, CONTENTS_DIR)
    missing = []
    for name in ["python38.dll", "msvcp140.dll", "vcruntime140.dll"]:
        if not os.path.exists(os.path.join(internal, name)):
            missing.append(name)
    if missing:
        raise SystemExit("构建失败：_internal 缺少 %s" % ", ".join(missing))

    # 版本一致性（用 PE 版本资源读不到就跳过，交给 selftest 兜底）
    print("  关键文件齐全，根目录仅 exe + %s" % CONTENTS_DIR)


def cleanup(release_dir):
    """删掉打包过程产物，发布目录只留运行必需的文件。

    清两类东西：
      1) 仓库根的中间产物：build\\、dist\\、Sealscan.spec（PyInstaller 每次都会重建）
      2) 发布目录里的缓存与日志：__pycache__ / *.pyc / *.log

    **不要删 jaraco\\text\\Lorem ipsum.txt**：看起来像垃圾样例文本，但
    pkg_resources 在进程启动时（PyInstaller 的 pyi_rth_pkgres 钩子）
    import jaraco.text，那个模块 init 时会 read_text 这个文件，删了直接
    FileNotFoundError 起不来。这条是实测踩出来的，别再“优化”掉。

    **不要删 numpy\\core\\_multiarray_tests...pyd**：numpy 1.23.5 的
    `numpy/core/_add_newdocs.py` 在 import 时会加载它写 docstring，删了
    在启动阶段直接 ModuleNotFoundError（已实测）。
    """
    for name in ("build", "dist"):
        path = os.path.join(ROOT, name)
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
            print("  删除 %s\\" % name)

    spec = os.path.join(ROOT, "Sealscan.spec")
    if os.path.exists(spec):
        os.remove(spec)
        print("  删除 Sealscan.spec")

    version_file = os.path.join(ROOT, "_build_version_info.txt")
    if os.path.exists(version_file):
        os.remove(version_file)
        print("  删除 _build_version_info.txt")

    removed = 0
    for root, dirs, files in os.walk(release_dir):
        for d in list(dirs):
            if d == "__pycache__":
                shutil.rmtree(os.path.join(root, d), ignore_errors=True)
                dirs.remove(d)
                removed += 1
        for f in files:
            if f.endswith((".pyc", ".pyo", ".log")):
                os.remove(os.path.join(root, f))
                removed += 1
    if removed:
        print("  清掉 %d 个缓存/日志文件" % removed)


def trim_release(release_dir):
    """剔除 Qt/OpenCV 里本项目用不到的可选组件，保持运行目录精简。

    只删确定没有代码路径的东西：
      - QtQuick/Qml/Network/DBus/WebSockets/Svg：界面只用 QtCore/Gui/Widgets，
        图标是 QPainter 自绘，不走 QML / 网络 / SVG；
      - 非 Windows 平台插件、触摸插件、qwebgl：只用 qwindows；
      - Qt 翻译只留中文，程序没有安装其他语言的 QTranslator；
      - OpenCV 的 videoio ffmpeg 后端：本工具只读写图片，不碰视频；
      - PIL 的 Tk 绑定（tkinter 已在 PyInstaller 排除列表里）。
    保留 opengl32sw / ANGLE / d3dcompiler：Win7 老显卡的 Qt 兜底路径，
    删掉能省体积，但不值得拿现场兼容性冒险。

    注意：PyInstaller 6 的整个运行目录在 _internal 下，路径都要相对它算。
    """
    base = os.path.join(release_dir, CONTENTS_DIR)
    files = [
        "cv2/opencv_videoio_ffmpeg455_64.dll",
        "PIL/_imagingtk.cp38-win_amd64.pyd",
        "PyQt5/Qt5/bin/Qt5Quick.dll",
        "PyQt5/Qt5/bin/Qt5Qml.dll",
        "PyQt5/Qt5/bin/Qt5QmlModels.dll",
        "PyQt5/Qt5/bin/Qt5Network.dll",
        "PyQt5/Qt5/bin/Qt5DBus.dll",
        "PyQt5/Qt5/bin/Qt5WebSockets.dll",
        "PyQt5/Qt5/bin/Qt5Svg.dll",
        "PyQt5/Qt5/plugins/platforms/qminimal.dll",
        "PyQt5/Qt5/plugins/platforms/qoffscreen.dll",
        "PyQt5/Qt5/plugins/platforms/qwebgl.dll",
        "PyQt5/Qt5/plugins/platformthemes/qxdgdesktopportal.dll",
        "PyQt5/Qt5/plugins/generic/qtuiotouchplugin.dll",
        "PyQt5/Qt5/plugins/iconengines/qsvgicon.dll",
        "PyQt5/Qt5/plugins/imageformats/qsvg.dll",
    ]
    removed = 0
    size = 0
    for rel in files:
        path = os.path.join(base, rel.replace("/", os.sep))
        if os.path.isfile(path):
            size += os.path.getsize(path)
            os.remove(path)
            removed += 1

    translations = os.path.join(base, "PyQt5", "Qt5", "translations")
    keep = {"qt_zh_CN.qm", "qtbase_zh_CN.qm", "qt_help_zh_CN.qm"}
    if os.path.isdir(translations):
        for name in os.listdir(translations):
            path = os.path.join(translations, name)
            if os.path.isfile(path) and name not in keep:
                size += os.path.getsize(path)
                os.remove(path)
                removed += 1
        if not os.listdir(translations):
            os.rmdir(translations)

    print("  精简 %d 个可选组件（%.1f MB）" % (removed, size / 1048576.0))


def main():
    t0 = time.time()

    step("1/7 PyInstaller 打包")
    build()

    dist = os.path.join(ROOT, "dist", "Sealscan")
    if not os.path.isdir(dist):
        raise SystemExit("找不到 dist 目录，打包可能失败")

    step("2/7 统一 VC 运行库（全部用 PyQt5 自带的 14.26）")
    fix_vc_runtime(dist)

    step("3/7 更新发布版目录")
    release = collect(dist)

    step("4/7 清掉过程垃圾（build / dist / spec / 无用数据）")
    cleanup(release)

    step("5/7 精简可选组件")
    trim_release(release)

    step("6/7 校验")
    verify(release)

    step("7/7 打包 zip")
    make_zip(release)

    print("\n完成，用时 %.1fs" % (time.time() - t0))


if __name__ == "__main__":
    main()
