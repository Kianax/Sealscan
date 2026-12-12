# Licensing and distribution

> This document is an engineering checklist, not legal advice. Before a public
> release, have the project’s legal owner review the final choice.

## 1. Project license: GPL-3.0-only

Sealscan is distributed under **GNU GPL v3.0, “only”** (`GPL-3.0-only`).

Reasons:

- The Windows build uses **PyQt5 5.15.9** under its GPL edition.
- PyQt5’s GPL edition requires the combined application to be distributed under
  GPLv3-compatible terms.
- The project also uses Qt 5.15.2, NumPy (BSD-3-Clause), opencv-python/OpenCV
  (MIT / Apache-2.0) and Pillow (HPND), all of which are compatible with a
  GPLv3-only combined distribution.
- PyInstaller’s bootloader exception permits building and distributing the
  packaged executable; the bootloader itself remains under its own license.

**Do not relicense Sealscan as MIT/Apache-2.0 while shipping PyQt5 GPL.** If a
permissive or proprietary distribution is required, the practical options are:

1. purchase a commercial PyQt license from Riverbank Computing; or
2. replace PyQt5 with a Qt binding whose license fits the intended distribution
   (for example PySide2/PySide6 under LGPL), then re-verify the Windows 7 /
   Python 3.8 support matrix.

Changing the binding is not a drop-in change: the GUI code uses PyQt5-specific
APIs and the current Win7 dependency pins.

## 2. What “GPL-3.0-only” means for this repo

- Source distributions must keep `LICENSE`, `NOTICE`,
  `THIRD_PARTY_LICENSES.md` and the `licenses/` directory.
- Modified versions must remain under GPL-3.0-only and must offer the
  corresponding source.
- Binary distributions (the `发布版` zip) must include or offer the complete
  corresponding source for the GPLed work, including the project code and the
  PyQt5/Qt components as required by their licenses.
- No additional restrictions may be imposed on recipients’ GPL rights.
- The software is provided without warranty; see `LICENSE`.

For a GitHub release, the simplest compliant pattern is:

1. publish the complete source at a tagged commit;
2. attach the Windows zip to the same release;
3. put the source tag/URL in the release notes and in the zip’s
   `使用说明.txt`;
4. keep the license/notice files in both the repository and the binary
   distribution.

## 3. Third-party license map

| Component | Version | License | Distribution note |
|---|---:|---|---|
| PyQt5 | 5.15.9 | GPL-3.0-only or commercial | GPL edition used; whole app GPL-3.0-only |
| Qt | 5.15.2 | LGPL-3.0 / GPL-3.0 / commercial | Keep Qt notices; LGPL obligations if Qt is used under LGPL |
| PyQt5-sip | 12.12.1 | SIP license; GPL-2.0/GPL-3.0 alternatives | Keep SIP license text |
| NumPy | 1.23.5 | BSD-3-Clause | Keep copyright notice |
| opencv-python | 4.5.5.64 | MIT | Wrapper license |
| OpenCV | 4.5.5 | Apache-2.0 | Keep Apache notices and bundled third-party notices |
| Pillow | 10.4.0 | HPND | Keep copyright and permission notice |
| Python | 3.8.10 | PSF-2.0 | Keep PSF license in binary distribution |
| PyInstaller | 6.14.2 | GPL-2.0-or-later with exception | Bootloader exception; keep COPYING |
| Microsoft VC++ runtime | 14.26.x | Microsoft redistributable | Keep Microsoft notices/terms |

The authoritative texts are in `licenses/` and are indexed by
`THIRD_PARTY_LICENSES.md`.

## 4. Project provenance (blocking check)

The project’s own code and the `sealscan/core/seal_enhance` algorithm package
must be owned or licensed by the project. See `docs/PROVENANCE.md`.

**Do not publish a release until the maintainer has signed off that:**

- the GUI/application code is original or properly assigned;
- the Python algorithm implementations are original or properly assigned;
- the `seal_enhance` package (including the 0.4.1 `exact.exp2` changes) may be
  distributed under GPL-3.0-only;
- all test images and screenshots are free of customer data and are licensed
  for public distribution;
- no contributor’s code was copied from a source with incompatible terms.

If a component cannot be cleared, remove it from the public repository or
replace it before publishing. A `LICENSE` file does not cure missing rights.

## 5. PyQt5/Qt binary checklist

When attaching `Sealscan_发布版_v0.1.0_*.zip`:

- [ ] `LICENSE`, `NOTICE`, `THIRD_PARTY_LICENSES.md`, `licenses/` included in
      the source release;
- [ ] zip’s `使用说明.txt` names the source tag/URL and the GPL-3.0-only license;
- [ ] Qt/PyQt5 license texts and copyright notices included or referenced;
- [ ] corresponding source available at the same release;
- [ ] no “all rights reserved” or proprietary EULA added to the binary;
- [ ] version and build hash recorded in release notes;
- [ ] Microsoft VC++ redistributable notice included;
- [ ] no third-party sample documents or customer images in the zip.

## 6. Contributor licensing

By submitting a pull request, a contributor agrees that their contribution is
licensed under GPL-3.0-only (inbound = outbound). No separate CLA is required
for the current project. If the project later needs dual licensing, that is a
different decision and requires explicit contributor permission.

## 7. Name and trademarks

“Sealscan” is the project name. The GPL does not grant trademark rights. Do not
imply that a fork is the official Sealscan release; identify modified versions
clearly.
