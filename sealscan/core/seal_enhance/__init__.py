"""seal_enhance —— 印章检测 → 双路滤镜增强拼接 → 整页纯白化（集成交接版）。

模块划分（按需替换，互不影响）：
    seal          印章定位（红度圆拟合 + 假章过滤）
    roi           印章 ROI 裁剪与回贴（不切字、擦边残片、羽化）
    magic_stitch  裁剪块/整页双路滤镜增强 + 纸墨配准 + 无缝拼接
    whiten        整页纯白化（纸→墨色轴重建、章内锐化、淡章保字、章周压白；exact 无损中间态加速）
    redhead       红头（红标题 / 红线横带）识别
    color         颜色工具：纸面背景场、红度图、alpha 反演
    io_utils      中文路径安全读写 + JPEG 4:4:4
    _magic_cache  滤镜饱和度查找表落盘预热（纯加速，无算法）

主链路：
    img = io_utils.imread(path)
    seals = seal.detect_seals(img)
    stitched, _ = magic_stitch.stitch(img, seals)
    white, rep = whiten.whiten(stitched, seals=seals)
    io_utils.imwrite(out_path, white)
"""

from . import color, io_utils, roi, seal, redhead, magic_stitch, whiten  # noqa: F401

__all__ = ["color", "io_utils", "roi", "seal", "redhead", "magic_stitch", "whiten"]
__version__ = "0.4.1"
