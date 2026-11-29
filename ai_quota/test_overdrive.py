"""Deterministic OVERDRIVE contracts: synthetic telemetry, temporary SQLite, no AI/RPC."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ai_quota.engine import Manager, Policy, Project, Snapshot, Window, decide
from ai_quota.runtime import QuotaDeferred, admission, ai_session, manager
from control_queue.schema import validate

NOW = 1_800_000_000
POLICY = Policy(20, 120, ("short", "weekly"),
                {"bat_lab": Project(2, priority=1), "other": Project(2)})
ACTIVE = replace(POLICY, overdrive_until=NOW + 3600)


def snapshot(short=100, weekly=19, at=NOW):
    return Snapshot(at, (Window("short", short, at + 18000),
                         Window("weekly", weekly, at + 604800)))


class OverdrivePolicyTests(unittest.TestCase):
    def test_normal_reserve_and_priority_at_requested_percentages(self):
        self.assertEqual(POLICY.reserve_percent, 20)
        for remaining in (25, 20, 19, 1, 0):
            with self.subTest(remaining=remaining):
                d = decide(POLICY, snapshot(weekly=remaining), NOW)
                self.assertEqual(d.allowed, remaining > 20)
                self.assertEqual(d.mode, "CRITICAL" if remaining > 20 else "WAITING_FOR_QUOTA")

    def test_explicit_overdrive_checks_every_provider_window(self):
        for window in ("short", "weekly"):
            for remaining in (25, 19, 1, 0):
                with self.subTest(window=window, remaining=remaining):
                    values = {"short": 100, "weekly": 100, window: remaining}
                    d = decide(ACTIVE, snapshot(**values), NOW)
                    self.assertEqual(d.allowed, remaining > 0)
                    self.assertEqual(d.mode, "OVERDRIVE" if remaining > 0 else "WAITING_FOR_QUOTA")
                    if remaining == 0:
                        self.assertEqual(d.reason, "provider quota exhausted")
                        self.assertGreater(d.retry_at, NOW)

    def test_expiry_exactly_restores_twenty_percent_reserve(self):
        expiry = ACTIVE.overdrive_until
        self.assertEqual(decide(ACTIVE, snapshot(at=expiry - 1), expiry - 1).mode, "OVERDRIVE")
        for now in (expiry, expiry + 1):
            d = decide(ACTIVE, snapshot(at=now), now)
            self.assertFalse(d.allowed)
            self.assertEqual(d.reason, "personal reserve reached")
            self.assertEqual(decide(ACTIVE, snapshot(weekly=25, at=now), now).mode, "CRITICAL")
        self.assertEqual(ACTIVE.reserve_percent, 20)

    def test_overdrive_never_admits_unknown_stale_or_invalid_telemetry(self):
        for snap in (None, snapshot(at=NOW - 121), snapshot(at=NOW + 1),
                     Snapshot(NOW, (Window("short", 100, NOW + 18000),)),
                     Snapshot(NOW, (Window("short", 100, NOW), Window("weekly", 19, NOW + 604800))),
                     Snapshot(NOW, (Window("short", 100, NOW + 18000),) * 2),
                     snapshot(weekly=float("nan")), snapshot(weekly=-1), snapshot(short=101)):
            with self.subTest(snapshot=snap):
                d = decide(ACTIVE, snap, NOW)
                self.assertFalse(d.allowed)
                self.assertEqual(d.mode, "UNKNOWN")

    def test_invalid_expiry_is_rejected(self):
        for expiry in (-1, True, "tomorrow", float("inf"), float("nan")):
            with self.subTest(expiry=expiry), self.assertRaises(ValueError):
                replace(POLICY, overdrive_until=expiry)


class OverdriveManagerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "quota.db"
        self.quota = Manager(self.path, ACTIVE)

    def acquire(self, **kwargs):
        return self.quota.acquire(kwargs.pop("project", "bat_lab"), "test", kwargs.pop("snap", snapshot()),
                                  necessary=kwargs.pop("necessary", True),
                                  observation=kwargs.pop("observation", False),
                                  now=kwargs.pop("now", NOW), **kwargs)

    def test_priority_starvation_has_finite_retry_without_relaxing_normal_policy(self):
        self.quota = Manager(self.path, POLICY)
        d = self.acquire(snap=snapshot(weekly=25))
        self.assertFalse(d.allowed)
        self.assertEqual(d.reason, "task priority insufficient")
        self.assertEqual(d.retry_at, NOW + 18000)
        self.quota = Manager(self.path, ACTIVE)
        self.assertTrue(self.acquire().allowed)

    def test_overdrive_preserves_local_only_and_observation(self):
        self.assertEqual(self.acquire(necessary=False).mode, "LOCAL_ONLY")
        self.assertEqual(self.acquire(observation=True).reason, "observation: would admit")
        self.assertEqual(self.quota.summary()["sessions"], 0)

    def test_overdrive_preserves_atomic_cross_project_reservation(self):
        other = Manager(self.path, ACTIVE)
        def acquire(quota, project):
            return quota.acquire(project, "test", snapshot(), necessary=True, observation=False, now=NOW)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(acquire, self.quota, "bat_lab"), pool.submit(acquire, other, "other")]
            decisions = [f.result() for f in futures]
        self.assertEqual(sum(d.allowed for d in decisions), 1)
        self.assertIn("BUSY", [d.mode for d in decisions])

    def test_overdrive_preserves_fresh_read_cadence_and_daily_budget(self):
        first = self.acquire()
        self.quota.finish(first.reservation, "success", now=NOW + 1)
        self.assertEqual(self.acquire(now=NOW + 2).mode, "UNKNOWN")
        waiting = self.acquire(snap=snapshot(at=NOW + 2), now=NOW + 2)
        self.assertFalse(waiting.allowed)
        self.assertEqual(waiting.retry_at, NOW + 600)
        second = self.acquire(snap=snapshot(at=NOW + 600), now=NOW + 600)
        self.assertTrue(second.allowed)
        self.quota.finish(second.reservation, "success", now=NOW + 601)
        budget = self.acquire(snap=snapshot(at=NOW + 1200), now=NOW + 1200)
        self.assertFalse(budget.allowed)
        self.assertEqual(budget.retry_at, NOW + 86400)


class OverdriveConfigurationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.policy = Path(temp.name) / "policy.toml"
        self.state = Path(temp.name) / "state"
        self.policy.write_text('[policy]\nreserve_percent=20\nmax_snapshot_age=120\n'
                               'required_windows=["short","weekly"]\n'
                               '[projects.bat_lab]\nmax_sessions_24h=2\n', encoding="utf-8")
        env = patch.dict(os.environ, {"BATLAB_QUOTA_POLICY": str(self.policy),
                                     "BATLAB_CONTROL_STATE_DIR": str(self.state)}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_unset_and_empty_actions_variable_default_to_off(self):
        self.assertEqual(manager().policy.overdrive_until, 0)
        for value in ("", "  "):
            with self.subTest(value=value), patch.dict(os.environ, {"BATLAB_QUOTA_OVERDRIVE_UNTIL": value}):
                self.assertEqual(manager().policy.overdrive_until, 0)

    def test_actions_environment_variable_accepts_explicit_aware_expiry(self):
        for value in ("2027-01-15T08:00:00Z", "2027-01-15T19:00:00+11:00"):
            with self.subTest(value=value), patch.dict(os.environ, {"BATLAB_QUOTA_OVERDRIVE_UNTIL": value}):
                policy = manager().policy
                expiry = datetime(2027, 1, 15, 8, tzinfo=timezone.utc).timestamp()
                self.assertEqual(policy.overdrive_until, expiry)
                self.assertTrue(policy.overdrive(expiry - 1))
                self.assertFalse(policy.overdrive(expiry))
                self.assertEqual(policy.reserve_percent, 20)

    def test_invalid_actions_variable_fails_before_creating_state(self):
        for value in ("true", "2027-01-15T08:00:00", "not-a-date", "1969-12-31T23:59:59Z"):
            with self.subTest(value=value), patch.dict(os.environ, {"BATLAB_QUOTA_OVERDRIVE_UNTIL": value}):
                with self.assertRaisesRegex(ValueError, "Invalid BATLAB_QUOTA_OVERDRIVE_UNTIL"):
                    manager()
                self.assertFalse(self.state.exists())

    def test_trusted_toml_expiry_and_explicit_environment_clear(self):
        source = self.policy.read_text()
        self.policy.write_text(source.replace('[policy]\n', f'[policy]\noverdrive_until={NOW + 3600}\n'))
        self.assertTrue(manager().policy.overdrive(NOW))
        with patch.dict(os.environ, {"BATLAB_QUOTA_OVERDRIVE_UNTIL": ""}):
            self.assertFalse(manager().policy.overdrive(NOW))

    def test_untrusted_request_cannot_activate_overdrive(self):
        request = dict(schema_version=2, request_id="overdrive", idempotency_key="overdrive",
                       task="ai-review", parameters={}, observation=False)
        for key in ("overdrive_until", "BATLAB_QUOTA_OVERDRIVE_UNTIL", "reserve_percent"):
            for target in ("parameters", "top-level"):
                data = {**request, "parameters": {}}
                (data["parameters"] if target == "parameters" else data)[key] = NOW + 3600
                with self.subTest(key=key, target=target), self.assertRaises(ValueError):
                    validate(json.dumps(data))

    def test_actions_controllers_forward_the_trusted_repository_variable(self):
        workflows = Path(__file__).resolve().parents[1] / '.github/workflows'
        # Every entry point that forwards the quota mode must also forward the
        # expiry in that same env scope. No repository variable is activated here.
        expected = {'autonomous.yml', 'autonomy-campaign.yml', 'autonomy-resume-two.yml',
                    'chat-command.yml', 'lab-control.yml', 'p4-ten-minute-loop.yml', 'resume-three.yml',
                    'p5-ft-d01.yml'}
        found = set()
        for workflow in workflows.glob('*.yml'):
            text = workflow.read_text(encoding='utf-8')
            mode = re.search(r'^( +)BATLAB_QUOTA_MODE: \$\{\{ vars.BATLAB_QUOTA_MODE \}\}$', text, re.M)
            if mode:
                found.add(workflow.name)
                with self.subTest(workflow=workflow.name):
                    mapping = mode[1] + 'BATLAB_QUOTA_OVERDRIVE_UNTIL: ${{ vars.BATLAB_QUOTA_OVERDRIVE_UNTIL }}'
                    self.assertIn(mode[0] + '\n' + mapping, text)
        self.assertEqual(found, expected)


class OverdriveSessionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.quota = Manager(Path(temp.name) / "quota.db", ACTIVE)
        clock = patch("ai_quota.runtime.time.time", return_value=NOW)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        provider = patch("ai_quota.runtime.collect", side_effect=AssertionError("No live RPC in contracts"))
        provider.start()
        self.addCleanup(provider.stop)

    def admit(self, snap=None):
        return admission("synthetic-turn", quota=self.quota, snapshot=snapshot() if snap is None else snap,
                         observation=False)

    def test_expiry_is_rechecked_inside_existing_session(self):
        with ai_session():
            with self.admit() as first:
                self.assertEqual(first.mode, "OVERDRIVE")
            self.clock.return_value = ACTIVE.overdrive_until
            with self.assertRaises(QuotaDeferred) as refused:
                with self.admit(snapshot(at=ACTIVE.overdrive_until)):
                    self.fail("expired OVERDRIVE must not invoke a provider")
            self.assertEqual(refused.exception.decision.reason, "personal reserve reached")
        self.assertEqual(self.quota.summary()["active"], 0)

    def test_each_turn_rechecks_provider_exhaustion_and_missing_telemetry(self):
        with ai_session():
            with self.admit():
                pass
            for snap in (snapshot(weekly=0), snapshot(at=NOW - 121),
                         Snapshot(NOW, (Window("short", 100, NOW + 18000),))):
                with self.subTest(snapshot=snap), self.assertRaises(QuotaDeferred):
                    with self.admit(snap):
                        self.fail("provider or telemetry gate must stop the next turn")
        self.assertEqual(self.quota.summary()["sessions"], 1)

    def test_eight_call_bound_and_single_session_survive_overdrive(self):
        with ai_session():
            reservations = []
            for _ in range(8):
                with self.admit() as d:
                    reservations.append(d.reservation)
            with self.assertRaises(QuotaDeferred) as refused:
                with self.admit():
                    self.fail("uncontrolled extra turn")
            self.assertEqual(refused.exception.decision.mode, "BOUNDED")
            self.assertEqual(len(set(reservations)), 1)
        self.assertEqual(self.quota.summary()["sessions"], 1)

    def test_uncertain_worker_blocks_relaunch_and_keeps_reservation(self):
        with ai_session():
            try:
                with self.admit():
                    raise subprocess.TimeoutExpired("simulated-worker", 1)
            except subprocess.TimeoutExpired:
                pass
            with self.assertRaises(QuotaDeferred) as refused:
                with self.admit():
                    self.fail("worker termination unverified")
            self.assertEqual(refused.exception.decision.mode, "BUSY")
        self.assertEqual(self.quota.summary()["active"], 1)
