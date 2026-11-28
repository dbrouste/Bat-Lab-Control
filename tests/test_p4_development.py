"""Synthetic durable-task, authorization, sandbox and cycle integration tests."""
import copy
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from control_queue.development import DevelopmentQueue, cycle_lock
from ai_quota.runtime import QuotaDeferred
from ai_quota.engine import Decision
from test_workflow_security import protected
from scripts import p4_technical as technical
from scripts import p4_authorization as authorization
from scripts.p4_source_worker import safe_environment, SourceWorker, IsolationUnavailable
from scripts.p4_source_worker import WorkerCommandFailed


class DurableTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.queue = DevelopmentQueue(self.root / "tasks.db")
        self.task = copy.deepcopy(technical.PREFLIGHT)
        self.queue.register(self.task)

    def test_restart_completion_no_replay_and_definition_drift(self):
        self.assertEqual(self.queue.claim(lambda t: True), self.task)
        self.queue.update(self.task["id"], "COMPLETED", evidence={"commit": "tested-sha"})
        restarted = DevelopmentQueue(self.root / "tasks.db")
        restarted.register(self.task)
        self.assertIsNone(restarted.claim(lambda t: True))
        self.assertEqual(restarted.get(self.task["id"])["evidence"]["commit"], "tested-sha")
        with self.assertRaises(ValueError):
            restarted.update(self.task["id"], "READY")
        changed = dict(self.task, priority=2)
        with self.assertRaisesRegex(ValueError, "drift"):
            restarted.register(changed)

    def test_dependencies_priority_and_unknown_permissions(self):
        next_task = dict(self.task, id="next", priority=200, dependencies=[self.task["id"]])
        self.queue.register(next_task)
        self.assertIsNone(self.queue.claim(lambda t: False))
        self.assertEqual(self.queue.claim(lambda t: True)["id"], self.task["id"])
        self.queue.update(self.task["id"], "COMPLETED")
        self.assertEqual(self.queue.claim(lambda t: True)["id"], "next")

    def test_quota_wait_and_renewal_are_temporary(self):
        self.queue.claim(lambda t: True, now=1)
        self.queue.update(self.task["id"], "WAITING_FOR_QUOTA", retry_at=100)
        restarted = DevelopmentQueue(self.root / "tasks.db")
        restarted.recover()
        self.assertIsNone(restarted.claim(lambda t: True, now=99))
        self.assertEqual(restarted.claim(lambda t: True, now=100)["id"], self.task["id"])

    def test_interrupted_worker_requires_descendant_verification(self):
        self.queue.claim(lambda t: True)
        self.queue.recover()
        self.assertEqual(self.queue.get(self.task["id"])["state"], "BLOCKED_HUMAN")
        self.assertIsNone(self.queue.claim(lambda t: True))

    def test_atomic_claim_across_connections(self):
        gate = threading.Barrier(2)
        results = []
        def worker():
            q = DevelopmentQueue(self.root / "tasks.db")
            gate.wait()
            results.append(q.claim(lambda t: True))
        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads: thread.start()
        for thread in threads: thread.join()
        self.assertEqual(sum(r is not None for r in results), 1)

    def test_kernel_lock_prevents_second_supervisor_and_releases(self):
        lock = self.root / "cycle.lock"
        with cycle_lock(lock) as first:
            self.assertTrue(first)
            with cycle_lock(lock) as second:
                self.assertFalse(second)
        with cycle_lock(lock) as third:
            self.assertTrue(third)


class AuthorizationEvidenceTests(unittest.TestCase):
    def test_missing_invalid_revoked_mutated_or_wrong_author(self):
        body = "fictional trusted human approval"
        valid = dict(number=124, state="open", body=body, user={"login": "dbrouste"})
        with patch.object(authorization, "APPROVAL_BODY_SHA256", hashlib.sha256(body.encode()).hexdigest()):
            self.assertTrue(authorization.verified_approval(valid))
            for issue in (None, {}, dict(valid, number=True), dict(valid, state="closed"),
                          dict(valid, user={"login": "github-actions[bot]"}), dict(valid, body=body + " revoked")):
                self.assertFalse(authorization.verified_approval(issue))

    def test_closed_global_blocker_never_grants_new_scope(self):
        for task in ("p45c", "p45d", "unknown", "p45a"):
            self.assertFalse(authorization.authorize(task, "source_development", approval_open=True,
                                                     scientific_blocked=False).allowed)


