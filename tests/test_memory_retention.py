# -*- coding: utf-8 -*-
"""批量常驻内存优化自检（2026-12-10 审计批次 B 之后）。

背景（实测口径）：12MP 单页原图约 98MB。批量 20 张时旧实现把每张的原图
都放进 results、处理完还留在各自的 DocState 里，光"已处理但没输出"的
常驻就接近 1.9GB。改造后：
  * 批量只带最终图和步骤名回来，裁剪中间态当场释放；
  * 结果只压一步撤销，且用 ORIGINAL 哨兵指向"原图"，不再钉住原图数组；
  * 非当前图片的原图被释放，需要时（切图/还原/重处理）用 loader 重读。

本用例分两层：
  A. DocState 单元层：release 的三种拒绝条件、按需重读、ORIGINAL 撤销、
     replace_with_result 不压中间态、无 loader 时报中文错。
  B. GUI 集成层：真跑一次 3 张批量，断言"非当前图原图已释放、当前图原图
     在手、撤销栈只有一步且根是 ORIGINAL"，切图后能重读回原图并撤销。
  C. 单批上限：临时把 MAX_BATCH_PAGES 设为 2，验证首次只处理 2 张、第二次
     点击补齐剩余，避免"上限"被实现成静默丢弃。

用法：QT_QPA_PLATFORM=offscreen python tests/test_memory_retention.py
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from PyQt5.QtWidgets import QApplication

from sealscan.gui.doc_state import ORIGINAL, DocState
from sealscan.gui.main_window import MainWindow

app = QApplication(sys.argv)


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError("%s 失败 %s" % (name, detail))
    print("  OK  %s %s" % (name, detail))


def pic(value):
    return np.full((40, 50, 3), value, np.uint8)


# ---------------------------------------------------------------- A. 单元层

def unit_tests():
    calls = []

    def loader(path):
        calls.append(path)
        return pic(7)

    # 1) 当前结果就是原图：不释放
    st = DocState("a.png", pic(7), loader)
    check("当前即原图时不释放", st.release_original() is False)
    check("原图仍在", st.original is not None)

    # 2) 撤销栈里直接引用原图（逐步 push 路径）：不释放
    st2 = DocState("b.png", pic(7), loader)
    st2.push("净化扫描", pic(9))
    check("撤销栈引用原图时不释放", st2.release_original() is False,
          "否则撤销会指向已释放的数组")

    # 3) 批量路径（ORIGINAL 哨兵）：可以释放，且撤销时能重读
    st3 = DocState("c.png", pic(7), loader)
    st3.replace_with_result(pic(9), ["裁剪", "净化扫描"], "ok")
    check("批量结果只压一步", len(st3.undo) == 1, "undo=%d" % len(st3.undo))
    check("撤销根是 ORIGINAL 哨兵", st3.undo[0][1] is ORIGINAL)
    check("批量结果不带中间态", len(st3.applied) == 2, str(st3.applied))
    before = len(calls)
    check("批量结果可释放原图", st3.release_original() is True)
    check("释放后原图为 None", st3.original is None)
    out = st3.undo_step()
    check("撤销时按需重读原图", len(calls) == before + 1 and out is st3.original)
    check("撤销后 applied 清空", st3.applied == [], str(st3.applied))
    check("重读回来就是原图像素", int(out[0, 0, 0]) == 7, str(out[0, 0, 0]))

    # 4) 重做回到结果，再还原原图
    st3.redo_step()
    check("重做回到结果", st3.applied == ["裁剪", "净化扫描"], str(st3.applied))
    check("还原原图后 applied 清空", st3.reset() is st3.original and st3.applied == [])

    # 5) 没有 loader 时释放后再取原图：中文报错，不允许静默 None
    st4 = DocState("d.png", pic(7))
    st4.replace_with_result(pic(9), ["裁剪"])
    st4.release_original()
    try:
        st4.ensure_original()
    except RuntimeError as exc:
        check("无 loader 报中文错", "原图已释放" in str(exc), str(exc))
    else:
        msg = "无 loader 时应抛 RuntimeError"
        raise AssertionError(msg)

    # 6) 空标签（未找到纸边）：不产生撤销步，也不该误判为已处理
    st5 = DocState("e.png", pic(7), loader)
    st5.replace_with_result(pic(7).copy(), [], "full_frame")
    check("无操作时不压撤销", st5.undo == [])
    check("无操作时未处理", st5.processed is False)


# ---------------------------------------------------------------- B. GUI 集成

def make_doc(path, seed):
    w, h = 900, 700
    shift = seed * 12
    quad = [(120 + shift, 90), (760, 140 + shift), (700, 620), (90, 560)]
    pw, ph = 620, 820
    paper = Image.new("RGB", (pw, ph), (247, 245, 240))
    pd = ImageDraw.Draw(paper)
    pd.rectangle([70, 70, 420, 104], fill=(55, 55, 55))
    for y in range(150, ph - 80, 36):
        pd.line([(60, y), (pw - 60, y)], fill=(125, 125, 125), width=4)
    src = np.float32([[0, 0], [pw, 0], [pw, ph], [0, ph]])
    m = cv2.getPerspectiveTransform(src, np.float32(quad))
    warped = cv2.warpPerspective(np.asarray(paper), m, (w, h))
    mask = cv2.warpPerspective(np.full((ph, pw), 255, np.uint8), m, (w, h))
    out = np.full((h, w, 3), 52, np.uint8)
    msk = mask > 127
    out[msk] = warped[msk]
    out = np.asarray(Image.fromarray(out).filter(ImageFilter.GaussianBlur(0.8)))
    cv2.imencode(".png", out)[1].tofile(path)
    return path


def wait_task(w, timeout=60.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.processEvents()
        if w._task is None:
            return True
        time.sleep(0.01)
    return False


def gui_tests():
    tmp = tempfile.mkdtemp(prefix="xsc_mem_")
    paths = [make_doc(os.path.join(tmp, "p%d.png" % i), i) for i in range(3)]

    w = MainWindow()
    w.resize(1100, 760)
    w.show()
    w.add_files(paths)
    assert wait_task(w), "打开首张图超时"
    app.processEvents()

    w.on_batch()
    assert wait_task(w), "批量处理超时"
    app.processEvents()

    states = [w._state_for(p) for p in paths]
    check("每张都有独立 state", all(s is not None for s in states))
    check("都有最终图", all(s.current is not None for s in states))

    applied = [s for s in states if s.applied]
    check("至少一张成功裁剪", bool(applied), "applied=%s" % [s.applied for s in states])
    for s in applied:
        check("%s 只压一步撤销" % s.name, len(s.undo) == 1, "undo=%d" % len(s.undo))
        check("%s 撤销根是 ORIGINAL" % s.name, s.undo[0][1] is ORIGINAL)

    cur = w._state
    others = [s for s in states if s is not cur]
    check("非当前图原图已释放", all(s.original is None for s in others),
          str([(s.name, s.original is None) for s in others]))
    check("当前图原图在手", cur.original is not None, cur.name)

    # 切到另一张：它要能重读回原图；上一张的原图被放掉
    idx = 0 if cur is states[1] else 1
    w.on_select(idx)
    app.processEvents()
    restored = states[idx]
    check("切图后原图重读成功", restored.original is not None, restored.name)
    lost = [s for s in states if s is not restored]
    check("切走后上一张原图释放", all(s.original is None for s in lost))

    # 撤销一步：回到原图，画面 = 重读的原图
    w.on_undo()
    app.processEvents()
    check("撤销后回到原图", restored.current is restored.original
          and restored.applied == [], str(restored.applied))

    # 再按"还原原图"不应崩（已经是原图，只提示）
    w.on_reset_original()
    app.processEvents()
    check("已是原图时还原不崩", restored.current is restored.original)

    w.close()


def gui_limit_test():
    """单批上限：超过上限只处理队首 N 张，再点一次继续剩余。"""
    tmp = tempfile.mkdtemp(prefix="xsc_lim_")
    paths = [make_doc(os.path.join(tmp, "l%d.png" % i), i) for i in range(3)]

    w = MainWindow()
    w.resize(1100, 760)
    w.show()
    w.add_files(paths)
    assert wait_task(w), "打开首张图超时"
    app.processEvents()

    w.MAX_BATCH_PAGES = 2
    w.on_batch()
    assert wait_task(w), "第一批超时"
    app.processEvents()

    states = [w._state_for(p) for p in paths]
    first = [s for s in states if s is not None and s.applied]
    rest = [s for s in states if s is None or not s.applied]
    check("单批只处理上限张数", len(first) == 2, "applied=%d" % len(first))
    check("剩余图未被误处理", len(rest) == 1, "pending=%d" % len(rest))

    # 第二次点击只接到剩余那张
    w.on_batch()
    assert wait_task(w), "第二批超时"
    app.processEvents()
    states = [w._state_for(p) for p in paths]
    check("第二次点击补齐剩余", all(s is not None and s.applied for s in states),
          str([(s.name if s else None, s.applied if s else None) for s in states]))

    w.close()


def main():
    print("[A] DocState 单元层")
    unit_tests()
    print("[B] GUI 批量集成")
    gui_tests()
    print("[C] 单批页数上限")
    gui_limit_test()
    print("\n全部通过")


if __name__ == "__main__":
    main()
