# Initial plan: tree-manifest

Build a small, dependency-free read-only CLI for recording and comparing filesystem integrity.

## [x] 1. Build, test, package, and document the manifest CLI (completed)

- Implement deterministic JSON manifest generation containing relative paths, byte sizes, and streaming SHA-256 digests.
- Add `--output` for manifest creation and `--verify MANIFEST` to report added, missing, and modified files with useful exit statuses.
- Skip symlinks and `.git` directories; treat scan, race, and invalid-manifest errors as incomplete operations rather than silently trusting output.
- Add standard-library tests for stable generation, verification outcomes, exclusions, invalid inputs, and CLI statuses.
- Package a `tree-manifest` command, document its contract, and run unit, compile, wheel, and installed-command checks.