class SandboxTests(unittest.TestCase):
    def test_normalization_preserves_git_content_and_refuses_edits(self):
        from scripts.p4_normalize_source import normalize
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as tmp:
            root = Path(tmp)
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")
                   and k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
            def git(*args):
                result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, env=env)
                if result.returncode:
                    raise RuntimeError(result.stderr.decode(errors="replace"))
            git("init", "--quiet")
            git("config", "core.autocrlf", "false")
            source = root / "fixture.py"
            source.write_bytes(b"# fictional source\n")
            git("add", "fixture.py")
            git("-c", "user.name=synthetic", "-c", "user.email=synthetic@example.invalid", "commit", "--quiet", "-m", "fixture")
            source.write_bytes(b"# fictional source\r\n")
            normalize(root)
            self.assertEqual(source.read_bytes(), b"# fictional source\n")
            source.write_bytes(b"# changed source\r\n")
            with self.assertRaisesRegex(ValueError, "Git object"):
                normalize(root)

    def test_environment_is_allowlisted_and_no_home_config_or_secrets_inherited(self):
        with patch.dict(os.environ, {"AWS_ACCESS_KEY_ID": "secret", "SSH_AUTH_SOCK": "secret",
                                     "OPENAI_API_KEY": "secret", "GH_TOKEN": "secret",
                                     "PYTHONPATH": "secret", "SAFE_FLAG": "secret",
                                     "PATH": "secret", "CODEX_HOME": "secret"}):
            env = safe_environment(Path("fresh-home"), Path("temp"))
        self.assertNotIn("secret", env.values())
        self.assertEqual(env["CODEX_HOME"], "fresh-home")

    def test_worker_cannot_start_ai_before_probe(self):
        worker = object.__new__(SourceWorker)
        worker.verified = False
        with self.assertRaises(IsolationUnavailable):
            worker.generate("test", Path("unused"))

    def test_missing_test_completion_is_isolation_failure_not_repair(self):
        worker = object.__new__(SourceWorker)
        worker.repo = Path("fictional-source")
        worker.command = Mock(return_value="no structured completion")
        with self.assertRaises(IsolationUnavailable):
            worker.run_tests("fictional_test.py")
        worker.command.side_effect = WorkerCommandFailed("launcher unavailable")
        with self.assertRaises(IsolationUnavailable):
            worker.run_tests("fictional_test.py")

    def test_profile_has_no_broad_reads_or_legacy_sandbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            worker = object.__new__(SourceWorker)
            worker.home = Path(tmp)
            worker.repo = Path(tmp) / "source"
            worker.temp = worker.repo / ".worker-temp"
            worker.configure(review=True)
            import tomllib
            config = tomllib.loads((worker.home / "config.toml").read_text())
            self.assertNotIn("sandbox_mode", config)
            fs = config["permissions"]["p4-source"]["filesystem"]
            self.assertEqual(fs[":root"], "deny")
            self.assertEqual(fs[str(worker.repo)], "read")
            self.assertFalse(config["permissions"]["p4-source"]["network"]["enabled"])


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name)
        self.api = SimpleNamespace(__file__=str(self.state / "source/scripts/controller.py"), OWNER_REPO="fictional/controller",
                                  request=Mock(), git=Mock(return_value="base"), run_cmd=Mock(),
                                  assert_only_expected_new_files=Mock(),
                                  require_approved_scientific_review=Mock(), codex_env=lambda: {})
        self.env = patch.dict(os.environ, BATLAB_CONTROL_STATE_DIR=str(self.state), BATLAB_QUOTA_MODE="active",
                              GH_P4_POLICY_READ_TOKEN="fictional-policy-token")
        self.env.start()
        self.addCleanup(self.env.stop)

    def row(self):
        return DevelopmentQueue(self.state / "development.sqlite3").get(technical.PREFLIGHT["id"])

    def ready_now(self):
        DevelopmentQueue(self.state / "development.sqlite3").update(technical.PREFLIGHT["id"], "READY")

    def test_revoked_approval_and_idle_never_collect_quota_or_launch_worker(self):
        with patch.object(technical, "approval", return_value=False), patch.object(technical, "SourceWorker") as worker, \
             patch.object(technical, "admission") as quota:
            technical.run_cycle(self.api)
        worker.assert_not_called()
        quota.assert_not_called()

    def test_revocation_between_claim_and_action_prevents_ai(self):
        fake = Mock()
        fake.temp = self.state / "unused-worker-temp"
        with patch.object(technical, "approval", side_effect=[True, True, True, False]), \
             patch.object(technical, "SourceWorker", return_value=fake), \
             patch.object(technical, "admission") as quota:
            with self.assertRaisesRegex(technical.DeploymentBlocked, "revoked"):
                technical.run_cycle(self.api)
        self.assertEqual(self.row()["state"], "BLOCKED_HUMAN")
        fake.generate.assert_not_called()
        quota.assert_not_called()

    def test_unknown_quota_wait_resumes_without_existing_directory_block(self):
        fake = Mock()
        fake.temp = self.state / "fake-temp"
        fake.temp.mkdir()
        fake.clean_temp.side_effect = lambda: fake.temp.rmdir()
        fake.generate.side_effect = AssertionError("AI must not start")
        deferred = QuotaDeferred(Decision(False, "UNKNOWN", "unknown real telemetry", retry_at=1))
        with patch.object(technical, "approval", return_value=True), \
             patch.object(technical, "SourceWorker", return_value=fake), \
             patch.object(technical, "admission", side_effect=deferred):
            technical.run_cycle(self.api)
            self.assertEqual(self.row()["state"], "WAITING_FOR_QUOTA")
            self.assertFalse(fake.temp.exists())
            self.ready_now()
            technical.run_cycle(self.api)
            self.assertEqual(self.row()["state"], "WAITING_FOR_QUOTA")
        fake.generate.assert_not_called()

    def test_missing_isolation_is_temporary_and_no_ai(self):
        with patch.object(technical, "approval", return_value=True), \
             patch.object(technical, "SourceWorker", side_effect=IsolationUnavailable("fictional unavailable")), \
             patch.object(technical, "admission") as quota:
            technical.run_cycle(self.api)
        self.assertEqual(self.row()["state"], "WAITING_FOR_RUNNER")
        quota.assert_not_called()

    def test_publication_wait_does_not_generate_or_admit_ai(self):
        queue = DevelopmentQueue(self.state / "development.sqlite3")
        queue.register(technical.PREFLIGHT)
        queue.update(technical.PREFLIGHT["id"], "WAITING_FOR_RUNNER", evidence={"pr": 9, "commit": "tested"})
        self.api.request.side_effect = [dict(head={"sha": "tested"}, state="open"), {"check_runs": []}]
        with patch.object(technical, "approval", return_value=True), patch.object(technical, "SourceWorker") as worker, \
             patch.object(technical, "admission") as quota:
            technical.run_cycle(self.api)
        self.assertEqual(self.row()["state"], "WAITING_FOR_RUNNER")
        worker.assert_not_called()
        quota.assert_not_called()

    def test_bootstrap_never_merges_an_existing_pr(self):
        queue = DevelopmentQueue(self.state / "development.sqlite3")
        queue.register(technical.PREFLIGHT)
        queue.update(technical.PREFLIGHT["id"], "WAITING_FOR_RUNNER", evidence={"pr": 9, "commit": "tested"})
        with patch.object(technical, "approval", return_value=True), \
             patch.object(technical, "finish_publication") as publication:
            technical.run_cycle(self.api, publish_enabled=False)
        publication.assert_not_called()
        self.assertEqual(self.row()["state"], "WAITING_FOR_RUNNER")

    def test_exact_commit_mismatch_prevents_merge(self):
        queue = Mock()
        self.api.request.return_value = dict(head={"sha": "changed"})
        with self.assertRaisesRegex(ValueError, "head"):
            technical.finish_publication(self.api, queue, technical.PREFLIGHT, {"pr": 9, "commit": "tested"})
        self.assertTrue(all(call.args[0] == "GET" for call in self.api.request.call_args_list))

    def test_bootstrap_reconciliation_requires_real_merge_identical_bytes_and_strict_policy(self):
        import base64
        root=self.state/'integrated'
        for key in ('script','test'):
            path=root/technical.PREFLIGHT[key];path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(b'# fictional independently reviewed source\n')
        evidence={'patch_sha256':technical.patch_digest(root,technical.PREFLIGHT)}
        queue=Mock()
        self.api.request.return_value={'merged':False}
        technical.reconcile_parent(self.api,queue,technical.PREFLIGHT,root,evidence)
        self.assertEqual(queue.update.call_args.args[1],'WAITING_FOR_RUNNER')
        queue.reset_mock()
        parent=dict(merged=True,base={'ref':'main'},head={'repo':{'full_name':self.api.OWNER_REPO}},merge_commit_sha='merged')
        encoded=base64.b64encode(b'# fictional independently reviewed source\n').decode()
        self.api.request.side_effect=[parent,protected(),{'commit':{'sha':'corrective-merge'}},{'status':'ahead'},
            {'encoding':'base64','content':encoded},{'encoding':'base64','content':encoded}]
        with patch.object(technical,'approval',return_value=True):
            technical.reconcile_parent(self.api,queue,technical.PREFLIGHT,root,evidence)
        self.assertEqual(queue.update.call_args.args[1],'COMPLETED')
        self.assertEqual(queue.update.call_args.kwargs['evidence']['merge_commit'],'corrective-merge')
        queue.reset_mock()
        self.api.request.side_effect=[parent,protected(),{'commit':{'sha':'corrective-merge'}},{'status':'ahead'},{'encoding':'base64','content':'Zm9yZ2Vk'}]
        with self.assertRaisesRegex(technical.DeploymentBlocked,'bytes'):
            technical.reconcile_parent(self.api,queue,technical.PREFLIGHT,root,evidence)
        queue.update.assert_not_called()

    def test_missing_policy_permission_is_human_block_and_never_merge(self):
        queue = DevelopmentQueue(self.state / "development.sqlite3")
        queue.register(technical.PREFLIGHT)
        queue.update(technical.PREFLIGHT["id"], "WAITING_FOR_RUNNER",
                     evidence={"pr": 9, "commit": "tested", "base": "base"})
        self.api.request.side_effect = [dict(head={"sha": "tested"}, state="open"),
            {"check_runs": [dict(name=n, app={"slug": "github-actions"},
                                 status="completed", conclusion="success") for n in technical.REQUIRED_CHECKS]},
            {"commit": {"sha": "base"}}]
        with patch.dict(os.environ, GH_P4_POLICY_READ_TOKEN=""), \
             patch.object(technical, "approval", return_value=True):
            with self.assertRaisesRegex(technical.DeploymentBlocked, "Administration read"):
                technical.run_cycle(self.api)
        self.assertEqual(self.row()["state"], "BLOCKED_HUMAN")
        self.assertIn("Administration read", self.row()["last_error"])
        self.assertTrue(all(call.args[0] == "GET" for call in self.api.request.call_args_list))

    def test_github_permission_refusal_is_not_an_infinite_temporary_wait(self):
        import urllib.error
        queue = DevelopmentQueue(self.state / "development.sqlite3")
        queue.register(technical.PREFLIGHT)
        queue.update(technical.PREFLIGHT["id"], "WAITING_FOR_RUNNER", evidence={"pr": 9, "commit": "tested"})
        self.api.request.side_effect = urllib.error.HTTPError("fictional", 403, "forbidden", {}, None)
        with patch.object(technical, "approval", return_value=True):
            with self.assertRaises(urllib.error.HTTPError):
                technical.run_cycle(self.api)
        self.assertEqual(self.row()["state"], "BLOCKED_HUMAN")
        self.assertIn("403", self.row()["last_error"])

    def test_known_pr_transient_polling_error_remains_recoverable(self):
        import urllib.error
        queue = DevelopmentQueue(self.state / "development.sqlite3")
        queue.register(technical.PREFLIGHT)
        queue.update(technical.PREFLIGHT["id"], "WAITING_FOR_RUNNER",
                     evidence={"pr": 9, "commit": "tested", "stage": "publish"})
        self.api.request.side_effect = urllib.error.URLError("fictional outage")
        with patch.object(technical, "approval", return_value=True):
            technical.run_cycle(self.api)
        self.assertEqual(self.row()["state"], "WAITING_FOR_RUNNER")

    def test_successful_mock_cycle_then_ci_merge_and_no_replay(self):
        generated = []
        test_calls = []
        class FakeWorker:
            def __init__(worker, repo, directory):
                worker.repo, worker.directory = repo, directory
                worker.directory.mkdir()
                worker.temp = repo / ".worker-temp"
                worker.temp.mkdir(parents=True)
                worker.tests = []
            def probe(worker, **kwargs): pass
            def generate(worker, prompt, output, **kwargs):
                if kwargs.get("review"):
                    return json.dumps({"approved": True, "reason": "fictional independent source review passed"})
                generated.append(prompt)
                for name in (technical.PREFLIGHT["script"], technical.PREFLIGHT["test"]):
                    p = worker.repo / name
                    p.parent.mkdir(exist_ok=True)
                    p.write_text("# fictional generated source\n")
                return "fictional generation"
            def clean_temp(worker): worker.temp.rmdir()
            def close(worker): pass
            def run_tests(worker, pattern):
                worker.tests.append(pattern)
                test_calls.append(pattern)
                if len(test_calls) == 1:
                    raise WorkerCommandFailed("controlled fictional test failure")
                return dict(tests=8, failures=0, errors=0, skipped=0)
        turns = []
        @contextmanager
        def admitted(task):
            turns.append(task)
            if task.endswith(":review") and sum(t.endswith(":review") for t in turns) == 1:
                raise QuotaDeferred(Decision(False, "RESERVE", "simulated quota wait", retry_at=1))
            yield
        published = dict(pr=9, commit="tested", pr_url="fictional/pr/9", base="base")
        self.api.git.return_value = "base"
        with patch.object(technical, "approval", return_value=True), \
             patch.object(technical, "SourceWorker", FakeWorker), \
             patch.object(technical, "admission", admitted), \
             patch.object(technical, "check_patch", return_value="digest"), \
             patch.object(technical, "publish", return_value=published) as publication:
            technical.run_cycle(self.api)
            self.assertEqual(self.row()["state"], "WAITING_FOR_QUOTA")
            self.assertEqual(self.row()["evidence"]["repairs"], 1)
            publication.assert_not_called()
            self.ready_now()
            technical.run_cycle(self.api)
            self.assertEqual(self.row()["state"], "WAITING_FOR_RUNNER")
            self.assertEqual(len(generated), 2)  # initial generation + one repair; no quota replay
            publication.assert_called_once()
            self.ready_now()
            self.api.request.side_effect = [
                dict(head={"sha": "tested"}, state="open"),
                {"check_runs": [dict(name=n, app={"slug": "github-actions"},
                                     status="completed", conclusion="success") for n in technical.REQUIRED_CHECKS]},
                {"commit": {"sha": "base"}},
                protected(),
                dict(merged=True, sha="merged")]
            technical.run_cycle(self.api)
            self.assertEqual(self.row()["state"], "COMPLETED")
            technical.run_cycle(self.api)
            publication.assert_called_once()
