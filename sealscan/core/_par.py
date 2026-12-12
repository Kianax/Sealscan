# -*- coding: utf-8 -*-
"""逐位等价的并行加速工具（只"切分 + 并行"，绝不改任何数值）。

为什么需要它
------------
「印章增强·纯白版」的耗时集中在两类算子上：

* **大核形态学**（``color.estimate_paper`` 的 175×175 椭圆闭运算）：
  OpenCV 对大核形态学**不做内部并行**——实测同一张图 16 线程与单线程耗时
  完全一样（约 7.4s / 6.4MP）。输出行只依赖输入行 ±R 的窗口，所以按行分带、
  每带带 R 行 halo 并行，结果与整图逐位相同；
* **彼此独立的纯函数**（印章检测 vs 整页增强、红头识别 vs 纸面估计 vs 墨掩膜、
  各枚章的"裁剪→增强→配准"）：输入互不依赖，可并发。

铁律（性能优化的底线，写在这里防止后人误改）
--------------------------------------------
本模块只允许"把同一份计算切开并行"，**不得**引入任何数值变化：
不降采样、不改 dtype 精度、不改核尺寸、不改阈值、不改运算顺序。
滤镜输出必须与优化前逐位相同——``tests/test_seal_stitch.py`` 与
12 张真实样本的逐像素比对是这条底线的守门人。

线程数策略：按物理核数封顶（形态学带数过多会因 halo 重复计算反而变慢，
实测 12 带最优）；小图直接退化为单带，不为几百行的小 patch 起线程池。
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, List, Sequence

import cv2
import numpy as np

__all__ = ["cpu_workers", "morph_rows", "closing", "run_parallel"]


def cpu_workers() -> int:
    """可用并行度（逻辑核数，封顶 16，下限 2）。"""
    return max(2, min(os.cpu_count() or 4, 16))


def _edges(h: int, n: int) -> List[int]:
    return [(h * i) // n for i in range(n + 1)]


def _band_count(h: int, radius: int, target: int = 12) -> int:
    """形态学带数：保证每带至少 2×半径高，否则 halo 重复计算占比过高。"""
    if radius <= 0:
        return 1
    return max(1, min(target, h // (2 * radius)))


def morph_rows(img: np.ndarray, kernel: np.ndarray, op: str) -> np.ndarray:
    """按行分带并行的 dilate / erode，与整图调用**逐位相同**。

    正确性依据：核锚点在中心，输出行 y 只依赖输入行 ``[y-R, y+R]``；每带取
    ``[y0-R, y1+R)`` 的子图（触及图像真边界时按 OpenCV 的默认形态学边界值补齐：
    dilate 补 0、erode 补 255），算完只回填本带自己的行区间。

    注意：``cv2.copyMakeBorder(value=255)`` 会变成 ``Scalar(255,0,0,0)``——只有
    第一个通道被填 255，多通道图必须显式传 ``(255, 255, 255, 0)``。
    """
    if op == "dilate":
        fn, pad = cv2.dilate, 0
    elif op == "erode":
        fn, pad = cv2.erode, 255
    else:
        raise ValueError("op 只能是 'dilate' 或 'erode'，收到 %r" % (op,))

    h = img.shape[0]
    radius = kernel.shape[0] // 2
    n = _band_count(h, radius)
    if n <= 1:
        return fn(img, kernel)

    out = np.empty_like(img)
    e = _edges(h, n)

    def work(i: int) -> None:
        y0, y1 = e[i], e[i + 1]
        if y1 <= y0:
            return
        a, b = y0 - radius, y1 + radius
        a2, b2 = max(0, a), min(h, b)
        sub = img[a2:b2]
        pt, pb = a2 - a, b - b2
        if pt or pb:
            sub = cv2.copyMakeBorder(sub, pt, pb, 0, 0, cv2.BORDER_CONSTANT,
                                     value=(pad, pad, pad, 0))
        out[y0:y1] = fn(sub, kernel)[y0 - a2 + pt: y1 - a2 + pt]

    with ThreadPoolExecutor(n) as ex:
        list(ex.map(work, range(n)))
    return out


def closing(img: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    """并行版形态学闭运算，等价 ``cv2.morphologyEx(img, cv2.MORPH_CLOSE, kernel)``。

    闭运算 = 先 dilate 再 erode（已实测 OpenCV 的 CLOSE 就是这两步、边界值同上），
    两趟各自并行；中间结果必须完整，所以不能一趟做完。
    """
    return morph_rows(morph_rows(img, kernel, "dilate"), kernel, "erode")


def run_parallel(tasks: Sequence[Callable[[], object]]) -> List[object]:
    """并发执行若干**互不依赖、无副作用**的纯函数，按原顺序返回结果。

    只用于"输入各自独立"的场景（并发不会改变任何结果）；有依赖关系的一律串行。
    单个任务直接在本线程跑，避免为 1 个任务白起线程池。
    """
    tasks = list(tasks)
    if len(tasks) <= 1:
        return [t() for t in tasks]
    with ThreadPoolExecutor(len(tasks)) as ex:
        return list(ex.map(lambda t: t(), tasks))
