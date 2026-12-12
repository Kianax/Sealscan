# -*- coding: utf-8 -*-
"""滤镜注册表 + 统一业务入口（单滤镜：印章增强·纯白版）。

分层（新增滤镜只改本文件，界面层不用动）：

    界面层   sealscan/gui/main_window.py     按钮 / 后台任务 / 状态栏
    业务层   本模块                          key -> 规格
    算法层   seal_enhance/（印章增强·纯白版：roi/magic_stitch/whiten/pipeline）
             three_filters.py + imaging_compat.py（魔法增强引擎，被
             seal_enhance/magic_stitch 的 enhancer 内部调用，不是独立滤镜）
    工具层   image_io.py

界面层只认 key（"seal_stitch"），不认算法实现。

历史沿革：v1.x 时本注册表有 7 个滤镜（黑白/红章保留/红章增强/红章精修 +
v1.2 实现三滤镜）。v2.0 按需求精简为**只保留「印章增强·纯白版」**一个滤镜，
其余滤镜及其算法层（docproc/seal/seal_refine/clean）已整体移除。
清单、口径与取舍见 docs/HANDOFF_印章增强拼接纯白版.md。
"""

from dataclasses import dataclass
from typing import Dict, List, Tuple

import numpy as np

# 界面分组标题
GROUP_MAIN = "滤镜"

#: 每个界面分组的按钮列数
GROUP_COLUMNS = {GROUP_MAIN: 2}


@dataclass(frozen=True)
class FilterSpec:
    """一个滤镜的完整业务描述。"""

    key: str                       # 界面层使用的唯一标识
    label: str                     # 按钮文字
    group: str                     # 所属界面分组
    tooltip: str = ""              # 按钮悬停说明
    kind: str = "seal_stitch"      # 算法分派类型（目前仅 "seal_stitch"）


#: 注册表（顺序即界面按钮顺序）
FILTERS: Tuple[FilterSpec, ...] = (
    FilterSpec(key="seal_stitch", label="净化扫描", group=GROUP_MAIN,
               kind="seal_stitch",
               tooltip="去底色、提清晰度，适合合同、票据与红头文件"),
)

_BY_KEY: Dict[str, FilterSpec] = {spec.key: spec for spec in FILTERS}


# ======================================================================
# 查询
# ======================================================================

def all_filters() -> List[FilterSpec]:
    """全部滤镜，顺序同注册表。"""
    return list(FILTERS)


def get(key: str) -> FilterSpec:
    """按 key 取规格；未知 key 抛 KeyError（界面层会转成状态栏提示）。"""
    try:
        return _BY_KEY[key]
    except KeyError:
        raise KeyError("未知滤镜：%s（可用：%s）"
                       % (key, ", ".join(_BY_KEY))) from None


def groups() -> List[Tuple[str, int, List[FilterSpec]]]:
    """按界面分组返回 (标题, 列数, [规格...])，顺序同注册表首次出现的顺序。"""
    out: List[Tuple[str, int, List[FilterSpec]]] = []
    index: Dict[str, List[FilterSpec]] = {}
    for spec in FILTERS:
        if spec.group not in index:
            index[spec.group] = []
            out.append((spec.group, GROUP_COLUMNS.get(spec.group, 2), index[spec.group]))
        index[spec.group].append(spec)
    return out


# ======================================================================
# 执行
# ======================================================================

def _check_input(rgb):
    if rgb is None:
        raise ValueError("没有可处理的图像")
    if not isinstance(rgb, np.ndarray):
        raise ValueError("输入必须是 numpy 数组，收到 %s" % type(rgb).__name__)
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("输入必须是 (H, W, 3) 的 RGB 数组，收到 %s" % (rgb.shape,))
    if rgb.dtype != np.uint8:
        raise ValueError("输入必须是 uint8，收到 %s" % rgb.dtype)


def _run(spec: FilterSpec, rgb: np.ndarray, safe: bool = False) -> np.ndarray:
    """按 kind 分派到具体算法层（算法模块在这里才 import，保持启动轻量）。

    safe=True 时走"只白化、不拼章"的安全模式，供弱边裁剪结果使用：
    背景里可能还有桌面/别的纸，完整印章检测会把纹理当章。
    """
    if spec.kind == "seal_stitch":
        # 懒加载：印章增强·纯白版（core/seal_enhance/，RGB 进 RGB 出）
        from .seal_enhance import pipeline
        return pipeline.apply_whiten_only(rgb) if safe else pipeline.apply(rgb)

    raise ValueError("未知的滤镜类型：%s" % spec.kind)


def apply_filter(key: str, rgb: np.ndarray, safe: bool = False) -> np.ndarray:
    """业务入口：按 key 应用滤镜，返回新的 uint8 RGB 数组。

    safe=True 只对"印章增强·纯白版"生效：只做整页增强 + 纯白化，不做
    印章检测/拼接；其他滤镜忽略该参数。
    保证不修改入参，也保证返回值不是入参本身，
    这样界面层可以直接把它压进撤销栈。
    """
    spec = get(key)
    _check_input(rgb)

    out = _run(spec, rgb, safe=safe)
    if out is rgb:
        out = rgb.copy()
    return out
