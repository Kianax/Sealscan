# -*- coding: utf-8 -*-
"""图片读写（带输入护栏）。

读图必须按 EXIF 转正——这是实际踩过的坑：
相机竖拍的照片像素是横向存储的，靠 EXIF Orientation 标记旋转。
原版 OpenCV 的 imread 会自动转正，而裸读像素会得到 90° 旋转的错误结果。
PIL 的 ImageOps.exif_transpose 等价于 cv2 的默认行为。

输入护栏（2026-12-10 审计批次 B 新增；T-01 扩展 WebP/MPO）
-----------------------------------------------------------
1. **按内容判格式，不看扩展名**：`Image.open(path, formats=PIL_FORMATS)` 在
   解码前就把可用工厂限制为 JPEG/PNG/BMP/TIFF/WEBP，再校验 `im.format`。
   MPO 只有在 MIME 为 ``image/jpeg`` 或 ``image/mpo`` 时才按 JPEG 兼容容器
   放行（Pillow 没有独立的 MPO 工厂 key，不能写进 formats 列表）。
   GIF/PSD/PDF 等仍拒绝，改名成 .jpg 也没用。
2. **体积与像素双上限**：文件 ≤ ``MAX_FILE_MB``，像素 ≤ ``MAX_PIXELS``。
   Pillow 自带的解压炸弹阈值（约 8900 万像素）只是 warning，这里在 open 之后、
   转数组之前用整数比较拦掉，避免"先分配几百 MB 再报错"。
3. **异常统一成中文**：PIL 的 `cannot identify image file` 这类英文原文不往界面抛，
   一律翻译成 :class:`ImageLoadError`，调用方直接展示 `str(exc)` 即可。
   原始异常仍挂在 `__cause__` 上，排查时 traceback 能看到。
4. **缩略图也走同一套 header 检查**：`inspect_image()` 只读文件头，不分配像素，
   供列表缩略图和验收脚本复用，禁止绕过 80MP/200MB 上限。

写图改**原子写**：先写同目录临时文件再 `os.replace`。中途崩溃/关窗最多留下一个
``.tmp``，不会把已有的同名输出图截断成半张。
"""

import contextlib
import os
import warnings

import numpy as np
from PIL import Image, ImageOps

#: 允许解码的容器格式（Pillow 的 `Image.format` 口径，不是扩展名）。
#: WEBP 是本产品真实样本的常见容器；GIF/PSD 仍不接收。
ALLOWED_FORMATS = ("JPEG", "PNG", "BMP", "TIFF", "WEBP")

#: 仅当 MIME 明确是 image/jpeg 或 image/mpo 时，才把 MPO 当作 JPEG 兼容容器。
JPEG_COMPATIBLE_FORMATS = ("MPO",)

#: 传给 Image.open(formats=...) 的允许工厂集合；MPO 由 JPEG 工厂识别，
#: 不要把 "MPO" 放进来（Pillow 的 OPEN 表没有这个独立 key）。
PIL_FORMATS = ALLOWED_FORMATS

#: 扩展名白名单（对话框过滤、拖放校验共用）。
SUPPORTED_EXT = (".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp")

#: 给用户看的格式列表，避免各处手写不一致。
FORMAT_LABEL = "JPG/PNG/BMP/TIF/WEBP"

#: 单文件体积上限（MB）。扫描件 600dpi 的 TIFF 也很少超过 200 MB。
MAX_FILE_MB = 200

#: 单图像素上限。A4@600dpi ≈ 3500 万，50MP 手机 ≈ 5000 万，留到 8000 万。
MAX_PIXELS = 80_000_000

# 纯字面量的错误原因抽成常量，调用处只传名字（ruff TRY003 也要求这么做）。
_ERR_UNREADABLE = "文件不存在或无法访问"
_ERR_EMPTY = "文件是空的（0 字节）"
_ERR_BOMB = "图片像素异常巨大，已拒绝解码"
_ERR_UNKNOWN = "无法识别的图片内容（可能已损坏）"
_ERR_MEMORY = "内存不足，图片无法解码"
_ERR_DECODE = "图片解码失败（文件可能已损坏）"
_ERR_DISK_FULL = "磁盘空间不足，写图失败"


