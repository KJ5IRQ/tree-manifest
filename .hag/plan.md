# Initial plan: tree-manifest

Build a small, dependency-free read-only CLI for recording and comparing filesystem integrity.

## [x] 1. Build, test, package, and document the manifest CLI (completed)

- Implement deterministic JSON manifest generation containing relative paths, byte sizes, and streaming SHA-256 digests.
- Add `--output` for manifest creation and `--verify MANIFEST` to report added, missing, and modified files with useful exit statuses.
- Skip symlinks and `.git` directories; treat scan, race, and invalid-manifest errors as incomplete operations rather than silently trusting output.
- Add standard-library tests for stable generation, verification outcomes, exclusions, invalid inputs, and CLI statuses.
- Package a `tree-manifest` command, document its contract, and run unit, compile, wheel, and installed-command checks.

## [x] 2. Support manifests stored inside the scanned tree (completed)

- Exclude the selected output or verification manifest path from the scan, preventing it from becoming a false added file.
- Cover in-tree generation and clean verification with unit and installed-command smoke tests.

## [x] 3. Write manifest files atomically (completed)

- Flush a temporary file beside the requested destination and atomically replace the destination only after the complete JSON manifest is ready.
- Cover a replacement failure to prove an existing manifest remains intact and temporary output is cleaned up.

## [x] 4. Validate manifest record invariants (completed)

- Reject absolute or traversing paths, boolean/non-integer sizes, and malformed SHA-256 digests before a comparison can report misleading results.
- Cover malformed record variants and rerun tests, compilation, and wheel build.

## [x] 5. Make manifest path keys injective (completed)

- Replace lossy display-path keys with canonical ASCII percent encoding, including a literal-percent escape, and move the format to manifest version 2.
- Cover a literal `%FF` filename beside an invalid UTF-8 byte filename and verify both survive generation and installed-command comparison distinctly.

## [x] 6. Release the incompatible manifest format as 0.2.0 (completed)

- Bump both package and CLI versions to reflect the version-2 manifest format incompatibility.
- Rebuild and install the package, then verify package metadata and CLI version agree.

## [x] 7. Cover mutation detection while hashing (completed)

- Modify a candidate after its first descriptor-backed hash read and assert generation returns `2` rather than creating a false manifest.
- Re-run the unittest suite, compile check, and wheel build.
