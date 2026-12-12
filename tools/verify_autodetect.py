# -*- coding: utf-8 -*-
"""自动找边实现验收：把 autodetect.py 与纯 Python 逐像素基准做对拍。

用法：
    python tools/verify_autodetect.py [输入图路径] [--out DIR]

分三层验证：
  1) 算子层：Lanczos 重采样 vs 手写 imaging.resize 逐像素循环
  2) 算法层：gradient / radarScan / RANSAC 的向量化实现 vs 纯 Python 逐像素基准
  3) 全流程：detect_document_edges_fallback vs 纯 Python 基准，四角坐标逐位比较

纯 Python 基准是**故意**写成最笨的双层/三层循环，只用于对拍，不参与生产。

最后一节会在 procW=600 下跑真实照片，报耗时、四角坐标，并把裁剪结果存盘，
同时和 cv2 加速版（detect.py）的结果比一下偏差。
"""
from __future__ import print_function

import argparse
import math
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sealscan.core import autodetect as ad          # noqa: E402
from sealscan.core import imaging_compat as ic      # noqa: E402
from sealscan.core.image_io import load_image, save_image  # noqa: E402
from sealscan.core.warp import warp_perspective     # noqa: E402

DEFAULT_SRC = None
DEFAULT_OUT = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "out_autodetect")


# ======================================================================
# 纯 Python 基准（逐像素循环，禁止向量化）
# ======================================================================

def _ref_clamp(x):
    """imaging.clamp：int64(x+0.5) 后钳位。"""
    v = int(math.floor(x + 0.5))
    return 255 if v > 255 else (v if v > 0 else 0)


def _ref_sinc(x):
    if x == 0:
        return 1.0
    return math.sin(math.pi * x) / (math.pi * x)


def _ref_weights(dst_size, src_size, support=3.0):
    """imaging.precomputeWeights 的顺序累加版。"""
    du = float(src_size) / float(dst_size)
    scale = du if du >= 1.0 else 1.0
    ru = int(math.ceil(scale * support))

    table = []
    for v in range(dst_size):
        fu = (v + 0.5) * du - 0.5
        begin = max(0, int(math.ceil(fu - ru)))
        end = min(src_size - 1, int(math.floor(fu + ru)))
        taps = []
        total = 0.0
        for u in range(begin, end + 1):
            x = abs((u - fu) / scale)
            if x >= 3.0:
                continue
            w = _ref_sinc(x) * _ref_sinc(x / 3.0)
            if w == 0.0:
                continue
            taps.append((u, w))
            total += w
        if total != 0.0:
            taps = [(u, w / total) for u, w in taps]
        table.append(taps)
    return table


def ref_resize_lanczos(img, dst_w):
    """imaging.Resize(img, dst_w, 0, Lanczos) 的逐像素参考版。"""
    src_h, src_w = img.shape[:2]
    dst_h = max(1, int(math.floor(float(dst_w) * src_h / src_w + 0.5)))

    hmat = _ref_weights(dst_w, src_w)
    tmp = np.zeros((src_h, dst_w, 3), np.uint8)
    for y in range(src_h):
        for v in range(dst_w):
            for c in range(3):
                acc = 0.0
                for u, w in hmat[v]:
                    acc += float(img[y, u, c]) * w
                tmp[y, v, c] = _ref_clamp(acc)

    vmat = _ref_weights(dst_h, src_h)
    out = np.zeros((dst_h, dst_w, 3), np.uint8)
    for y in range(dst_h):
        for x in range(dst_w):
            for c in range(3):
                acc = 0.0
                for u, w in vmat[y]:
                    acc += float(tmp[u, x, c]) * w
                out[y, x, c] = _ref_clamp(acc)
    return out


def ref_gradient_map(img):
    """computeRGBGradientMap 的逐点参考版，返回 (mag, gx, gy) 二维列表。"""
    h, w = img.shape[:2]
    mag = [[0.0] * w for _ in range(h)]
    gxs = [[0.0] * w for _ in range(h)]
    gys = [[0.0] * w for _ in range(h)]

    for y in range(1, h - 1):
        for x in range(1, w - 1):
            best_mag, best_gx, best_gy = 0.0, 0.0, 0.0

            def get(dx, dy, off):
                return int(img[y + dy, x + dx, off])

            for off in range(3):
                gx = (get(1, -1, off) + 2 * get(1, 0, off) + get(1, 1, off)
                      - get(-1, -1, off) - 2 * get(-1, 0, off) - get(-1, 1, off))
                gy = (get(-1, 1, off) + 2 * get(0, 1, off) + get(1, 1, off)
                      - get(-1, -1, off) - 2 * get(0, -1, off) - get(1, -1, off))
                m = math.sqrt(gx * gx + gy * gy)
                if m > best_mag:          # 严格大于 -> 相等时保留靠前通道
                    best_mag, best_gx, best_gy = m, abs(float(gx)), abs(float(gy))

            mag[y][x] = best_mag
            gxs[y][x] = best_gx
            gys[y][x] = best_gy
    return mag, gxs, gys


