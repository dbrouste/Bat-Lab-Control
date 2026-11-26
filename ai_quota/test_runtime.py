import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_quota.engine import Manager, Policy, Project, Snapshot, Window
from ai_quota.runtime import admission, ai_session, QuotaDeferred


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.manager = Manager(Path(self.temp.name) / "quota.db",
                               Policy(20, 120, ("short",), {"bat_lab": Project(4)}))
        self.now = time.time()
        self.snapshot = Snapshot(self.now, (Window("short", 90, self.now + 18000),))

    def test_observation_cannot_invoke_provider(self):
        called = []
        with self.assertRaises(QuotaDeferred):
            with admission("test", quota=self.manager, snapshot=self.snapshot, observation=True):
                called.append(True)
        self.assertFalse(called)
        self.assertEqual(self.manager.summary()["sessions"], 0)

    def test_success_and_failure_release_only_after_worker_stops(self):
        with admission("test", quota=self.manager, snapshot=self.snapshot, observation=False):
            self.assertEqual(self.manager.summary()["active"], 1)
        self.assertEqual(self.manager.summary()["active"], 0)

    def test_uncertain_timeout_keeps_lock(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            with admission("test", quota=self.manager, snapshot=self.snapshot, observation=False):
                raise subprocess.TimeoutExpired("worker", 1)
        self.assertEqual(self.manager.summary()["active"], 1)

    def test_default_observation(self):
        with patch.dict("os.environ", {"BATLAB_QUOTA_MODE": ""}):
            with self.assertRaises(QuotaDeferred):
                with admission("test", quota=self.manager, snapshot=self.snapshot):
                    self.fail("must not invoke")

    def test_history_never_persists_raw_account_or_tokens_as_quota(self):
        self.manager.record_snapshot(self.snapshot)
        self.assertEqual(self.manager.summary()["quota_observations"], 1)
        self.assertIsNone(self.manager.summary()["reported_tokens"])

    def test_cycle_keeps_one_reservation_through_development_and_review(self):
        with ai_session():
            with admission("development", quota=self.manager, snapshot=self.snapshot, observation=False) as first:
                self.assertEqual(self.manager.summary()["active"], 1)
            with admission("review", quota=self.manager, snapshot=self.snapshot, observation=False) as second:
                self.assertEqual(first.reservation, second.reservation)
                self.assertEqual(self.manager.summary()["sessions"], 1)
            self.assertEqual(self.manager.summary()["active"], 1)
        self.assertEqual(self.manager.summary()["active"], 0)
        self.assertEqual(self.manager.summary()["decisions"]["reserved"], 2)

    def test_cycle_rechecks_quota_and_bounds_turns(self):
        with self.assertRaises(QuotaDeferred):
            with ai_session():
                with admission("development", quota=self.manager, snapshot=self.snapshot, observation=False):
                    pass
                exhausted = Snapshot(self.now, (Window("short", 0, self.now + 18000),))
                with admission("review", quota=self.manager, snapshot=exhausted, observation=False):
                    self.fail("exhausted quota")
        self.assertEqual(self.manager.summary()["active"], 0)

    def test_cycle_timeout_retains_reservation(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            with ai_session():
                with admission("development", quota=self.manager, snapshot=self.snapshot, observation=False):
                    raise subprocess.TimeoutExpired("worker", 1)
        self.assertEqual(self.manager.summary()["active"], 1)

    def test_swallowed_timeout_cannot_unlock_or_start_repair(self):
        with ai_session():
            try:
                with admission("development", quota=self.manager, snapshot=self.snapshot, observation=False):
                    raise subprocess.TimeoutExpired("worker", 1)
            except subprocess.TimeoutExpired:
                pass
            with self.assertRaises(QuotaDeferred):
                with admission("repair", quota=self.manager, snapshot=self.snapshot, observation=False):
                    self.fail("worker may still be alive")
        self.assertEqual(self.manager.summary()["active"], 1)

    def test_session_has_hard_eight_call_bound(self):
        with ai_session():
            for _ in range(8):
                with admission("bounded", quota=self.manager, snapshot=self.snapshot, observation=False):
                    pass
            with self.assertRaises(QuotaDeferred):
                with admission("excess", quota=self.manager, snapshot=self.snapshot, observation=False):
                    self.fail("call bound")
        self.assertEqual(self.manager.summary()["sessions"], 1)
        self.assertEqual(self.manager.summary()["active"], 0)
