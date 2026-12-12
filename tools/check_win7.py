# -*- coding: utf-8 -*-
"""打包产物的 Win7 兼容性静态核查。

用法：
    python tools/check_win7.py [发布目录]        # 默认 发布版

查四件事（都是**静态**检查，不需要 Win7 机器）：
  1. 依赖版本是否还在 Win7 可用的一代（对照 requirements.txt 的锁定）
  2. 可执行文件 / DLL 的 PE 子系统版本是否 <= 6.01（>6.1 的镜像 Win7 直接拒绝加载）
  3. 导入表里有没有 Win8+ 才有的 API 集 DLL（如 api-ms-win-core-path-l1-1-0.dll）
  4. 源码有没有引入 requirements.txt 之外的新第三方依赖

**能证明什么**：没有明显的新增 Win7 阻碍，版本边界没有被破坏。
**不能证明什么**：真机上 Qt 插件、显卡驱动、CPU 指令集是否真的能起来。
  那必须用 check_env.py 在 Win7 机器上实测（本脚本末尾也会提醒）。

兼容 Python 3.8，无第三方依赖。
"""

import os
import re
import struct
import sys
from collections import OrderedDict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DIR = os.path.join(ROOT, "发布版")
REQ = os.path.join(ROOT, "requirements.txt")

# Win7 允许的最大 PE 子系统版本
WIN7_MAX_SUBSYSTEM = (6, 1)

# Win8 及以上才提供的 API 集 / 系统 DLL（出现即视为不兼容 Win7）
WIN8_PLUS_DLLS = {
    "api-ms-win-core-path-l1-1-0.dll": "PathCch* 系列，Win8 起才有",
    "bcryptprimitives.dll": "ProcessPrng，Win8 起才有",
    "api-ms-win-shcore-scaling-l1-1-1.dll": "Win8.1 起",
    "dcomp.dll": "DirectComposition，Win8 起",
}

# 允许的顶层第三方模块（其余必须在标准库里）
ALLOWED_THIRD_PARTY = {"numpy", "cv2", "PIL", "PyQt5", "sealscan"}


# ======================================================================
# PE 解析（手工解析，避免为构建机装 pefile）
# ======================================================================

def read_pe(path):
    """返回 {machine, subsystem, os_version, imports}，解析失败返回 None。"""
    with open(path, "rb") as f:
        data = f.read()

    if len(data) < 0x40 or data[:2] != b"MZ":
        return None
    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    if data[e_lfanew:e_lfanew + 4] != b"PE\0\0":
        return None

    coff = e_lfanew + 4
    machine, n_sect, _ts, _psym, _nsym, opt_size, _ch = struct.unpack_from(
        "<HHIIIHH", data, coff)
    opt = coff + 20
    magic = struct.unpack_from("<H", data, opt)[0]
    is_64 = (magic == 0x20B)

    os_major, os_minor = struct.unpack_from("<HH", data, opt + 40)
    ss_major, ss_minor = struct.unpack_from("<HH", data, opt + 48)

    dd_off = opt + (112 if is_64 else 96)
    try:
        import_rva, _import_size = struct.unpack_from("<II", data, dd_off + 8)
    except struct.error:
        import_rva = 0

    sections = []
    sect_off = opt + opt_size
    for i in range(n_sect):
        base = sect_off + i * 40
        _name = data[base:base + 8].rstrip(b"\0").decode("latin1")
        vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", data, base + 8)
        sections.append((vaddr, max(vsize, rawsize), rawptr, rawsize))

    def rva2off(rva):
        for vaddr, span, rawptr, rawsize in sections:
            if vaddr <= rva < vaddr + span:
                delta = rva - vaddr
                if delta < rawsize:
                    return rawptr + delta
        return None

    imports = []
    if import_rva:
        off = rva2off(import_rva)
        while off is not None and off + 20 <= len(data):
            desc = data[off:off + 20]
            name_rva = struct.unpack_from("<I", desc, 12)[0]
            if name_rva == 0:
                break
            noff = rva2off(name_rva)
            if noff is None:
                break
            end = data.find(b"\0", noff)
            if end < 0:
                break
            imports.append(data[noff:end].decode("latin1"))
            off += 20

    return {
        "machine": machine,
        "is64": is_64,
        "subsystem": (ss_major, ss_minor),
        "os_version": (os_major, os_minor),
        "imports": imports,
    }


