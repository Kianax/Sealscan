# Contributing to Sealscan

感谢你愿意改进 Sealscan。这个项目优先保证 **Windows 7 / Python 3.8 兼容性** 和 **图像处理结果可复现**，所以提交前请先看下面的约束。

## 1. 开发环境

- Windows 10/11 开发机，Python **3.8.10 x64**；
- 不建议使用 Python 3.9+ 或升级 Qt/NumPy/OpenCV/Pillow 的主版本；
- 运行时依赖：

```powershell
python -m pip install -r requirements.txt
```

- 构建发布版另见 [docs/BUILDING.md](docs/BUILDING.md)。

## 2. 跑测试

```powershell
python tests\run_all.py --timeout 300
```

当前基线是 24/24 PASS。GUI 用例使用 offscreen Qt；如果本机没有桌面，设置：

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
```

真实样张的找边/印章验收需要额外图片，见 [docs/TESTING.md](docs/TESTING.md)。

## 3. 提交前检查

- [ ] 只改与当前问题相关的模块，避免顺手重构无关代码；
- [ ] 运行 `python tests\run_all.py --timeout 300`，结果 24/24；
- [ ] 涉及算法/裁剪的改动，补做逐像素对拍，不能只凭肉眼；
- [ ] 涉及界面的改动，确认启动仍直接进入主界面，不恢复启动小窗/进度条；
- [ ] 新增文件不包含本机绝对路径、用户名、客户文档、密钥或访问令牌；
- [ ] 更新相关文档和 `CHANGELOG.md`（如果用户可见）；
- [ ] 不提交 `发布版/`、`*.zip`、`Output/`、`*.log`、`__pycache__/` 等产物。

## 4. 算法和裁剪改动

以下文件属于高风险区：

```text
sealscan/core/seal_enhance/
sealscan/core/detect.py
sealscan/core/autodetect.py
sealscan/core/paper.py
sealscan/core/warp.py
sealscan/core/crop_output.py
```

要求：

1. 先建立当前输出的基线（逐像素哈希或 `maxdiff` 统计）；
2. 修改后跑 `tests/test_seal_stitch.py`、`tests/test_par_equivalence.py` 及相关的 paper/crop 测试；
3. 真实样本验收通过线：`paper_step_max <= 3`、`text_mismatch_px == 0`、同输入两次输出逐像素一致；
4. 不要为了“看起来更好”改变固定流水线顺序；
5. 不要整目录覆盖 `seal_enhance`，尤其是 `magic_stitch.py` 的 `plans/page_enh` 兼容层。

## 5. 界面改动

已确认的产品口径：

- 启动时主界面直接出现，不创建启动卡片/进度条；
- 文件打开、拖放、缩略图优先可用，重模块后台加载；
- 全局字号比默认放大 40%；
- 顶栏只保留左侧「＋」打开入口；
- 预览按图片自身比例显示，不套固定 A4 白框；
- 手动框选保留水平/竖直虚线、角点放大镜、可拖动的取消/完成条；
- 批量区不放长说明文字，依赖悬浮提示；
- 主滤镜只保留「净化扫描」。

改动前先看 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 6. Issue 和 Pull Request

- Bug 请使用 Bug Report 模板，附 Windows 版本、Python 版本、应用版本、复现步骤和错误日志；
- 功能建议请说明使用场景，不要只写“优化一下”；
- PR 请保持主题单一，描述改了什么、为什么改、怎么验证；
- 不要在一个 PR 里混入无关格式化或依赖升级；
- 维护者可以要求补测试、补真实样张或拆分 PR。

## 7. 许可证与贡献授权

本项目使用 **GPL-3.0-only**。提交 PR 即表示你同意你的贡献按 GPL-3.0-only 授权，并确认你有权提交该代码/图片。

不要提交：

- 客户合同、票据、身份证、印章、个人照片等真实材料；
- 从其他项目复制但许可证不兼容的代码；
- 未确认权属的算法包、模型或素材。

权属记录见 [docs/PROVENANCE.md](docs/PROVENANCE.md)。

## 8. 安全问题

不要公开提安全 Issue。请按 [SECURITY.md](SECURITY.md) 私密报告。

## 9. 行为准则

参与讨论和贡献即表示同意遵守 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。
