# Open-source publishing checklist

This is the pre-upload checklist for the Sealscan GitHub repository. It is
written for the maintainer who will run `git init` / `git push`.

## A. Legal and ownership (confirmed)

- [x] Legal copyright holder confirmed: `Kianax` (individual); `NOTICE` updated.
- [x] Complete `docs/PROVENANCE.md`; status is now **COMPLETE**.
- [x] Confirm `sealscan/core/seal_enhance` may be distributed under
      GPL-3.0-only (owner confirmation, 2026-12-12).
- [x] Confirm the Python algorithm implementations are original or properly assigned.
- [x] Confirm all screenshots/test fixtures contain no customer or personal data.
- [x] Approve GPL-3.0-only. Do **not** publish under MIT/Apache while shipping
      PyQt5 GPL; see `docs/LICENSING.md`.
- [x] Publishing in a personal capacity; no employer permission required.

## B. Source tree hygiene

- [ ] No `发布版/`, `*.zip`, `Output/`, `*.log`, `__pycache__/`, `.venv/`,
      `tests/_run_logs/` in git.
- [ ] No absolute local paths, usernames, customer names, document numbers, or
      personal photos.
- [ ] No tokens, passwords, private keys, browser cookies, or API keys.
- [ ] No customer test documents; use synthetic/redacted fixtures.
- [ ] `python tools/check_public_repo.py` passes (warnings allowed until release).
- [ ] Screenshot in `docs/images/main-window.png` is current and contains no
      personal file names.
- [ ] Version in `sealscan/__init__.py` and PE metadata agree.

## C. Required repository files

- [ ] `LICENSE` (GPL-3.0)
- [ ] `NOTICE`
- [ ] `THIRD_PARTY_LICENSES.md`
- [ ] `licenses/` texts (Qt, PyQt5-sip, NumPy, OpenCV, Pillow, PyInstaller,
      Python)
- [ ] `README.md`
- [ ] `CONTRIBUTING.md`
- [ ] `CODE_OF_CONDUCT.md`
- [ ] `SECURITY.md`
- [ ] `CHANGELOG.md`
- [ ] `requirements.txt` / `requirements-build.txt` / `requirements-dev.txt`
- [ ] `docs/ARCHITECTURE.md`, `BUILDING.md`, `TESTING.md`, `RELEASING.md`,
      `LICENSING.md`, `PROVENANCE.md`, `PRIVACY.md`
- [ ] `.github/ISSUE_TEMPLATE/*`, `PULL_REQUEST_TEMPLATE.md`,
      `.github/workflows/tests.yml`
- [ ] `.gitignore`, `.gitattributes`, `.editorconfig`
- [ ] `sbom/cyclonedx.json`

## D. Test gate

```powershell
python tests\run_all.py --timeout 300
python tools\check_public_repo.py
```

- [ ] 24/24 PASS
- [ ] Hygiene PASS
- [ ] Packaged `Sealscan.exe --selftest` PASS
- [x] Win7 SP1 x64 real-machine/VM checklist PASS (verified 2026-12-13)
- [ ] No source changes after the release package was built

## E. Create the GitHub repository

Suggested repository settings:

| Setting | Recommendation |
|---|---|
| Name | `Sealscan` |
| Description | `Windows offline document scanner: perspective crop, seal enhancement, batch export` |
| Visibility | Public |
| Default branch | `main` |
| Topics | `document-scanner`, `image-processing`, `opencv`, `pyqt5`, `windows`, `offline` |
| License | GPL-3.0 (detected from LICENSE) |
| Releases | Enable |
| Security advisories | Enable private vulnerability reporting |
| Branch protection | Require `tests` workflow and one review after the repo is active |

## F. First commit

```powershell
cd Sealscan
git init
git branch -M main
git add .
git status
git commit -m "Initial public release: Sealscan 0.1.0"
git remote add origin https://github.com/Kianax/Sealscan.git
git push -u origin main
```

Before `git add .`, confirm `git status --short` does not list release artifacts,
logs, samples, or local environment directories.

## G. Release

Follow `docs/RELEASING.md`:

- [ ] tag `v0.1.0`;
- [ ] attach the Windows zip;
- [ ] include SHA-256 of zip/exe;
- [ ] state Win7 validation status honestly;
- [ ] link corresponding source / tag;
- [ ] include GPL/third-party notices in the source release;
- [ ] do not upload internal audit logs or customer samples.

## H. Post-publish

- [ ] Check README rendering and screenshot;
- [ ] Check CI badge / workflow is green;
- [ ] Check release assets download;
- [ ] Check `LICENSE` is detected by GitHub;
- [ ] Enable private vulnerability reporting;
- [x] Add repository URL to `README.md` (set to `https://github.com/Kianax/Sealscan`);
- [ ] Update `CHANGELOG.md` with the actual publish date.

## Current status

- Win7 SP1 x64 real-machine validation: PASS (2026-12-13).
- 24/24 regression: PASS.
- Packaged `Sealscan.exe --selftest`: PASS.
- GitHub repository: pushed to `https://github.com/Kianax/Sealscan`.
- No blocking items for the 0.1.0 source release; rerun the package and selftest after any code or packaging change.
