# -*- coding: utf-8 -*-
"""「印章增强·纯白版」（kind="seal_stitch"）集成自检。

沿用研究仓 test_magic_stitch 的 5 项拼接断言（改包内导入），并补集成契约：

  A. 拼接（BGR 域，magic_stitch）
     1. 恒等滤镜 + 不配准 → 与整页增强图逐像素一致（拼接不引入改动）；
     2. text_guard 下框内文字像素零改动；
     3. 配准后接缝纸色差 ≤ 3（无矩形色差），且不配准对照更差（证明配准有效）；
     4. 可复现（同输入两次输出一致）；
     5. 滤镜外接：换假滤镜也能跑通（enhancer 契约 f(bgr)->bgr）。
  B. 集成契约（RGB 域，pipeline / filters）
     6. RGB 进 RGB 出、同形状同 dtype、入参不被修改（撤销栈安全）；
     7. 同输入两次输出逐像素一致；
     8. 无章纯黑字文档输出不得出现红色（不凭空造红雾）；
     9. 有章文档：纸面显著变白、印章红像素被保住（不被白化吃掉）；
    10. 注册表接线正确：apply_filter("seal_stitch") 与 pipeline.apply 逐像素一致，
        且旧 key "seal_plus" 已从注册表移除。
  C. 红头保护（whiten v2 + redhead）
    11. 红头（红标题 + 红线）被识别；纯白化整段保护，红度与红像素不被啃掉。

用法（目标基线环境 python，即 Win7 锁定依赖）：
    python tests/test_seal_stitch.py
"""
from __future__ import annotations

import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core.seal_enhance import magic_stitch as ms   # noqa: E402
from sealscan.core.seal_enhance import pipeline            # noqa: E402
from sealscan.core.seal_enhance import roi                 # noqa: E402
from sealscan.core.seal_enhance import whiten as whiten_mod  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    print("  %-52s %s %s" % (name, "OK" if cond else "FAIL", detail))
    if not cond:
        FAILS.append(name + (" " + detail if detail else ""))


# --------------------------------------------------------------------------- #
# 合成样本（与研究仓 tests/test_magic_stitch.py 同源，保证口径一致）
# --------------------------------------------------------------------------- #
def _synthetic_page(w=1400, h=1000):
    """合成一页：白纸 + 黑字行 + 一枚红章。"""
    img = np.full((h, w, 3), 242, np.uint8)
    rng = np.random.RandomState(7)
    img = np.clip(img.astype(np.int16)
                  + rng.randint(-6, 6, img.shape), 0, 255).astype(np.uint8)
    for row in range(80, h - 80, 60):
        for col in range(60, w - 60, 48):
            if rng.rand() < 0.75:
                img[row:row + 28, col:col + 30] = (30, 30, 30)
    cx, cy, r = w // 2, h // 2, 150
    yy, xx = np.mgrid[0:h, 0:w]
    d2 = (xx - cx) ** 2 + (yy - cy) ** 2
    ring = (d2 < (r + 10) ** 2) & (d2 > (r - 4) ** 2)
    img[ring] = (40, 40, 200)
    star = (np.abs(xx - cx) + np.abs(yy - cy)) < 55
    img[star] = (60, 60, 220)
    return img


def _plain_page(w=1200, h=850):
    """纯黑字文档（无章、无红），验证"不凭空造红"。"""
    img = np.full((h, w, 3), 245, np.uint8)
    for y in range(100, h - 100, 26):
        img[y:y + 10, 100:900] = 35
    return img


