# Sealscan

**Windows 离线文档扫描整理工具。** 手机拍照 → 自动/手动透视裁剪 → 印章增强与整页纯白化 → 单张或批量输出。

![Sealscan 主界面](docs/images/main-window.png)

Sealscan 面向合同、票据、红头文件等纸质文档的数字化整理。所有处理都在本机完成，不上传图片，不需要网络。

## 功能

- **自动找边**：识别纸张四角，支持透视裁剪；弱边时保留该边，不强行裁切。
- **手动框选**：同一套自动检测预置框，再拖四角微调；带水平/竖直辅助线和放大镜。
- **净化扫描**：印章增强 + 整页纯白化 + 红头保护，一个滤镜完成。
- **两种裁剪规格**：压缩裁剪（A4@300 封顶）或裁剪原图。
- **逐图状态**：每张图独立撤销/重做，切图不丢结果。
- **批量处理**：一次最多 20 张，先处理到列表，再统一输出。
- **输入格式**：JPG / PNG / BMP / TIF / WEBP（MPO 按 JPEG 兼容处理）。
- **本地优先**：无网络请求、无遥测、无账号系统。

## 当前状态

- 应用版本：`0.1.0`
- 核心滤镜：`seal_enhance 0.4.1`
- 目标系统：Windows 7 SP1 x64 / Windows 10 / Windows 11
- Python：3.8.10 x64（依赖版本已锁定，见 `requirements.txt`）
- 回归基线：24 个测试用例全部通过
- Win7 目前只有静态兼容检查，**真机尚未验证**；详见 [已知边界](#已知边界)

## 快速开始（源码运行）

前置条件：Windows + Python 3.8 x64。项目锁定的是 Win7 可用依赖，不建议升级 Python 或依赖版本。

```powershell
git clone https://github.com/Kianax/Sealscan.git
cd Sealscan

py -3.8 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

python main.py
```

也可以双击 `启动 Sealscan.bat`。启动脚本会依次查找：

1. `SEALSCAN_PYTHONW` 环境变量；
2. 项目旁的 `Python38e\pythonw.exe`；
3. 项目内 `python38\pythonw.exe`；
4. PATH 中的 `pythonw.exe`。

## 使用流程

1. 把图片拖入窗口，或点左侧「＋」选择文件；
2. 点「自动框选」，或点「手动框选」后拖四角；
3. 点「净化扫描」；
4. 点右上角「输出」保存单张，或在左侧「批量裁剪并增强」后点「输出已处理图片」。

批量结果默认写到程序目录下的 `Output` 文件夹；程序目录不可写时会回退到用户图片/文档目录。

## 目录结构

```text
Sealscan/
├─ main.py                     应用入口
├─ sealscan/core/              找边、纸张精修、裁剪、滤镜、批量
├─ sealscan/gui/               PyQt5 界面
├─ tests/                      24 个回归用例
├─ tools/                      验收与构建工具
├─ docs/                       架构、构建、测试、发布和合规文档
├─ licenses/                   第三方许可证原文
├─ requirements.txt            运行时依赖（锁定）
└─ requirements-build.txt      打包依赖（PyInstaller 6）
```

详细模块说明见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 构建发布版

```powershell
python -m pip install -r requirements-build.txt

# 方式 A：安装到项目内 tools/pyinstaller6（已被 .gitignore 忽略）
python -m pip install --target tools\pyinstaller6 pyinstaller==6.14.2

# 方式 B：安装到任意目录，并指定环境变量
$env:SEALSCAN_PYINSTALLER6 = "C:\BuildTools\pyinstaller6"
python tools\build_release.py
```

输出：

```text
发布版\
  Sealscan.exe
  _internal\
Sealscan_发布版_v0.1.0_YYYYMMDD_HHMM.zip
```

`发布版` 根目录只应包含 `Sealscan.exe` 和 `_internal`；`使用说明.txt`、`LICENSE`、`NOTICE`、`THIRD_PARTY_LICENSES.md` 和 `licenses/` 放在 zip 外层。构建、签名和发布检查见 [docs/BUILDING.md](docs/BUILDING.md) 与 [docs/RELEASING.md](docs/RELEASING.md)；首次公开到 GitHub 前先完成 [docs/OPEN_SOURCE_CHECKLIST.md](docs/OPEN_SOURCE_CHECKLIST.md)。

## 测试

```powershell
python tests\run_all.py --timeout 300
```

GUI 测试使用 `QT_QPA_PLATFORM=offscreen`，可以在无桌面 CI 中运行。真实样张的找边/印章验收见 [docs/TESTING.md](docs/TESTING.md)。

## 已知边界

- **Win7 真机尚未验证**：目前通过依赖版本、PE 子系统和 Win8+ 导入的静态检查，并在 Windows 10 上运行自检；发布前必须在 Win7 SP1 x64 真机跑完整流程。
- **Pillow 10.4.0 仍有已知 advisory**：为保留 Win7/Python 3.8 兼容性锁定该版本，通过格式白名单和本地文件边界降低风险；详见 `SECURITY.md`。
- **内存**：净化扫描按页处理；单页 6.4MP 约需 1.2GB、12MP 约需 1.6GB，批量单次最多 20 页，不等于任意页数都不会 OOM。
- **批量中途不能取消**：当前设计选择；任务运行中关闭窗口会等任务结束再退出。
- 主题色、图标、快捷键和输出目录规则可继续调整；改动算法必须做逐像素对拍，不能只凭肉眼验收。

## 隐私

Sealscan 不联网、不上传图片、不收集遥测。运行日志和输出文件只留在本机；详见 [docs/PRIVACY.md](docs/PRIVACY.md)。

## 许可证

本项目以 **GNU General Public License v3.0 only（GPL-3.0-only）** 发布，见 [LICENSE](LICENSE)。

> 重要：本项目使用 PyQt5 的 GPL 版本。如果要以非 GPL 方式分发，需要购买 PyQt 商业许可证，或替换 Qt 绑定。依赖许可证、Qt 分发义务和第三方声明见 [docs/LICENSING.md](docs/LICENSING.md) 与 [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)。

## 参与贡献

- 提交 Issue 前先看 [CONTRIBUTING.md](CONTRIBUTING.md) 和 Issue 模板；
- 安全问题不要公开提 Issue，按 [SECURITY.md](SECURITY.md) 私密报告；
- 参与本项目即表示同意按 GPL-3.0-only 授权你的贡献。

## 致谢

Sealscan 使用 NumPy、OpenCV、Pillow、PyQt5/Qt、PyInstaller 等开源项目。完整清单和许可证原文见 [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) 和 `licenses/`。

---

**关键词**：document scanner, perspective crop, seal enhancement, image processing, PyQt5, Windows, offline.
