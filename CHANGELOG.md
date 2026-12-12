# Changelog

All notable user-visible changes are documented here. The project follows
Semantic Versioning for application releases.

## [Unreleased]

### Added

- Open-source repository materials: GPL-3.0-only license, NOTICE, third-party
  license texts, architecture/build/test/release documentation.
- GitHub issue/PR templates, CI test workflow and repository hygiene check.
- `requirements-build.txt` / `requirements-dev.txt`.
- Portable launcher search order (`SEALSCAN_PYTHONW`, sibling `Python38e`,
  local `python38`, PATH).
- Release/provenance checklists.

### Changed

- Public README rewritten for GitHub; internal machine-specific paths removed
  from launchers, build script defaults and verification tooling.
- `seal_enhance.magic_stitch` derives its default project root from the package
  location instead of a fixed local path.

### Security

- Added a public security policy and private vulnerability reporting guidance.
- Documented the pinned Pillow 10.4.0 residual advisory and its mitigations.

### Validated

- Windows 7 SP1 x64 real-machine validation passed on 2026-12-13.

## [0.1.0] - 2026-12-11

### Added

- Initial Sealscan 0.1.0 baseline: offline Windows document scanner with
  automatic/manual perspective crop, seal enhancement, white-page cleanup and
  batch output.
- Per-image undo/redo state, batch processing with a 20-page cap, input format
  guard (including WebP/MPO), atomic output and DPI metadata.
- PyInstaller 6 onedir build with `Sealscan.exe` + `_internal` layout.
- 24 script-based regression tests and Win7 static compatibility check.

### Changed

- Renamed the project from Xscanner/Sealdoc to Sealscan.
- Startup now goes directly to the main window: no splash card, no startup
  progress bar; file open/drag/thumbnail are prioritized while heavy modules
  warm in the background.
- Lazy-load batch, crop, paper-refine and OpenCV paths to keep the first frame
  light.

### Known limitations

- Pillow 10.4.0 advisory is accepted for Win7 compatibility, not cleared.
- Batch processing has no in-flight cancel action.
- Batch is capped at 20 pages per run and is not a guarantee against OOM on a
  4GB machine.
