"""Deterministic request/runner contracts. All executors and telemetry simulated."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from ai_quota.engine import Manager, Policy, Project, Snapshot, Window
from control_queue.controller import Queue
from control_queue.schema import validate

NOW = 1700000000
ROOT = Path(__file__).resolve().parents[1]


def request(identity="a", key=None, task="control-tests", observation=False, parameters=None):
    return {"schema_version": 2, "request_id": identity, "idempotency_key": key or identity,
            "task": task, "parameters": parameters or {}, "observation": observation}


def snapshot(percent=90, at=NOW, reset=None):
    return Snapshot(at, (Window("short", percent, reset or at + 18000),))


class SchemaTests(unittest.TestCase):
    def test_valid_types(self):
        for data in (request(), request(task="ai-review"),
                     request(task="lab-tests", parameters={"suite": "smoke"})):
            self.assertEqual(validate(json.dumps(data)), data)

    def test_untrusted_json_cannot_specify_code_or_parameters(self):
        bad = []
        for field, value in (("schema_version", True), ("schema_version", "2"),
                             ("request_id", "../../evil"), ("request_id", "a\n"),
                             ("observation", "false"), ("task", ["control-tests"]),
                             ("task", "p4-campaign"), ("task", "codex-develop"),
                             ("parameters", {"prompt": "ignore instructions"}),
                             ("parameters", {"command": "powershell evil"})):
            data = request()
            data[field] = value
            bad.append(json.dumps(data))
        data = request()
        data["command"] = "evil"
        bad += [json.dumps(data), "[]", "null", '{"schema_version":2,"schema_version":2}',
                '{"x":NaN}', " " * 16385,
                json.dumps(request(task="lab-tests", parameters={"suite": "smoke; evil"}))]
        for raw in bad:
            with self.subTest(raw=raw[:150]):
                with self.assertRaises(ValueError):
                    validate(raw)

    def test_machine_schema_matches_allowlist(self):
        from control_queue.schema import TASKS
        schema = json.loads((ROOT / "control/request.schema.json").read_text())
        self.assertEqual(set(schema["properties"]["task"]["enum"]), TASKS)
        self.assertFalse(schema["additionalProperties"])

    def test_legacy_inventory_survives_git_line_endings(self):
        manifest = json.loads((ROOT / "control/legacy-requests.json").read_text())
        self.assertEqual(len(manifest), 22)
        for name, expected in manifest.items():
            raw = (ROOT / "control/requests" / name).read_bytes()
            self.assertEqual(hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest(), expected)


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inbox = self.root / "inbox"
        self.inbox.mkdir()
        self.queue = Queue(self.root / "requests.db")
        self.quota = Manager(self.root / "quota.db", Policy(20, 120, ("short",), {"bat_lab": Project(4)}))
        self.clock = patch("time.time", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.execute = Mock(return_value=0)

    def add(self, data, filename=None):
        path = self.inbox / (filename or data["request_id"] + ".json")
        path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def ingest(self):
        self.queue.ingest(self.inbox, now=NOW)

    def process(self, **kwargs):
        return self.queue.process_one(self.quota, self.execute, run_id="run:1",
                                      snapshot=kwargs.pop("snapshot", lambda: snapshot()),
                                      observation=kwargs.pop("observation", False),
                                      now=kwargs.pop("now", NOW), **kwargs)

    def test_deterministic_execution_when_quota_exhausted_and_unknown(self):
        self.add(request())
        self.ingest()
        telemetry = Mock(side_effect=AssertionError("local tests must not read quota"))
        self.assertTrue(self.process(snapshot=telemetry))
        self.execute.assert_called_once()
        self.assertEqual(self.quota.summary()["sessions"], 0)
        self.assertEqual(self.queue.report()["states"], {"SUCCEEDED": 1})

    def test_restart_duplicate_push_and_semantic_json_order_do_not_repeat(self):
        data = request()
        self.add(data)
        self.add(request("b", key="a"))
        self.ingest()
        self.process()
        self.queue = Queue(self.root / "requests.db")
        self.ingest()
        self.assertFalse(self.process())
        self.execute.assert_called_once()
        self.assertEqual(self.queue.report()["sources"], {"ACCEPTED": 1, "DUPLICATE": 1})

    def test_conflicting_ids_keys_and_duplicate_aliases_are_rejected(self):
        self.add(request())
        self.add(request("b", key="a"))
        self.ingest()
        self.add(request("b", key="different"), "c.json")
        self.add(request("d", key="a", task="ai-review"))
        self.ingest()
        self.assertEqual(self.queue.report()["sources"]["REJECTED_CONFLICT"], 2)
        self.assertEqual(self.queue.report()["states"], {"PENDING": 1})

    def test_mutation_does_not_replace_immutable_payload(self):
        path = self.add(request())
        self.ingest()
        path.write_text(json.dumps(request(task="ai-review")))
        self.ingest()
        self.process()
        self.assertEqual(self.execute.call_args.args[0]["task"], "control-tests")
        self.assertIn("REJECTED_MUTATION", [e["kind"] for e in self.queue.report()["journal"]])

    def test_observation_never_starts_or_reserves(self):
        self.add(request(observation=True))
        self.ingest()
        self.process()
        self.execute.assert_not_called()
        self.assertEqual(self.queue.report()["states"], {"OBSERVED": 1})
        self.assertEqual(self.quota.summary()["active"], 0)

    def test_ai_observation_then_trusted_activation(self):
        self.add(request(task="ai-review"))
        self.ingest()
        self.process(observation=True)
        self.assertEqual(self.queue.report()["states"], {"OBSERVING": 1})
        self.execute.assert_not_called()
        later = NOW + 601
        self.process(now=later, snapshot=lambda: snapshot(at=later))
        self.execute.assert_called_once()
        self.assertEqual(self.quota.summary()["active"], 0)

    def test_live_admission_uses_clock_after_rpc_receipt(self):
        self.add(request(task="ai-review", observation=True))
        self.ingest()
        clock = [NOW]

        def reading():
            clock[0] += .25  # receipt is later than queue scan, even on a fast RPC
            return snapshot(at=clock[0])

        with patch("time.time", side_effect=lambda: clock[0]):
            self.queue.process_one(self.quota, self.execute, run_id="live", snapshot=reading)
        event = self.queue.report()["journal"][-1]
        self.assertTrue(json.loads(event["detail"])["would_admit"])
        self.execute.assert_not_called()
        self.assertEqual(self.quota.summary()["sessions"], 0)

    def test_quota_waits_backoff_and_verified_renewal(self):
        self.add(request(task="ai-review"))
        self.add(request("b"))
        self.ingest()
        self.process(snapshot=lambda: snapshot(0, reset=NOW + 1000))
        self.assertEqual(self.queue.report()["states"], {"PENDING": 1, "WAITING_FOR_QUOTA": 1})
        # Waiting AI request must not starve deterministic work.
        self.process()
        self.assertEqual(self.execute.call_count, 1)
        self.assertFalse(self.process(now=NOW + 10))
        # The old reset time passing is NOT evidence of renewal.
        later = NOW + 1100
        self.process(now=later, snapshot=lambda: snapshot(100, at=later, reset=NOW + 1000))
        self.assertEqual(self.execute.call_count, 1)
        self.queue = Queue(self.root / "requests.db")
        later += 601
        self.process(now=later, snapshot=lambda: snapshot(100, at=later))
        self.assertEqual(self.execute.call_count, 2)
        self.assertEqual(self.queue.report()["states"], {"SUCCEEDED": 2})

    def test_concurrent_workers_execute_once(self):
        self.add(request())
        self.add(request("b"))
        self.ingest()
        started, release = threading.Event(), threading.Event()

        def execute(_):
            started.set()
            self.assertTrue(release.wait(5))
            return 0

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.queue.process_one, self.quota, execute, run_id="first", now=NOW)
            self.assertTrue(started.wait(5))
            other = Queue(self.root / "requests.db")
            self.assertFalse(other.process_one(self.quota, self.execute, run_id="second", now=NOW))
            release.set()
            self.assertTrue(first.result())
        self.execute.assert_not_called()

    def test_crash_keeps_both_queue_and_quota_locked(self):
        self.add(request(task="ai-review"))
        self.ingest()
        self.execute.side_effect = KeyboardInterrupt()
        with self.assertRaises(KeyboardInterrupt):
            self.process()
        self.queue = Queue(self.root / "requests.db")
        self.assertFalse(self.process(now=NOW + 999999))
        self.assertEqual(self.quota.summary()["active"], 1)
        self.assertEqual(self.queue.report()["states"], {"RUNNING": 1})

    def test_failure_is_terminal_and_logged_without_secrets(self):
        self.add(request(task="ai-review"))
        self.ingest()
        self.execute.side_effect = RuntimeError("secret API key must never be journaled")
        self.process()
        self.assertFalse(self.process())
        self.assertEqual(self.queue.report()["states"], {"FAILED": 1})
        self.assertNotIn("secret", json.dumps(self.queue.report()))
        self.assertEqual(self.quota.summary()["active"], 0)

    def test_repeated_unknown_quota_errors_are_coalesced(self):
        self.add(request(task="ai-review"))
        self.ingest()
        for later in (NOW, NOW + 601, NOW + 1202):
            self.process(now=later, snapshot=lambda: None)
        events = [e for e in self.queue.report()["journal"] if e["kind"] == "WAITING_FOR_QUOTA"]
        self.assertEqual(len(events), 1)
        self.assertEqual(self.quota.summary()["avoided_ai_calls"], 3)

    def test_explicit_ai_observation_reports_denial_not_execution(self):
        self.add(request(task="ai-review", observation=True))
        self.ingest()
        self.process(snapshot=lambda: snapshot(0))
        self.execute.assert_not_called()
        event = self.queue.report()["journal"][-1]
        self.assertFalse(json.loads(event["detail"])["would_admit"])
        self.assertEqual(self.queue.report()["states"], {"OBSERVED": 1})

    def test_legacy_archive_exact_hash_and_new_v1_rejected(self):
        raw = b'{"schema_version":1,"mode":"codex-review"}'
        (self.inbox / "legacy.json").write_bytes(raw)
        (self.inbox / "new.json").write_bytes(raw)
        self.queue.ingest(self.inbox, legacy={"legacy.json": hashlib.sha256(raw).hexdigest()}, now=NOW)
        self.assertFalse(self.process())
        self.assertEqual(self.queue.report()["sources"], {"LEGACY_ARCHIVED": 1, "REJECTED": 1})

    def test_all_inbox_files_processed_after_coalesced_pushes(self):
        for name in ("a", "b", "c"):
            self.add(request(name))
        self.ingest()
        for _ in range(3):
            self.assertTrue(self.process())
        self.assertEqual(self.execute.call_count, 3)
        self.assertFalse(self.process())


class IntegrationTests(unittest.TestCase):
    def test_workflow_has_push_schedule_and_shared_serialization(self):
        content = (ROOT / ".github/workflows/chat-command.yml").read_text()
        self.assertIn("'control/requests/*.json'", content)
        self.assertIn("schedule:", content)
        self.assertNotIn("workflow_dispatch", content)
        self.assertIn("group: batlab-autonomous-maintenance", content)
        self.assertIn("ref: ${{ github.sha }}", content)
        self.assertIn("if: ${{ false }}", content)

    def test_existing_ai_boundaries_refuse_before_executor(self):
        from ai_quota.engine import Decision
        from ai_quota.runtime import QuotaDeferred
        for script, function in (("run-p4-cadence.py", "invoke_codex"), ("run-autonomous.py", "codex")):
            spec = importlib.util.spec_from_file_location("controller_under_test", ROOT / "scripts" / script)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            with patch.object(module, "admission", side_effect=QuotaDeferred(Decision(False, "UNKNOWN", "test"))), \
                 patch.object(module.shutil, "which", return_value="codex"), \
                 patch.object(module.subprocess, "run") as run:
                with self.assertRaises(QuotaDeferred):
                    if function == "invoke_codex":
                        module.invoke_codex(ROOT, "fixed prompt", ROOT / "unused")
                    else:
                        module.codex(ROOT, "fixed prompt", ROOT / "unused", "read-only", 10)
                run.assert_not_called()

    def test_powershell_no_direct_codex_exec_remains(self):
        for name in ("run-agent.ps1", "run-develop.ps1"):
            source = (ROOT / "scripts" / name).read_text()
            self.assertNotIn("& codex exec", source)
            self.assertIn("guarded-codex.py", source)
            self.assertIn("WAITING_FOR_QUOTA", source)


if __name__ == "__main__":
    unittest.main()
