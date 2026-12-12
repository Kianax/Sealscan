# -*- coding: utf-8 -*-
"""一键跑完 tests/ 下的全部自检脚本，输出可归档的基线结果。

为什么需要它：这些用例是"脚本式"的（各自 `python tests/xxx.py`，靠退出码与
stdout 里的 PASS 判定），之前只能人工一个个跑，没法作为回归基线。

用法（在仓库根目录）：
    python tests/run_all.py                 # 全部，默认 180s/个，GUI 走 offscreen
    python tests/run_all.py --timeout 300   # 改超时
    python tests/run_all.py --ui            # 不强制 offscreen（会弹窗）
    python tests/run_all.py test_filters_registry test_seal_stitch   # 只跑指定几个

输出：
    tests/_run_logs/<用例名>.log      每个用例的完整 stdout/stderr
    tests/_run_logs/summary.txt       汇总表（PASS / FAIL / TIMEOUT / ERROR）
    退出码：全部 PASS 为 0，否则 1
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
LOGS = TESTS / "_run_logs"


def discover(only: list) -> list:
    files = sorted(TESTS.glob("test_*.py"))
    if only:
        keep = {n if n.startswith("test_") else "test_%s" % n for n in only}
        files = [f for f in files if f.stem in keep]
    return files


def run_one(path: Path, timeout: int, ui: bool) -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    if not ui:
        # 让 PyQt5 在无窗口后端跑，避免弹窗打扰；同时保证 CI/远程可用
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        env["QT_LOGGING_RULES"] = "*.debug=false"

    t0 = time.perf_counter()
    try:
        # 便携 Python 的 python38._pth 不保证包含本项目根目录，不能只靠
        # PYTHONPATH（嵌入式解释器会忽略它）。用 -c 先注入根目录，再跑用例。
        bootstrap = (
            "import runpy, sys; "
            "sys.path.insert(0, %r); "
            "runpy.run_path(%r, run_name='__main__')"
            % (str(ROOT), str(path))
        )
        proc = subprocess.run([sys.executable, "-c", bootstrap],
                              cwd=str(ROOT), env=env, timeout=timeout,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        out = proc.stdout.decode("utf-8", "replace")
        code = proc.returncode
        status = "PASS" if code == 0 else "FAIL"
    except subprocess.TimeoutExpired as exc:
        out = (exc.stdout or b"").decode("utf-8", "replace")
        code = -1
        status = "TIMEOUT"
    except Exception as exc:                     # noqa: BLE001  - 收集器本身不能挂
        out = "runner error: %r" % (exc,)
        code = -2
        status = "ERROR"
    dt = time.perf_counter() - t0

    LOGS.mkdir(exist_ok=True)
    (LOGS / ("%s.log" % path.stem)).write_text(out, encoding="utf-8")
    if status != "PASS":
        # 失败日志会被下一次全量跑覆盖，单独留一份带时间戳的，便于事后追偶发
        stamp = time.strftime("%Y%m%d_%H%M%S")
        (LOGS / ("fail_%s_%s.log" % (path.stem, stamp))).write_text(out, encoding="utf-8")
    return {"name": path.stem, "status": status, "code": code,
            "sec": dt, "tail": out.strip().splitlines()[-1][:90] if out.strip() else ""}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("only", nargs="*", help="只跑指定用例（文件名不带 .py 也可）")
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--ui", action="store_true", help="不强制 offscreen 后端")
    args = ap.parse_args(argv)

    files = discover(args.only)
    if not files:
        print("没找到用例")
        return 2

    print("解释器: %s" % sys.executable)
    print("用例数: %d   超时: %ds/个   GUI: %s"
          % (len(files), args.timeout, "真实窗口" if args.ui else "offscreen"))
    print("-" * 78)

    rows = []
    for f in files:
        r = run_one(f, args.timeout, args.ui)
        rows.append(r)
        print("%-8s %-34s %6.1fs  %s" % (r["status"], r["name"], r["sec"], r["tail"]))

    n_pass = sum(1 for r in rows if r["status"] == "PASS")
    n_fail = sum(1 for r in rows if r["status"] == "FAIL")
    n_to = sum(1 for r in rows if r["status"] == "TIMEOUT")
    n_err = sum(1 for r in rows if r["status"] == "ERROR")
    print("-" * 78)
    print("合计 %d：PASS %d / FAIL %d / TIMEOUT %d / ERROR %d"
          % (len(rows), n_pass, n_fail, n_to, n_err))

    summary = ["%s\t%s\t%.1fs\t%s" % (r["name"], r["status"], r["sec"], r["tail"]) for r in rows]
    summary.append("TOTAL %d PASS %d FAIL %d TIMEOUT %d ERROR %d"
                   % (len(rows), n_pass, n_fail, n_to, n_err))
    LOGS.mkdir(exist_ok=True)
    (LOGS / "summary.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
    return 0 if n_pass == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
