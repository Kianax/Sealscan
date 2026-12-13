# Sealscan

Windows 离线文档扫描+印章增强工具。对合同、红头文件等纸质文档的照片，做透视裁剪、页面净化、印章局部增强，最后单张保存或批量输出。

![Sealscan 主界面](docs/images/main-window.png)

专门为win7环境的老电脑做了适配，所有步骤都离线执行，程序不发起任何网络请求。

## 能做什么

自动找边会识别纸张四角并做透视裁剪。检测到弱边时保留原边，不会对没有把握的边做强行裁切。

手动框选沿用自动检测给出的预置框，拖四角微调。编辑时有水平、竖直辅助线和放大镜。

「净化扫描」把印章增强、整页纯白化和红头保护放在同一个滤镜里。裁剪规格有两种，压缩裁剪按 A4@300 封顶，也可以保留原图尺寸。

每张图单独记录状态，可以撤销、重做，切换图片不会丢结果。批量一次最多20张，图片先进入处理列表，等整个列表处理结束后再统一输出。

支持 JPG、PNG、BMP、TIF、WEBP；MPO 按 JPEG 兼容处理。程序没有网络请求、遥测和账号系统。

## 当前状态

当前版本为 `0.1.0`，核心滤镜 `seal_enhance 0.4.1`。目标系统是 Windows 7 SP1 x64、Windows 10 和 Windows 11。源码使用 Python 3.8.10 x64，依赖版本已经锁定，见 `requirements.txt`。24个回归用例全部通过。2026-12-13 在 Win7 SP1 x64 真机完成验证，边界见[已知边界](#已知边界)。

## 快速开始（源码运行）

源码运行需要 Windows 和 Python 3.8 x64。依赖按 Win7 可用版本锁定，不建议升级 Python 或依赖版本。

```powershell
git clone https://github.com/Kianax/Sealscan.git
cd Sealscan

py -3.8 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

python main.py
```

不想配环境时，可以双击 `启动 Sealscan.bat`。启动脚本按以下顺序查找解释器：

1. `SEALSCAN_PYTHONW` 环境变量；
2. 项目旁的 `Python38e\pythonw.exe`；
3. 项目内 `python38\pythonw.exe`；
4. PATH 中的 `pythonw.exe`。

## 使用流程

1. 把图片拖入窗口，或点左侧「＋」选择文件。
2. 点「自动框选」，或点「手动框选」后拖四角。
3. 点「净化扫描」。
4. 点右上角「输出」保存单张。批量处理时，先在左侧点「批量裁剪并增强」，处理完再点「输出已处理图片」。

批量结果默认写到程序目录下的 `Output` 文件夹。程序目录不可写时，改用用户图片或文档目录。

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

模块说明见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 构建发布版

```powershell
python -m pip install -r requirements-build.txt

# 方式 A：安装到项目内 tools/pyinstaller6（已被 .gitignore 忽略）
python -m pip install --target tools\pyinstaller6 pyinstaller==6.14.2

# 方式 B：安装到任意目录，并指定环境变量
$env:SEALSCAN_PYINSTALLER6 = "C:\BuildTools\pyinstaller6"
python tools\build_release.py
```

构建产物：

```text
发布版\
  Sealscan.exe
  _internal\
Sealscan_发布版_v0.1.0_YYYYMMDD_HHMM.zip
```

`发布版`根目录只放 `Sealscan.exe` 和 `_internal`。`使用说明.txt`、`LICENSE`、`NOTICE`、`THIRD_PARTY_LICENSES.md` 和 `licenses/` 放在 zip 外层。构建、签名和发布检查见 [docs/BUILDING.md](docs/BUILDING.md) 与 [docs/RELEASING.md](docs/RELEASING.md)；首次公开到 GitHub 前先完成 [docs/OPEN_SOURCE_CHECKLIST.md](docs/OPEN_SOURCE_CHECKLIST.md)。

## 测试

```powershell
python tests\run_all.py --timeout 300
```

GUI 测试使用 `QT_QPA_PLATFORM=offscreen`，可以在无桌面 CI 中运行。真实样张的找边和印章验收见 [docs/TESTING.md](docs/TESTING.md)。

## 已知边界

Windows 7 SP1 x64 已于 2026-12-13 在真机验证。后续发布仍要按 `docs/TESTING.md` 复测。

Pillow 10.4.0 还有一个未清除的 advisory。为了 Win7/Python 3.8 兼容性继续锁定这个版本，风险靠格式白名单和本地文件边界控制。剩余说明见 `SECURITY.md`。

净化扫描按页处理。单页6.4MP约需1.2GB，12MP约需1.6GB。批量一次最多20页，但不承诺任意页数都不会 OOM。

批量任务开始后不能取消，这是当前的设计选择。任务运行中关闭窗口，会等任务结束再退出。

主题色、图标、快捷键和输出目录规则还可以调整。改算法必须做逐像素对拍，不能只靠肉眼或截图判断。

## 隐私

Sealscan 不联网、不上传图片，也不收集遥测。运行日志和输出文件只留在本机。文件去向和隐私说明见 [docs/PRIVACY.md](docs/PRIVACY.md)。

## 许可证

项目按 **GNU General Public License v3.0 only（GPL-3.0-only）** 发布，完整条款放在 [LICENSE](LICENSE) 文件中。

PyQt5 使用的是 GPL 版本。若要按非 GPL 方式分发，需要购买 PyQt 商业许可证，或者换掉 Qt 绑定。依赖许可证、Qt 分发义务和第三方声明见 [docs/LICENSING.md](docs/LICENSING.md) 与 [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)。

## 参与贡献

提 Issue 前先看 [CONTRIBUTING.md](CONTRIBUTING.md) 和 Issue 模板。安全问题不要公开提，按 [SECURITY.md](SECURITY.md) 私密报告。参与本项目即表示同意按 GPL-3.0-only 授权你的贡献。

## 致谢

Sealscan 使用 NumPy、OpenCV、Pillow、PyQt5/Qt、PyInstaller 等开源项目，完整清单和许可证原文见 [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) 和 `licenses/`。