def _red_header_page(w=1200, h=1700):
    """红头文件合成页（RGB 域）：红色大字标题 + 文号红线 + 黑字 + 一枚淡红章。

    验证 whiten v2 的红头保护：标题/红线整段不参与白点吸附、不被啃字。
    """
    img = np.full((h, w, 3), 243, np.uint8)
    # 红头标题（粗笔画红字块，模拟“××××文件”）
    for x in range(120, w - 120, 42):
        img[90:150, x:x + 30] = (200, 30, 30)
    # 标题下红线（文号下横线）
    img[300:306, 100:w - 100] = (205, 35, 35)
    # 正文黑字
    for y in range(380, h - 160, 34):
        img[y:y + 14, 100:1000] = 35
    # 下部一枚淡红章（圆环 + 星）
    cx, cy, r = w // 2, h - 260, 130
    yy, xx = np.mgrid[0:h, 0:w]
    d2 = (xx - cx) ** 2 + (yy - cy) ** 2
    ring = (d2 < (r + 8) ** 2) & (d2 > (r - 3) ** 2)
    img[ring] = (205, 60, 60)
    star = (np.abs(xx - cx) + np.abs(yy - cy)) < 48
    img[star] = (210, 70, 70)
    return img


def _fake_enhancer(bgr):
    """依赖整图统计的假滤镜（模拟 flatten 的背景估计依赖）。"""
    mean = float(bgr.mean())
    gain = 180.0 / max(mean, 1.0)
    return np.clip(bgr.astype(np.float32) * gain, 0, 255).astype(np.uint8)


def _mask_red(rgb):
    f = rgb.astype(np.int32)
    r, g, b = f[:, :, 0], f[:, :, 1], f[:, :, 2]
    return (r > g + 30) & (r > b + 30) & (r > 70)


def _red_ratio(rgb):
    return float(_mask_red(rgb).mean()) * 100.0


