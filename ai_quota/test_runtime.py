import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_quota.engine import Manager, Policy, Project, Snapshot, Window
from ai_quota.runtime import admission, QuotaDeferred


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
