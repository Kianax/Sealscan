## Summary

What changed, and why?

## Scope

- [ ] UI / workflow
- [ ] Detection / crop
- [ ] Seal enhancement / whitening
- [ ] Batch / export
- [ ] Windows packaging / compatibility
- [ ] Tests / docs / repository maintenance

## Verification

- [ ] `python tests\run_all.py --timeout 300` — 24/24 PASS
- [ ] Algorithm change: pixel-level comparison attached (maxdiff / text_mismatch / hash)
- [ ] GUI change: startup still goes directly to the main window (no splash/progress)
- [ ] Packaged build affected: `Sealscan.exe --selftest` PASS
- [ ] New images/logs contain no customer data or personal information
- [ ] `CHANGELOG.md` / docs updated if user-visible

## Risks

Any compatibility, performance, memory, license or Win7 impact?

## Related issue

Closes #