def walk_binaries(root):
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if name.lower().endswith((".exe", ".dll", ".pyd")):
                yield os.path.join(dirpath, name)


# ======================================================================
# 各项检查
# ======================================================================

def _read_selftest_versions(log_path):
    """从打包 exe 的 --selftest 日志里读实际随包的版本。

    构建机可能装了别的版本（例如单独注入 Pillow 9.5 打包），光看
    importlib.metadata 会误判；日志里的 Pillow/numpy/cv2 才是包内真实版本。
    """
    found = {}
    if not log_path or not os.path.isfile(log_path):
        return found
    with open(log_path, "r", encoding="utf-8", errors="replace") as f:
        for raw_line in f:
            line = raw_line.strip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key in ("numpy", "Pillow", "cv2"):
                found[key] = value
    return found


def check_versions(selftest_log=None):
    print("== 1. 依赖版本（对照 requirements.txt）==")
    pins = OrderedDict()
    with open(REQ, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            m = re.match(r"^([A-Za-z0-9_.\-]+)==([0-9][^\s#]*)", line)
            if m:
                pins[m.group(1)] = m.group(2)

    try:
        from importlib.metadata import version
    except ImportError:                       # py3.7 及更早
        from importlib_metadata import version

    packed = _read_selftest_versions(selftest_log)
    if packed:
        print("  包内实际版本（来自 --selftest 日志）：%s"
              % ", ".join("%s=%s" % kv for kv in sorted(packed.items())))

    ok = True
    module_of = {"opencv-python": "cv2", "Pillow": "Pillow", "numpy": "numpy"}
    for name, want in pins.items():
        mod = module_of.get(name)
        got = packed.get(mod) if mod else None
        source = "包内"
        if got is None:
            source = "构建机"
            try:
                got = version(name)
            except Exception:                 # noqa: BLE001
                got = "未安装"
        same = (got == want) or (mod and want.startswith(str(got) + "."))
        ok = ok and same
        print("  %-16s 期望 %-12s 实际 %-12s %s（%s）"
              % (name, want, got, "OK" if same else "不一致", source))
    return ok


def check_pe(root):
    print("\n== 2. PE 子系统版本（Win7 要求 <= 6.01）==")
    if not os.path.isdir(root):
        print("  目录不存在：%s" % root)
        return False

    n_bad = 0
    n_checked = 0
    worst = (0, 0, "")
    for path in walk_binaries(root):
        info = read_pe(path)
        if info is None:
            continue
        n_checked += 1
        ss = info["subsystem"]
        if ss > worst[:2]:
            worst = (ss[0], ss[1], os.path.basename(path))
        if ss > WIN7_MAX_SUBSYSTEM and not os.path.basename(path).lower().startswith("api-ms-"):
            n_bad += 1
            print("  [超限] %-40s 子系统 %d.%02d"
                  % (os.path.relpath(path, root), ss[0], ss[1]))

    print("  已检查 %d 个 exe/dll/pyd；最高子系统版本 %d.%02d（%s）"
          % (n_checked, worst[0], worst[1], worst[2] or "-"))
    if n_bad:
        print("  → %d 个镜像要求 Win8+，Win7 会拒绝加载" % n_bad)
    return n_bad == 0 and n_checked > 0


def check_imports(root):
    print("\n== 3. 导入表里的 Win8+ API ==")
    if not os.path.isdir(root):
        print("  目录不存在，跳过")
        return False

    hits = {}
    scanned = 0
    for path in walk_binaries(root):
        info = read_pe(path)
        if not info:
            continue
        scanned += 1
        for dll in info["imports"]:
            low = dll.lower()
            if low in WIN8_PLUS_DLLS:
                hits.setdefault(low, []).append(os.path.basename(path))

    if not scanned:
        print("  没有可解析的镜像")
        return False
    if hits:
        for dll, users in sorted(hits.items()):
            print("  [不兼容] %s（%s）被 %s 引用"
                  % (dll, WIN8_PLUS_DLLS[dll], ", ".join(sorted(set(users))[:3])))
        return False
    print("  已扫描 %d 个镜像，未引用 Win8+ 专有 DLL" % scanned)
    return True


def check_source_deps():
    print("\n== 4. 源码有没有引入新依赖 ==")
    pkg = os.path.join(ROOT, "sealscan")
    stdlib = getattr(sys, "stdlib_module_names", None)
    if stdlib is None:                        # py3.8 没有这个属性，用已知清单兜底
        stdlib = {
            "os", "sys", "math", "time", "datetime", "struct", "re", "io",
            "json", "copy",
            "types", "typing", "dataclasses", "collections", "itertools",
            "functools", "threading", "traceback", "platform", "subprocess",
            "hashlib", "random", "logging", "shutil", "tempfile", "webbrowser",
            "unittest", "argparse", "queue", "weakref", "gc", "errno", "string",
            "__future__", "abc", "bisect", "operator", "warnings", "contextlib",
            "decimal", "glob", "shlex", "signal", "socketserver", "stat",
            "concurrent",   # concurrent.futures：_par.py 的分带并行线程池
        }

    pattern = re.compile(r"^\s*(?:from\s+([A-Za-z_][\w.]*)|import\s+([A-Za-z_][\w.]*))",
                         re.M)
    unknown = {}
    for dirpath, _dirnames, filenames in os.walk(pkg):
        for name in filenames:
            if not name.endswith(".py"):
                continue
            path = os.path.join(dirpath, name)
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
            for m in pattern.finditer(text):
                mod = (m.group(1) or m.group(2)).split(".")[0]
                if not mod or mod in stdlib or mod in ALLOWED_THIRD_PARTY:
                    continue
                if mod in ("sealscan",):
                    continue
                unknown.setdefault(mod, set()).add(os.path.relpath(path, ROOT))

    if unknown:
        for mod, files in sorted(unknown.items()):
            print("  [未登记] %-16s 出现在 %s" % (mod, ", ".join(sorted(files))[:3]))
        return False
    print("  sealscan/ 下只用到 标准库 + numpy / cv2 / PIL / PyQt5")
    return True


def main():
    import argparse
    import platform

    parser = argparse.ArgumentParser(description="发布包 Win7 兼容性静态核查")
    parser.add_argument("root", nargs="?", default=DEFAULT_DIR, help="发布目录")
    parser.add_argument("--selftest", default=None,
                        help="打包 exe 的 --selftest 日志；用于核对包内实际版本")
    args = parser.parse_args()
    root = args.root

    print("发布目录：%s" % root)
    print("本机系统：%s %s（**不是** Win7，只能做静态核查）\n"
          % (platform.system(), platform.version()))

    results = OrderedDict()
    results["依赖版本"] = check_versions(args.selftest)
    results["PE 子系统"] = check_pe(root)
    results["Win8+ 导入"] = check_imports(root)
    results["源码依赖"] = check_source_deps()

    print("\n== 结论 ==")
    for name, ok in results.items():
        print("  %-12s %s" % (name, "PASS" if ok else "FAIL"))

    if all(results.values()):
        print("\n静态结论：没有发现 Win7 阻碍（版本边界正确、子系统 <= 6.01、无 Win8+ 依赖）。")
        print("注意：这只说明「不该坏」，不等于「在 Win7 上真的能跑」。")
        print("      必须拷到 Win7 SP1 x64 真机，跑：python check_env.py")
        return 0

    print("\n静态结论：存在 Win7 风险项，见上面的 [超限]/[不兼容]/[未登记]。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
