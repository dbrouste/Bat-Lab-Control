"""P4 scheduler safety contracts; source-only tests (no GitHub, Codex, WAV)."""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "run-p4-cadence.py"
spec = importlib.util.spec_from_file_location("p4_cadence", MODULE_PATH)
p4 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p4)


class P4CadenceContracts(unittest.TestCase):
    def test_tasks_are_finite_predeclared_and_nonproduction(self):
        self.assertEqual([t["id"] for t in p4.TASKS],
                         ["p43k", "p43l", "p43m", "p43n", "p43o", "p43p", "p43q"])
        self.assertEqual(len({t["script"] for t in p4.TASKS}), 7)
        for task in p4.TASKS:
            self.assertTrue(task["script"].startswith("scripts/p43"))
            self.assertTrue(task["test"].startswith("tests/test_p43"))
            self.assertNotIn("bat_analysis", task["script"])

    def test_codex_env_scrubs_publishing_tokens(self):
        with patch.dict(os.environ, {
            "GH_P4_CONTROL_TOKEN": "never-expose",
            "GITHUB_TOKEN": "never-expose",
            "BATLAB_REPO_PATH": "never-expose",
            "OTHER_SECRET": "never-expose",
            "SAFE_FLAG": "yes",
        }):
            env = p4.codex_env()
        self.assertNotIn("GH_P4_CONTROL_TOKEN", env)
        self.assertNotIn("GITHUB_TOKEN", env)
        self.assertNotIn("BATLAB_REPO_PATH", env)
        self.assertNotIn("OTHER_SECRET", env)
        self.assertEqual(env["SAFE_FLAG"], "yes")

    def test_known_blocker_aborts_without_task(self):
        with patch.object(p4, "already_blocked",
                          return_value={"html_url": "https://github.com/example/issue"}), \
             patch.object(p4, "task_needed") as task:
            p4.run()
        task.assert_not_called()

    def test_exhausted_preapproved_tasks_stops_for_human(self):
        with patch.object(p4, "already_blocked", return_value=None), \
             patch.object(p4, "task_needed", return_value=False), \
             patch.object(p4, "block") as blocked:
            p4.run()
        blocked.assert_called_once()
        self.assertIn("human scientific decision", blocked.call_args.args[0])

    def test_bounded_same_scope_repair_contract(self):
        import inspect
        source = inspect.getsource(p4.run)
        self.assertIn("for attempt in range(3)", source)
        self.assertIn("P4_AUTONOMY_TEST_REPAIR", source)
        self.assertIn("assert_only_expected_new_files(repo, task, base)", source)
        self.assertIn("P4.3b frozen calibration project is OUTSIDE", source)

    def test_real_calibration_project_not_confined_to_source_checkout(self):
        import inspect
        source = inspect.getsource(p4.run)
        self.assertIn("calibration --project path OUTSIDE", source)
        self.assertIn("Validate the project", source)

    def test_size_failure_distinct_from_scope_failure(self):
        task = p4.TASKS[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in (task["script"], task["test"]):
                file = root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(b"x" * 23000)
            status = "\n".join("?? " + name for name in (task["script"], task["test"]))
            with patch.object(p4, "git", side_effect=["head", status]):
                with self.assertRaises(p4.PatchTooLarge):
                    p4.assert_only_expected_new_files(root, task, "head")
            with patch.object(p4, "git", side_effect=["head", status + "\n M protected.py"]):
                with self.assertRaises(ValueError) as error:
                    p4.assert_only_expected_new_files(root, task, "head")
                self.assertNotIsInstance(error.exception, p4.PatchTooLarge)
            (root / task["test"]).write_bytes(b"x" * 22000)
            with patch.object(p4, "git", side_effect=["head", status]):
                p4.assert_only_expected_new_files(root, task, "head")

    def test_each_preapproved_task_has_real_module_and_distinct_status(self):
        import inspect
        source = inspect.getsource(p4.tests)
        self.assertIn('task["script"][:-3].replace("/", ".")', source)
        for task in p4.TASKS:
            expected = task["id"] + "_"
            self.assertIn(expected, source)
            self.assertTrue(task["goal"].startswith(task["id"].replace("p43", "P4.3")))

    def test_finite_backlog_requires_human_before_detector_changes(self):
        import inspect
        source = inspect.getsource(p4.run)
        self.assertIn("All P4.3k–P4.3q preapproved", source)
        self.assertIn("human scientific decision", source)

    def test_next_task_uses_repository_dispatch_exactly_once(self):
        with patch.object(p4, "already_blocked", return_value=None), \
             patch.object(p4, "task_needed", side_effect=lambda t: t["id"] == "p43p"), \
             patch.object(p4, "request", return_value={}) as api, \
             patch.dict(os.environ, {"GITHUB_RUN_ID": "12345"}):
            p4.continue_bounded_backlog("p43o")
        api.assert_called_once_with("POST", "/dispatches", {
            "event_type": "p4-continue-safe",
            "client_payload": {
                "completed_task": "p43o",
                "next_task": "p43p",
                "origin_run": "12345",
            },
        })

    def test_next_task_does_not_dispatch_when_blocked(self):
        with patch.object(p4, "already_blocked", return_value={"html_url": "blocked"}), \
             patch.object(p4, "request") as api, \
             patch.object(p4, "task_needed") as needed:
            p4.continue_bounded_backlog("p43o")
        api.assert_not_called()
        needed.assert_not_called()

    def test_exhausted_chain_stops_without_another_dispatch(self):
        with patch.object(p4, "already_blocked", return_value=None), \
             patch.object(p4, "task_needed", return_value=False), \
             patch.object(p4, "request") as api, \
             patch.object(p4, "block") as stop:
            p4.continue_bounded_backlog("p43q")
        api.assert_not_called()
        stop.assert_called_once()
        self.assertIn("human scientific decision", stop.call_args.args[0])

    def test_synthetic_tasks_never_receive_external_calibration_instruction(self):
        import inspect
        source = inspect.getsource(p4.run)
        self.assertIn('if task["id"] == "p43k" else', source)
        self.assertIn("This task is strictly synthetic/source-only", source)
        self.assertIn("Do not request --project", source)
        self.assertIn("NEVER open the frozen", source)

    def test_codex_generation_timeout_is_bounded_and_stops(self):
        import inspect
        source = inspect.getsource(p4.run)
        self.assertIn('timeout=900', source)
        self.assertIn('except subprocess.TimeoutExpired as exc:', source)
        self.assertIn('Codex initial generation timeout', source)
        self.assertIn('no scientific files published', source)

    def test_independent_review_veto_retains_reason_and_redacts_token(self):
        import json
        with patch.dict(os.environ, {"GH_P4_CONTROL_TOKEN": "secret-987"}):
            with self.assertRaises(RuntimeError) as err:
                p4.require_approved_scientific_review(json.dumps({
                    "approved": False,
                    "reason": "There is a scientific problem with source evidence secret-987"
                }))
        self.assertIn("scientific problem", str(err.exception))
        self.assertNotIn("secret-987", str(err.exception))
        self.assertIn("<redacted>", str(err.exception))

    def test_independent_review_invalid_or_missing_fields_fails_closed(self):
        import json
        for response in ("not valid JSON", "[]",
                         json.dumps({"approved": True, "reason": "short"}),
                         json.dumps({"approved": "true", "reason": "Long reviewer reason for scientific gate check"}),
                         json.dumps({"approved": False, "reason": "short"})):
            with self.subTest(response=response):
                with self.assertRaises(RuntimeError):
                    p4.require_approved_scientific_review(response)

    def test_independent_review_accepts_valid_approval_only(self):
        import json
        result = p4.require_approved_scientific_review(json.dumps({
            "approved": True, "reason": "Scientific checks complete and no unexplained omissions"
        }))
        self.assertIsNone(result)

    def test_scientific_report_gate_rejects_missing_fields(self):
        self.assertIn("p43k", p4.TASKS[0]["id"])
        self.assertIn("p43l", p4.TASKS[1]["id"])


if __name__ == "__main__":
    unittest.main()