def ref_dynamic_threshold(mag):
    """calculateDynamicThreshold 的顺序采样版。"""
    step = 5
    h, w = len(mag), len(mag[0])
    samples = []
    for y in range(step, h - step, step):
        for x in range(step, w - step, step):
            samples.append(mag[y][x])
    if not samples:
        return 30.0
    samples.sort()
    return max(25.0, samples[int(float(len(samples)) * 0.85)])


def ref_is_noise(mag, x, y, is_horizontal):
    if is_horizontal:
        return mag[y - 1][x] < mag[y][x] * 0.2 and mag[y + 1][x] < mag[y][x] * 0.2
    return mag[y][x - 1] < mag[y][x] * 0.2 and mag[y][x + 1] < mag[y][x] * 0.2


def ref_radar_scan(mag, gx, gy, w, h, region, threshold, bg_luma):
    """radarScan 的逐点参考版。"""
    points = []
    step = 4
    is_horizontal = region in ("top", "bottom")

    if bg_luma >= 240.0:
        adjust = 0.65
    elif bg_luma >= 220.0:
        adjust = 0.80
    elif bg_luma <= 15.0:
        adjust = 0.65
    elif bg_luma <= 35.0:
        adjust = 0.80
    else:
        adjust = 1.0
    local_th = threshold * adjust
    dir_factor = 1.6 if adjust < 1.0 else 2.0

    axis_start, axis_end = (0, w) if is_horizontal else (0, h)
    margin = int(float(axis_end - axis_start) * 0.1)
    axis_start += margin
    axis_end -= margin

    for i in range(axis_start, axis_end, step):
        if region == "top":
            scan_start, scan_end, scan_step = 0, h // 2, 1
        elif region == "bottom":
            scan_start, scan_end, scan_step = h - 1, h // 2, -1
        elif region == "left":
            scan_start, scan_end, scan_step = 0, w // 2, 1
        else:
            scan_start, scan_end, scan_step = w - 1, w // 2, -1

        best_pos = -1
        max_score = 0.0
        j = scan_start
        while j != scan_end:
            x, y = (i, j) if is_horizontal else (j, i)
            info_mag = mag[y][x]

            if info_mag < local_th:
                j += scan_step
                continue
            if is_horizontal:
                if gy[y][x] < gx[y][x] * dir_factor:
                    j += scan_step
                    continue
            else:
                if gx[y][x] < gy[y][x] * dir_factor:
                    j += scan_step
                    continue
            if ref_is_noise(mag, x, y, is_horizontal):
                j += scan_step
                continue

            dist = abs(float(j - scan_start))
            score = info_mag * (1.0 / (1.0 + 0.008 * dist))

            if score > max_score:
                max_score = score
                best_pos = j
            elif max_score > 0 and score < max_score * 0.3:
                break
            j += scan_step

        if best_pos != -1:
            points.append((float(i), float(best_pos)) if is_horizontal
                          else (float(best_pos), float(i)))
    return points


def ref_ransac(pts, default_line, rng, iterations=1000):
    """fitLineRANSAC 的顺序累加版（同一个随机流、同样一次性抽 1000 对下标）。"""
    n = len(pts)
    if n < 10:
        return default_line

    best = default_line
    best_score = -1.0
    dist_th = 4.0
    two_var = 2.0 * dist_th * dist_th

    pairs = rng.integers(0, n, size=(iterations, 2))
    for k in range(iterations):
        i, j = int(pairs[k, 0]), int(pairs[k, 1])
        if i == j:
            continue
        x1, y1 = pts[i]
        x2, y2 = pts[j]
        if math.hypot(x1 - x2, y1 - y2) < 20.0:
            continue
        a, b = y1 - y2, x2 - x1
        c = -a * x1 - b * y1
        norm = math.sqrt(a * a + b * b)
        if norm == 0:
            continue
        a, b, c = a / norm, b / norm, c / norm

        score = 0.0
        for p in pts:
            d = abs(a * p[0] + b * p[1] + c)
            if d < dist_th:
                score += math.exp(-(d * d) / two_var)
        if score > best_score:
            best_score = score
            best = (a, b, c)

    if best_score < float(n) * 0.15:
        return default_line
    return best


