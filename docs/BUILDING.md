# Building from source

Sealscan targets **Windows 7 SP1 x64 / Windows 10 / Windows 11** and **Python
3.8.10 x64**. The dependency pins are deliberate; do not upgrade NumPy, OpenCV,
Pillow, PyQt5 or Qt to “latest” before checking the Win7 compatibility matrix.

## 1. Run from source

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python main.py
```

`main.py` inserts its own directory into `sys.path`, so it can be launched from
any working directory.

## 2. Test before building

```powershell
python tests\run_all.py --timeout 300
```

Expected baseline: `PASS 24 / FAIL 0 / TIMEOUT 0 / ERROR 0`.

## 3. Build the Windows release

PyInstaller **6.14.2** is required for the `--contents-directory _internal`
layout. The global PyInstaller 5.x cannot produce the intended clean layout.

### Option A: install into the project (ignored by git)

```powershell
python -m pip install --target tools\pyinstaller6 -r requirements-build.txt
python tools\build_release.py
```

### Option B: install outside the project

```powershell
python -m pip install --target C:\BuildTools\pyinstaller6 -r requirements-build.txt
$env:SEALSCAN_PYINSTALLER6 = "C:\BuildTools\pyinstaller6"
python tools\build_release.py
```

### Optional environment overrides

The build script derives defaults from the interpreter that runs it. Override
only when needed:

| Variable | Purpose |
|---|---|
| `SEALSCAN_PYTHON` | Python executable used for PyInstaller |
| `SEALSCAN_PYQT_BIN` | PyQt5 `Qt5\bin` directory (VC runtime source) |
| `SEALSCAN_SETUPTOOLS_VENDOR` | setuptools `_vendor` path (backports fix) |
| `SEALSCAN_PYINSTALLER6` | PyInstaller 6 install directory |
| `SEALSCAN_SOURCE_URL` | Optional source/tag URL written into the zip's `使用说明.txt` |
| `SEALSCAN_BUILD_PATHS` | extra `--paths` entries, separated by `os.pathsep` |

## 4. Output layout

```text
发布版\
  Sealscan.exe
  _internal\
    python38.dll
    PyQt5\
    numpy\
    cv2\
    PIL\
    ... VC runtime DLLs ...
Sealscan_发布版_v0.1.0_YYYYMMDD_HHMM.zip
```

The zip contains an outer `使用说明.txt`, plus `LICENSE`, `NOTICE`,
`THIRD_PARTY_LICENSES.md` and `licenses/`; the application folder contains only
`Sealscan.exe` + `_internal`. `build_release.py` validates the application
folder layout and adds the legal files to the zip automatically.

## 5. Build notes

- The script replaces the five VC runtime DLLs with the consistent set shipped
  by the PyQt5 wheel (14.26.x). Mixing System32 DLLs with the Python runtime can
  break QtCore on Win7.
- PyInstaller 6 imports `setuptools._vendor.backports.tarfile` through its
  pkg_resources hook; the script adds that vendor path and the hidden import.
- The script removes unused Qt/OpenCV components, but never removes the Qt
  platform plugin required at runtime.
- Code signing is not performed by the build script. If you sign releases, sign
  `Sealscan.exe` after building and record the certificate fingerprint.

## 6. Self-test the package

```powershell
.\发布版\Sealscan.exe --selftest _release_selftest.txt
python tools\check_win7.py 发布版
```

`--selftest` checks imports, autodetect, crop, filter, paper and batch paths.
`check_win7.py` is a static check only; it does not prove Win7 runtime support.
See [TESTING.md](TESTING.md) and [RELEASING.md](RELEASING.md).
