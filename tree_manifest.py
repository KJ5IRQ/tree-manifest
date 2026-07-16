"""Create and verify deterministic, read-only filesystem manifests."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any, TextIO

__version__ = "0.2.0"
CHUNK_SIZE = 1024 * 1024
MANIFEST_VERSION = 2


def display_path(path: Path) -> str:
    """Return a stable UTF-8/backslash-escaped filesystem path."""
    return os.fsencode(path).decode("utf-8", errors="backslashreplace")


def manifest_path(path: Path) -> str:
    """Encode a relative filesystem path into an injective ASCII manifest key."""
    separator = os.fsencode(os.sep)[0]
    encoded: list[str] = []
    for byte in os.fsencode(path):
        if byte == separator:
            encoded.append("/")
        elif 32 <= byte <= 126 and byte != ord("%"):
            encoded.append(chr(byte))
        else:
            encoded.append(f"%{byte:02X}")
    return "".join(encoded)


def _error(path: Path, action: str, error: OSError) -> str:
    return f"{action} {display_path(path)}: {error.strerror or error}"


def _same_file(left: os.stat_result, right: os.stat_result) -> bool:
    fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
    return all(getattr(left, field) == getattr(right, field) for field in fields)


def _directory_flags() -> int:
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    return flags


def discover_files(root: Path) -> tuple[list[Path], list[str]]:
    """Discover regular files without following links or entering .git."""
    files: list[Path] = []
    errors: list[str] = []
    pending = [root]
    while pending:
        directory = pending.pop()
        descriptor: int | None = None
        try:
            descriptor = os.open(directory, _directory_flags())
            if not stat.S_ISDIR(os.fstat(descriptor).st_mode):
                errors.append(f"cannot scan {display_path(directory)}: no longer a directory")
                continue
            with os.scandir(descriptor) as entries:
                for entry in entries:
                    path = directory / entry.name
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError as error:
                        errors.append(_error(path, "cannot stat", error))
                        continue
                    if stat.S_ISLNK(info.st_mode):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        if entry.name != ".git":
                            pending.append(path)
                    elif stat.S_ISREG(info.st_mode):
                        files.append(path)
        except OSError as error:
            errors.append(_error(directory, "cannot scan", error))
        finally:
            if descriptor is not None:
                os.close(descriptor)
    return files, errors


def hash_file(path: Path) -> tuple[tuple[int, str] | None, str | None]:
    """Return the stable file size and streaming SHA-256 digest for a file."""
    descriptor: int | None = None
    try:
        before = path.stat(follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode):
            return None, f"cannot hash {display_path(path)}: no longer a regular file"
        flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(path, flags)
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or not _same_file(before, opened):
            return None, f"cannot hash {display_path(path)}: file changed before reading"
        digest = hashlib.sha256()
        with os.fdopen(descriptor, "rb", closefd=False) as file:
            while chunk := file.read(CHUNK_SIZE):
                digest.update(chunk)
        after = path.stat(follow_symlinks=False)
    except OSError as error:
        return None, _error(path, "cannot read", error)
    finally:
        if descriptor is not None:
            os.close(descriptor)
    if not _same_file(before, after):
        return None, f"cannot hash {display_path(path)}: file changed while reading"
    return (before.st_size, digest.hexdigest()), None


def build_manifest(root: Path, excluded_path: Path | None = None) -> tuple[dict[str, Any], list[str]]:
    """Build a manifest, optionally excluding the manifest file itself."""
    files, errors = discover_files(root)
    excluded = Path(os.path.abspath(excluded_path)) if excluded_path is not None else None
    records: list[dict[str, Any]] = []
    for path in files:
        if excluded is not None and Path(os.path.abspath(path)) == excluded:
            continue
        result, error = hash_file(path)
        if error:
            errors.append(error)
            continue
        assert result is not None
        size, digest = result
        relative = manifest_path(path.relative_to(root))
        records.append({"path": relative, "sha256": digest, "size": size})
    records.sort(key=lambda record: record["path"])
    return {"files": records, "version": MANIFEST_VERSION}, sorted(errors)


def _is_manifest_path(value: object) -> bool:
    if not isinstance(value, str) or not value or value.startswith("/"):
        return False
    if any(part in ("", ".", "..") for part in value.split("/")):
        return False
    index = 0
    while index < len(value):
        character = value[index]
        if character == "%":
            if index + 2 >= len(value) or any(part not in "0123456789ABCDEF" for part in value[index + 1 : index + 3]):
                return False
            index += 3
        elif not 32 <= ord(character) <= 126:
            return False
        else:
            index += 1
    return True


def load_manifest(path: Path) -> tuple[dict[str, dict[str, Any]] | None, str | None]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return None, f"cannot read manifest {display_path(path)}: {error}"
    if not isinstance(payload, dict) or payload.get("version") != MANIFEST_VERSION or not isinstance(payload.get("files"), list):
        return None, f"invalid manifest {display_path(path)}: expected version {MANIFEST_VERSION} and a files list"
    records: dict[str, dict[str, Any]] = {}
    for record in payload["files"]:
        if not isinstance(record, dict):
            return None, f"invalid manifest {display_path(path)}: file record is not an object"
        file_path, size, digest = record.get("path"), record.get("size"), record.get("sha256")
        valid_path = _is_manifest_path(file_path)
        valid_digest = isinstance(digest, str) and len(digest) == 64 and all(character in "0123456789abcdef" for character in digest)
        if not valid_path or isinstance(size, bool) or not isinstance(size, int) or size < 0 or not valid_digest:
            return None, f"invalid manifest {display_path(path)}: malformed file record"
        if file_path in records:
            return None, f"invalid manifest {display_path(path)}: duplicate path {file_path}"
        records[file_path] = {"sha256": digest, "size": size}
    return records, None


def compare_manifest(expected: dict[str, dict[str, Any]], actual: Iterable[dict[str, Any]]) -> dict[str, list[str]]:
    current = {str(record["path"]): {"sha256": record["sha256"], "size": record["size"]} for record in actual}
    expected_paths = set(expected)
    current_paths = set(current)
    return {
        "added": sorted(current_paths - expected_paths),
        "missing": sorted(expected_paths - current_paths),
        "modified": sorted(path for path in expected_paths & current_paths if expected[path] != current[path]),
    }


def validate_root(root: Path) -> str | None:
    try:
        info = root.stat(follow_symlinks=False)
    except OSError as error:
        return _error(root, "cannot access", error)
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        return f"invalid root {display_path(root)}: expected a directory (not a symlink)"
    return None


def _write_json(payload: dict[str, Any], output: Path | None, stdout: TextIO, stderr: TextIO) -> bool:
    rendered = json.dumps(payload, sort_keys=True, indent=2) + "\n"
    temporary: Path | None = None
    try:
        if output is None:
            stdout.write(rendered)
        else:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=output.parent, prefix=f".{output.name}.", delete=False
            ) as file:
                temporary = Path(file.name)
                file.write(rendered)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, output)
            temporary = None
    except OSError as error:
        print(_error(output or Path("<stdout>"), "cannot write", error), file=stderr)
        return False
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass
    return True


def main(argv: list[str] | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tree-manifest", description="Create or verify read-only SHA-256 filesystem manifests.")
    parser.add_argument("root", nargs="?", default=".", help="directory to scan (default: current directory)")
    parser.add_argument("--output", type=Path, help="write a generated manifest to this file instead of stdout")
    parser.add_argument("--verify", type=Path, metavar="MANIFEST", help="compare ROOT with an existing manifest")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    root = Path(args.root)
    root_error = validate_root(root)
    if root_error:
        print(f"error: {root_error}", file=err)
        return 2
    if args.verify is not None and args.output is not None:
        parser.error("--output cannot be used with --verify")
    manifest, errors = build_manifest(root, args.verify if args.verify is not None else args.output)
    if errors:
        for error in errors:
            print(f"error: {error}", file=err)
        return 2
    if args.verify is None:
        return 0 if _write_json(manifest, args.output, out, err) else 2
    expected, error = load_manifest(args.verify)
    if error:
        print(f"error: {error}", file=err)
        return 2
    assert expected is not None
    comparison = compare_manifest(expected, manifest["files"])
    if not _write_json(comparison, None, out, err):
        return 2
    return 1 if any(comparison.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
