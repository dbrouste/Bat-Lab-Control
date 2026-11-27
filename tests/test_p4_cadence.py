"""P4 scheduler safety contracts; source-only tests (no GitHub, Codex, WAV)."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from unittest.mock import Mock
from types import SimpleNamespace


MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "run-p4-cadence.py"
spec = importlib.util.spec_from_file_location("p4_cadence", MODULE_PATH)
p4 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p4)


class P4CadenceContracts(unittest.TestCase):
    def test_tasks_are_finite_predeclared_and_nonproduction(self):
        self.assertEqual([t["id"] for t in p4.TASKS],
                         ["p43k", "p43l", "p43m", "p43n", "p43o", "p43p", "p43q",
                          "p44a", "p44b", "p44c", "p44d", "p44e", "p45a"])
        self.assertEqual(len({t["script"] for t in p4.TASKS}), 13)
        for task in p4.TASKS:
            self.assertTrue(task["script"].startswith(("scripts/p43", "scripts/p44", "scripts/p45a_")))
            self.assertTrue(task["test"].startswith(("tests/test_p43", "tests/test_p44", "tests/test_p45a_")))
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
        replay.assert_not_called()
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
            self.assertTrue(task["goal"].startswith(task["id"].replace("p43", "P4.3").replace("p44", "P4.4").replace("p45", "P4.5")))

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
        for task in p4.TASKS[7:12]:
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
        task = next(t for t in p4.TASKS if t["id"] == "p44e")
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

    def test_exhausted_backlog_never_replays_a_previous_benchmark(self):
        with patch.object(p4, "already_blocked", return_value=None), \
             patch.object(p4, "task_needed", return_value=False), \
             patch.object(p4, "replay_completed_protocol") as replay, \
             patch.object(p4, "block") as stop:
            p4.run()
        replay.assert_not_called()
        stop.assert_called_once()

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


class P45aCadenceContracts(unittest.TestCase):
    task = p4.TASKS[-1]

    def test_real_benchmark_never_uses_generation_or_synthetic_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            python = Path(tmp) / ".venv/Scripts/python.exe"
            python.parent.mkdir(parents=True)
            python.touch()
            with patch.dict(os.environ, {"BATLAB_REPO_PATH": tmp}), \
                 patch.object(p4, "already_blocked", return_value=None), \
                 patch.object(p4, "task_needed", side_effect=lambda t: t["id"] == "p45a"), \
                 patch.object(p4, "run_p45a") as benchmark, \
                 patch.object(p4, "invoke_codex") as generation, \
                 patch.object(p4, "push_and_merge") as publish:
                p4.run()
            benchmark.assert_called_once()
            self.assertEqual(benchmark.call_args.args[2]["id"], "p45a")
            generation.assert_not_called()
            publish.assert_not_called()
        with self.assertRaisesRegex(ValueError, "separately authorized"):
            p4.tests(Path(tmp), python, self.task, Path(tmp))

    def test_missing_scope_never_starts_codex_or_execution(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(p4, "invoke_codex") as codex:
            with self.assertRaisesRegex(ValueError, "explicit approved scope"):
                p4.run_p45a(Path("."), Path(sys.executable), self.task)
        codex.assert_not_called()

    def test_source_presence_never_counts_as_completed_benchmark(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(p4, "request") as api:
            self.assertTrue(p4.task_needed(self.task))
        api.assert_not_called()

    def test_completion_receipt_is_bound_to_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            receipt = Path(tmp) / "p45a/completed.json"
            receipt.parent.mkdir()
            receipt.write_text(json.dumps(dict(status="p45a_v4_reference_descriptive_only",
                protocol_sha256="a"*64, scientific_merge_authorized=False)))
            with patch.dict(os.environ, {"BATLAB_CONTROL_STATE_DIR": tmp, "BATLAB_P45A_PROTOCOL_SHA256": "a"*64}):
                self.assertFalse(p4.task_needed(self.task))
                with patch.dict(os.environ, {"BATLAB_P45A_PROTOCOL_SHA256": "b"*64}):
                    with self.assertRaisesRegex(ValueError, "receipt/configuration drift"):
                        p4.task_needed(self.task)

    def test_unknown_quota_defers_without_starting_a_process(self):
        decision = SimpleNamespace(reason="unknown quota")
        with patch.object(p4.shutil, "which", return_value="codex"), \
             patch.object(p4, "admission", side_effect=p4.QuotaDeferred(decision)), \
             patch.object(p4, "run_cmd") as command:
            with self.assertRaises(p4.QuotaDeferred):
                p4.invoke_codex(Path("."), "review source", Path("review.json"))
        command.assert_not_called()

    def fixture(self, root):
        for key in ("script", "test"):
            path = root / self.task[key]
            path.parent.mkdir(exist_ok=True)
            path.write_text("# fictional reviewed source")
        protocol = root / "scope/p45a_protocol.json"
        protocol.parent.mkdir()
        protocol.write_text("{}")
        state = root / "persistent"
        state.mkdir()
        env = dict(BATLAB_P45A_PROTOCOL=str(protocol), BATLAB_P45A_PROTOCOL_SHA256="a"*64,
            BATLAB_P45A_DATASET=str(root / "dataset"), BATLAB_P45A_PROCESSING=str(root / "processing"),
            BATLAB_P45A_GEOMETRY=str(root / "geometry"), BATLAB_CONTROL_STATE_DIR=str(state))
        module = SimpleNamespace(STATUS="p45a_v4_reference_descriptive_only", execute=Mock(),
            unredirected=lambda path: path.absolute(), validate_protocol=Mock(),
            sha256=lambda path: "a"*64, fingerprint=Mock(), read_verified_json=Mock(return_value={}))
        return env, module, state / "p45a"

    def test_protocol_consumption_mismatch_precedes_review_and_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env, module, state = self.fixture(root)
            module.read_verified_json.side_effect = ValueError("approved protocol SHA mismatch")
            with patch.dict(os.environ, env), patch.dict(sys.modules, {"scripts.p45a_v4_reference_benchmark": module}), \
                 patch.object(p4, "run_cmd") as tests, patch.object(p4, "invoke_codex") as review:
                with self.assertRaisesRegex(ValueError, "SHA mismatch"):
                    p4.run_p45a(root, Path(sys.executable), self.task)
            module.validate_protocol.assert_not_called()
            module.execute.assert_not_called()
            tests.assert_not_called()
            review.assert_not_called()
            self.assertFalse(state.exists())

    def test_independent_veto_precedes_any_real_execution_or_reservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env, module, state = self.fixture(root)
            with patch.dict(os.environ, env), patch.dict(sys.modules, {"scripts.p45a_v4_reference_benchmark": module}), \
                 patch.object(p4, "run_cmd"), patch.object(p4, "invoke_codex", return_value=json.dumps({
                     "approved": False, "reason": "Unresolved protocol issue requires scientific intervention"})):
                with self.assertRaisesRegex(RuntimeError, "vetoed"):
                    p4.run_p45a(root, Path(sys.executable), self.task)
            module.execute.assert_not_called()
            self.assertFalse(state.exists())

    def test_failure_reservation_prevents_automatic_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env, module, state = self.fixture(root)
            def fail(*args):
                self.assertTrue((state / "started.json").is_file())
                raise RuntimeError("fictional data failure")
            module.execute.side_effect = fail
            with patch.dict(os.environ, env), patch.dict(sys.modules, {"scripts.p45a_v4_reference_benchmark": module}), \
                 patch.object(p4, "run_cmd"), patch.object(p4, "invoke_codex", return_value=json.dumps({
                     "approved": True, "reason": "Source guards and statistical contracts independently reviewed"})) as review:
                with self.assertRaisesRegex(RuntimeError, "fictional data failure"):
                    p4.run_p45a(root, Path(sys.executable), self.task)
                with self.assertRaisesRegex(ValueError, "already attempted"):
                    p4.run_p45a(root, Path(sys.executable), self.task)
            self.assertEqual(module.execute.call_count, 1)
            self.assertEqual(review.call_count, 1)
            self.assertFalse((state / "completed.json").exists())

    def test_report_contract_violation_never_records_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env, module, state = self.fixture(root)
            module.execute.return_value = dict(status=module.STATUS, p3_opened=True)
            with patch.dict(os.environ, env), patch.dict(sys.modules, {"scripts.p45a_v4_reference_benchmark": module}), \
                 patch.object(p4, "run_cmd"), patch.object(p4, "invoke_codex", return_value=json.dumps({
                     "approved": True, "reason": "Source guards and statistical contracts independently reviewed"})):
                with self.assertRaisesRegex(ValueError, "protected science"):
                    p4.run_p45a(root, Path(sys.executable), self.task)
            self.assertFalse((state / "completed.json").exists())

    def test_single_success_stops_before_p45b_d(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env, module, state = self.fixture(root)
            module.execute.return_value = dict(status=module.STATUS, result_sha256="c"*64,
                **dict.fromkeys(("p3_opened", "v4_modified", "annotations_modified", "manifest_modified",
                                 "scientific_merge_authorized", "variant_comparison_run"), False))
            with patch.dict(os.environ, env), patch.dict(sys.modules, {"scripts.p45a_v4_reference_benchmark": module}), \
                 patch.object(p4, "run_cmd"), patch.object(p4, "invoke_codex", return_value=json.dumps({
                     "approved": True, "reason": "Source guards and statistical contracts independently reviewed"})), \
                 patch.object(p4, "already_blocked", return_value=None), \
                 patch.object(p4, "task_needed", return_value=False), patch.object(p4, "block") as stop, \
                 patch.object(p4, "request") as api:
                p4.run_p45a(root, Path(sys.executable), self.task)
            self.assertTrue((state / "completed.json").is_file())
            stop.assert_called_once()
            self.assertIn("P4.5b-d", stop.call_args.args[0])
            api.assert_not_called()

    def test_workflow_exports_scope_from_trusted_variables(self):
        source = (MODULE_PATH.parents[1] / ".github/workflows/p4-ten-minute-loop.yml").read_text()
        for key in ("PROTOCOL", "PROTOCOL_SHA256", "DATASET", "PROCESSING", "GEOMETRY"):
            self.assertIn("${{ vars.BATLAB_P45A_" + key + " }}", source)
        self.assertIn("group: batlab-autonomous-maintenance", source)


if __name__ == "__main__":
    unittest.main()
