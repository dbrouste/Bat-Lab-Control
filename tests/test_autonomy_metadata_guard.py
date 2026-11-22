"""Regression: auto-generated tests must not compare unstable Windows atime/stat metadata.

The validated content fingerprint must remain exact; only *candidate-generated*
tests using filesystem metadata are rejected, without changing existing tests.
"""
import importlib.util
import tempfile
import unittest
from pathlib import Path


SPEC = importlib.util.spec_from_file_location(
    "autonomy_metadata_guard",
    Path(__file__).resolve().parents[1] / "scripts" / "run-autonomous.py",
)
autonomy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(autonomy)


class TestGeneratedTestMetadataGuard(unittest.TestCase):
    def _run(self, text):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            new_test = root / "tests" / "test_autonomy_candidate.py"
            new_test.parent.mkdir(parents=True)
            new_test.write_text(text, encoding="utf-8")
            autonomy.reject_brittle_generated_test_metadata(
                root, ["tests/test_autonomy_candidate.py"])

    def test_exact_stat_snapshot_rejected(self):
        with self.assertRaisesRegex(autonomy.CandidateTestsFailed, "Path.stat"):
            self._run("def test_file():\n    assert Path('x').stat() == Path('y').stat()\n")

    def test_os_stat_snapshot_rejected(self):
        with self.assertRaisesRegex(autonomy.CandidateTestsFailed, "os.stat"):
            self._run("import os\ndef test_file():\n    assert os.stat('x') == os.stat('y')\n")

    def test_explicit_atime_rejected(self):
        with self.assertRaisesRegex(autonomy.CandidateTestsFailed, "access times"):
            self._run("def test_file():\n    assert item.st_atime_ns == 0\n")

    def test_byte_fingerprint_allowed(self):
        self._run(
            "import hashlib\n"
            "def test_file():\n"
            "    before = hashlib.sha256(b'a').hexdigest()\n"
            "    assert before == hashlib.sha256(b'a').hexdigest()\n")

    def test_existing_test_source_is_not_checked(self):
        # Only caller-supplied NEW test paths are scanned. Existing repository
        # regression fixtures remain unchanged and are still run by pytest.
        self._run("def test_file():\n    assert True\n")


if __name__ == "__main__":
    unittest.main()
