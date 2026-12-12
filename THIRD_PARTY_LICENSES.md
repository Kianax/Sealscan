# Third-party licenses

Sealscan is distributed under **GPL-3.0-only**. The application uses the
GPLed edition of PyQt5, which is why the combined work is GPL-3.0-only. This is
not legal advice; see `docs/LICENSING.md` for the distribution checklist.

The runtime license texts below are included in `licenses/`; build-only
components are listed separately with upstream links. Links point to upstream
projects for source and current license information.

## Runtime components

| Component | Version | License | License text / upstream |
|---|---:|---|---|
| Python | 3.8.10 | PSF-2.0 | `licenses/Python-3.8-LICENSE.txt`; https://docs.python.org/3.8/license.html |
| PyQt5 | 5.15.9 | GPL-3.0-only **or** commercial | GPL text: `LICENSE`; upstream: https://www.riverbankcomputing.com/software/pyqt/ |
| PyQt5-Qt5 (Qt) | 5.15.2 | LGPL-3.0 / GPL-3.0 / commercial | `licenses/Qt5-LGPL-3.0.txt`; https://www.qt.io/licensing |
| PyQt5-sip | 12.12.1 | SIP license (GPL-2.0/GPL-3.0 alternatives) | `licenses/PyQt5-sip-LICENSE.txt`, `licenses/PyQt5-sip-GPL-3.0.txt`; https://www.riverbankcomputing.com/software/sip/ |
| NumPy | 1.23.5 | BSD-3-Clause | `licenses/NumPy-LICENSE.txt`; https://numpy.org |
| opencv-python (wrapper) | 4.5.5.64 | MIT | `licenses/opencv-python-LICENSE.txt`; https://github.com/opencv/opencv-python |
| OpenCV (library and bundled third-party code) | 4.5.5 | Apache-2.0; bundled components under their own licenses | `licenses/OpenCV-3rd-party-LICENSES.txt`; https://opencv.org |
| Pillow | 10.4.0 | HPND | `licenses/Pillow-LICENSE.txt`; https://python-pillow.org |
| Microsoft Visual C++ runtime | 14.26.x (PyQt5 wheel set) | Microsoft redistributable terms | `licenses/Microsoft-VC-Runtime-NOTICE.txt`; see Microsoft’s redistributable license |

## Build-only components

These are used to build the Windows executable. PyInstaller’s bootloader is
included in the built executable; the other build tools are not part of the
application’s runtime source.

| Component | Version | License | License text / upstream |
|---|---:|---|---|
| PyInstaller | 6.14.2 | GPL-2.0-or-later with bootloader exception | `licenses/PyInstaller-COPYING.txt`; https://pyinstaller.org |
| pyinstaller-hooks-contrib | 2026.11 | Apache-2.0 | https://github.com/pyinstaller/pyinstaller-hooks-contrib |
| setuptools | 75.3.4 | MIT | https://setuptools.pypa.io |
| pywin32-ctypes | 0.2.3 | BSD-3-Clause | https://github.com/enthought/pywin32-ctypes |
| altgraph | 0.17.5 | MIT | https://altgraph.readthedocs.io |
| pefile | 2023.2.7 | MIT | https://github.com/erocarrera/pefile |
| packaging | 26.2 | Apache-2.0 or BSD-2-Clause | https://github.com/pypa/packaging |
| importlib-metadata | 8.5.0 | Apache-2.0 | https://github.com/python/importlib_metadata |
| zipp | 3.20.2 | MIT | https://github.com/jaraco/zipp |

## Notes for binary distributors

- If you distribute a **Windows executable** built with this project, you are
  distributing PyQt5/Qt binaries and the PyInstaller bootloader. Keep all
  notices, provide the corresponding source (or a GPL-compliant written offer),
  and comply with the Qt LGPL/GPL terms.
- Do not remove `LICENSE`, `NOTICE`, `THIRD_PARTY_LICENSES.md` or `licenses/`
  from a source distribution.
- `docs/LICENSING.md` contains the release checklist; `docs/PROVENANCE.md`
  contains the ownership/provenance checklist for the project’s own modules.
