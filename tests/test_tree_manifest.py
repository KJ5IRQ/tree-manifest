import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tree_manifest as manifest


class TreeManifestTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.output_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.output_root = Path(self.output_directory.name)

    def tearDown(self):
        self.output_directory.cleanup()
        self.temporary_directory.cleanup()

    def write(self, relative_path, content):
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def invoke(self, *arguments):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            status = manifest.main([str(self.root), *arguments], stdout=stdout, stderr=stderr)
        return status, stdout.getvalue(), stderr.getvalue()

    def test_generation_is_deterministic_and_hashes_relative_paths(self):
        self.write("z/file", b"z")
        self.write("a/file", b"alpha")
        first = self.invoke()
        second = self.invoke()
        self.assertEqual(first, second)
        status, output, errors = first
        self.assertEqual((status, errors), (0, ""))
        payload = json.loads(output)
        self.assertEqual(payload["version"], manifest.MANIFEST_VERSION)
        self.assertEqual([record["path"] for record in payload["files"]], ["a/file", "z/file"])
        self.assertEqual(payload["files"][0]["size"], 5)
        self.assertEqual(payload["files"][0]["sha256"], hashlib.sha256(b"alpha").hexdigest())

    def test_file_changed_during_hash_returns_an_incomplete_scan(self):
        path = self.write("changing", b"original payload")
        original_fdopen = manifest.os.fdopen
        changed = False

        class ChangingReader:
            def __init__(self, handle):
                self.handle = handle

            def __enter__(self):
                return self

            def __exit__(self, *arguments):
                self.handle.close()
                return False

            def read(self, size=-1):
                nonlocal changed
                chunk = self.handle.read(size)
                if chunk and not changed:
                    changed = True
                    path.write_bytes(b"changed! payload")
                return chunk

        def changing_fdopen(descriptor, mode, *, closefd):
            return ChangingReader(original_fdopen(descriptor, mode, closefd=closefd))

        with mock.patch.object(manifest.os, "fdopen", side_effect=changing_fdopen), mock.patch.object(manifest, "CHUNK_SIZE", 1):
            status, stdout, errors = self.invoke()
        self.assertTrue(changed)
        self.assertEqual((status, stdout), (2, ""))
        self.assertIn("file changed while reading", errors)

    @unittest.skipUnless(os.name == "posix", "byte filenames require POSIX")
    def test_percent_encoding_distinguishes_literal_and_non_utf8_names(self):
        root_bytes = os.fsencode(self.root)
        for suffix, content in ((b"name-%FF", b"literal"), (b"name-\xff", b"byte")):
            with open(root_bytes + b"/" + suffix, "wb") as file:
                file.write(content)
        output = self.output_root / "manifest.json"
        status, stdout, errors = self.invoke("--output", str(output))
        self.assertEqual((status, stdout, errors), (0, "", ""))
        self.assertEqual([record["path"] for record in json.loads(output.read_text())["files"]], ["name-%25FF", "name-%FF"])
        status, stdout, errors = self.invoke("--verify", str(output))
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual(json.loads(stdout), {"added": [], "missing": [], "modified": []})

    def test_skips_nested_git_and_symlinks(self):
        self.write(".git/config", b"hidden")
        self.write("visible", b"visible")
        target = self.write("target", b"target")
        os.symlink(target, self.root / "linked")
        status, output, errors = self.invoke()
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual([record["path"] for record in json.loads(output)["files"]], ["target", "visible"])

    def test_failed_output_replacement_preserves_existing_manifest(self):
        self.write("data", b"stable")
        output = self.output_root / "manifest.json"
        output.write_text("old manifest\n", encoding="utf-8")
        with mock.patch.object(manifest.os, "replace", side_effect=OSError("replace denied")):
            status, stdout, errors = self.invoke("--output", str(output))
        self.assertEqual((status, stdout), (2, ""))
        self.assertIn("cannot write", errors)
        self.assertEqual(output.read_text(encoding="utf-8"), "old manifest\n")
        self.assertEqual(list(self.output_root.glob(".manifest.json.*")), [])

    def test_manifest_inside_root_is_excluded_during_generation_and_verification(self):
        self.write("data", b"stable")
        output = self.root / "manifest.json"
        status, stdout, errors = self.invoke("--output", str(output))
        self.assertEqual((status, stdout, errors), (0, "", ""))
        generated = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual([record["path"] for record in generated["files"]], ["data"])
        status, stdout, errors = self.invoke("--verify", str(output))
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual(json.loads(stdout), {"added": [], "missing": [], "modified": []})

    def test_malformed_manifest_records_return_two(self):
        invalid = self.output_root / "invalid.json"
        valid = {"path": "data", "sha256": "0" * 64, "size": 1}
        malformed_records = [
            {**valid, "path": "../outside"},
            {**valid, "path": "/absolute"},
            {**valid, "sha256": "g" * 64},
            {**valid, "size": True},
        ]
        for record in malformed_records:
            with self.subTest(record=record):
                invalid.write_text(json.dumps({"version": manifest.MANIFEST_VERSION, "files": [record]}), encoding="utf-8")
                status, stdout, errors = self.invoke("--verify", str(invalid))
                self.assertEqual((status, stdout), (2, ""))
                self.assertIn("malformed file record", errors)

    def test_output_file_and_clean_verification(self):
        self.write("data", b"stable")
        output = self.output_root / "manifest.json"
        status, stdout, errors = self.invoke("--output", str(output))
        self.assertEqual((status, stdout, errors), (0, "", ""))
        status, stdout, errors = self.invoke("--verify", str(output))
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual(json.loads(stdout), {"added": [], "missing": [], "modified": []})

    def test_verification_reports_added_missing_and_modified(self):
        self.write("modified", b"before")
        self.write("missing", b"gone")
        output = self.output_root / "manifest.json"
        self.assertEqual(self.invoke("--output", str(output))[0], 0)
        self.write("modified", b"after!")
        (self.root / "missing").unlink()
        self.write("added", b"new")
        status, stdout, errors = self.invoke("--verify", str(output))
        self.assertEqual((status, errors), (1, ""))
        self.assertEqual(json.loads(stdout), {"added": ["added"], "missing": ["missing"], "modified": ["modified"]})

    def test_invalid_roots_and_manifest_return_two(self):
        file_path = self.write("file", b"x")
        for root in (self.root / "missing", file_path):
            stderr = io.StringIO()
            status = manifest.main([str(root)], stdout=io.StringIO(), stderr=stderr)
            self.assertEqual(status, 2)
            self.assertIn("error:", stderr.getvalue())
        invalid = self.output_root / "invalid.json"
        invalid.write_text("not json", encoding="utf-8")
        status, stdout, errors = self.invoke("--verify", str(invalid))
        self.assertEqual((status, stdout), (2, ""))
        self.assertIn("cannot read manifest", errors)

    def test_invalid_manifest_schema_returns_two(self):
        invalid = self.output_root / "invalid.json"
        invalid.write_text(json.dumps({"version": 99, "files": []}), encoding="utf-8")
        status, stdout, errors = self.invoke("--verify", str(invalid))
        self.assertEqual((status, stdout), (2, ""))
        self.assertIn("invalid manifest", errors)


if __name__ == "__main__":
    unittest.main()