def ref_detect(img, proc_w, seed=12345):
    """DetectDocumentEdgesFallback 的全流程参考版（预处理复用已经验过的算子）。"""
    src_h, src_w = img.shape[:2]
    if src_w > proc_w:
        ratio = float(src_w) / float(proc_w)
        proc = ic.resize_lanczos(img, proc_w, 0)
    else:
        ratio = 1.0
        proc = img.copy()
    proc = ic.adjust_sigmoid(proc, 0.5, 5.0)
    proc = ic.sharpen(proc, 1.0)
    proc = ic.blur(proc, 2.0)

    h, w = proc.shape[:2]
    bg = ad.get_background_luma(proc)
    mag, gxs, gys = ref_gradient_map(proc)
    threshold = ref_dynamic_threshold(mag)

    rng = np.random.default_rng(seed)

    def fit(pts, default_line):
        return ref_ransac(pts, default_line, rng)

    l_top = fit(ref_radar_scan(mag, gxs, gys, w, h, "top", threshold, bg), (0.0, 1.0, 0.0))
    l_bot = fit(ref_radar_scan(mag, gxs, gys, w, h, "bottom", threshold, bg), (0.0, 1.0, -float(h)))
    l_left = fit(ref_radar_scan(mag, gxs, gys, w, h, "left", threshold, bg), (1.0, 0.0, 0.0))
    l_right = fit(ref_radar_scan(mag, gxs, gys, w, h, "right", threshold, bg), (1.0, 0.0, -float(w)))

    corners = [
        ad.intersect_lines(l_top, l_left),
        ad.intersect_lines(l_top, l_right),
        ad.intersect_lines(l_bot, l_right),
        ad.intersect_lines(l_bot, l_left),
    ]
    quad = [(max(0.0, min(float(src_w), x * ratio)), max(0.0, min(float(src_h), y * ratio)))
            for x, y in corners]
    if not ad.is_valid_quad(quad, src_w, src_h):
        return [(0.0, 0.0), (float(src_w), 0.0),
                (float(src_w), float(src_h)), (0.0, float(src_h))], False
    return quad, True


# ======================================================================
# 断言工具
# ======================================================================

_FAILED = []


def check(name, ok, detail=""):
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", name,
                         ("  " + detail) if detail else ""))
    if not ok:
        _FAILED.append(name)
    return ok


def max_abs_diff(a, b):
    a = np.asarray(a, np.float64)
    b = np.asarray(b, np.float64)
    return float(np.max(np.abs(a - b))) if a.size else 0.0


# ======================================================================
# 各节
# ======================================================================

def check_lanczos(img):
    print("\n== 1. Lanczos 重采样（vs imaging.resize 逐像素参考）==")
    small = img[:300, :400]
    got = ic.resize_lanczos(small, 150, 0)
    ref = ref_resize_lanczos(small, 150)
    same = got.shape == ref.shape
    check("输出尺寸一致", same, "%s vs %s" % (got.shape, ref.shape))
    if not same:
        return
    diff = np.abs(got.astype(np.int16) - ref.astype(np.int16))
    n_diff = int(np.count_nonzero(diff))
    ratio = float(n_diff) / float(diff.size)
    # 核函数用 sin 计算，基准实现的 math.Sin 与 numpy 的 sin 会差 1 ULP；归一化的
    # 求和顺序也不同。两者叠加只有 ~1e-16 的权重差，但重采样值恰好落在 x.5
    # 边界上的像素会被四舍五入推到相邻灰阶，实测 0.07%，且全部只差 1 级。
    check("逐像素一致（允许 .5 边界的 1 级抖动）",
          int(diff.max()) <= 1 and ratio <= 0.002,
          "不同 %d / %d = %.3f%%，最大差 %d"
          % (n_diff, diff.size, ratio * 100.0, int(diff.max())))


