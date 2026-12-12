"""Windows 中文路径安全的读写封装。

读图统一走 ``sealscan.core.image_io.load_image``：格式白名单、200MB/80MP
护栏和 EXIF 转正只有这一套，验收入口也不再通过 cv2.imdecode 旁路。
写图仍用 cv2.imencode，JPEG 走 4:4:4 无色度下采样。
"""

from __future__ import annotations

import os

import cv2
import numpy as np

from ..image_io import ImageLoadError, load_image


def imread(path: str, flags: int = cv2.IMREAD_COLOR) -> np.ndarray | None:
    """读成 BGR（兼容原有 seal_enhance 算法约定），失败返回 None。

    ``flags`` 只为兼容旧调用签名；统一走 RGB 解码后转 BGR，不再暴露
    cv2.imdecode 的格式绕过路径。
    """
    try:
        rgb = load_image(path)
    except (ImageLoadError, OSError, ValueError):
        return None
    # load_image 已按 EXIF 转正并统一为 RGB；seal_enhance 算法包按 BGR 约定。
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def imwrite(path: str, img: np.ndarray, quality: int = 94) -> bool:
    """写图。JPEG 走 4:4:4 无色度下采样 + 高质量。

    默认的 4:2:0 会把红章的高频色度"抹"到旁边的纯白纸上，形成一圈粉雾——
    PNG 里明明是 255,255,255，存成 JPG 就变成 240,238,252，看上去就是"章块底色不白"。
    """
    ext = os.path.splitext(path)[1].lower() or ".png"
    if ext in (".jpg", ".jpeg"):
        params = [cv2.IMWRITE_JPEG_QUALITY, int(quality)]
        fac = getattr(cv2, "IMWRITE_JPEG_SAMPLING_FACTOR", None)
        if fac is not None:
            params += [fac, getattr(cv2, "IMWRITE_JPEG_SAMPLING_FACTOR_444", 0)]
        ok, buf = cv2.imencode(ext, img, params)
    else:
        ok, buf = cv2.imencode(ext, img)
    if not ok:
        return False
    buf.tofile(path)
    return True
