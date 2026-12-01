"""Synthetic FT-D01 contracts using the real SQLite queue, OS lock and quota manager."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import base64
import hashlib
import sys
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import tomllib
import unittest
from unittest.mock import patch

from ai_quota.engine import Manager, Policy, Snapshot, Window
from control_queue.development import DevelopmentQueue, cycle_lock
from scripts.p4_source_worker import IsolationUnavailable, WorkerCommandFailed
from scripts.p5_ft_d01 import run_cycle
from scripts.p5_ft_d01_api import EvidenceWorker, HttpFailure, LiveAPI, runner_available
from scripts.p5_ft_d01_scope import (
    BRANCH, DEFINITION, ISSUES, TARGET, Refused, inventory, issue_matches, validate_request,
)

BASE, UPSTREAM, HEAD, MERGE = ("a" * 40, "b" * 40, "c" * 40, "d" * 40)
REPAIRED = "e" * 40
ROOT = Path(__file__).resolve().parents[1]
# Exact source-only fixture for hosted checkouts without the review bundle.
TARGET_WORKFLOW = b'''name: Python DSP tests
# Run DSP CI only on demand to conserve GitHub Actions minutes.
on:
  workflow_dispatch: {}

# Cancel superseded runs when several commits land on the same branch.
concurrency:
  group: python-dsp-${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}
  cancel-in-progress: true

jobs:
  test:
    runs-on: ubuntu-24.04
    timeout-minutes: 20
    strategy:
      fail-fast: false
      matrix:
        # Full validation on both supported Python versions when manually invoked.
        python-version: ["3.11", "3.12"]
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: ${{ matrix.python-version }}
          cache: pip
          cache-dependency-path: requirements.txt
      - name: Install headless Qt runtime
        run: sudo apt-get update && sudo apt-get install -y libegl1 xvfb xauth libxcb-cursor0 libxkbcommon-x11-0 libxcb-xinerama0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-randr0 libxcb-shape0 libxcb-xfixes0 libxcb-xkb1 libxcb-render0 libxcb-sync1 libxcb-shm0 libx11-xcb1 libxcb1 libopengl0
      - name: Install DSP dependencies
        run: |
          python -m pip install --upgrade pip
          pip install -r requirements.txt
          pip install 'pytest>=8,<10'
          # PySide6 6.12.0 crashes while constructing pyqtgraph.PlotWidget on Linux CI.
          # Keep the runtime dependency unchanged until the Qt regression is isolated.
          pip install 'PySide6==6.10.2' 'PySide6-Addons==6.10.2'
      - name: Verify IQ amplitude, export, and morphology independently
        run: |
          python -m unittest discover -s tests -p 'test_iq_amplitude_export.py' -v
          python -m unittest discover -s tests -p 'test_amplitude*.py' -v
          python -m unittest discover -s tests -p 'test_wav_amplitude.py' -v
          python -m unittest discover -s tests -p 'test_legacy_features.py' -v
          python -m unittest discover -s tests -p 'test_morphology_features.py' -v
          python -m unittest discover -s tests -p 'test_annotation_features_validation.py' -v
      - name: Verify Reassignment-v2 modelling speed and multiprocessing
        if: github.ref == 'refs/heads/Reassignment-v2'
        env:
          QT_QPA_PLATFORM: offscreen
        run: |
          python -m pytest -q tests/test_fast_ridge_simplification.py tests/test_ridge_worker_units.py tests/test_ridge_multiprocessing.py tests/test_ridge_stitching.py tests/test_chirp_groups.py
      - name: Run pytest-based DSP regression cases
        env:
          QT_QPA_PLATFORM: xcb
        run: |
          xvfb-run -a python -m pytest -q tests/test_adaptive_overlap.py tests/test_spectral_subtraction.py tests/test_spectrogram_zoom_edges.py
      - name: Verify manual chirp stacking filters and spectrogram
        env:
          QT_QPA_PLATFORM: xcb
        run: |
          xvfb-run -a python -m pytest -q tests/test_chirp_stack.py tests/test_chirp_stack_filters.py tests/test_chirp_stack_directory.py
      - name: Diagnose Qt XCB shared-library dependencies
        run: |
          QT_XCB_PLUGIN="$(python -c 'from PySide6.QtCore import QLibraryInfo; from pathlib import Path; print(Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)) / "platforms" / "libqxcb.so")')"
          echo "Qt XCB plugin: $QT_XCB_PLUGIN"
          ldd "$QT_XCB_PLUGIN"
          if ldd "$QT_XCB_PLUGIN" | grep -q 'not found'; then
            echo "::error::Qt XCB platform plugin has missing shared-library dependencies"
            exit 1
          fi
      - name: Verify Qt XCB platform startup
        env:
          QT_QPA_PLATFORM: xcb
          QT_DEBUG_PLUGINS: '1'
        run: xvfb-run -a python -c 'from PySide6.QtWidgets import QApplication; from PySide6.QtGui import QGuiApplication; app = QApplication([]); print("Qt platform:", QGuiApplication.platformName())'
      - name: Verify pyqtgraph PlotWidget startup
        env:
          QT_QPA_PLATFORM: xcb
        run: xvfb-run -a python -X faulthandler -c 'from PySide6.QtWidgets import QApplication; import pyqtgraph as pg; app = QApplication([]); widget = pg.PlotWidget(); print("PlotWidget initialized"); widget.close()'
      - name: Run tests
        env:
          QT_QPA_PLATFORM: xcb
        run: |
          # Qt UI tests run in their own separate Python process to avoid
          # PySide6/shiboken native crashes when mixed with DSP tests.
          xvfb-run -a python -X faulthandler - <<'PY'
          import unittest

          def without_compact_ui(suite):
              result = unittest.TestSuite()
              for item in suite:
                  if isinstance(item, unittest.TestSuite):
                      subset = without_compact_ui(item)
                      if subset.countTestCases():
                          result.addTest(subset)
                  elif not item.id().startswith("test_ui_compact."):
                      result.addTest(item)
              return result

          all_tests = unittest.defaultTestLoader.discover("tests", pattern="test_*.py")
          dsp_tests = without_compact_ui(all_tests)
          print(f"Running {dsp_tests.countTestCases()} DSP / non-compact-UI tests")
          result = unittest.TextTestRunner(verbosity=2).run(dsp_tests)
          raise SystemExit(0 if result.wasSuccessful() else 1)
          PY
      - name: Run UI tests in isolation
        env:
          QT_QPA_PLATFORM: xcb
        run: xvfb-run -a python -X faulthandler -m unittest discover -s tests -p 'test_ui_compact.py' -v
'''

def git_blob(data):
    return {"sha": hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest(),
            "encoding": "base64", "size": len(data), "content": base64.b64encode(data).decode()}



class Worker:
    def __init__(self, api, path):
        self.path = path
        self.api = api
        (path / ".worker-temp").mkdir()

    def probe(self, *, review=False):
        if self.api.isolation_failure == ("read" if review else "write"):
            raise IsolationUnavailable("synthetic probe refusal")

    def generate(self, prompt, output, *, review=False):
        self.api.calls.append("review" if review else "generate")
        if self.api.timeout:
            raise subprocess.TimeoutExpired("synthetic child", 1)
        if review:
            if self.api.drift is True:
                (self.path / "main.py").write_text("unauthorized change", encoding="utf-8")
            return '{"approved":true,"reason":"synthetic approval"}'
        for path in (
            "bat_analyser/tracker_evidence.py", "bat_analyser/window.py",
            "tests/test_tracker_evidence.py", "tests/test_tracker_evidence_ui.py",
        ):
            content = "# synthetic workflow state fixture"
            target = self.path / path
            target.parent.mkdir(exist_ok=True)
            target.write_text(content + f"\n# attempt {len(self.api.calls)}\n", encoding="utf-8")
        assert not (self.path / "upstream").exists()
        if self.api.drift == "generation":
            (self.path.parent / "upstream/bat_analysis/reassignment_tracking.py").write_text(
                "unauthorized change", encoding="utf-8")
        return "synthetic output"

    def close(self):
        if self.api.drift == "after_review" and (self.path / "ft-d01-review.patch").exists():
            sibling = self.path.parent / "upstream/bat_analysis/reassignment_tracking.py"
            sibling.write_text("unauthorized change", encoding="utf-8")

    def run_tests(self, pattern):
        return {"tests": 4, "failures": int(self.api.test_failure), "skipped": 0, "errors": 0}


class API:
    def __init__(self, state):
        self.path = state
        policy = Policy.from_toml(Path(__file__).resolve().parents[1] / "ai_quota/example.toml")
        self.manager = Manager(state / "quota.sqlite3", replace(policy, overdrive_until=0))
        self.calls = []
        self.head = self.number = None
        self.isolation_failure = self.drift = self.timeout = self.test_failure = False
        self.lost_pr = self.merged_flag = False
        self.base_sha, self.ci_result, self.policy_flag = BASE, "passed", True
        self.percent = 98
        self.reads = 0
        self.runner_error = None

    def state(self):
        return self.path

    def quota(self):
        return self.manager

    def snapshot(self):
        self.reads += 1
        now = time.time()
        if self.percent is None:
            return None
        return Snapshot(now, tuple(Window(name, self.percent, now + 1000)
                                   for name in self.manager.policy.required_windows))

    def quota_active(self):
        return True

    def authorize(self):
        pass

    def runner(self):
        if self.runner_error:
            raise self.runner_error

    def worker(self, path, directory):
        return Worker(self, path)

    def base(self):
        return self.base_sha

    def source(self):
        return BASE, UPSTREAM, {"main.py": b"x = 1\n", "requirements.txt": b"",
                                 "bat_analyser/window.py": b"x = 2\n",
                                 "upstream/bat_analysis/reassignment_tracking.py":
                                     b"# synthetic pinned tracker fixture"}

    def ref_target(self):
        return self.head, self.number

    def prepare_commit(self, base, parent, files):
        self.calls.append("prepare")
        return HEAD

    def confirm_content(self, head, base, patch, parent=None):
        assert head in (HEAD, REPAIRED) and base == BASE and len(patch) == 4

    def publish_ref(self, head):
        self.calls.append("push")
        self.head = head

    def advance_ref(self, old, additions, deletions):
        assert old == self.head and len(additions) == 4 and not deletions
        self.calls.append("advance")
        self.head = REPAIRED
        return self.head

    def pull(self, number):
        return {"number": number, "head": {"sha": self.head}, "state": "open",
                "merged": self.merged_flag, "merge_commit_sha": MERGE}

    def open_pr(self):
        self.calls.append("PR")
        self.number = 42
        if self.lost_pr:
            raise HttpFailure(0)
        return self.pull(self.number)

    def dispatch(self):
        self.calls.append("dispatch")

    def comment(self, text):
        self.calls.append("comment")

    def ci(self, head, dispatch):
        assert head == self.head
        return self.ci_result, [23], [{"head_sha": head, "name": "DSP", "status": "completed",
                                       "conclusion": "success", "app": {"id": 15368}}], []

    def policy(self):
        return ({"DSP"}, 1) if self.policy_flag else None

    def approvals(self, number, head):
        return 1

    def merge(self, number, head):
        self.calls.append("merge")
        self.merged_flag = True

    def merged(self, pr, base, patch):
        return pr["merged"] and base == BASE and len(patch) == 4


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.api = API(self.path)
        self.queue = DevelopmentQueue(self.path / "development.sqlite3")
        self.quota_output = patch("ai_quota.runtime.emit")
        self.quota_output.start()
        self.addCleanup(self.quota_output.stop)

    def record(self):
        return self.queue.get("FT-D01")

    def cycle(self):
        # These tests cover queue/review/publication. The child oracle has its
        # own end-to-end subprocess regressions in test_p5_ft_d01_acceptance.
        from scripts.p5_ft_d01_acceptance import digest, RECEIPT_VERSION

        def approved(worker, source, snapshot, *, authorize):
            authorize()
            return {"version": RECEIPT_VERSION, "snapshot": digest(snapshot),
                    "reference": "a" * 64, "native": "b" * 64}

        with patch("scripts.p5_ft_d01.accept", side_effect=approved):
            return run_cycle(self.api)

    def due(self):
        record = self.record()
        self.queue.update("FT-D01", record["state"], retry_at=0)

    def test_public_request_and_issue_contract(self):
        self.assertEqual(validate_request({"task": "FT-D01"}), {"task": "FT-D01"})
        for value in (None, [], "FT-D01", {"task": True}, {"task": "P4"},
                      {"task": "FT-D01", "prompt": "anything"},
                      {"task": "FT-D01", "path": "../"}, {"task": "FT-D01", "command": "run"}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_request(value)
        _, number, digest = ISSUES[0]
        issue = {"number": number, "state": "open", "user": {"login": "dbrouste"}, "body": "edit"}
        self.assertFalse(issue_matches(issue, number, digest))
        from scripts.p5_ft_d01_scope import sha
        body = sha(b"edit")
        self.assertTrue(issue_matches(issue, number, body))
        for key, value in (("number", 25), ("state", "closed"), ("user", {"login": "other"})):
            self.assertFalse(issue_matches(dict(issue, **{key: value}), number, body))

    def test_sqlite_concurrent_claim_has_one_winner(self):
        self.queue.register(DEFINITION)
        barrier = threading.Barrier(2)

        def claim():
            queue = DevelopmentQueue(self.path / "development.sqlite3")
            barrier.wait(timeout=5)
            return queue.claim(lambda task: task["id"] == "FT-D01")

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = [workers.submit(claim), workers.submit(claim)]
            self.assertEqual(sum(future.result(timeout=10) is not None for future in results), 1)

    def test_shared_queue_collision_does_not_recover_p4(self):
        p4 = dict(DEFINITION, id="synthetic-P4", priority=999)
        self.queue.register(p4)
        self.queue.claim(lambda task: task["id"] == p4["id"])
        before = self.queue.get(p4["id"])
        with patch.object(DevelopmentQueue, "recover", side_effect=AssertionError):
            self.assertEqual(self.cycle(), "SHARED_WORKER_BUSY")
        self.assertEqual(self.queue.get(p4["id"]), before)
        self.assertEqual(self.api.calls, [])

    def test_interrupted_own_stages_are_blocked_without_replay(self):
        self.queue.register(DEFINITION)
        self.queue.update("FT-D01", "REVIEWING")
        self.assertEqual(self.cycle(), "BLOCKED_HUMAN")
        self.assertEqual(self.cycle(), "BLOCKED_HUMAN")
        self.assertEqual(self.api.calls, [])

    def test_kernel_lock_denial_has_no_api_calls(self):
        with cycle_lock(self.path / "p4-development.lock") as acquired:
            self.assertTrue(acquired)
            with ThreadPoolExecutor(max_workers=1) as thread:
                self.assertEqual(thread.submit(self.cycle).result(timeout=5), "LOCK_UNAVAILABLE")
        self.assertEqual(self.api.calls, [])

    def test_active_reservation_is_never_finished_by_controller(self):
        decision = self.api.manager.acquire("bat_lab", "other", self.api.snapshot(),
                                            necessary=True, observation=False)
        self.assertTrue(decision.allowed)
        self.assertEqual(self.cycle(), "WAITING_FOR_QUOTA")
        self.assertEqual(self.api.manager.summary()["active"], 1)
        self.assertEqual(self.api.calls, [])

    def test_timeout_retains_uncertain_reservation(self):
        self.api.timeout = True
        self.assertEqual(self.cycle(), "BLOCKED_HUMAN")
        self.assertEqual(self.api.manager.summary()["active"], 1)
        self.assertEqual(self.cycle(), "BLOCKED_HUMAN")
        self.assertEqual(self.api.calls, ["generate"])

    def test_observation_timeout_stops_without_repair_or_quota_release(self):
        timeout = subprocess.TimeoutExpired("synthetic observation", 120)
        with patch.object(Worker, "run_observation", create=True, side_effect=timeout) as run:
            self.assertEqual(run_cycle(self.api), "BLOCKED_HUMAN")
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0][-4], "reference")
        self.assertEqual(self.record()["evidence"]["candidate_stage"], "test")
        self.assertEqual(self.api.manager.summary()["active"], 1)
        self.assertEqual(run_cycle(self.api), "BLOCKED_HUMAN")
        self.assertEqual(self.api.calls, ["generate"])

    def test_unknown_and_reserve_quota_defer_without_model(self):
        for percent in (None, 20):
            self.api.percent = percent
            self.assertEqual(self.cycle(), "WAITING_FOR_QUOTA")
            self.assertGreaterEqual(self.record()["retry_at"], time.time() + 599)
            self.due()
        self.assertEqual(self.api.calls, [])

    def test_live_quota_recheck_before_review_defers_without_repair(self):
        live = self.api.snapshot

        def snapshot():
            if "generate" in self.api.calls:
                return None
            return live()
        self.api.snapshot = snapshot
        self.assertEqual(self.cycle(), "WAITING_FOR_QUOTA")
        self.assertEqual(self.record()["evidence"]["candidate_stage"], "review")
        self.assertEqual(self.api.calls, ["generate"])

    def test_isolation_failure_has_no_ai_reservation(self):
        for mode in ("write", "read"):
            self.api.isolation_failure = mode
            self.assertEqual(self.cycle(), "WAITING_FOR_RUNNER")
            self.due()
        self.assertEqual(self.api.manager.summary()["sessions"], 0)
        self.assertEqual(self.api.calls, [])

    def test_runner_busy_identity(self):
        runner = {"id": 21, "name": "NUCBOX_K8", "status": "online", "busy": False,
                  "labels": [{"name": name} for name in ("self-hosted", "Windows", "X64", "BATLAB")]}
        self.assertTrue(runner_available([runner], []))
        self.assertFalse(runner_available([dict(runner, status="offline")], []))
        busy = [dict(runner, busy=True)]
        self.assertFalse(runner_available(busy, []))
        own = {"name": "ft-d01", "runner_id": 21, "runner_name": "nucbox_k8", "status": "in_progress"}
        self.assertTrue(runner_available(busy, [own]))
        self.assertFalse(runner_available(busy, [dict(own, name="P4")]))
        self.assertFalse(runner_available(busy, [own, own]))

    def test_generation_upstream_sibling_digest_drift_blocks(self):
        self.api.drift = "generation"
        self.assertEqual(self.cycle(), "BLOCKED_HUMAN")
        self.assertEqual(self.api.calls, ["generate"])

    def test_review_cannot_modify_baseline(self):
        self.api.drift = True
        self.assertEqual(self.cycle(), "BLOCKED_HUMAN")
        self.assertEqual(self.api.calls, ["generate", "review"])

    def test_upstream_drift_after_review_prevents_publication(self):
        self.api.drift = "after_review"
        self.assertEqual(self.cycle(), "BLOCKED_HUMAN")
        self.assertEqual(self.api.calls, ["generate", "review"])
        self.assertEqual(self.record()["last_error"], "reviewed snapshot changed before publication")

    def test_unavailable_runner_defers_before_quota_or_worker(self):
        self.api.runner_error = HttpFailure(403)
        self.assertEqual(self.cycle(), "WAITING_FOR_RUNNER")
        self.assertEqual(self.api.calls, [])
        self.assertEqual(self.api.reads, 0)

    def test_unsafe_names_refused(self):
        from scripts.p5_ft_d01_scope import safe_name
        for name in ("../main.py", "main.py:stream", "x/CON.py", "x\\file.py", "/main.py"):
            with self.subTest(name=name), self.assertRaises(Refused):
                safe_name(name)

    def test_hardlink_refused(self):
        source = self.path / "source"
        source.mkdir()
        first = source / "main.py"
        first.touch()
        try:
            os.link(first, source / "alias.py")
        except PermissionError:
            self.skipTest("this sandbox does not permit hardlink creation")
        with self.assertRaises(Refused):
            inventory(source, anchor=self.path)

    def test_failed_tests_bound_generation_and_never_publish(self):
        self.api.test_failure = True
        self.assertEqual(self.cycle(), "BLOCKED_HUMAN")
        self.assertEqual(self.api.calls, ["generate"] * 3)

    def test_publication_lost_response_is_terminal_and_idempotent(self):
        self.api.lost_pr = True
        self.assertEqual(self.cycle(), "BLOCKED_HUMAN")
        self.assertEqual(self.record()["evidence"]["intent"], "open PR")
        self.assertEqual(self.cycle(), "BLOCKED_HUMAN")
        self.assertEqual(self.api.calls.count("PR"), 1)
        self.assertNotIn("dispatch", self.api.calls)

    def test_completion_requires_exact_head_and_is_immutable(self):
        self.assertEqual(self.cycle(), "WAITING_FOR_RUNNER")
        self.due()
        self.assertEqual(self.cycle(), "COMPLETED")
        record, calls = self.record(), list(self.api.calls)
        self.assertEqual(record["evidence"]["merge"], MERGE)
        self.assertEqual(self.cycle(), "COMPLETED")
        self.assertEqual(self.record(), record)
        self.assertEqual(self.api.calls, calls)

    def test_moved_head_never_merges(self):
        self.assertEqual(self.cycle(), "WAITING_FOR_RUNNER")
        self.api.head = "f" * 40
        self.due()
        self.assertEqual(self.cycle(), "BLOCKED_HUMAN")
        self.assertNotIn("merge", self.api.calls)

    def test_ci_failure_schedules_bounded_repair_without_merge(self):
        self.assertEqual(self.cycle(), "WAITING_FOR_RUNNER")
        self.api.ci_result = "failed"
        self.due()
        self.assertEqual(self.cycle(), "WAITING_FOR_RUNNER")
        self.assertEqual(self.record()["evidence"]["candidate_stage"], "repair")
        self.assertNotIn("merge", self.api.calls)

    def test_unverifiable_policy_allows_pr_but_no_merge(self):
        self.api.policy_flag = False
        self.assertEqual(self.cycle(), "WAITING_FOR_RUNNER")
        self.due()
        self.assertEqual(self.cycle(), "BLOCKED_HUMAN")
        self.assertIn("PR", self.api.calls)
        self.assertNotIn("merge", self.api.calls)
        self.assertFalse(self.record()["evidence"]["target_policy_verified"])

    def test_ci_repair_retests_and_advances_the_same_pr(self):
        self.assertEqual(self.cycle(), "WAITING_FOR_RUNNER")
        self.api.ci_result = "failed"
        self.due()
        self.assertEqual(self.cycle(), "WAITING_FOR_RUNNER")
        # Move the fixture's completed reservation outside the real cadence window.
        with self.api.manager._transaction() as db:
            db.execute("UPDATE sessions SET started=started-90000, finished=finished-90000")
        self.due()
        self.assertEqual(self.cycle(), "WAITING_FOR_RUNNER")
        self.assertEqual(self.api.calls.count("PR"), 1)
        self.assertEqual(self.api.calls.count("generate"), 2)
        self.assertEqual(self.api.calls.count("review"), 2)
        self.assertEqual(self.api.calls.count("advance"), 1)
        self.assertEqual(self.record()["evidence"]["head"], REPAIRED)
        self.api.ci_result = "passed"
        self.due()
        self.assertEqual(self.cycle(), "COMPLETED")


class WorkflowTests(unittest.TestCase):
    def test_p5_steps_validate_and_use_the_trusted_dedicated_runtime(self):
        import yaml

        workflow = Path(__file__).resolve().parents[1] / ".github/workflows/p5-ft-d01.yml"
        document = yaml.load(workflow.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        steps = [step for step in document["jobs"]["ft-d01"]["steps"] if "run" in step]
        self.assertEqual(len(steps), 2)
        self.assertNotIn("BATLAB_REPO_PATH", workflow.read_text(encoding="utf-8"))
        for step, entry in zip(steps, ("test_p5_ft_d01*.py", "scripts/run-p5-ft-d01.py")):
            with self.subTest(step=step["name"]):
                self.assertEqual(step["env"]["BATLAB_P5_PYTHON"], "${{ vars.BATLAB_P5_PYTHON }}")
                run = step["run"]
                assignment = run.index("$python = $env:BATLAB_P5_PYTHON")
                validation = run.index(
                    r"if ($python -notmatch '^[A-Za-z]:[\\/]' -or -not (Test-Path -LiteralPath $python -PathType Leaf))")
                failure = run.index("throw 'BATLAB_P5_PYTHON")
                invocation = run.index("& $python -I -B")
                self.assertLess(assignment, validation)
                self.assertLess(validation, failure)
                self.assertLess(failure, invocation)
                self.assertIn(entry, run[invocation:])

    def test_p5_exact_guard_and_no_widening(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("optional static YAML audit dependency")
        from scripts.audit_workflows import P5_RUNNER_GUARD, audit_document
        root = Path(__file__).resolve().parents[1]
        document = yaml.load((root / ".github/workflows/p5-ft-d01.yml").read_text(encoding="utf-8-sig"),
                             Loader=yaml.BaseLoader)
        self.assertEqual(audit_document(document), [])
        job = document["jobs"]["ft-d01"]
        job["if"] += " || github.actor == 'dbrouste'"
        self.assertTrue(audit_document(document))
        job["if"] = P5_RUNNER_GUARD
        document["on"]["workflow_dispatch"] = {"inputs": {"prompt": {}}}
        self.assertTrue(audit_document(document))


class GitHubAdapterTests(unittest.TestCase):
    def setUp(self):
        self.api = LiveAPI()
        self.calls = []
        self.run = {
            "id": 42, "run_attempt": 2, "head_sha": HEAD, "head_branch": BRANCH, "event": "workflow_dispatch",
            "path": ".github/workflows/tests.yml", "created_at": "2026-01-02T00:00:00Z",
            "status": "completed", "conclusion": "success",
        }
        self.jobs = [{"id": index, "run_id": 42, "run_attempt": 2, "head_sha": HEAD, "status": "completed",
                      "conclusion": "success", "name": name,
                      "steps": [{"name": step, "status": "completed", "conclusion": "success"}
                                for step in ("Run tests", "Run UI tests in isolation")]}
                     for index, name in enumerate(("test (3.11)", "test (3.12)"), start=100)]
        self.checks = [{"head_sha": HEAD, "status": "completed", "conclusion": "success"}]
        self.statuses = []

    def request(self, repo, endpoint, **kwargs):
        self.assertEqual(repo, TARGET)
        self.calls.append(endpoint)
        if endpoint.startswith("/actions/workflows/tests.yml/runs?head_sha=" + HEAD):
            return {"workflow_runs": [self.run], "total_count": 1}
        if endpoint.startswith("/actions/runs/42/attempts/2/jobs?"):
            return {"jobs": self.jobs, "total_count": len(self.jobs)}
        if endpoint == "/contents/.github/workflows/tests.yml?ref=" + HEAD:
            return dict(git_blob(TARGET_WORKFLOW), type="file", path=".github/workflows/tests.yml")
        if endpoint.startswith("/commits/" + HEAD + "/check-runs?"):
            return {"check_runs": self.checks, "total_count": len(self.checks)}
        if endpoint.startswith("/commits/" + HEAD + "/statuses?"):
            return self.statuses
        raise AssertionError("unexpected API request")

    def test_fixed_workflow_matrix_and_failures(self):
        snapshot = ROOT / "reference/analyser/tests-workflow.yml"
        if snapshot.is_file():
            self.assertEqual(snapshot.read_bytes(), TARGET_WORKFLOW)
        with patch.object(self.api, "request", side_effect=self.request):
            self.assertEqual(self.api.ci(HEAD, 0)[:2], ("passed", [42]))
            self.jobs[1]["conclusion"] = "failure"
            self.assertEqual(self.api.ci(HEAD, 0)[0], "failed")
            self.jobs[1]["conclusion"] = "success"
            self.checks.append(dict(self.checks[0], conclusion="cancelled"))
            self.assertEqual(self.api.ci(HEAD, 0)[0], "failed")
            self.checks.pop()
            self.statuses = [{"context": "extra", "state": "error"}]
            self.assertEqual(self.api.ci(HEAD, 0)[0], "failed")

    def test_stale_or_moved_workflow_does_not_satisfy_ci(self):
        with patch.object(self.api, "request", side_effect=self.request):
            self.assertEqual(self.api.ci(HEAD, 2_000_000_000)[0], "pending")
            self.run["head_sha"] = MERGE
            self.assertEqual(self.api.ci(HEAD, 0)[0], "pending")

    def test_successful_workflow_requires_each_matrix_job(self):
        with patch.object(self.api, "request", side_effect=self.request):
            complete = self.jobs.copy()
            for index in range(len(complete)):
                self.jobs = complete[:index] + complete[index + 1:]
                self.assertEqual(self.api.ci(HEAD, 0)[0], "failed")
            self.jobs = [complete[0], complete[0]]
            self.assertEqual(self.api.ci(HEAD, 0)[0], "failed")
            self.jobs = complete + [dict(complete[0], name="unexpected")]
            self.assertEqual(self.api.ci(HEAD, 0)[0], "failed")

    def test_requires_both_completed_steps_in_each_matrix_job(self):
        with patch.object(self.api, "request", side_effect=self.request):
            for job in self.jobs:
                original = job["steps"]
                for index in range(2):
                    for status, conclusion in (("completed", "skipped"), ("completed", "cancelled"),
                                               ("completed", "failure"), ("in_progress", None)):
                        with self.subTest(job=job["name"], step=index, conclusion=conclusion):
                            job["steps"] = [dict(step) for step in original]
                            job["steps"][index].update(status=status, conclusion=conclusion)
                            self.assertEqual(self.api.ci(HEAD, 0)[0], "failed")
                    job["steps"] = original[:index] + original[index+1:]
                    self.assertEqual(self.api.ci(HEAD, 0)[0], "failed")
                    job["steps"] = original + [original[index]]
                    self.assertEqual(self.api.ci(HEAD, 0)[0], "failed")
                job["steps"] = original + [{"name": "Verify Reassignment-v2 modelling speed and multiprocessing",
                                            "status": "completed", "conclusion": "skipped"}]
            self.assertEqual(self.api.ci(HEAD, 0)[0], "passed")
            self.jobs[-1]["run_attempt"] = 1
            self.assertEqual(self.api.ci(HEAD, 0)[0], "failed")

    def test_workflow_commands_are_pinned(self):
        with patch.object(self.api, "request", side_effect=self.request), patch(
                __name__ + ".TARGET_WORKFLOW", TARGET_WORKFLOW.replace(b"unittest", b"true")):
            with self.assertRaises(Refused):
                self.api.ci(HEAD, 0)

    def test_snapshot_preserves_existing_synthetic_tests_without_assets(self):
        synthetic = b'"""Synthetic tracker regression."""\nimport unittest\n'
        corpus_test = b'def test_audio():\n    return load("fixtures/example.wav")\n'
        blobs = {name: git_blob(data) for name, data in {
            "main.py": b"", "requirements.txt": b"", "window.py": b"",
            "test_existing.py": synthetic, "test_corpus.py": corpus_test}.items()}
        root, package, tests = "1" * 40, "2" * 40, "3" * 40

        def leaf(name):
            return {"path": name, "type": "blob", "mode": "100644", "sha": blobs[name]["sha"]}

        trees = {
            root: [leaf("main.py"), leaf("requirements.txt"),
                   {"path": "bat_analyser", "type": "tree", "mode": "040000", "sha": package},
                   {"path": "tests", "type": "tree", "mode": "040000", "sha": tests}],
            package: [leaf("window.py")],
            tests: [leaf("test_existing.py"), leaf("test_corpus.py"),
                    {"path": "fixtures", "type": "tree", "mode": "040000", "sha": "4" * 40}],
        }

        def request(repo, endpoint):
            self.assertEqual(repo, TARGET)
            oid = endpoint.rsplit("/", 1)[1]
            if endpoint.startswith("/git/commits/"):
                return {"sha": BASE, "tree": {"sha": root}}
            if endpoint.startswith("/git/trees/"):
                return {"sha": oid, "truncated": False, "tree": trees[oid]}
            return next(blob for blob in blobs.values() if blob["sha"] == oid)

        with patch.object(self.api, "request", side_effect=request):
            files = self.api.snapshot_files(TARGET, BASE)
        self.assertEqual(files["tests/test_existing.py"], synthetic)
        self.assertEqual(set(files), {"main.py", "requirements.txt", "bat_analyser/window.py",
                                      "tests/test_existing.py"})

    def test_target_protection_403_is_unverified(self):
        with patch.object(self.api, "request", side_effect=HttpFailure(403)):
            self.assertIsNone(self.api.policy())


class WorkerLaunchTests(unittest.TestCase):
    def test_base_probe_cleanup_failure_revokes_verification(self):
        worker = object.__new__(EvidenceWorker)
        worker.verified = True

        def base_probe(*, review):
            worker.verified = True
            raise PermissionError("fictional canary cleanup failure")

        with patch("scripts.p4_source_worker.SourceWorker.probe", side_effect=base_probe):
            with self.assertRaises(PermissionError):
                worker.probe(review=True)
        self.assertFalse(worker.verified)

    def test_upstream_probe_failure_revokes_worker_verification(self):
        worker = object.__new__(EvidenceWorker)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        worker.directory = Path(temporary.name)
        worker.temp = worker.directory / "source" / ".worker-temp"
        worker.temp.mkdir(parents=True)
        worker.artifacts = worker.directory / "observations"
        worker.artifacts.mkdir()

        def base_probe(*, review):
            worker.verified = True
            worker._configured_review = bool(review)

        with patch("scripts.p4_source_worker.SourceWorker.probe", side_effect=base_probe), \
                patch.object(worker, "command", side_effect=WorkerCommandFailed("writable upstream")):
            with self.assertRaises(IsolationUnavailable):
                worker.probe()
        self.assertFalse(worker.verified)

    def test_probe_mismatched_profile_never_verifies_read_only(self):
        for mode in (False, True):
            with self.subTest(mode=mode):
                worker = object.__new__(EvidenceWorker)
                worker.verified = True
                worker.read_only = True
                def base_probe(*, review):
                    worker.verified = True
                    worker._configured_review = not mode
                with patch("scripts.p4_source_worker.SourceWorker.probe", side_effect=base_probe):
                    with self.assertRaises(IsolationUnavailable):
                        worker.probe(review=mode)
                self.assertFalse(worker.verified)
                self.assertIsNone(worker.read_only)

    def test_probe_cleanup_preserves_failure_and_never_verifies(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = object.__new__(EvidenceWorker)
            worker.directory = Path(directory)
            worker.temp = worker.directory / "source" / ".worker-temp"
            worker.temp.mkdir(parents=True)
            worker.artifacts = worker.directory / "observations"
            worker.artifacts.mkdir()
            def base_probe(*, review):
                worker.verified = True
                worker._configured_review = bool(review)
            for failure in (WorkerCommandFailed("fictional probe"), None):
                with self.subTest(failure=type(failure).__name__), \
                        patch("scripts.p4_source_worker.SourceWorker.probe", side_effect=base_probe), \
                        patch.object(worker, "command", side_effect=failure, return_value="UPSTREAM_READ"), \
                        patch.object(Path, "unlink", side_effect=PermissionError("fictional cleanup")):
                    with self.assertRaises(IsolationUnavailable if failure else PermissionError):
                        worker.probe(review=True)
                    self.assertFalse(worker.verified)
                    self.assertIsNone(worker.read_only)

    def test_probe_cleanup_inside_caller_exception_checks_own_success(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = object.__new__(EvidenceWorker)
            worker.directory = Path(directory)
            worker.temp = worker.directory / "source" / ".worker-temp"
            worker.temp.mkdir(parents=True)
            worker.artifacts = worker.directory / "observations"
            worker.artifacts.mkdir()
            def base_probe(*, review):
                worker.verified = True
                worker._configured_review = bool(review)
            for marker in ("UPSTREAM_READ", "INVALID"):
                with self.subTest(marker=marker), \
                        patch("scripts.p4_source_worker.SourceWorker.probe", side_effect=base_probe), \
                        patch.object(worker, "command", return_value=marker), \
                        patch.object(Path, "unlink", side_effect=PermissionError("fictional cleanup")):
                    try:
                        raise ValueError("fictional caller exception")
                    except ValueError:
                        expected = PermissionError if marker == "UPSTREAM_READ" else IsolationUnavailable
                        with self.assertRaises(expected):
                            worker.probe(review=True)
                    self.assertFalse(worker.verified)
                    self.assertIsNone(worker.read_only)

    def test_source_only_exec_uses_mxc_and_skips_git_check(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = object.__new__(EvidenceWorker)
            worker.directory = Path(directory)
            worker.repo = worker.directory / "source"
            worker.home = worker.directory / "codex-home"
            worker.temp = worker.repo / ".worker-temp"
            worker.home.mkdir()
            worker.repo.mkdir()
            worker.cli = "synthetic-mxc-client"
            worker.env = {"TEMP": str(worker.temp), "TMP": str(worker.temp)}
            worker.verified = False
            output = worker.directory / "response.txt"
            output.write_text("synthetic", encoding="utf-8")
            with self.assertRaises(IsolationUnavailable):
                worker.generate("fixed prompt", output)
            for review in (False, True):
                worker.configure(review=review)
                config = tomllib.loads((worker.home / "config.toml").read_text(encoding="utf-8"))
                self.assertEqual(config["windows"]["sandbox"], "mxc")
                profile = config["permissions"]["p4-source"]
                self.assertFalse(profile["network"]["enabled"])
                rules = profile["filesystem"]
                self.assertEqual(rules[str(worker.repo)], "read" if review else "write")
                self.assertEqual(rules[str(worker.directory / "upstream")], "read")
                self.assertNotIn(str(worker.directory), rules)

            worker.verified = True
            worker.read_only = True  # Mock a completed read-only probe, not configure alone.
            with patch("scripts.p5_ft_d01_api.subprocess.run",
                       return_value=subprocess.CompletedProcess([], 0)) as run:
                self.assertEqual(worker.generate("fixed prompt", output, review=True), "synthetic")
            command = run.call_args.args[0]
            self.assertEqual(command[:2], ["synthetic-mxc-client", "exec"])
            self.assertIn("--skip-git-repo-check", command)
            self.assertIn("--strict-config", command)
            self.assertIn("--ephemeral", command)
            self.assertEqual(run.call_args.kwargs["cwd"], worker.repo)
