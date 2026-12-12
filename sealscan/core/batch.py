# -*- coding: utf-8 -*-
"""批量处理：全部图片自动找边裁剪 + 滤镜。

GUI 的批量按钮现在只"处理到内存状态"，不写文件；写文件由
``export_states`` / 主窗口的「输出已处理图片」负责。本模块保留
``batch_process`` 供命令行/自检和旧的独立批处理使用。

约定（输出）：
    - 文件名统一为 scanned_年月日_时分秒.jpg，多张时追加 _01、_02…
    - 输出目录优先程序目录下的 Output；程序目录不可写（装到
      Program Files、只读盘）时自动回退到"图片\\Sealscan"或"文档\\Sealscan"
    - 单张失败不中断整批，最后汇总成功/失败数量

本模块只依赖 numpy / PIL / cv2（可选），不引用 Qt，方便单独测试。
"""

import datetime
import os
import sys
import tempfile

from . import filters
from .autodetect import detect_document_edges_fallback
from .crop_output import MODE_A4_300, MODE_ORIGINAL, normalize_mode, render_crop
from .detect import HAS_CV2, detect_document_edges
from .dpi_meta import output_dpi, read_source_dpi
from .geometry import quad_report
from .image_io import load_image, save_image
from .paper import SIDE_FRAME, SIDE_LOW, SIDE_UNVERIFIED, refine_quad_paper

DEFAULT_FILTER = "seal_stitch"