class ImageLoadError(Exception):
    """读图失败。``str(exc)`` 是可以直接显示给用户的中文原因。"""


def _fmt_pixels(n):
    """把像素数写成"亿/万/个"，避免 0.0 亿这种读不出量级的表述。"""
    if n >= 1e8:
        return "%.1f 亿像素" % (n / 1e8)
    if n >= 1e4:
        return "%.0f 万像素" % (n / 1e4)
    return "%d 像素" % n


#: 即使不加载解码插件，也要能告诉用户"这是什么格式被拒"。
_BLOCKED_MAGIC = (
    (b"GIF87a", "GIF"),
    (b"GIF89a", "GIF"),
    (b"8BPS", "PSD"),
    (b"%PDF-", "PDF"),
)


def _blocked_format_name(path):
    """只读文件头识别明确拒绝的容器；读不到返回 None。"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(8)
    except OSError:
        return None
    for magic, name in _BLOCKED_MAGIC:
        if head.startswith(magic):
            return name
    return None


def _unsupported_or_unknown(path):
    name = _blocked_format_name(path)
    if name:
        return ImageLoadError("不支持的图片格式：%s（只收 %s）"
                              % (name, FORMAT_LABEL))
    return ImageLoadError(_ERR_UNKNOWN)


def _check_file_size(path, max_file_mb):
    """检查存在性、空文件和体积上限；返回字节数。"""
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        raise ImageLoadError(_ERR_UNREADABLE) from exc
    if size <= 0:
        raise ImageLoadError(_ERR_EMPTY)
    if size > max_file_mb * 1024 * 1024:
        raise ImageLoadError("文件过大（%.1f MB，上限 %g MB）"
                             % (size / 1048576.0, max_file_mb))
    return size


def normalized_format(im):
    """返回用于策略判断的规范格式名。

    MPO 是部分相机/手机生成的 JPEG 多图容器；Pillow 对它的 MIME 可能是
    ``image/mpo``（标准 CIPA DC-007）或 ``image/jpeg``，两者都按 JPEG 兼容
    容器处理；其他 MIME 仍视为未知格式。
    """
    fmt = (im.format or "").upper()
    if fmt in JPEG_COMPATIBLE_FORMATS:
        mime = (im.get_format_mimetype() or "").lower()
        return "JPEG" if mime in ("image/jpeg", "image/mpo") else fmt
    return fmt


def _check_header(im, max_pixels):
    """只查文件头：格式白名单 + 像素上限。不碰像素数据，便宜。"""
    fmt = normalized_format(im)
    if fmt not in ALLOWED_FORMATS:
        raise ImageLoadError("不支持的图片格式：%s（只收 %s）"
                             % (fmt or "未知", FORMAT_LABEL))
    w, h = im.size
    if w * h > max_pixels:
        raise ImageLoadError("图片太大（%d×%d 共 %s，上限 %s）"
                             % (w, h, _fmt_pixels(w * h),
                                _fmt_pixels(max_pixels)))
    return fmt


def inspect_image(path, max_pixels=MAX_PIXELS, max_file_mb=MAX_FILE_MB):
    """只读文件头，返回 ``(format, width, height)``；失败抛 ImageLoadError。

    不分配像素缓冲区，供缩略图、文件列表和验收脚本复用同一套格式/体积/
    像素策略。调用方不要再用 cv2.imread/imdecode 旁路。
    """
    _check_file_size(path, max_file_mb)
    try:
        with warnings.catch_warnings():
            # Pillow 在 >89MP 时先发 warning；我们的 80MP 上限会在 header
            # 检查里给出中文拒绝原因，不需要把这条英文 warning 漏到界面。
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(path, formats=PIL_FORMATS) as im:
                fmt = _check_header(im, max_pixels)
                w, h = im.size
        return fmt, int(w), int(h)
    except ImageLoadError:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageLoadError(_ERR_BOMB) from exc
    except Image.UnidentifiedImageError as exc:
        raise _unsupported_or_unknown(path) from exc
    except MemoryError as exc:
        raise ImageLoadError(_ERR_MEMORY) from exc
    except Exception as exc:      # 翻译成可读原因再上抛（不含 traceback 原文）
        raise ImageLoadError(_ERR_DECODE) from exc


def load_image(path, max_pixels=MAX_PIXELS, max_file_mb=MAX_FILE_MB):
    """读图 -> (H, W, 3) uint8 RGB（已按 EXIF 转正）。

    失败抛 :class:`ImageLoadError`（中文原因）；不会返回 None。
    ``max_pixels`` / ``max_file_mb`` 可调小，便于测试与特殊场景。
    """
    try:
        _check_file_size(path, max_file_mb)

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(path, formats=PIL_FORMATS) as im:
                _check_header(im, max_pixels)
                upright = ImageOps.exif_transpose(im)   # 按 EXIF Orientation 转正
                rgb = upright.convert("RGB")            # 统一三通道，去掉 alpha/CMYK
                arr = np.asarray(rgb, dtype=np.uint8)
    except ImageLoadError:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageLoadError(_ERR_BOMB) from exc
    except Image.UnidentifiedImageError as exc:
        raise _unsupported_or_unknown(path) from exc
    except MemoryError as exc:
        raise ImageLoadError(_ERR_MEMORY) from exc
    except Exception as exc:      # 翻译成可读原因再上抛（不含 traceback 原文）
        raise ImageLoadError(_ERR_DECODE) from exc

    if arr.ndim != 3 or arr.shape[2] != 3:
        raise ImageLoadError("图片通道数异常：%s" % (arr.shape,))
    return arr


def save_image(path, arr, quality=95, dpi=None):
    """保存 RGB 数组（原子写）；按扩展名决定格式，jpg 走有损质量 95。

    ``dpi``：可选整数，写入 JPEG/PNG/TIFF 的打印分辨率元数据。A4@300
    输出建议传 300；原图裁剪模式不传，避免把原图尺寸误标成 300 DPI。

    原子性：先写 ``<name>.tmp`` 再 ``os.replace``。失败时删掉临时文件，
    目标路径保持原样（要么是旧文件，要么不存在），不会出现半张图。
    """
    ext = os.path.splitext(path)[1].lower()
    fmt = Image.registered_extensions().get(ext)
    if fmt is None:
        raise ValueError("不支持的输出格式：%s" % (ext or "(无扩展名)"))

    im = Image.fromarray(arr)
    save_kwargs = {}
    if dpi is not None and ext in (".jpg", ".jpeg", ".png", ".tif", ".tiff"):
        save_kwargs["dpi"] = (int(dpi), int(dpi))
    if fmt == "JPEG":
        save_kwargs.update(quality=quality, subsampling=0)

    tmp = path + ".tmp"
    try:
        try:
            im.save(tmp, format=fmt, **save_kwargs)
            os.replace(tmp, path)
        except FileNotFoundError as exc:
            raise OSError("输出目录不存在：%s" % os.path.dirname(path)) from exc
        except PermissionError as exc:
            raise OSError("写不进去（文件被其他程序占用，或没有写入权限）：%s"
                          % os.path.basename(path)) from exc
        except OSError as exc:
            if getattr(exc, "errno", None) == 28:      # ENOSPC
                raise OSError(_ERR_DISK_FULL) from exc
            raise OSError("写入失败：%s" % exc) from exc
    finally:
        with contextlib.suppress(OSError):
            if os.path.exists(tmp):
                os.remove(tmp)


def suggest_output_name(src_path, suffix="_scan"):
    """在源文件名后加后缀，默认输出到同目录。"""
    root, _ = os.path.splitext(src_path)
    return root + suffix + ".jpg"

