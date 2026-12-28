"""Exact bytes and filesystem boundaries of the Crew Commons exchange."""
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from sync.crew_sync import merge, read_document, sample_bundles, sync_files, write_document
from sync.storage import MAX_BYTES


class TestLocalSync(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.out = self.folder / "merged.crew.json"
        self.paths = []
        for doc in sample_bundles():
            path = self.folder / (doc["seat"] + ".crew.json")
            write_document(path, doc)
            self.paths.append(path)
        self.preview = sync_files(self.paths)

    def publish(self, output=None):
        return sync_files(self.paths, output=output or self.out, expected_sha256=self.preview["sha256"])

    def test_independent_file_pin(self):
        doc = sample_bundles()[0]
        self.assertEqual(read_document(self.paths[0], expected_sha256=doc["sha256"]), doc)
        with self.assertRaisesRegex(ValueError, "checksum"):
            read_document(self.paths[1], expected_sha256=doc["sha256"])

    def test_preview_is_read_only_and_bounded(self):
        before = {p: p.read_bytes() for p in self.folder.iterdir()}
        report = sync_files(self.paths, known_by="2026-11-03T10:00:00Z")
        self.assertEqual(report["winners"], {"exhibit.gate": "gate.frost"})
        self.assertNotIn("Gate faces", json.dumps(report))
        self.assertEqual(before, {p: p.read_bytes() for p in self.folder.iterdir()})
        self.assertTrue(report["preview"])

    def test_sample_cannot_publish(self):
        artificial = sync_files()
        self.assertTrue(artificial["synthetic"])
        with self.assertRaises(ValueError):
            sync_files(output=self.out, expected_sha256=artificial["sha256"])
        self.assertFalse(self.out.exists())

    def test_full_history_output_even_for_narrow_view(self):
        report = sync_files(self.paths, known_by="2026-11-03T10:00:00Z",
                            output=self.out, expected_sha256=self.preview["sha256"])
        self.assertFalse(report["preview"])
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o600)
        self.assertEqual(json.loads(self.out.read_bytes()), merge(sample_bundles()))
        self.assertEqual(sync_files([self.out]), self.preview)

    def test_stale_preview_after_valid_replacement(self):
        with self.assertRaisesRegex(ValueError, "checksum"):
            sync_files(self.paths[:-1], output=self.out, expected_sha256=self.preview["sha256"])
        self.assertFalse(self.out.exists())

    def test_publish_requires_pin(self):
        with self.assertRaises(ValueError):
            sync_files(self.paths, output=self.out)
        self.assertFalse(self.out.exists())

    def test_refuse_overwrite_or_in_place_mutation(self):
        original = self.paths[0].read_bytes()
        with self.assertRaises(FileExistsError):
            self.publish(self.paths[0])
        self.assertEqual(self.paths[0].read_bytes(), original)
        self.assertCountEqual(self.paths, self.folder.iterdir())

    def test_never_read_unrelated_private_files(self):
        key = self.folder / "vault.key"
        key.write_text("fictional protected content")
        with self.assertRaises(ValueError):
            sync_files([key])
        with self.assertRaisesRegex(ValueError, "vault directory"):
            self.publish()
        self.assertEqual(key.read_text(), "fictional protected content")
        self.assertFalse(self.out.exists())

    def test_invalid_output_name_and_permissions(self):
        with self.assertRaises(ValueError):
            self.publish(self.folder / "vault.enc.json")
        self.folder.chmod(0o755)
        self.addCleanup(self.folder.chmod, 0o700)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            self.publish()
        self.assertFalse(self.out.exists())

    def test_symlinks_and_hardlinks_rejected(self):
        alias = self.folder / "alias.crew.json"
        alias.symlink_to(self.paths[0])
        with self.assertRaises(OSError):
            sync_files([alias])
        with self.assertRaises(FileExistsError):
            self.publish(alias)
        alias.unlink()
        os.link(self.paths[0], alias)
        with self.assertRaises(ValueError):
            sync_files([alias])

    def test_symlinked_exchange_directory_refused(self):
        linked = self.folder / "linked"
        linked.symlink_to(self.folder, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.publish(linked / "nested.crew.json")
        self.assertFalse((self.folder / "nested.crew.json").exists())

    def test_nested_link_and_relative_parent_traversal_refused(self):
        actual = self.folder / "actual"
        actual.mkdir(mode=0o700)
        linked = self.folder / "linked"
        linked.symlink_to(self.folder, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.publish(linked / "actual" / "outside.crew.json")
        with self.assertRaises(ValueError):
            self.publish(actual / ".." / "other.crew.json")

    def test_configured_empty_vault_subtree_refused(self):
        root = self.folder / "configured"
        target = root / "nested"
        target.mkdir(mode=0o700, parents=True)
        with patch.dict(os.environ, FOREVER_BRAIN_DIR=str(root)):
            with self.assertRaisesRegex(ValueError, "configured vault"):
                self.publish(target / "inside.crew.json")
        self.assertEqual([], list(target.iterdir()))

    def test_special_file_does_not_block(self):
        pipe = self.folder / "pipe.crew.json"
        os.mkfifo(pipe)
        with self.assertRaises(ValueError):
            sync_files([pipe])

    def test_large_file_refused(self):
        with self.out.open("wb") as stream:
            stream.truncate(MAX_BYTES + 1)
        with self.assertRaisesRegex(ValueError, "small regular"):
            sync_files([self.out])

    def test_noncanonical_json_refused_without_echo(self):
        for raw in (b'{"scope":"private","scope":"crew"}', b'[NaN]', b'1', b'{}\xff',
                    b'[' * 2000 + b']' * 2000):
            self.out.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "invalid exchange JSON"):
                sync_files([self.out])

    def test_crash_before_final_link_leaves_no_partial_output(self):
        with patch("sync.storage.os.fsync", side_effect=OSError("simulated disk failure")):
            with self.assertRaises(OSError):
                self.publish()
        self.assertCountEqual(self.paths, self.folder.iterdir())

    def test_output_failure_preserves_independent_private_state(self):
        vault = self.folder / "private"
        vault.mkdir(mode=0o700)
        sentinel = vault / "vault.enc.json"
        sentinel.write_text("fictional immutable marker")
        with patch.dict(os.environ, FOREVER_BRAIN_DIR=str(vault)):
            with self.assertRaises(ValueError):
                self.publish(vault / "new.crew.json")
            self.publish()
        self.assertEqual(list(vault.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_text(), "fictional immutable marker")
