# -*- coding: utf-8 -*-
"""单张图片的独立编辑状态：原图、当前结果、撤销/重做栈和操作记录。

为什么要有这一层：
    主窗口过去只维护"当前这张图"的一份撤销栈，切到列表里的另一张图时，
    上一张的撤销栈会被清空，处理成果也跟着丢。现在每张图片都有独立的
    DocState，切图只切换"当前激活的 state"，各图互不影响。

内存口径（2026-12-10 审计批次 B 之后）：
    撤销栈里保存的是 numpy 数组引用，不是拷贝；``current`` / ``undo`` /
    ``redo`` 之间共享同一份像素，只有真正产生新图的操作才会新增数组。
    每个文件最多保留 ``MAX_HISTORY`` 步。

    **原图可以释放、按需重读**：批量处理几十张时，每张都留一份原图 +
    中间态，12MP 页约 98MB/张、20 张就 1.9GB。现在 ``original`` 允许为
    None——``release_original()`` 只释放"没人再引用"的那份（当前结果不是
    原图、撤销/重做里也没直接存着它），之后 ``ensure_original()`` 用构造时
    注入的 loader 从磁盘读回来。批量结果只保留最终图，撤销一步用
    :data:`ORIGINAL` 哨兵表示"回原图"，因此不会把原图数组钉在栈里。
"""

import os

#: 单张图片保留的撤销步数（切图不会清空，所以不宜无限增长）
MAX_HISTORY = 6


class _OriginalRef(object):
    """撤销栈里的"原图"哨兵：表示回到原图，但不持有数组。"""

    __slots__ = ()

    def __repr__(self):
        return "<原图>"


#: 撤销栈里用 ``before is ORIGINAL`` 判断"这一步是回到原图"
ORIGINAL = _OriginalRef()


class DocState(object):
    """一张图片的完整编辑会话。"""

    def __init__(self, path, original, loader=None):
        """
        original: 原图数组；允许为 None（批量处理时按需重读）。
        loader:   可调用的重读函数 ``loader(path) -> ndarray``，批量流程创建
                  state 时传入；原图被释放后再取回就靠它。
        """
        self.path = path
        self.name = os.path.basename(path)
        self._loader = loader
        self.original = original
        self.current = original
        #: [(操作名, 操作前图像或 ORIGINAL, 操作前 applied 快照)]，栈顶是最近一步
        self.undo = []
        #: [(操作名, 操作后图像, 操作后 applied 快照)]
        self.redo = []
        #: 当前结果上已经生效的操作名，按执行顺序
        self.applied = []
        #: 最近一次自动找边的结论（ok / weak_edge / ...）
        self.reason = ""
        #: 来源文件的打印分辨率（读不到为 None）；导出时作为 DPI 口径
        self.source_dpi = None
        #: 最近一次裁剪使用的输出规格和尺寸信息（用于输出 DPI 元数据）
        self.crop_mode = None
        self.crop_info = None
        #: 最近一次批量输出的路径（仅用于状态提示）
        self.output_path = None

    # ---------------------------------------------------------------- 原图

    def ensure_original(self):
        """取原图；已被 release 过就从磁盘重读一次。没有 loader 时抛错。"""
        if self.original is None:
            if self._loader is None:
                raise RuntimeError("原图已释放，且当前状态没有可用的重读函数")
            self.original = self._loader(self.path)
        return self.original

    def release_original(self):
        """释放原图数组，返回是否真的释放了。

        只有同时满足下面三条才释放，保证任何已有操作都还能正确回退：
          * 原图还在；
          * 当前结果不是原图本身；
          * 撤销/重做栈里没有直接引用原图数组（批量路径用 ORIGINAL 哨兵）。
        """
        if self.original is None:
            return False
        if self.current is self.original:
            return False
        for _label, img, _applied in self.undo:
            if img is self.original:
                return False
        for _label, img, _applied in self.redo:
            if img is self.original:
                return False
        self.original = None
        return True

    # ---------------------------------------------------------------- 查询

    @property
    def can_undo(self):
        return bool(self.undo)

    @property
    def can_redo(self):
        return bool(self.redo)

    @property
    def processed(self):
        """是否至少做过一次操作（裁剪 / 滤镜 / 旋转 / 还原）。"""
        return bool(self.applied)

    @property
    def output_ready(self):
        """是否满足"输出已处理图片"的口径：裁剪过或加过滤镜。

        只旋转/只还原不算——否则 Output 里会混进原图的副本。
        """
        return any(label.startswith("裁剪") or label.startswith("净化扫描")
                   for label in self.applied)

    def status_text(self):
        """文件列表第二行显示的状态。"""
        if not self.applied:
            return "未处理"
        prefix = "已处理：" if self.output_ready else "已编辑："
        return prefix + " · ".join(self.applied)

    def detail_text(self):
        if not self.applied:
            return "未处理"
        return "%s（%d 步）" % (self.status_text(), len(self.applied))

    # ---------------------------------------------------------------- 编辑

    def push(self, label, result, before=None):
        """记录一步操作，并把当前结果换成 ``result``。

        ``before`` 可显式传入操作前图像；批量处理时一次生成"裁剪 + 滤镜"
        两步，第二步的 before 就是裁剪结果，不能再用 self.current 猜。
        """
        base = self.current if before is None else before
        self.undo.append((label, base, tuple(self.applied)))
        if len(self.undo) > MAX_HISTORY:
            self.undo.pop(0)
        self.redo = []
        self.current = result
        self.applied.append(label)

    def undo_step(self):
        """撤销一步，返回撤销后的图像；没有可撤销时返回 None。"""
        if not self.undo:
            return None
        label, before, applied_before = self.undo.pop()
        if before is ORIGINAL:                 # 批量那一步：按需重读原图
            before = self.ensure_original()
        self.redo.append((label, self.current, tuple(self.applied)))
        self.current = before
        self.applied = list(applied_before)
        return self.current

    def redo_step(self):
        """重做一步，返回重做后的图像；没有可重做时返回 None。"""
        if not self.redo:
            return None
        label, after, applied_after = self.redo.pop()
        self.undo.append((label, self.current, tuple(self.applied)))
        self.current = after
        self.applied = list(applied_after)
        return self.current

    def reset(self):
        """还原为原图；作为一步可撤销操作，但不计入"已裁剪/已滤镜"。"""
        original = self.ensure_original()
        self.undo.append(("还原原图", self.current, tuple(self.applied)))
        if len(self.undo) > MAX_HISTORY:
            self.undo.pop(0)
        self.redo = []
        self.current = original
        self.applied = []
        self.crop_mode = None
        self.crop_info = None
        return self.current

    def replace_with_result(self, image, labels, reason=""):
        """批量入口：只保留最终图，撤销一步回原图（不钉住中间数组）。

        labels 是这次批量实际执行的步骤名（如 ["裁剪", "净化扫描"]），
        只用于状态栏/输出判定；不再逐步骤压栈。
        """
        self.current = image
        self.applied = list(labels)
        if labels:
            self.undo = [(" · ".join(labels), ORIGINAL, ())]
        else:
            self.undo = []
        self.redo = []
        self.reason = reason

    def replace_with_steps(self, steps, reason=""):
        """用一批"从原图开始"的操作结果重建状态（保留逐步撤销，兼容旧调用）。"""
        self.current = self.ensure_original()
        self.undo = []
        self.redo = []
        self.applied = []
        for label, out in steps:
            self.push(label, out)
        self.reason = reason


def load_state(path, loader):
    """构造一个新状态；loader 由调用方注入，避免本模块依赖 core 读图。"""
    return DocState(path, loader(path), loader)
