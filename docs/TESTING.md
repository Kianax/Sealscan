# Testing and validation

The repository uses a lightweight, script-based test harness rather than
pytest-only tests, so the same commands work on a plain Windows Python 3.8
environment.

## 1. Full regression

```powershell
python tests\run_all.py --timeout 300
```

The harness:

- discovers `tests/test_*.py`;
- sets `QT_QPA_PLATFORM=offscreen`;
- runs each case in a separate process;
- stops a case at `--timeout` seconds;
- prints `PASS/FAIL/TIMEOUT/ERROR` and a final summary.

Current baseline: **24 / 24 PASS**.

## 2. High-value cases

| Test | What it protects |
|---|---|
| `test_seal_stitch` | seam continuity, text pixels unchanged, red-header protection, repeatability |
| `test_seal_whiten_v04` | 0.4.1 whitening contract and seal-sharpen bounds |
| `test_par_equivalence` | parallel acceleration is bit-identical to serial |
| `test_memory_retention` | per-page batch commit, original release, 20-page cap |
| `test_input_guard` | 18 format/size/pixel/thumbnail/WebP-MPO guards |
| `test_ui_shell` | app bar, buttons, crop dropdown, version menu, shortcuts |
| `test_thread_lifecycle` | closing while a worker is active |
| `test_crop_output` / `test_a4_300_contract` | A4 cap and original-crop contracts |
| `test_paper_refine` | four-edge paper refinement and edge states |
| `test_detect` / `test_autodetect` | cv2 and numpy detector equivalence |
| `test_export_dpi` / `test_exif_dpi` | source/output DPI behavior |

## 3. Real-image acceptance (not part of default tests)

The full golden set is not shipped in this repository (customer/privacy
reasons). A maintainer with the internal samples should run:

```powershell
python tools\verify_autodetect.py "PATH\TO\SAMPLES" -o out_autodetect
python tools\verify_seal_stitch.py "PATH\TO\SAMPLES" -o out_seal
```

Acceptance thresholds:

- `paper_step_max <= 3`
- `text_mismatch_px == 0`
- two runs on the same input are pixel-identical
- auto/manual/batch use the same detection chain

Never commit customer documents. Use synthetic fixtures or redacted images for
public regression.

## 4. GUI smoke test

On Windows with a desktop:

```powershell
python main.py
```

Check:

1. main window appears directly (no splash/progress window);
2. drag/drop and `＋` open an image;
3. thumbnail and preview render;
4. automatic crop shows a quad;
5. manual crop can drag corners and confirm/cancel;
6. “净化扫描” completes without blocking the UI permanently;
7. batch + export write to `Output`;
8. closing during a task behaves as documented (waits, no crash).

## 5. Win7 validation (release gate)

Static check:

```powershell
python tools\check_win7.py
```

Real-machine / VM check on **Windows 7 SP1 x64**:

```powershell
python check_env.py
python main.py
.\发布版\Sealscan.exe --selftest _release_selftest.txt
```

Test at least one real image through open → auto crop → seal enhance → export,
and one 2-page batch. Record:

- Windows build and CPU;
- Python/dependency versions;
- pass/fail per step;
- peak memory if available;
- whether Qt platform plugin and VC runtime load correctly.

Static PASS does not equal Win7 runtime PASS.

### Validation record

| Date | Environment | Result | Evidence |
|---|---|---|---|
| 2026-12-13 | Windows 7 SP1 x64 real machine | PASS (owner-confirmed) | Maintained outside the public repository |

The Win7 real-machine check was completed by the project owner on 2026-12-13.
Re-run this section after any change to the packaging, Qt runtime, VC runtime,
or crop/enhance pipeline.

## 6. CI

`.github/workflows/tests.yml` runs the 24-case suite on a Windows runner with
Python 3.8 and `QT_QPA_PLATFORM=offscreen`.

CI is a regression smoke check, not a substitute for Win7 real-machine testing
or the private golden-image set.

## 7. Coverage and audit tools

Optional local tools are listed in `requirements-dev.txt`:

```powershell
pip install -r requirements-dev.txt
ruff check .
pip-audit -r requirements.txt
```

The pinned Pillow 10.4.0 advisory is documented and accepted for Win7
compatibility; do not “fix” it by silently jumping to Pillow 11+.
