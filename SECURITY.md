# Security Policy

## Supported versions

| Version | Status |
|---|---|
| 0.1.x | Supported for this repository baseline |
| Older/unversioned builds | Not supported |

The project targets Windows 7 SP1 x64 / Windows 10 / Windows 11 and Python 3.8.
Security fixes may be constrained by that support matrix; a fix that requires
dropping Win7 may be documented as a known limitation rather than applied
silently.

## Reporting a vulnerability

**Do not open a public GitHub issue for a security vulnerability.**

Use GitHub’s **private vulnerability reporting** for this repository:

1. open the repository’s **Security** tab;
2. choose **Report a vulnerability**;
3. include affected version, Windows version, reproduction steps and impact.

If private reporting is unavailable, contact the repository maintainers through
their GitHub profile and ask for a private channel; do not post exploit details
publicly.

Please include:

- Sealscan version and whether you use source or the packaged exe;
- Windows version and Python version (if source);
- input file type/size (do not attach customer or personal documents);
- crash log / `error.log` content after removing paths and personal data;
- whether the issue is reproducible with a synthetic image.

## Scope

In scope:

- memory-safety or code-execution issues in the application code;
- malformed-image handling that causes a crash, hang, or out-of-bounds access;
- unsafe archive/output path handling;
- secrets or credentials accidentally committed to the repository;
- dependency vulnerabilities that materially affect Sealscan.

Out of scope (unless they lead to a concrete security impact):

- image-quality differences or OCR/algorithm accuracy;
- denial of service by intentionally huge images beyond the documented
  200MB/80MP guard;
- issues requiring a already-compromised machine or administrator privileges;
- third-party library reports that are already covered by the upstream advisory
  and accepted in `docs/LICENSING.md`.

## Known dependency risk

Pillow **10.4.0** remains pinned for Windows 7 / Python 3.8 compatibility. It has
known advisories that are not cleared in this baseline. Mitigations:

- the application only opens local image files selected by the user;
- `sealscan/core/image_io.py` enforces a format allowlist and size/pixel limits;
- the project does not expose a network image service.

This is a documented residual risk, not a claim that the dependency is
vulnerability-free. See `docs/LICENSING.md` and the project’s audit records.

## Disclosure

Maintainers will:

- acknowledge a private report within a reasonable time;
- validate and reproduce with synthetic data where possible;
- prepare a fix and a coordinated disclosure date;
- credit the reporter if they wish.

Do not publish details before a fix or coordinated disclosure is agreed.

## Repository hygiene

- Never commit access tokens, passwords, private keys, customer documents, or
  personal data.
- Use `.gitignore` and the repository hygiene check before pushing.
- If a secret was committed, rotate it immediately; deleting the file is not
  sufficient because it remains in git history.
