"""Bounded read-only planner timeout recovery and campaign identity guards."""
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "autonomy_timeout_recovery",
    Path(__file__).resolve().parents[1] / "scripts" / "run-autonomous.py")
autonomy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(autonomy)


class PlannerTimeoutRecovery(unittest.TestCase):
    def test_single_readonly_timeout_retries_without_relaxation(self):
        goal = {
            "goal": "Reject duplicate UNIQUE indexes during schema validation",
            "reason": "The legacy index silently removes other campaign results",
        }
        expired = subprocess.TimeoutExpired(["codex", "exec"], 240)
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            autonomy, "codex", side_effect=[expired, json.dumps(goal)]
        ) as mocked:
            record = {}
            result = autonomy.plan_with_retry(
                Path(tmp), "Plan a small read-only fix", Path(tmp), record)
            self.assertEqual(result, goal)
            self.assertEqual(record["planner_timeout_attempts"], [1])
            self.assertEqual(record["planner_attempts"], 2)
            self.assertEqual(mocked.call_count, 2)
            for call in mocked.call_args_list:
                self.assertEqual(call.args[3], "read-only")
                self.assertEqual(call.args[4], 240)
                self.assertEqual(call.args[1], "Plan a small read-only fix")
            self.assertNotIn("planner_format_errors", record)

    def test_repeated_timeouts_stop_without_fabricated_approval(self):
        expired = subprocess.TimeoutExpired(["codex", "exec"], 240)
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            autonomy, "codex", side_effect=[expired, expired, expired]
        ) as mocked:
            record = {}
            with self.assertRaises(subprocess.TimeoutExpired):
                autonomy.plan_with_retry(
                    Path(tmp), "Plan a safe fix", Path(tmp), record)
            self.assertEqual(mocked.call_count, 3)
            self.assertEqual(record["planner_timeout_attempts"], [1, 2, 3])
            self.assertNotIn("plan", record)
            self.assertNotIn("planner_attempts", record)

    def test_technical_timeout_does_not_increase_cycle_or_retry_limits(self):
        self.assertEqual(autonomy.MAX_CYCLES, 5)
        self.assertEqual(autonomy.MAX_RETRIES, 2)
        self.assertEqual(autonomy.MAX_PLANNER_ATTEMPTS, 3)
        self.assertEqual(autonomy.MAX_MINUTES, 120)
        self.assertEqual(autonomy.TARGET_BRANCH, "develop")

    def test_exact_resume_source_identity_is_hardcoded(self):
        source = (Path(__file__).resolve().parents[1] /
                  "scripts" / "run-autonomous.py").read_text(encoding="utf-8")
        self.assertIn('resume_two != "45324523730:3"', source)
        self.assertIn('validated_batch() != "resume-2"', source)
        self.assertIn("cycles = 2", source)
        self.assertIn('for number in (47, 48, 49):', source)
        self.assertIn('pr.get("merged") is True', source)
        self.assertIn('report["previously_merged_cycles"] = 3', source)


if __name__ == "__main__":
    unittest.main()
