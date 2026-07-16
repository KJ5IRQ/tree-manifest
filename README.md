# tree-manifest

`tree-manifest` creates deterministic, read-only SHA-256 inventories of a directory and later compares the same directory against that inventory. It never modifies, moves, or deletes scanned files.

When writing a manifest file, it writes and flushes a temporary file in the destination directory before atomically replacing the destination. A failed write therefore leaves an existing manifest intact.

## Install and create a manifest

Requires Python 3.10 or later.

```sh
python3 -m pip install .
tree-manifest ~/documents --output /tmp/documents-manifest.json
```

Without `--output`, the JSON manifest is written to standard output. An output or verification manifest located inside the scanned root is automatically excluded, so it does not appear as a spurious added file during verification:

```sh
tree-manifest ~/documents > documents-manifest.json
```

A manifest has sorted relative paths, sizes, and SHA-256 digests:

```json
{
  "files": [
    {"path": "notes/todo.txt", "sha256": "<sha256>", "size": 42}
  ],
  "version": 2
}
```

## Verify later

```sh
tree-manifest ~/documents --verify /tmp/documents-manifest.json
```

Verification writes JSON with sorted `added`, `missing`, and `modified` relative paths. It returns `0` when the tree matches, `1` when it differs, and `2` for invalid input, invalid manifests, or incomplete scans. Creation returns `0` on success and `2` on errors.

Manifests are validated before comparison: records must use non-absolute relative paths, non-negative integer sizes, and lowercase 64-character SHA-256 digests.

The scanner hashes in fixed-size chunks, skips symlinks and all directories named `.git`, and refuses roots that are symlinks. It opens paths without following links where supported and rejects files that change while they are being read. Manifest path keys use an injective ASCII percent encoding: `%` itself and every non-ASCII byte are encoded, so filenames remain unambiguous and JSON-safe.

Use `tree-manifest --help` and `tree-manifest --version` for command details.