def check_operators(img):
    print("\n== 2. 算子级：gradient / 阈值 / 雷达扫描 vs 逐点参考 ==")
    small = ic.resize_lanczos(img[:400, :400], 160, 0)   # 縮小后再比，纯 Python 参考跑得动
    h, w = small.shape[:2]

    mag2, gx2, gy2 = ad.compute_rgb_gradient_map2(small)
    mag, gx, gy = ad.compute_rgb_gradient_map(small)
    r_mag, r_gx, r_gy = ref_gradient_map(small)

    cand = np.array(r_mag, np.float64)
    check("梯度 Mag 逐点一致", max_abs_diff(mag, cand) == 0.0,
          "max|Δ|=%.3g" % max_abs_diff(mag, cand))
    check("|Gx| 逐点一致", max_abs_diff(gx, np.array(r_gx, np.float64)) == 0.0)
    check("|Gy| 逐点一致", max_abs_diff(gy, np.array(r_gy, np.float64)) == 0.0)
    # sqrt(mag2) 必须能还原 Mag（平方幅值口径用于 refine_corners）
    check("平方幅值口径与 Mag 自洽", max_abs_diff(np.sqrt(mag2.astype(np.float64)), mag) == 0.0)

    th = ad.calculate_dynamic_threshold(mag)
    th_ref = ref_dynamic_threshold(r_mag)
    check("动态阈值一致", th == th_ref, "%.6f vs %.6f" % (th, th_ref))
    th2 = ad.calculate_dynamic_threshold2(mag2)
    check("平方阈值与阈值自洽", abs(th2 - th * th) < 1e-9, "%.6f vs %.6f" % (th2, th * th))

    bg = ad.get_background_luma(small)
    for region in ("top", "bottom", "left", "right"):
        got = ad.radar_scan(mag, gx, gy, region, th, bg)
        ref = ref_radar_scan(r_mag, r_gx, r_gy, w, h, region, th, bg)
        same = len(got) == len(ref) and all(
            abs(a[0] - b[0]) < 1e-12 and abs(a[1] - b[1]) < 1e-12 for a, b in zip(got, ref))
        check("雷达扫描 %s 一致" % region, same,
              "点 %d vs %d" % (len(got), len(ref)))


def check_pipeline(img):
    print("\n== 3. 全流程：autodetect vs 纯 Python 基准（procW=160）==")
    t0 = time.time()
    got, got_ok = ad.detect_document_edges_fallback(img, proc_w=160)
    t1 = time.time()
    ref, ref_ok = ref_detect(img, 160)
    t2 = time.time()

    check("ok 标志一致", got_ok == ref_ok, "%s vs %s" % (got_ok, ref_ok))
    dev = max(math.hypot(a[0] - b[0], a[1] - b[1]) for a, b in zip(got, ref))
    check("四角坐标一致", dev < 1e-6, "最大偏差 %.3g px（向量化 %.2fs / 参考 %.2fs）"
          % (dev, t1 - t0, t2 - t1))


def check_full(img, out_dir):
    print("\n== 4. 真实照片全流程（procW=600）==")
    t0 = time.time()
    pts, ok = ad.detect_document_edges_fallback(img)
    dt = time.time() - t0
    check("检出有效四边形", ok, "%.2fs  %s" % (dt, ["(%.1f, %.1f)" % p for p in pts]))

    try:
        from sealscan.core.detect import detect_document_edges as fast
        fpts, fok = fast(img)
        if fok and ok:
            dev = max(math.hypot(a[0] - b[0], a[1] - b[1]) for a, b in zip(pts, fpts))
            print("    cv2 加速版偏差 %.2f px（两版底层算子不同，允许有差异）" % dev)
        else:
            print("    cv2 加速版 ok=%s（无法对比）" % fok)
    except Exception as exc:                       # noqa: BLE001
        print("    cv2 加速版跳过：%s" % exc)

    if ok:
        out = warp_perspective(img, pts)
        if not os.path.isdir(out_dir):
            os.makedirs(out_dir)
        path = os.path.join(out_dir, "autodetect_warp.jpg")
        save_image(path, out)
        print("    裁剪结果：%s  %s" % (path, out.shape))
    return dt


def main():
    ap = argparse.ArgumentParser(description="自动找边实现验收")
    ap.add_argument("src", nargs="?", default=None,
                    help="输入图片路径；不提供时退出并提示")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--skip-slow", action="store_true", help="跳过纯 Python 参考对拍")
    args = ap.parse_args()

    if not args.src:
        ap.error("请提供输入图片路径，例如：python tools/verify_autodetect.py samples/page.jpg")
    if not os.path.isfile(args.src):
        print("找不到输入图：%s" % args.src)
        return 2

    img = load_image(args.src)
    print("输入：%s  %s" % (args.src, img.shape))

    if not args.skip_slow:
        check_lanczos(img)
        check_operators(img)
        check_pipeline(img)

    dt = check_full(img, args.out)

    print("\n== 结论 ==")
    if _FAILED:
        print("FAIL：%d 项未通过 -> %s" % (len(_FAILED), ", ".join(_FAILED)))
        return 1
    print("PASS：全部通过（procW=600 耗时 %.2fs）" % dt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
