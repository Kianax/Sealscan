# Architecture

This document describes the Sealscan 0.1.0 code layout and the contracts that
must remain stable while integrating algorithm or UI work.

## 1. Runtime shape

```text
main.py
  → QApplication + theme
  → MainWindow (PyQt5)
      ├─ FileListPanel        file list, thumbnails, drag-and-drop
      ├─ CanvasPanel/Preview  dark viewport, zoom, manual quad
      ├─ DocState[]           per-image current + undo/redo
      └─ Task(QThread)        long-running work + progress overlay
  → sealscan.core.*           pure image/algorithm APIs
```

The application is a desktop monolith, not a service. All processing is local.

## 2. Package map

```text
sealscan/
├─ __init__.py                 app version
├─ core/
│  ├─ image_io.py              allowlist, size/pixel guard, EXIF, atomic write
│  ├─ thumbs.py                header-only inspect + threaded thumbnails
│  ├─ detect.py                OpenCV edge detection (V6)
│  ├─ autodetect.py            pure-numpy fallback
│  ├─ paper.py                 paper-color model + four-edge refinement
│  ├─ geometry.py              quad ordering, shrink, clamp
│  ├─ warp.py                  perspective transform, cv2/numpy backends
│  ├─ crop_modes.py            lightweight crop-mode constants
│  ├─ crop_output.py           A4@300 cap / original crop + DPI contract
│  ├─ dpi_meta.py              source/output DPI rules
│  ├─ batch.py                 unified detect_quad, process_array, output dir
│  ├─ filters.py               filter registry (single seal_stitch filter)
│  ├─ three_filters.py         magic-enhance engine
│  ├─ imaging_compat.py        image compatibility operators
│  ├─ _par.py                  parallel helper
│  └─ seal_enhance/            seal pipeline (BGR boundary)
│     ├─ pipeline.py           RGB adapter, fixed order, MAX_SEALS
│     ├─ seal.py               seal detection / circle fitting
│     ├─ roi.py                V3 crop plan + text-guard paste
│     ├─ magic_stitch.py       dual enhancement, tone match, stitch
│     ├─ whiten.py             page whitening, red-head protection
│     ├─ redhead.py            red-header detection
│     ├─ color.py              color/alpha utilities
│     ├─ io_utils.py           BGR image IO wrapper
│     └─ _magic_cache.py       temporary saturation LUT cache
└─ gui/
   ├─ main_window.py           app bar, actions, task orchestration
   ├─ theme.py / widgets.py    design tokens, QSS, buttons, toast
   ├─ icons.py                 hand-drawn icons
   ├─ file_list.py             list + thumbnail thread pool
   ├─ canvas_panel.py          viewport shell + crop action bar
   ├─ preview.py               zoom/pan, manual quad, magnifier
   ├─ busy.py                  BusyOverlay + Task(QThread)
   └─ doc_state.py             per-image state, undo/redo, original release
```

## 3. Channel contract

- **Application side:** RGB `uint8`, shape `(H, W, 3)`.
- **seal_enhance package side:** BGR `uint8`.
- Conversion happens exactly once at `pipeline.apply()` entry and exit.
- Filters must not mutate their input; return a new array.
- Input arrays must be contiguous when crossing the seal-enhance boundary.

## 4. Main pipelines

### 4.1 Open + thumbnail

```text
add_files(paths)
  → FileListPanel.add_file()
  → inspect_image()  (format, header, size, pixel guard)
  → QThreadPool thumbnail decode
  → on_select()
  → load_image() → EXIF transpose → RGB uint8
  → DocState
```

### 4.2 Detect + crop

`batch.detect_quad(rgb)` is the only detection entry used by:

- automatic crop;
- the initial box for manual crop;
- batch processing.

It calls OpenCV detection first, falls back to numpy when appropriate, then
runs paper-color refinement and `quad_report`.

Crop modes:

- `MODE_A4_300`: shrink only if the result exceeds A4@300; never enlarge;
- `MODE_ORIGINAL`: keep all cropped pixels.

### 4.3 Seal enhancement

```text
filters.apply_filter("seal_stitch", rgb)
  → pipeline.apply()
    1. detect seals (redness + circle fit + false-seal filter)
    2. ROI crop plan (no glyph cutting)
    3. full-page + patch enhancement
    4. residual registration
    5. text_guard stitch
    6. full-page whitening (red-head protection, seal sharpen)
```

The order is part of the output contract. `MAX_SEALS=4` and
`OVERLAP_SKIP_FRAC=0.5` are integration guards; do not remove them without
pixel-level comparison.

### 4.4 Batch + export

- The GUI takes at most 20 pending images per batch run.
- The worker loads the original, processes one page, emits an `item` signal,
  then releases non-current originals.
- Results stay in `DocState`; they are not written until the user clicks
  “输出已处理图片”.
- Export uses `image_io.save_image()` with atomic replacement and DPI metadata.

## 5. Threading model

- UI actions start a `Task(QThread)`; results arrive through Qt signals.
- Heavy modules (`core.batch`, crop rendering, paper constants) are imported
  lazily so the first frame is light.
- Closing while a task runs uses “deferred close”: the window stays alive until
  the worker finishes, then closes.
- There is no cancel button by product decision. If cancellation is added, it
  must define safe interruption points and avoid half-written output.

## 6. Input and output contracts

- Supported input MIME types: JPEG, PNG, BMP, TIFF, WEBP; MPO normalized to
  JPEG.
- Single file ≤ 200 MB; single image ≤ 80 megapixels.
- Unknown/fake extensions are rejected by content.
- Output is atomic: a failed write leaves the previous file intact.
- Output DPI is derived from source DPI and crop scale, not hard-coded to 300.

## 7. Extension points

- **New filter:** add a `FilterSpec` in `core/filters.py` and dispatch by
  `kind`; keep the GUI key-based.
- **New crop mode:** add a constant in `crop_modes.py`, then handle it in
  `crop_output.py` and the UI dropdown.
- **New detector:** keep `batch.detect_quad()` as the single facade; do not add
  a second GUI-side detection path.
- **New output format:** extend `image_io.py` and update the guard/tests; do not
  bypass the loader.

## 8. Non-goals / known boundaries

- No OCR, PDF export, cloud sync or mobile app in 0.1.0.
- No guarantee that any page count is OOM-safe; 20 is a hard per-run cap.
- Win7 real-machine validation passed on Windows 7 SP1 x64 (2026-12-13).
- No telemetry or network code should be added without an explicit product and
  privacy review.
