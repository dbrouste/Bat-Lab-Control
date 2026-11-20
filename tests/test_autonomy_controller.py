"""Tests of the hard boundary: only small production fixes + new tests pass."""
import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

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

    def test_planner_accepts_strict_fenced_json(self):
        payload = {"goal": "Fix cleanup on temporary report failure",
                   "reason": "Temporary files may remain after failed report export"}
        self.assertEqual(autonomy.parse_plan("```json\n"
                         + json.dumps(payload) + "\n```"), payload)

    def test_planner_schema_rejects_extra_fields_and_long_text(self):
        with self.assertRaisesRegex(ValueError, "exactly keys"):
            autonomy.parse_plan(json.dumps({
                "goal": "Fix temporary report file cleanup",
                "reason": "A failed export leaves partial files",
                "approval": True}))
        with self.assertRaisesRegex(ValueError, "goal must have"):
            autonomy.parse_plan(json.dumps({
                "goal": "x" * 301,
                "reason": "A failed export leaves partial files"}))

    def test_planner_retries_invalid_schema_without_relaxing_it(self):
        good = {"goal": "Fix temporary report file cleanup",
                "reason": "A failed export leaves partial files"}
        record = {}
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                autonomy, "codex", side_effect=[
                    json.dumps({**good, "approval": True}), json.dumps(good)]
                ) as mock_codex:
            result = autonomy.plan_with_retry(Path(tmp), "safe task",
                                                   Path(tmp), record)
            self.assertEqual(result, good)
            self.assertEqual(record["planner_attempts"], 2)
            self.assertEqual(len(record["planner_format_errors"]), 1)
            self.assertEqual(mock_codex.call_count, 2)
            self.assertIn("Your last reply was rejected",
                          mock_codex.call_args.args[1])

    def test_planner_fails_closed_after_three_bad_replies(self):
        record = {}
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                autonomy, "codex", return_value='{"goal": "short"}'
                ) as mock_codex:
            with self.assertRaisesRegex(ValueError, "after 3 attempts"):
                autonomy.plan_with_retry(Path(tmp), "safe task",
                                               Path(tmp), record)
            self.assertEqual(mock_codex.call_count, 3)
            self.assertEqual(len(record["planner_format_errors"]), 3)

    def test_pytest_diagnostic_includes_failed_test_and_assertion(self):
        output = (
            "=== FAILURES ===\n"
            "E   AssertionError: previous report was truncated\n"
            "FAILED tests/test_autonomy_report_atomic_write.py::test_write_failure "
            "- AssertionError: previous report was truncated\n"
            "1 failed, 120 passed\n"
        )
        diagnostic = autonomy.pytest_failure_diagnostic(output)
        self.assertIn("FAILED tests/test_autonomy_report_atomic_write.py", diagnostic)
        self.assertIn("AssertionError", diagnostic)
        self.assertNotIn("120 passed", diagnostic)

    def test_pytest_diagnostic_redacts_windows_user_paths(self):
        sample = "FAILED tests/test_example.py - IOError: C:\\\\Users\\\\person\\\\secret\\\\file.wav"
        diagnostic = autonomy.pytest_failure_diagnostic(sample)
        self.assertIn("<local-path>", diagnostic)
        self.assertNotIn("person", diagnostic)

    def test_pytest_failure_exposes_bounded_details_for_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = "FAILED tests/test_autonomy_atomic.py::test_rollback - AssertionError: previous file replaced"
            with patch.object(autonomy.subprocess, "run", return_value=SimpleNamespace(
                    stdout=source, stderr="", returncode=1)):
                target = Path(tmp) / "pytest.log"
                with self.assertRaisesRegex(RuntimeError, "test_rollback"):
                    autonomy.pytest(Path(tmp), "python", target)
                self.assertIn(source, target.read_text(encoding="utf-8"))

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

    def test_quarantine_known_html_atomic_task(self):
        plan = {
            "goal": "Make laboratory/report.py save HTML atomically",
            "reason": "A temporary file replacement prevents truncated reports",
        }
        why = autonomy.blocked_goal_reason(plan, [])
        self.assertIn("quarantined", why)
        self.assertIsNone(autonomy.blocked_goal_reason({
            "goal": "Escape HTML report labels in hover details",
            "reason": "Literal HTML identifiers may contain markup characters",
        }, []))

    def test_planner_retries_known_blocked_task_and_selects_alternative(self):
        blocked = {
            "goal": "Write HTML atomically via temporary-file replacement",
            "reason": "A partial-write can truncate the original report",
        }
        alternate = {
            "goal": "Preserve generator records for CSV export",
            "reason": "Single-use iterable rows disappear on a second pass",
        }
        record = {}
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                autonomy, "codex", side_effect=[
                    json.dumps(blocked), json.dumps(alternate)]
                ) as mock_codex:
            plan = autonomy.plan_with_retry(Path(tmp), "safe task", Path(tmp),
                                            record, [])
            self.assertEqual(plan, alternate)
            self.assertEqual(record["planner_attempts"], 2)
            self.assertEqual(len(record["planner_blocked_reasons"]), 1)
            self.assertIn("DIFFERENT safe maintenance task",
                          mock_codex.call_args.args[1])

    def test_planner_can_abstain_when_only_task_is_quarantined(self):
        proposal = {"goal": "No further safe maintenance changes",
                    "reason": "Atomic HTML replacement remains incompatible with worker file mocks"}
        self.assertIsNone(autonomy.blocked_goal_reason(proposal, []))

    def test_planner_skips_already_rejected_goal(self):
        goal = "Fix cleanup on failed report generation"
        proposal = {"goal": goal, "reason": "Failure leaks report resources"}
        self.assertIn("already rejected", autonomy.blocked_goal_reason(
            proposal, [goal]))

    def test_candidate_test_failures_are_distinct_from_baseline_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(autonomy.subprocess, "run", return_value=SimpleNamespace(
                    stdout="FAILED tests/test_example.py::test_case",
                    stderr="", returncode=1)):
                output = Path(tmp) / "pytest.log"
                with self.assertRaises(autonomy.CandidateTestsFailed):
                    autonomy.pytest(Path(tmp), "python", output, candidate=True)
                with self.assertRaises(RuntimeError) as ctx:
                    autonomy.pytest(Path(tmp), "python", output)
                self.assertNotIsInstance(ctx.exception,
                                         autonomy.CandidateTestsFailed)

    def test_review_rejection_is_categorized(self):
        with self.assertRaises(autonomy.CandidateReviewRejected):
            autonomy.require_review_approval(json.dumps({
                "approved": False,
                "reason": "The new test does not protect the failure path",
            }))

    def test_batch_scope_keeps_true_run_identity(self):
        with patch.dict(os.environ, {"BATLAB_BATCH": "trial-5"}):
            self.assertEqual(autonomy.validated_batch(), "trial-5")
        with patch.dict(os.environ, {"BATLAB_BATCH": "extend-1"}):
            self.assertEqual(autonomy.validated_batch(), "extend-1")
        with patch.dict(os.environ, {"BATLAB_BATCH": ""}):
            self.assertEqual(autonomy.validated_batch(), "")

    def test_batch_scope_rejects_unsafe_identifiers(self):
        for value in ("../unsafe", "X", "space in name", "name/dir", "x" * 25):
            with self.subTest(value=value):
                with patch.dict(os.environ, {"BATLAB_BATCH": value}):
                    with self.assertRaises(ValueError):
                        autonomy.validated_batch()

    def test_quarantine_json_summary_atomic_variants(self):
        variants = (
            "Make save_reports atomically replace campaign_summary.json",
            "Atomically replace campaign_summary.json in save_reports",
            "Write campaign summary JSON using a temporary file in save_reports",
            "Replace the summary JSON file via a tempfile in local_campaign",
        )
        for goal in variants:
            with self.subTest(goal=goal):
                plan = {"goal": goal,
                        "reason": "Prevent truncated report after failed writes"}
                self.assertEqual(autonomy.goal_family(plan),
                                 "json_summary_atomic_replace")
                self.assertIn("quarantined",
                              autonomy.blocked_goal_reason(plan, []))

    def test_quarantine_considers_reason_when_goal_omits_atomic_keyword(self):
        # Run 44815813468 cycle 13: the goal was phrased generically, while
        # its justification explicitly proposed a temporary-file replacement.
        examples = (
            ("Preserve existing campaign_summary.json on write failure "
             "in local_campaign.save_reports",
             "Summary direct write truncates the old file; a temporary file "
             "and replacement prevent data loss."),
            ("Preserve existing campaign summary on failure in save_reports",
             "Writing through a tempfile and os.replace would avoid truncation."),
            ("Prevent report HTML truncation in write_html",
             "Use an atomic replacement instead of writing directly."),
        )
        for goal, reason in examples:
            with self.subTest(goal=goal):
                self.assertIn("quarantined", autonomy.blocked_goal_reason(
                    {"goal": goal, "reason": reason}, []))

    def test_quarantine_reason_still_allows_unrelated_repairs(self):
        # Mentioning the problem as background must not block a CSV fix
        # when the goal does not target the atomic JSON/HTML replacement.
        proposal = {
            "goal": "Validate CSV fields before exporting",
            "reason": "Atomic JSON summary replacement is handled separately; "
                      "the current bug concerns CSV columns.",
        }
        self.assertIsNone(autonomy.blocked_goal_reason(proposal, []))

    def test_quarantine_does_not_block_independent_summary_fixes(self):
        allowed = (
            "Defer summary writing until after CSV export succeeds",
            "Validate CSV row fields before writing campaign_summary.json",
            "Preserve an existing campaign summary on CSV write failure",
            "Fix HTML hover escaping in report.py",
        )
        for goal in allowed:
            with self.subTest(goal=goal):
                self.assertIsNone(autonomy.blocked_goal_reason(
                    {"goal": goal, "reason": "Avoid inconsistency after CSV failure"},
                    []))

    def test_normalized_rejected_goal_blocks_rewordings(self):
        old = "Fix cleanup of temporary report files on failed export"
        new = "Correct failed export cleanup of temporary report files"
        self.assertTrue(autonomy.equivalent_rejected_goal(new, old))
        self.assertIn("semantically equivalent",
            autonomy.blocked_goal_reason(
                {"goal": new, "reason": "Preserve report after failure"}, [old]))
        self.assertFalse(autonomy.equivalent_rejected_goal(
            "Validate CSV fieldnames before writing reports", old))

    def test_quarantine_retry_selects_new_goal(self):
        blocked = {
            "goal": "Make save_reports atomically replace campaign_summary.json",
            "reason": "Current direct write can truncate report on failure",
        }
        valid = {
            "goal": "Validate CSV headers before report generation",
            "reason": "Invalid headers can corrupt a previously completed report",
        }
        record = {}
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                autonomy, "codex", side_effect=[json.dumps(blocked), json.dumps(valid)]
                ) as mock_codex:
            actual = autonomy.plan_with_retry(Path(tmp), "plan safe maintenance",
                                               Path(tmp), record, [])
            self.assertEqual(actual, valid)
            self.assertEqual(record["planner_attempts"], 2)
            self.assertEqual(len(record["planner_blocked_reasons"]), 1)
            self.assertEqual(mock_codex.call_count, 2)

    def test_quarantine_exhaustion_preserves_fail_closed_behavior(self):
        blocked = json.dumps({
            "goal": "Atomically replace campaign_summary.json in save_reports",
            "reason": "Failure may leave a truncated report",
        })
        record = {}
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                autonomy, "codex", return_value=blocked) as mock_codex:
            with self.assertRaisesRegex(ValueError, "exhausted safe alternatives"):
                autonomy.plan_with_retry(Path(tmp), "safe plan", Path(tmp), record, [])
            self.assertEqual(mock_codex.call_count, 3)

    def test_configuration_cannot_increase_code_scope(self):
        self.assertNotIn("laboratory/transverse_ridge.py", autonomy.MODIFIABLE)
        self.assertNotIn("laboratory/dataset.py", autonomy.MODIFIABLE)
        self.assertEqual(autonomy.MAX_CYCLES, 5)
        self.assertEqual(autonomy.MAX_RETRIES, 2)


if __name__ == "__main__":
    unittest.main()
