# Privacy

Sealscan is designed as a local, offline desktop tool.

## What the application does

- Opens image files selected by the user (file picker or drag-and-drop);
- Processes images locally with NumPy / OpenCV / PyQt5 / Pillow;
- Writes output only to the path chosen by the user or to the local `Output`
  folder;
- Keeps undo/redo state in process memory;
- Writes a local `error.log` if the application hits an unhandled error.

## What the application does not do

- No account, login, cloud sync or telemetry;
- No network upload of images or filenames;
- No analytics SDK, advertising SDK or crash-reporting service;
- No remote configuration or auto-update channel.

## Local data locations

| Data | Location |
|---|---|
| Output images | User-selected path, or `程序目录\Output`; if not writable, a user Pictures/Documents fallback |
| Runtime log | `error.log` next to the application executable |
| Filter cache | `%TEMP%` saturation lookup table (about 50 MB) used to speed up the magic-enhance filter |
| Undo/redo | Process memory only; discarded when the application exits |

The `%TEMP%` cache contains no user image content; it is a precomputed color
lookup table. It can be deleted at any time.

## Logs and bug reports

`error.log` may contain local file paths from the machine where the error
occurred. Before attaching a log to a public issue, remove:

- user names and absolute paths;
- customer names, document numbers, and any personal data;
- any text that appears in the scanned document.

Prefer reproducing with a synthetic or blank image.

## Third-party components

Third-party libraries are listed in `THIRD_PARTY_LICENSES.md`. Sealscan does not
add network features around them. If a future contribution adds networking,
telemetry, crash reporting or cloud processing, it must update this document
and the README before merge.

## Contact

Privacy questions can be raised in a GitHub issue without personal data, or
through the maintainers’ private contact for sensitive reports.