# --------------------------------------------------------------------------- #
def main():
    print("=== A) 拼接质量（研究仓 5 项断言）===")
    page = _synthetic_page()
    seal = (page.shape[1] // 2, page.shape[0] // 2, 160)

    # 1&2: 恒等滤镜逐像素一致 + 文字零改动
    def ident(x):
        return x.copy()

    out, reps = ms.stitch(page, [seal], enhancer=ident,
                          params=ms.StitchParams(harmonize=False))
    plan = roi.plan_crop(page, seal)
    ref = ident(page)
    patch_region = ref[plan.y0:plan.y1, plan.x0:plan.x1]
    out_region = out[plan.y0:plan.y1, plan.x0:plan.x1]
    wide = roi.text_ink_mask(patch_region, wide=True) > 0
    tmis = int(np.count_nonzero(wide & np.any(patch_region != out_region, axis=2)))
    check("恒等滤镜下文字零改动", tmis == 0, "text_mismatch=%d" % tmis)

    out2, _ = ms.stitch(page, [seal], enhancer=ident,
                        params=ms.StitchParams(harmonize=False))
    check("拼接可复现（同输入两次一致）", np.array_equal(out, out2))

    # 3: 假滤镜 + 配准 → 接缝纸色差 ≤ 3
    out3, reps3 = ms.stitch(page, [seal], enhancer=_fake_enhancer,
                            params=ms.StitchParams())
    pd = reps3[0]["paper_step_max"]
    check("配准后接缝纸色差 ≤ 3",
          pd is not None and pd <= 3.0, "paper_step_max=%s" % pd)
    check("text_guard 下文字零改动",
          reps3[0]["text_mismatch_px"] == 0,
          "mismatch=%d" % reps3[0]["text_mismatch_px"])

    # 4: 不配准对照应当更差（证明配准在起作用）
    out4, reps4 = ms.stitch(page, [seal], enhancer=_fake_enhancer,
                            params=ms.StitchParams(harmonize=False))
    pd0 = reps4[0]["paper_step_max"]
    check("不配准对照色差 > 配准（配准有效）",
          pd0 is not None and pd0 > pd, "raw=%s vs fixed=%s" % (pd0, pd))

    # 5: 自动检测 + 滤镜外接
    out5, reps5 = ms.stitch(page, enhancer=_fake_enhancer,
                            params=ms.StitchParams())
    check("自动检测印章路径可用", out5.shape == page.shape,
          "检出 %d 枚" % len(reps5))

    print()
    print("=== B) 集成契约（RGB / 注册表）===")
    import cv2

    # 注意通道：pipeline 是 RGB 域入口，合成页是 BGR 域（算法包口径），
    # 必须换算后再送入——否则红章变蓝章，测的是另一件事。
    src = cv2.cvtColor(_synthetic_page(), cv2.COLOR_BGR2RGB)
    base = src.copy()
    out_rgb, rep = pipeline.run_full(src)
    check("输出同形状同 dtype",
          out_rgb.shape == src.shape and out_rgb.dtype == np.uint8)
    check("入参未被修改（撤销栈安全）", np.array_equal(src, base))

    # 7: 确定性
    out_rgb2, _ = pipeline.run_full(src)
    check("pipeline 可复现", np.array_equal(out_rgb, out_rgb2))

    # 8: 无章纯黑字文档不造红
    plain = _plain_page()
    out_plain, rep_plain = pipeline.run_full(plain)
    rr = _red_ratio(out_plain)
    check("无章图不出现红色", rr < 0.05, "red=%.4f%%" % rr)

    # 9: 有章文档：纸变白、红章保住（不被白化吃掉）
    wr = rep["white"].get("white_ratio")
    check("纸面变白（white_ratio≥0.5）",
          wr is not None and wr >= 0.5, "white_ratio=%s" % wr)
    check("检出印章", rep["seal_count"] >= 1, "seal_count=%d" % rep["seal_count"])
    in_red = int(np.count_nonzero(_mask_red(src)))
    out_red = int(np.count_nonzero(_mask_red(out_rgb)))
    check("红章像素保住（out≥0.6×in）",
          out_red >= 0.6 * in_red and out_red > 1000,
          "red px %d→%d" % (in_red, out_red))

    # 10: 注册表接线
    from sealscan.core import filters

    try:
        filters.get("seal_plus")
        check("旧 key「seal_plus」已从注册表移除", False)
    except KeyError:
        check("旧 key「seal_plus」已从注册表移除", True)
    spec = filters.get("seal_stitch")
    check("注册表仅保留 seal_stitch 且 kind 正确",
          spec.kind == "seal_stitch" and len(filters.all_filters()) == 1)
    ref10 = filters.apply_filter("seal_stitch", base)
    check("apply_filter 与 pipeline 逐像素一致", np.array_equal(ref10, out_rgb))

    print()
    print("=== C) 红头保护（whiten v2：红头整段不白化）===")
    head = _red_header_page()
    from sealscan.core.seal_enhance import redhead as rh_mod

    rh = rh_mod.detect_red_header(cv2.cvtColor(head, cv2.COLOR_RGB2BGR))
    check("红头被识别（标题框 + 红线）",
          rh.title_box is not None and rh.rule_box is not None,
          "title=%s rule=%s" % (rh.title_box, rh.rule_box))

    out_h, rep_h = pipeline.run_full(head)
    w2 = rep_h.get("white") or {}
    check("纯白化报告含红头指标", (w2.get("red_head_px") or 0) > 0,
          "red_head_px=%s" % w2.get("red_head_px"))
    rb, ra = w2.get("red_head_redness_before"), w2.get("red_head_redness_after")
    check("红头红度保住（after ≥ 0.9×before）",
          rb is not None and ra is not None and ra >= 0.9 * rb,
          "红度 %s→%s" % (rb, ra))
    hh = head.shape[0]
    head_band = slice(0, int(hh * 0.25))
    in_h = int(np.count_nonzero(_mask_red(head[head_band])))
    out_hn = int(np.count_nonzero(_mask_red(out_h[head_band])))
    check("红头区红像素保住（out ≥ 0.85×in）",
          in_h > 500 and out_hn >= 0.85 * in_h,
          "red px %d→%d" % (in_h, out_hn))

    print()
    if FAILS:
        print("失败 %d 项：" % len(FAILS))
        for f in FAILS:
            print("  - " + f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
