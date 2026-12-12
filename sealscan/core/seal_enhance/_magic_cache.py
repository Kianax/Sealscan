# -*- coding: utf-8 -*-
"""魔法增强滤镜的**预热缓存**：把 sealscan 首次构建的 256³ 饱和度查找表落盘。

为什么要做
----------
原项目 ``imaging_compat._sat_lut`` 首次构建 256³ HSL 查找表要 **2.4 s**（16 线程
逐像素 HSL 往返），之后每次整页查表只要 0.12 s。但这个缓存只在**进程内**有效，
而"魔法增强"是每张图都要调 3 次（整页 + 各裁剪块）的热点，于是每启动一次程序
都要白烧 2.4 s——这正是"滤镜要好几秒"里最莫名其妙的一块。

这里做的事只有一件：把原项目算好的表原样存到系统临时目录，下次启动直接读回来
（50 MB，读取约 0.05 s）。**不改原项目任何文件**，只是往它自己的
``_SAT_LUT_CACHE`` 里塞一个与它算出来逐位相同的表。

安全性
------
* 文件名带 ``imaging_compat.py`` 的指纹（路径 + 大小 + mtime），原项目一改算法
  缓存自动失效，不会拿旧表算新图；
* 写失败（只读 temp、无权限）静默退回"原项目现场构建"，不影响结果；
* 表内容与原项目 ``_sat_lut`` 的返回值逐位相同（就是它算出来的那一块），
  因此滤镜输出不受任何影响。
"""

from __future__ import annotations

import hashlib
import os
import tempfile
import threading

import numpy as np

__all__ = ["ensure_sat_lut"]

_LOCK = threading.Lock()
_CACHE_DIR = os.path.join(tempfile.gettempdir(), "seal_enhance_cache")
_LUT_SHAPE = (256, 256, 256, 3)


def _fingerprint(ic_mod) -> str:
    """原项目 imaging_compat.py 的指纹，用来让缓存随算法变更自动失效。"""
    path = getattr(ic_mod, "__file__", "") or ""
    try:
        st = os.stat(path)
        raw = f"{os.path.basename(path)}|{st.st_size}|{int(st.st_mtime)}"
    except OSError:
        raw = "unknown"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]


def _lut_path(ic_mod, key: float) -> str:
    return os.path.join(_CACHE_DIR, f"sat_lut_{key:g}_{_fingerprint(ic_mod)}.npy")


def ensure_sat_lut(ic_mod, percentage: float) -> None:
    """确保 ``ic_mod._SAT_LUT_CACHE`` 里有 ``percentage`` 档的查找表。

    命中磁盘缓存时直接注入；否则走原项目的构建逻辑，构建完顺手落盘。
    任何 I/O 异常都被吞掉——缓存只是加速手段，绝不能影响滤镜结果。
    """
    key = round(float(percentage), 6)
    cache = getattr(ic_mod, "_SAT_LUT_CACHE", None)
    if cache is None or cache.get(key) is not None:
        return

    with _LOCK:
        if cache.get(key) is not None:
            return
        path = _lut_path(ic_mod, key)
        try:
            if os.path.exists(path):
                lut = np.load(path)
                if lut.shape == _LUT_SHAPE and lut.dtype == np.uint8:
                    cache[key] = lut
                    return
        except Exception:
            pass                                # 读坏/被占用：当作没缓存

        lut = ic_mod._sat_lut(key)              # 原项目现场构建（并写进它自己的缓存）
        try:
            os.makedirs(_CACHE_DIR, exist_ok=True)
            tmp = path[:-4] + ".tmp.npy"
            np.save(tmp, lut)
            os.replace(tmp, path)
        except Exception:
            pass                                # 只读环境：退回"每次现场构建"
