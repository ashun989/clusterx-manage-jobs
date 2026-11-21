import errno
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "smoke-projects/storage-access/main.py"
SPEC = importlib.util.spec_from_file_location("storage_access", SCRIPT)
storage = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(storage)


class StorageAccessModeTests(unittest.TestCase):
    def fixture(self, root):
        directory = root / ".clusterx-smoke" / "test-run" / "input"
        directory.mkdir(parents=True)
        (directory / "payload.bin").write_bytes(storage.payload())
        return directory

    def test_read_only_reads_fixture_and_requires_denied_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = self.fixture(root)
            original = Path.open
            for error in (errno.EROFS, errno.EACCES, errno.EPERM):
                def open_probe(path, *args, **kwargs):
                    if path.name == "write-probe.bin":
                        raise OSError(error, "private path must not be printed")
                    return original(path, *args, **kwargs)
                with self.subTest(errno=error), mock.patch.object(Path, "open", open_probe):
                    result = storage.check_target("file", "input", root, "test-run", "ro")
                self.assertTrue(result["ok"])
                self.assertTrue(result["write_denied"])
                self.assertFalse(result["cleanup"])
                self.assertEqual(result["cleanup_owner"], "development-machine")
                self.assertEqual(list(directory.iterdir()), [directory / "payload.bin"])

    def test_read_only_fails_and_cleans_probe_if_writable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = self.fixture(root)
            with self.assertRaisesRegex(RuntimeError, "unexpectedly accepted"):
                storage.check_target("file", "input", root, "test-run", "ro")
            self.assertFalse((directory / "write-probe.bin").exists())
            self.assertTrue((directory / "payload.bin").exists())

    def test_missing_or_corrupt_fixture_is_not_a_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(FileNotFoundError):
                storage.check_target("file", "input", root, "test-run", "ro")
            directory = self.fixture(root)
            (directory / "payload.bin").write_bytes(b"wrong")
            with self.assertRaisesRegex(RuntimeError, "mismatch"):
                storage.check_target("file", "input", root, "test-run", "ro")

    def test_unrelated_write_error_and_cleanup_failure_are_not_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.fixture(root)
            original = Path.open
            def open_probe(path, *args, **kwargs):
                if path.name == "write-probe.bin":
                    raise OSError(errno.ENOSPC, "private")
                return original(path, *args, **kwargs)
            with mock.patch.object(Path, "open", open_probe), self.assertRaises(OSError):
                storage.check_target("file", "input", root, "test-run", "ro")
            with mock.patch.object(Path, "unlink", side_effect=OSError("private")), self.assertRaises(OSError):
                storage.check_target("file", "input", root, "test-run", "ro")

    def test_invalid_mapping_fails_before_storage_io(self):
        targets = [("file", "input", Path("/fixture")), ("object", "output", Path("/fixture"))]
        for mappings in ([('missing', 'ro')], [('input', 'ro'), ('input', 'rw')], [('input', 'bad')]):
            with self.subTest(mappings=mappings), mock.patch.object(storage, "check_target") as check:
                with self.assertRaises(ValueError):
                    storage.run(targets, "test-run", mappings)
                check.assert_not_called()
        with self.assertRaises(ValueError):
            storage.run(targets + [targets[0]], "test-run")

    def test_result_file_and_sanitized_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result_file = root / "result.json"
            command = [sys.executable, str(SCRIPT), '--run-id', 'test-run',
                       '--target', f'file:input:{root}', '--target', f'object:output:{root}',
                       '--result-file', str(result_file)]
            run = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            result = json.loads(run.stdout)
            self.assertEqual(result, json.loads(result_file.read_text()))
            self.assertEqual(result_file.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(str(root), run.stdout)
            self.assertTrue(all(t['cleanup'] for t in result['targets']))
            command[-1] = str(root / 'absent' / 'result.json')
            run = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(run.returncode, 1)
            self.assertIn('result_error_type', json.loads(run.stdout))
            self.assertNotIn(str(root), run.stdout)


if __name__ == "__main__":
    unittest.main()
