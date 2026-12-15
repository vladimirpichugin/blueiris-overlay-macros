import tempfile
import unittest
import os
from pathlib import Path
from unittest.mock import patch

from jsonio import atomic_write_json, atomic_write_json_pair, atomic_write_text, load_json


class JsonIOTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "config.json"

    def test_missing_file_returns_none_but_empty_object_is_preserved(self):
        self.assertIsNone(load_json(self.path))
        atomic_write_json(self.path, {})
        self.assertEqual(load_json(self.path), {})

    def test_reads_utf8_with_optional_bom(self):
        self.path.write_text('\ufeff{"weather": "Clear, 12°C"}', encoding="utf-8")
        self.assertEqual(load_json(self.path), {"weather": "Clear, 12°C"})

    def test_bad_json_is_reported_and_file_is_unchanged(self):
        for content in ("", "{", "[]", "null", "42", '{"x": NaN}', '{"x": Infinity}', '{"x": 1e1000}',
                        '{"x": 1, "x": 2}', '{"outer": {"x": 1, "x": 2}}'):
            with self.subTest(content=content):
                self.path.write_text(content, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "config.json"):
                    load_json(self.path)
                self.assertEqual(self.path.read_text(encoding="utf-8"), content)

    def test_encoding_and_permission_errors_are_visible(self):
        self.path.write_bytes(b"\xff")
        with self.assertRaisesRegex(ValueError, "UTF-8"):
            load_json(self.path)
        with patch.object(Path, "read_text", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                load_json(self.path)

    def test_atomic_write_creates_parents_and_preserves_exact_text(self):
        target = self.path.parent / "nested" / "weather.txt"
        atomic_write_text(target, "Clear\r\n+12°C\n")
        self.assertEqual(target.read_bytes(), "Clear\r\n+12°C\n".encode("utf-8"))
        self.assertEqual(list(target.parent.iterdir()), [target])

    def test_replace_failure_preserves_previous_file_and_cleans_temporary_file(self):
        atomic_write_text(self.path, "old contents")
        with patch("jsonio.os.replace", side_effect=PermissionError("file is locked")):
            with self.assertRaises(PermissionError):
                atomic_write_text(self.path, "new contents")
        self.assertEqual(self.path.read_text(encoding="utf-8"), "old contents")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_flush_failure_preserves_previous_file(self):
        atomic_write_text(self.path, "old contents")
        with patch("jsonio.os.fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                atomic_write_text(self.path, "new contents")
        self.assertEqual(self.path.read_text(encoding="utf-8"), "old contents")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_invalid_encoding_closes_descriptor_and_cleans_temporary_file(self):
        with self.assertRaises(LookupError):
            atomic_write_text(self.path, "contents", encoding="invalid-encoding")
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_non_finite_or_non_object_output_does_not_replace_file(self):
        atomic_write_json(self.path, {"version": "old"})
        for data in ({"x": float("nan")}, {"x": float("inf")}, []):
            with self.subTest(data=data), self.assertRaises(ValueError):
                atomic_write_json(self.path, data)
            self.assertEqual(load_json(self.path), {"version": "old"})

    def test_pair_saves_both_files_and_cleans_temporary_files(self):
        settings = self.path.parent / "settings.json"
        atomic_write_json_pair(self.path, {"version": "new"}, settings, {"enabled": False})
        self.assertEqual(load_json(self.path), {"version": "new"})
        self.assertEqual(load_json(settings), {"enabled": False})
        self.assertEqual(set(self.path.parent.iterdir()), {self.path, settings})

    def test_pair_validates_both_documents_before_changing_either_file(self):
        settings = self.path.parent / "settings.json"
        atomic_write_text(self.path, "previous contents")
        with self.assertRaises(ValueError):
            atomic_write_json_pair(self.path, {}, settings, {"x": float("nan")})
        self.assertEqual(self.path.read_text(), "previous contents")
        self.assertFalse(settings.exists())

    def test_pair_restores_exact_original_bytes_when_second_replace_fails(self):
        settings = self.path.parent / "settings.json"
        previous = b'\xef\xbb\xbf{ "version": "old" }\r\n'
        self.path.write_bytes(previous)
        atomic_write_json(settings, {"enabled": True})
        real_replace = os.replace

        def fail_settings(source, target):
            if Path(target) == settings:
                raise PermissionError("settings locked")
            return real_replace(source, target)

        with patch("jsonio.os.replace", side_effect=fail_settings):
            with self.assertRaises(PermissionError):
                atomic_write_json_pair(self.path, {}, settings, {})
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(load_json(settings), {"enabled": True})
        self.assertEqual(set(self.path.parent.iterdir()), {self.path, settings})

    def test_pair_staging_failure_leaves_first_file_untouched(self):
        settings = self.path.parent / "settings.json"
        self.path.write_bytes(b"original bytes")
        real_fsync = os.fsync
        calls = 0

        def fail_second_flush(descriptor):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("disk full")
            return real_fsync(descriptor)

        with patch("jsonio.os.fsync", side_effect=fail_second_flush):
            with self.assertRaises(OSError):
                atomic_write_json_pair(self.path, {}, settings, {})
        self.assertEqual(self.path.read_bytes(), b"original bytes")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_pair_removes_only_new_first_file_on_failure(self):
        settings = self.path.parent / "settings.json"
        real_replace = os.replace

        def fail_settings(source, target):
            if Path(target) == settings:
                raise PermissionError("settings locked")
            return real_replace(source, target)

        with patch("jsonio.os.replace", side_effect=fail_settings):
            with self.assertRaises(PermissionError):
                atomic_write_json_pair(self.path, {}, settings, {})
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_pair_preserves_recovery_backup_when_rollback_itself_fails(self):
        settings = self.path.parent / "settings.json"
        self.path.write_bytes(b"original bytes")
        real_replace = os.replace
        calls = 0

        def fail_after_first_replace(source, target):
            nonlocal calls
            calls += 1
            if calls > 1:
                raise PermissionError("disk unavailable")
            return real_replace(source, target)

        with patch("jsonio.os.replace", side_effect=fail_after_first_replace):
            with self.assertRaisesRegex(OSError, "backup saved beside it") as caught:
                atomic_write_json_pair(self.path, {}, settings, {})
        self.assertNotIn(str(self.path.parent), str(caught.exception))
        backups = list(self.path.parent.glob("*.tmp"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), b"original bytes")

    def test_pair_rejects_the_same_destination(self):
        with self.assertRaises(ValueError):
            atomic_write_json_pair(self.path, {}, self.path, {})
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
