# -*- coding: utf-8 -*-
"""Repository hygiene check for the public Sealscan repository.

This is intentionally dependency-free so it can run in CI and on a minimal
Windows/Python 3.8 machine.

Usage:
    python tools/check_public_repo.py
    python tools/check_public_repo.py --release

Default mode checks paths, secrets, required files and accidental build
artifacts. ``--release`` additionally requires the provenance/placeholder
checks to be complete; use it in the release checklist, not in normal CI.
"""

from __future__ import print_function

import argparse
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SKIP_DIRS = {
    ".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", "build", "dist", "发布版", "Output", "out_autotest",
    "out_autodetect", "out_seal", "out_seal_stitch", "licenses",
    "tests/_run_logs",
    "_run_logs",
}
SKIP_PREFIXES = ("_",)
TEXT_EXTS = {
    ".py", ".md", ".txt", ".bat", ".ps1", ".cmd", ".toml", ".yml", ".yaml",
    ".json", ".cff", ".gitignore", ".gitattributes", ".editorconfig",
}

REQUIRED = [
    "LICENSE",
    "NOTICE",
    "README.md",
    "CONTRIBUTING.md",
    "CODE_OF_CONDUCT.md",
    "SECURITY.md",
    "THIRD_PARTY_LICENSES.md",
    "CHANGELOG.md",
    "requirements.txt",
    "requirements-build.txt",
    "docs/ARCHITECTURE.md",
    "docs/BUILDING.md",
    "docs/TESTING.md",
    "docs/RELEASING.md",
    "docs/LICENSING.md",
    "docs/PROVENANCE.md",
    "docs/PRIVACY.md",
    ".github/workflows/tests.yml",
    ".github/PULL_REQUEST_TEMPLATE.md",
]

PATH_PATTERNS = [
    re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+", re.I),
    re.compile(r"[A-Za-z]:[\\/]+Sealscan-Python", re.I),
    re.compile(r"[A-Za-z]:[\\/]+Python38e", re.I),
    re.compile(r"[A-Za-z]:[\\/]+Sealscan-BuildTools", re.I),
    re.compile(r"[A-Za-z]:[\\/]+Software[\\/]+Doubao", re.I),
    re.compile(r"[A-Za-z]:[\\/]+Xscanner-Python", re.I),
    re.compile(r"[A-Za-z]:[\\/]+Sealdoc-Python", re.I),
    re.compile(r"\.workbuddy", re.I),
]

SECRET_PATTERNS = [
    re.compile(r"ghp_[A-Za-z0-9]{30,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"-----BEGIN (RSA|OPENSSH|EC|DSA) PRIVATE KEY-----"),
    re.compile(
        r"(?i)\b(password|passwd|secret|api[_-]?key|access[_-]?token)\b"
        r"\s*[:=]\s*['\"][^'\"]{8,}['\"]"
    ),
]

BINARY_EXTS = {".exe", ".dll", ".pyd", ".zip", ".7z", ".log", ".pyc", ".pyo"}


def relpath(path):
    return os.path.relpath(path, ROOT).replace(os.sep, "/")


def iter_files():
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [
            d for d in dirs
            if d not in SKIP_DIRS and (not d.startswith(".") or d == ".github")
        ]
        for name in files:
            if name.startswith(SKIP_PREFIXES):
                continue
            path = os.path.join(base, name)
            yield path


def is_text(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in TEXT_EXTS:
        return True
    return os.path.basename(path) in {
        ".gitignore", ".gitattributes", ".editorconfig", "LICENSE", "NOTICE",
        "CHANGELOG",
    }


def read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def main():
    ap = argparse.ArgumentParser(description="Sealscan public repository hygiene check")
    ap.add_argument("--release", action="store_true",
                    help="also require provenance/placeholders to be complete")
    args = ap.parse_args()

    errors = []
    warnings = []

    for required in REQUIRED:
        if not os.path.isfile(os.path.join(ROOT, required)):
            errors.append("缺少必需文件: %s" % required)

    for path in iter_files():
        rel = relpath(path)
        size = os.path.getsize(path)
        ext = os.path.splitext(path)[1].lower()

        # Release zips are ignored by .gitignore and are not source files.
        if ext == ".zip":
            continue
        if rel == "tools/check_public_repo.py":
            continue

        if ext in BINARY_EXTS:
            errors.append("发现不应提交的二进制/产物: %s (%d bytes)" % (rel, size))
        if size > 10 * 1024 * 1024:
            errors.append("文件超过 10MB: %s (%d bytes)" % (rel, size))
        if not is_text(path):
            continue

        text = read_text(path)
        for pattern in PATH_PATTERNS:
            m = pattern.search(text)
            if m:
                errors.append("发现本机/个人绝对路径: %s -> %r" % (rel, m.group(0)))
                break
        for pattern in SECRET_PATTERNS:
            m = pattern.search(text)
            if m:
                errors.append("疑似密钥/令牌: %s -> %r" % (rel, m.group(0)))
                break

    license_text = read_text(os.path.join(ROOT, "LICENSE"))
    if "GNU GENERAL PUBLIC LICENSE" not in license_text:
        errors.append("LICENSE 不是 GPL 文本")
    if "Version 3" not in license_text:
        errors.append("LICENSE 不是 GPLv3")

    provenance = read_text(os.path.join(ROOT, "docs", "PROVENANCE.md"))
    if "NOT COMPLETE" in provenance:
        warnings.append("docs/PROVENANCE.md 仍标记 NOT COMPLETE：开源发布前必须由权利人签认")

    readme = read_text(os.path.join(ROOT, "README.md"))
    if "<your-account>" in readme:
        warnings.append("README.md 仍有 <your-account> 占位符：建仓后替换为真实仓库地址")
    if "OWNER/REPOSITORY" in read_text(os.path.join(
            ROOT, ".github", "ISSUE_TEMPLATE", "config.yml")):
        warnings.append("Issue 模板仍有 OWNER/REPOSITORY 占位符")

    print("== Sealscan repository hygiene ==")
    print("root: %s" % ROOT)
    print("required files: %d" % len(REQUIRED))
    print("errors: %d" % len(errors))
    for item in errors:
        print("  ERROR  %s" % item)
    print("warnings: %d" % len(warnings))
    for item in warnings:
        print("  WARN   %s" % item)

    if args.release:
        if "NOT COMPLETE" in provenance:
            errors.append("--release: provenance 未完成")
        if "<your-account>" in readme:
            errors.append("--release: README 仍有仓库地址占位符")
        if errors:
            print("\nRELEASE CHECK: FAIL")
            return 1
        print("\nRELEASE CHECK: PASS")
        return 0

    if errors:
        print("\nHYGIENE CHECK: FAIL")
        return 1
    print("\nHYGIENE CHECK: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
