# Releasing Sealscan

This is the release gate for a public GitHub release. It assumes the repository
is already open source under GPL-3.0-only.

## 0. Release blockers

Do not publish if any of these is unresolved:

- [ ] `docs/PROVENANCE.md` is incomplete or ownership is unclear;
- [ ] `LICENSE`, `NOTICE`, `THIRD_PARTY_LICENSES.md` or `licenses/` missing;
- [x] Win7 SP1 x64 real-machine validation passed (2026-12-13);
- [ ] 24/24 regression not green;
- [ ] packaged `--selftest` not green;
- [ ] source contains personal paths, customer documents, secrets, or
  `发布版/`/`Output/`/`*.zip` artifacts;
- [ ] version/PE metadata mismatch;
- [ ] no source tag or corresponding-source pointer for the binary.

## 1. Freeze the version

1. Update `sealscan/__init__.py` `__version__`.
2. Update `CHANGELOG.md`.
3. Confirm `README.md` does not claim unverified Win7 support.
4. Commit the version bump; create an annotated git tag:

```powershell
git tag -a v0.1.0 -m "Sealscan 0.1.0"
```

## 2. Verify source

```powershell
python tests\run_all.py --timeout 300
python tools\check_public_repo.py
```

Expected: 24/24 PASS and repository hygiene PASS.

## 3. Build the binary

```powershell
python tools\build_release.py
```

The build must produce:

```text
发布版\Sealscan.exe
发布版\_internal\
Sealscan_发布版_v0.1.0_YYYYMMDD_HHMM.zip
```

Check the zip:

- `Sealscan/Sealscan.exe` and `Sealscan/_internal/...` only;
- `使用说明.txt` at the zip root;
- `使用说明.txt` points recipients to the corresponding source (release page
  Source code / same tag), or set `SEALSCAN_SOURCE_URL` when building;
- `LICENSE`, `NOTICE`, `THIRD_PARTY_LICENSES.md` and `licenses/` at the zip
  root (the build script adds them automatically);
- no `Output/`, no logs, no sample customer documents;
- source tag referenced in the release notes.

## 4. Self-test the binary

```powershell
.\发布版\Sealscan.exe --selftest _release_selftest.txt
python tools\check_win7.py 发布版
```

Then run the manual Win7 checklist in [TESTING.md](TESTING.md).

## 5. Record hashes

```powershell
Get-FileHash .\Sealscan_发布版_v0.1.0_YYYYMMDD_HHMM.zip -Algorithm SHA256
Get-FileHash .\发布版\Sealscan.exe -Algorithm SHA256
```

Put both hashes and the source tag in the GitHub release notes.

## 6. Publish on GitHub

1. Push the source commit and tag.
2. Create a GitHub Release from the tag.
3. Attach the zip and a short `SHA256SUMS.txt`.
4. In the release notes include:
   - version and date;
   - supported Windows versions;
   - Win7 validation status (do not overclaim);
   - known limitations;
   - source tag/URL and GPL-3.0-only notice;
   - SHA-256 of the zip/exe.
5. Do not attach the repository’s internal audit logs, customer samples or
   old `_1027/_1051` packages unless deliberately archived.

## 7. Binary distribution obligations

For a GPL-3.0-only project that bundles PyQt5/Qt/PyInstaller:

- provide the complete corresponding source for the released binary;
- keep all third-party notices and license texts in the release;
- do not add restrictions beyond GPL-3.0-only;
- provide the Qt/PyQt5 notices and source/relink information as applicable;
- keep the PyInstaller bootloader notice/exception.

See [LICENSING.md](LICENSING.md) for the detailed checklist.

## 8. Post-release

- verify the GitHub release assets download and hash;
- open a clean Windows VM (Win10 and Win7 if possible) and run the binary;
- record the release verification in the issue/release notes;
- if a regression is found, prefer a new patch release over rewriting the tag.