def app_dir():
    """程序所在目录：打包后是 exe 目录，开发时是项目根目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _can_write_dir(path):
    """真的写一个探针文件来判断可写，不用 os.access（Windows 上它只看只读位，
    装在 Program Files 时经常误判为可写）。目录不存在会顺手创建。"""
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".write_probe_%d" % os.getpid())
        with open(probe, "wb") as f:
            f.write(b"x")
        os.remove(probe)
    except OSError:
        return False
    return True


def _fallback_output_dir():
    """程序目录不可写时的落盘位置：图片\\Sealscan > 文档\\Sealscan > 临时目录。"""
    home = os.path.expanduser("~")
    for rel in ("Pictures", "Documents", ""):
        base = os.path.join(home, rel) if rel else home
        if os.path.isdir(base):
            cand = os.path.join(base, "Sealscan")
            if _can_write_dir(cand):
                return cand
    last = os.path.join(tempfile.gettempdir(), "Sealscan")
    os.makedirs(last, exist_ok=True)
    return last


#: 进程内缓存（用 dict 而不是 global 变量，避免"改了但没生效"的坑）
_OUTPUT_DIR_CACHE = {}  # type: dict


def default_output_dir(for_test=None):
    """输出目录：程序目录\\Output 可写就用它，否则回退到用户目录（见上）。

    ``for_test`` 只给用例注入"假装这里是程序目录"用，正常调用不传。
    """
    if for_test is None and "dir" in _OUTPUT_DIR_CACHE:
        return _OUTPUT_DIR_CACHE["dir"]
    primary = os.path.join(for_test or app_dir(), "Output")
    target = primary if _can_write_dir(primary) else _fallback_output_dir()
    if for_test is None:
        _OUTPUT_DIR_CACHE["dir"] = target
    return target


def detect_quad(rgb):
    """自动找边 + 纸张精修的统一入口，返回 ``(quad, reason, states, info)``。

    这是「自动框选」「手动框选预置框」「批量处理」三处共用的唯一检测链：
    手动框选不再只调用裸检测器，而是和自动框选走完全相同的
    ``detect_document_edges -> refine_quad_paper -> quad_report`` 路径，
    因此两处预置出来的四边形逐点一致。

    reason:
      ok          检测+精修都通过，可以裁剪
      unverified  检测通过，但估不出纸色（深色纸/彩色纸），未做颜色校验；
                  仍按检测结果裁剪，只是不当作"已验证"
      weak_edge   某条边纸色低置信或纸伸出画面；**该边不裁、其余边照裁**
      full_frame / unreliable / no_edge  几何层没通过，没有可用四边形

    返回的 states 顺序为上/右/下/左；没有四边形时为空列表。
    """
    def _try(fn):
        """返回 (pts, reason, states, info)；异常/几何失败返回 None。"""
        try:
            pts, ok = fn(rgb)
        except Exception:  # noqa: BLE001  个别图在 cv2 路径上会异常，退回纯 numpy
            return None, "no_edge", [], []
        if not ok:
            return None, "no_edge", [], []
        # 初框也允许“贴边”：2 条边贴画面可能只是纸被截断，先精修，弱边会被
        # _open_weak_sides 放回边界，不能在这里就整张放弃。覆盖率 >=97% 的
        # 真·整图仍判 full_frame，省掉无意义的精修。
        verdict, _detail = quad_report(pts, rgb.shape[1], rgb.shape[0],
                                       allow_border_crop=True)
        if verdict != "ok":
            return None, verdict, [], []
        pts, states, info = refine_quad_paper(rgb, pts)
        verdict, _detail = quad_report(pts, rgb.shape[1], rgb.shape[0],
                                       allow_border_crop=True)
        if verdict != "ok":
            return None, verdict, states, info
        if all(st == SIDE_UNVERIFIED for st in states):
            return pts, "unverified", states, info
        if any(st in (SIDE_LOW, SIDE_FRAME) for st in states):
            return pts, "weak_edge", states, info
        return pts, "ok", states, info

    if HAS_CV2:
        result = _try(detect_document_edges)
        if result[0] is not None:
            return result
        if result[1] in ("full_frame", "unreliable"):
            # 同一套算法+同一套纸张模型，换 numpy 版只会得到同样结论，别再白跑一遍
            return result

    return _try(detect_document_edges_fallback)


def _detect_quad(rgb):
    """兼容旧调用：只取四边形与结论。"""
    pts, reason, _states, _info = detect_quad(rgb)
    return pts, reason


def _unique_path(path):
    """同一秒内跑两次批量时不覆盖：scanned_...jpg -> scanned_..._2.jpg。"""
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    n = 2
    while os.path.exists("%s_%d%s" % (root, n, ext)):
        n += 1
    return "%s_%d%s" % (root, n, ext)


def output_name(stamp, index, total):
    """批量输出文件名（与旧版一致，便于用户按时间找文件）。"""
    suffix = "" if total == 1 else "_%02d" % index
    return "scanned_%s%s.jpg" % (stamp, suffix)


def output_path(out_dir, stamp, index, total):
    """生成不覆盖旧文件的输出路径。"""
    return _unique_path(os.path.join(out_dir, output_name(stamp, index, total)))


def process_array(rgb, filter_key=DEFAULT_FILTER, crop_mode=MODE_A4_300,
                  collect_steps=True):
    """对一张已读入的图像做自动裁剪 + 滤镜，返回可写入 DocState 的步骤。

    ``crop_mode``:
      * ``MODE_A4_300``（默认）：裁剪结果超过 A4@300 才等比压缩，
        保证后续滤镜输入不超过约 8.7MP；
      * ``MODE_ORIGINAL``：完全保留裁剪后的原始像素。

    ``collect_steps``：True 时把每一步的结果都收进 ``steps``（逐步撤销用）；
    GUI 批量处理传 False——只要最终图和步骤名，中间态（裁剪图）当场释放，
    否则 20 张 12MP 图光中间态就多占 500MB。

    返回 dict:
        image  最终 RGB
        reason 检测结论
        states 四边状态
        steps  [(操作名, 该步结果), ...]；collect_steps=False 时为空
        labels 本次实际执行的步骤名（不依赖 steps，批量路径用它写状态栏）
        warn   给界面提示的说明
        crop_mode / crop_info  本次裁剪模式与尺寸信息
    """
    pts, reason, states, _info = detect_quad(rgb)
    steps = []
    labels = []
    out = rgb
    crop_info = None

    if pts is not None:
        cropped, crop_info = render_crop(rgb, pts, mode=crop_mode)
        labels.append("裁剪")
        if collect_steps:
            steps.append(("裁剪", cropped))
        out = cropped
        if reason == "weak_edge":
            # 弱边的外侧可能还留着桌面/别的纸：只做整页增强 + 纯白化，
            # 不做印章检测/拼接，避免把木纹、文件夹当成章贴回去。
            out = filters.apply_filter(filter_key, out, safe=True)
            labels.append("净化扫描（弱边白化）")
        else:
            out = filters.apply_filter(filter_key, out)
            labels.append("净化扫描")
        if collect_steps:
            steps.append((labels[-1], out))
    # pts is None（full_frame / unreliable / no_edge）：没有可裁的四边形，
    # 保留原图，也不净化——对整张桌面照片跑印章增强只会把纹理当成章。

    warn = ""
    if reason == "weak_edge":
        warn = "弱边保留原图边界，其余边已裁；已白化，未做印章拼接"
    elif reason in ("full_frame", "unreliable", "no_edge"):
        warn = "未找到可裁的纸边，保留原图"

    return {
        "image": out,
        "reason": reason,
        "states": states,
        "steps": steps,
        "labels": labels,
        "warn": warn,
        "crop_mode": normalize_mode(crop_mode),
        "crop_info": crop_info,
    }


def process_one(src_path, out_dir, stamp, index, total, filter_key=DEFAULT_FILTER,
                crop_mode=MODE_A4_300):
    """处理单张并落盘（保留给命令行/独立批量使用）。返回 (输出路径, 结论)。"""
    arr = load_image(src_path)
    result = process_array(arr, filter_key, crop_mode=crop_mode)
    out_path = output_path(out_dir, stamp, index, total)
    dpi = output_dpi(read_source_dpi(src_path), crop_mode, result["crop_info"])
    save_image(out_path, result["image"], dpi=dpi)
    return out_path, result["reason"]


def batch_process(paths, out_dir=None, filter_key=None, progress=None,
                  crop_mode=MODE_A4_300):
    """批量处理入口（直接写文件）。

    progress: 可选回调 progress(index, total, filename)，用于更新遮罩文字。
    crop_mode: 默认 A4@300 上限；传 MODE_ORIGINAL 则保留原图裁剪尺寸。
    返回 dict：out_dir / saved（成功路径列表）/ failed（[(文件名, 原因)]）
    / weak（[(文件名, 原因)]，已裁剪但边缘证据弱、未跑滤镜，便于界面提示）。
    """
    out_dir = out_dir or default_output_dir()
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filter_key = filter_key or DEFAULT_FILTER
    crop_mode = normalize_mode(crop_mode)

    total = len(paths)
    saved, failed, weak = [], [], []
    for i, path in enumerate(paths, 1):
        if progress is not None:
            try:
                progress(i, total, os.path.basename(path))
            except Exception:  # noqa: BLE001  进度回调出错不影响主流程
                pass
        try:
            out_path, reason = process_one(path, out_dir, stamp, i, total,
                                           filter_key, crop_mode=crop_mode)
            saved.append(out_path)
            if reason == "weak_edge":
                weak.append((os.path.basename(path),
                             "弱边保留原图边界，其余边已裁；已白化，未做印章拼接"))
        except Exception as exc:  # noqa: BLE001  单张失败不中断整批
            failed.append((os.path.basename(path), str(exc)))

    return {"out_dir": out_dir, "saved": saved, "failed": failed, "weak": weak}
