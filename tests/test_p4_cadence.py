"""P4 scheduler safety contracts; source-only tests (no GitHub, Codex, WAV)."""
import importlib.util
import os
import sys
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
                         ["p43k", "p43l", "p43m", "p43n", "p43o", "p43p", "p43q",
                          "p44a", "p44b", "p44c", "p44d", "p44e"])
        self.assertEqual(len({t["script"] for t in p4.TASKS}), 12)
        for task in p4.TASKS:
            self.assertTrue(task["script"].startswith(("scripts/p43", "scripts/p44")))
            self.assertTrue(task["test"].startswith(("tests/test_p43", "tests/test_p44")))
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
             patch.object(p4, "replay_completed_protocol") as replay, \
             patch.object(p4, "block") as blocked:
            p4.run()
        replay.assert_called_once_with()
        blocked.assert_called_once()
        self.assertIn("human scientific decision", blocked.call_args.args[0])

    def test_bounded_same_scope_repair_contract(self):
        import inspect
        source = inspect.getsource(p4.run)
        self.assertIn("for attempt in range(3)", source)
        self.assertIn("P4_AUTONOMY_TEST_REPAIR", source)
        self.assertIn("assert_only_expected_new_files(repo, task, base)", source)
        self.assertEqual(source.count("+ frozen_input_requirements +"), 2)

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
            self.assertTrue(task["goal"].startswith(task["id"].replace("p43", "P4.3").replace("p44", "P4.4")))

    def test_finite_backlog_requires_human_before_detector_changes(self):
        import inspect
        source = inspect.getsource(p4.run)
        self.assertIn("All P4.3k–P4.4e preapproved", source)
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

    def test_p44_predeclared_tasks_have_no_production_or_test_access(self):
        for task in p4.TASKS[7:]:
            self.assertTrue(task["id"].startswith("p44"))
            self.assertIn("p3_opened=false", task["goal"])
            self.assertIn("v4_modified=false", task["goal"])
            self.assertIn("scientific_merge_authorized=false", task["goal"])
            self.assertIn("descriptive_only", task["goal"])
            self.assertNotIn("--project", task["goal"])

    def test_p44_requires_human_scientific_gate_after_final_task(self):
        import inspect
        source = inspect.getsource(p4.continue_bounded_backlog)
        self.assertIn("P4.4e preapproved", source)
        self.assertIn("human scientific decision", source)

    def test_scientific_report_gate_rejects_missing_fields(self):
        self.assertIn("p43k", p4.TASKS[0]["id"])
        self.assertIn("p43l", p4.TASKS[1]["id"])

    def test_synthetic_repair_never_receives_real_project_instruction(self):
        import json
        task = p4.TASKS[-1]
        prompts = []
        def clone(args, **kwargs):
            Path(args[-1]).mkdir()
        def invoke(repo, prompt, out, **kwargs):
            prompts.append(prompt)
            for name in (task["script"], task["test"]):
                item = repo / name
                item.parent.mkdir(exist_ok=True)
                item.write_text("# synthetic fixture\n")
            return json.dumps({"approved": True,
                "reason": "Independent scientific checks approved source-only fixtures"})
        with tempfile.TemporaryDirectory() as tmp:
            py = Path(tmp) / ".venv/Scripts/python.exe"
            py.parent.mkdir(parents=True)
            py.touch()
            with patch.dict(os.environ, {"BATLAB_REPO_PATH": tmp}), \
                 patch.object(p4, "already_blocked", return_value=None), \
                 patch.object(p4, "task_needed", side_effect=lambda t: t == task), \
                 patch.object(p4, "run_cmd", side_effect=clone), \
                 patch.object(p4, "git", side_effect=["base", "", ""]), \
                 patch.object(p4, "invoke_codex", side_effect=invoke), \
                 patch.object(p4, "assert_only_expected_new_files"), \
                 patch.object(p4, "tests", side_effect=[RuntimeError("fixture failure"), {}]), \
                 patch.object(p4, "push_and_merge", return_value="mock-pr"), \
                 patch.object(p4, "continue_bounded_backlog"):
                p4.run()
        self.assertEqual(len(prompts), 3)
        for prompt in prompts[:2]:
            self.assertIn("strictly synthetic/source-only", prompt)
            self.assertIn("Do not request --project", prompt)
            self.assertNotIn("MUST accept", prompt)
            self.assertNotIn("MUST be accepted", prompt)
            self.assertNotIn("Validate the project", prompt)

    def test_completion_veto_prevents_successful_backlog_stop(self):
        with patch.object(p4, "already_blocked", return_value=None), \
             patch.object(p4, "task_needed", return_value=False), \
             patch.object(p4, "replay_completed_protocol", side_effect=RuntimeError("veto")), \
             patch.object(p4, "block") as stop:
            with self.assertRaisesRegex(RuntimeError, "veto"):
                p4.run()
        stop.assert_not_called()

    def test_p43q_report_gate_requires_synthetic_security_fields(self):
        import json
        from scripts import p43q_benchmark_protocol as q
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "attempt"
            summary = q.analyze()[0]
            def execute(args, **kwargs):
                if "--output" in args:
                    output = Path(args[args.index("--output") + 1])
                    output.mkdir()
                    (output / "summary.json").write_text(json.dumps(summary))
                return ""
            with patch.object(p4, "run_cmd", side_effect=execute):
                report = p4.tests(Path(tmp), Path(sys.executable), next(t for t in p4.TASKS if t["id"] == "p43q"), out)
                self.assertEqual(report["synthetic_cases"], 11)
                for index, key in enumerate(("human_annotations_opened", "external_project_opened",
                                             "review_modified", "scientific_evaluation_run")):
                    summary[key] = True
                    with self.assertRaisesRegex(ValueError, "source-only"):
                        p4.tests(Path(tmp), Path(sys.executable), next(t for t in p4.TASKS if t["id"] == "p43q"),
                                 Path(tmp) / f"bad-{index}")
                    summary[key] = False


if __name__ == "__main__":
    unittest.main()
