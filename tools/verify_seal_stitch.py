# -*- coding: utf-8 -*-
"""「印章增强·纯白版」真实样本验收：走 sealscan 集成入口跑全流程并出报告。

与研究仓 demo_white_stitch 的区别：这里**只走项目内的集成路径**
（seal_enhance/pipeline.run_full —— 与界面按钮 filters.apply_filter 的
"seal_stitch" 分支同一条路，RGB 进 RGB 出），用来证明装进 sealscan 后
行为与研究验收口径一致。

用法：
    python tools\\verify_seal_stitch.py <图片或目录> [-o 输出目录]

输出：
    <out>/<图名>_stitch_white.jpg   集成入口输出（纯白版）
    <out>/<图名>_src.jpg            原图对照
    <out>/stitch_report.csv         章数/接缝纸阶跃/文字改动/白占比/章红度/耗时

验收线（沿用研究口径）：
    接缝纸阶跃 paper_step_max ≤ 3；text_mismatch_px == 0（text_guard）；
    纯白化文字偏移 med/p95 小；同输入两次输出逐像素一致。
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core.image_io import SUPPORTED_EXT
from sealscan.core.seal_enhance.io_utils import imread, imwrite
from sealscan.core.seal_enhance.pipeline import run_full

EXTS = SUPPORTED_EXT


def process(path, out_dir):
    img = imread(path)
    if img is None:
        print("[跳过] 读不出: %s" % path)
        return []
    name = os.path.splitext(os.path.basename(path))[0]

    # 项目口径：算法包是 BGR，业务入口是 RGB——这里走 RGB 入口（GUI 同款）
    import cv2
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

    t0 = time.time()
    out_rgb, rep = run_full(rgb)
    dt = time.time() - t0

    # 二次运行验证确定性（同一入口，逐像素比对）
    out_rgb2, _ = run_full(rgb)
    reproducible = bool((out_rgb == out_rgb2).all())

    out_bgr = cv2.cvtColor(out_rgb, cv2.COLOR_RGB2BGR)
    imwrite(os.path.join(out_dir, "%s_src.jpg" % name), img)
    imwrite(os.path.join(out_dir, "%s_stitch_white.jpg" % name), out_bgr)

    seals = rep.get("seals") or []
    step_max = max([s.get("paper_step_max") or 0.0 for s in seals], default=0.0)
    tmis = sum(int(s.get("text_mismatch_px") or 0) for s in seals)
    w = rep.get("white") or {}
    rh_px = w.get("red_head_px") or 0
    print("  [%.1fs] 章数=%d 接缝阶跃=%.1f 文字改动=%d 白占比=%s 章红度 %s→%s 文字偏移 %s/%s 红头px=%s 红头红度 %s→%s 可复现=%s"
          % (dt, rep.get("seal_count", 0), step_max, tmis, w.get("white_ratio"),
             w.get("seal_redness_before"), w.get("seal_redness_after"),
             w.get("text_shift_med"), w.get("text_shift_p95"),
             rh_px, w.get("red_head_redness_before"),
             w.get("red_head_redness_after"), reproducible))

    return [{
        "文件": os.path.basename(path),
        "耗时s": round(dt, 1),
        "章数": rep.get("seal_count", 0),
        "接缝纸阶跃max": step_max,
        "文字改动px": tmis,
        "档位": w.get("seal_level"),
        "强度": w.get("seal_strength"),
        "白占比": w.get("white_ratio"),
        "纸中位数前": str(tuple(w.get("paper_med_before", ()))),
        "纸中位数后": str(tuple(w.get("paper_med_after", ()))),
        "章红度前": w.get("seal_redness_before"),
        "章红度后": w.get("seal_redness_after"),
        "红头px": rh_px,
        "红头红度前": w.get("red_head_redness_before"),
        "红头红度后": w.get("red_head_redness_after"),
        "文字偏移med": w.get("text_shift_med"),
        "文字偏移p95": w.get("text_shift_p95"),
        "可复现": reproducible,
    }]


def main():
    ap = argparse.ArgumentParser(description="印章增强·纯白版 真实样本验收（集成入口）")
    ap.add_argument("input", help="图片路径或目录")
    ap.add_argument("-o", "--out", default="out_seal_stitch", help="输出目录")
    args = ap.parse_args()

    # 走注册表入口前先验证 key 接线（界面按钮与本工具同一条注册表路）
    from sealscan.core import filters
    assert "seal_stitch" in {s.key for s in filters.all_filters()}

    os.makedirs(args.out, exist_ok=True)
    if os.path.isdir(args.input):
        files = [os.path.join(args.input, f) for f in sorted(os.listdir(args.input))
                 if f.lower().endswith(EXTS)]
    else:
        files = [args.input]

    rows = []
    for f in files:
        print("[文件] %s" % os.path.basename(f))
        rows += process(f, args.out)

    if rows:
        keys = list(rows[0].keys())
        with open(os.path.join(args.out, "stitch_report.csv"), "w",
                  newline="", encoding="utf-8-sig") as fh:
            wr = csv.DictWriter(fh, fieldnames=keys)
            wr.writeheader()
            for r in rows:
                wr.writerow(r)

        bad = [r["文件"] for r in rows
               if (r["接缝纸阶跃max"] or 0) > 3 or r["文字改动px"] != 0
               or not r["可复现"]]
        print("\n共 %d 张 → %s" % (len(rows), args.out))
        if bad:
            print("超出验收线：%s" % ", ".join(bad))
            return 1
        print("全部满足验收线（接缝阶跃≤3、文字零改动、可复现）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
