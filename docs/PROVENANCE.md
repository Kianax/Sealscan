# Provenance and ownership record

> **Status: COMPLETE — owner-confirmed for public release.**
>
> Confirmed by the project owner (Kianax) on 2026-12-12: the code is original
> or owned by the project, no third-party copyright is involved, and the
> project is released under GPL-3.0-only. This page is a record, not a
> substitute for a legal opinion.

## 1. Project identity

| Item | Value |
|---|---|
| Project | Sealscan |
| Version at this handoff | 0.1.0 |
| Core filter package | `sealscan/core/seal_enhance`, version 0.4.1 |
| Intended license | GPL-3.0-only (because PyQt5 GPL edition is used) |
| Maintainer / legal owner | Kianax (individual) |
| Public repository | https://github.com/Kianax/Sealscan |

## 2. Module provenance

| Module / asset | Origin | Current status | Evidence |
|---|---|---|---|
| `main.py`, `sealscan/gui/` | Original project UI/application work | Confirmed | Owner statement, 2026-12-12 |
| `sealscan/core/image_io.py`, `thumbs.py`, `crop_output.py`, `batch.py`, `filters.py` | Original project integration code | Confirmed | Owner statement, 2026-12-12 |
| `sealscan/core/autodetect.py`, `detect.py`, `geometry.py`, `warp.py`, `gui/preview.py` | Original Python algorithm implementation | Confirmed | Owner statement, 2026-12-12 |
| `sealscan/core/seal_enhance/` | Project-owned “印章增强拼接纯白版” research package; later 0.4.1 `exact.exp2` integration | Confirmed by owner | Owner statement, 2026-12-12 |
| `sealscan/core/seal_enhance/magic_stitch.py` | Project adaptation; retains `plans/page_enh` compatibility | Confirmed | Change history + owner statement |
| `sealscan/core/three_filters.py`, `imaging_compat.py` | Original Python image-processing modules | Confirmed | Owner statement, 2026-12-12 |
| `assets/sealscan.ico`, `sealscan/gui/icons.py`, UI styling | Original/project-designed assets | Confirmed | Design ownership + owner statement |
| `docs/images/main-window.png` | Screenshot of this project; blank UI, no customer data | Confirmed | Owner statement, 2026-12-12 |
| `tests/` fixtures and generated images | Project-generated synthetic/test images; no customer data | Confirmed | Fixture source list + owner statement |
| Third-party dependencies | See `THIRD_PARTY_LICENSES.md` | Separate licenses | License texts in `licenses/` |

## 3. Ownership checks (completed)

- [x] The `seal_enhance` package is project-owned and may be distributed under
      GPL-3.0-only (owner confirmation, 2026-12-12).
- [x] The Python algorithm code is original or owned by the project.
- [x] No contributor copied code from a repository with incompatible terms.
- [x] Images under `docs/` and `tests/` are original, synthetic, or licensed
      for public distribution; no customer document, ID card, invoice, seal,
      or personal photo is included.
- [x] The legal copyright holder is Kianax (individual).
- [x] The project is published in a personal capacity, not for an employer;
      no employer permission is required.

## 4. Ownership statement

```text
除非另有说明，Sealscan 的源代码、界面资源和文档由 Kianax 创作，
并以 GPL-3.0-only 授权。seal_enhance 算法包的相关权利
已由 Kianax 确认可随本项目分发。第三方组件遵循其各自许可证。
```

## 5. Release gate

A release is blocked if any of the following is true:

- any sample/document image contains personal or customer data;
- `LICENSE`, `NOTICE`, `THIRD_PARTY_LICENSES.md` or `licenses/` is missing.
