"""Tests of the hard boundary: only small production fixes + new tests pass."""
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("autonomy", Path(__file__).resolve().parents[1] / "scripts" / "run-autonomous.py")
autonomy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(autonomy)


class GuardTests(unittest.TestCase):
    def _git(self, root, *args):
        subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True)

    def setup_repo(self, root):
        self._git(root, "init", "-q")
        for name in ("laboratory/report.py", "laboratory/local_campaign.py", "tests/test_existing.py", "README.md"):
            dest = root / name
            dest.parent.mkdir(exist_ok=True)
            dest.write_text("x = 1\n", encoding="utf-8")
        self._git(root, "add", ".")
        self._git(root, "-c", "user.name=Lab", "-c", "user.email=lab@example.org", "commit", "-qm", "baseline")

    def test_new_test_and_small_fix_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self.setup_repo(repo)
            (repo / "laboratory/report.py").write_text("x = 2\n")
            (repo / "tests/test_autonomy_example.py").write_text("def test_ok():\n    assert True\n")
            paths, new = autonomy.changed_files(repo)
            self.assertEqual(paths, ["laboratory/report.py", "tests/test_autonomy_example.py"])
            self.assertEqual(new, ["tests/test_autonomy_example.py"])

    def test_no_new_test_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self.setup_repo(repo)
            (repo / "laboratory/report.py").write_text("x = 2\n")
            with self.assertRaisesRegex(ValueError, "regression test"):
                autonomy.changed_files(repo)

    def test_existing_test_edit_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self.setup_repo(repo)
            (repo / "tests/test_existing.py").write_text("x = 2\n")
            (repo / "tests/test_autonomy_example.py").write_text("assert True\n")
            with self.assertRaisesRegex(ValueError, "not allowlisted"):
                autonomy.changed_files(repo)

    def test_scientific_metric_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self.setup_repo(repo)
            (repo / "laboratory/transverse_ridge.py").write_text("x = 42\n")
            (repo / "tests/test_autonomy_example.py").write_text("assert True\n")
            with self.assertRaisesRegex(ValueError, "not allowlisted"):
                autonomy.changed_files(repo)

    def test_plan_requires_strict_json(self):
        with self.assertRaises(ValueError):
            autonomy.parse_plan("```json\n{}\n```")
        with self.assertRaises(ValueError):
            autonomy.parse_plan(json.dumps({"goal": "safe", "reason": "reason"}))
        self.assertEqual(autonomy.parse_plan(json.dumps({"goal": "Fix deterministic recovery logic", "reason": "A missed status breaks resumption"}))["goal"], "Fix deterministic recovery logic")

    def test_scientific_ast_protected(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self.setup_repo(repo)
            head = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
            (repo / "laboratory/local_campaign.py").write_text("x = 2\n")
            with self.assertRaisesRegex(ValueError, "Protected campaign"):
                autonomy.protect_scientific_code(repo, head)

    def test_benign_report_change_does_not_change_campaign_scoring(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self.setup_repo(repo)
            head = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
            (repo / "laboratory/report.py").write_text("x = 2\n")
            autonomy.protect_scientific_code(repo, head)

    def test_independent_rejection_preserves_reason(self):
        reason = "The regression test does not assert cleanup on connection failure."
        with self.assertRaisesRegex(ValueError, "regression test does not assert cleanup"):
            autonomy.require_review_approval(json.dumps(
                {"approved": False, "reason": reason}))

    def test_independent_review_accepts_only_explicit_approval(self):
        reason = "Test verifies the failure path and no metric changed."
        self.assertEqual(autonomy.require_review_approval(
            json.dumps({"approved": True, "reason": reason})), reason)
        with self.assertRaisesRegex(ValueError, "invalid schema"):
            autonomy.require_review_approval(json.dumps(
                {"approved": "true", "reason": reason}))
        with self.assertRaisesRegex(ValueError, "invalid JSON"):
            autonomy.require_review_approval("APPROVED")

    def test_independent_review_must_have_explanatory_reason(self):
        with self.assertRaisesRegex(ValueError, "invalid schema"):
            autonomy.require_review_approval(json.dumps(
                {"approved": True, "reason": "OK"}))

    def test_fingerprint_detects_same_file_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            self.setup_repo(repo)
            original = autonomy.file_fingerprints(repo, ["laboratory/report.py"])
            (repo / "laboratory/report.py").write_text("x = 2\n", encoding="utf-8")
            self.assertNotEqual(original,
                autonomy.file_fingerprints(repo, ["laboratory/report.py"]))

    def test_configuration_cannot_increase_code_scope(self):
        self.assertNotIn("laboratory/transverse_ridge.py", autonomy.MODIFIABLE)
        self.assertNotIn("laboratory/dataset.py", autonomy.MODIFIABLE)
        self.assertEqual(autonomy.MAX_CYCLES, 5)
        self.assertEqual(autonomy.MAX_RETRIES, 2)


if __name__ == "__main__":
    unittest.main()
