"""Real sanitized shape and deterministic malformed/transport/clock contracts."""
import io
import json
from pathlib import Path
import queue
import subprocess
import unittest
from unittest.mock import MagicMock, Mock, patch

from .engine import decide
from .provider import collect, parse_response, read_rpc, TelemetryError, utc
from .test_provider import NOW, POLICY, response


class ValidationTests(unittest.TestCase):
    def test_real_sanitized_cli_0172_fixture(self):
        raw = json.loads(Path(__file__).with_name("fixtures").joinpath("codex-0.172-rate-limits.json").read_text())
        snap = parse_response(raw, 1795690000)
        self.assertEqual([(w.name, w.remaining_percent) for w in snap.windows], [("short", 57), ("weekly", 33)])
        self.assertNotEqual(decide(POLICY, snap, 1795690000).mode, "UNKNOWN")
        self.assertEqual(utc(snap.windows[0].resets_at), "2026-11-26T13:01:51Z")

    def test_null_map_legacy_view_and_swapped_windows(self):
        raw = response()
        raw["rateLimitsByLimitId"] = None
        raw["rateLimits"]["primary"], raw["rateLimits"]["secondary"] = raw["rateLimits"]["secondary"], raw["rateLimits"]["primary"]
        snap = parse_response(raw, NOW)
        self.assertEqual([w.name for w in snap.windows], ["short", "weekly"])
        self.assertEqual(snap.windows[0].remaining_percent, 90)

    def test_unidentified_duplicate_missing_durations_fail_closed(self):
        for duration in (None, True, 300.0, "300", 60, 10080):
            raw = response()
            raw["rateLimits"]["primary"]["windowDurationMins"] = duration
            self.assertIsNone(parse_response(raw, NOW))
        for raw in ({**response(), "rateLimitsByLimitId": []},
                    {**response(), "rateLimitsByLimitId": {}},
                    {**response(), "rateLimitsByLimitId": {"codex": None}}):
            self.assertIsNone(parse_response(raw, NOW))

    def test_invalid_and_elapsed_timestamps(self):
        for value in (True, "1795680001", None, float("nan"), float("inf"), -1,
                      NOW * 1000, NOW, NOW - 1, NOW + 18061):
            self.assertIsNone(parse_response(response(reset=value), NOW))
        for value in (True, None, -1, float("nan"), NOW * 1000):
            self.assertIsNone(parse_response(response(), value))
        snap = parse_response(response(), NOW)
        self.assertEqual(decide(POLICY, snap, NOW - .001).mode, "UNKNOWN")
        self.assertEqual(decide(POLICY, snap, NOW + 121).mode, "UNKNOWN")

    def test_malformed_backend_constraints_and_windows(self):
        cases = []
        for field, value in (("primary", None), ("secondary", []), ("individualLimit", []),
                             ("individualLimit", {"remainingPercent": True, "resetsAt": NOW + 100}),
                             ("spendControlReached", "false"), ("spendControlReached", 0),
                             ("rateLimitReachedType", "unknown_future_restriction")):
            raw = response()
            raw["rateLimits"][field] = value
            cases.append(raw)
        cases.append({k: v for k, v in response().items() if k != "ordinaryUsageAllowed"})
        for raw in cases:
            self.assertIsNone(parse_response(raw, NOW))


class CollectionTests(unittest.TestCase):
    def test_bounded_backoff_then_success(self):
        rpc = Mock(side_effect=[TelemetryError("rpc_timeout"), response(reset=True), response()])
        sleep, diagnostic = Mock(), Mock()
        self.assertIsNotNone(collect(now=NOW, rpc=rpc, sleep=sleep, diagnostic=diagnostic))
        self.assertEqual(rpc.call_count, 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [1, 2])
        self.assertEqual(diagnostic.call_args.args[0]["status"], "valid")

    def test_exhaustion_never_returns_cached_telemetry(self):
        rpc, sleep, diagnostic = Mock(return_value=response(reset=NOW - 1)), Mock(), Mock()
        self.assertIsNone(collect(now=NOW, rpc=rpc, sleep=sleep, diagnostic=diagnostic))
        self.assertEqual(rpc.call_count, 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertIsNone(diagnostic.call_args.args[0]["retry_seconds"])

    def test_auth_no_retry_and_arbitrary_error_text_never_logged(self):
        for error in (TelemetryError("rpc_authentication", phase="initialize", rpc_code=-32000),
                      RuntimeError("secret-account token=secret-url")):
            rpc, diagnostic = Mock(side_effect=error), Mock()
            collect(now=NOW, rpc=rpc, sleep=lambda _: None, diagnostic=diagnostic)
            encoded = json.dumps([c.args[0] for c in diagnostic.call_args_list])
            self.assertNotIn("secret", encoded)
            self.assertEqual(rpc.call_count, 1 if isinstance(error, TelemetryError) else 3)

    def test_wall_clock_jump_rejected_and_receipt_time_used(self):
        with patch("ai_quota.provider.time.time", side_effect=[NOW, NOW + 10]), \
             patch("ai_quota.provider.time.monotonic", side_effect=[0, .2, .2]):
            self.assertIsNone(collect(rpc=response, attempts=1, diagnostic=lambda _: None))
        with patch("ai_quota.provider.time.time", side_effect=[NOW, NOW + .2]), \
             patch("ai_quota.provider.time.monotonic", side_effect=[0, .2]):
            snap = collect(rpc=response, attempts=1, diagnostic=lambda _: None)
        self.assertEqual(snap.observed_at, NOW + .2)

    def test_diagnostic_whitelist_ignores_unknown_fields(self):
        raw = response()
        raw["accountId"] = "secret-account"
        raw["unknown"] = {"email": "secret-email", "message": "secret-token"}
        diagnostic = Mock()
        collect(now=NOW, rpc=lambda: raw, diagnostic=diagnostic)
        encoded = json.dumps(diagnostic.call_args.args[0])
        self.assertNotIn("secret", encoded)
        self.assertIn("resets_at_utc", encoded)

    def test_attempt_bound(self):
        for attempts in (0, 4, True, 1.5):
            with self.assertRaises(ValueError):
                collect(attempts=attempts)


class TransportTests(unittest.TestCase):
    def rpc(self, payload, *, wait_timeout=False):
        process = MagicMock()
        process.stdin = io.StringIO()
        process.stdout = io.StringIO(payload)
        process.wait.side_effect = [subprocess.TimeoutExpired("codex", 2), 0] if wait_timeout else None
        sent = []
        process.stdin.close = lambda: sent.extend(json.loads(s) for s in process.stdin.getvalue().splitlines())
        with patch("ai_quota.provider.executable", return_value="codex-native"), \
             patch("ai_quota.provider.subprocess.Popen", return_value=process) as spawn:
            try:
                result = read_rpc()
            except TelemetryError as exc:
                result = exc
        self.assertEqual([m["method"] for m in sent],
                         ["initialize"] if isinstance(result, TelemetryError) and result.phase == "initialize"
                         else ["initialize", "initialized", "account/rateLimits/read"])
        self.assertIs(spawn.call_args.kwargs["stderr"], subprocess.DEVNULL)
        self.assertTrue(process.stdout.closed)
        self.assertTrue(process.wait.called)
        return result, process

    def test_rpc_failures_are_distinct_and_anonymous(self):
        for payload, reason in (("", "rpc_eof"), ("bad-json\n", "rpc_invalid_json"),
                                ("[]\n", "rpc_invalid_envelope"),
                                ('{"id":true,"result":{}}\n', "rpc_unexpected_id"),
                                ('{"id":9,"result":{}}\n', "rpc_unexpected_id"),
                                ('{"id":1}\n', "rpc_missing_result"),
                                ("x" * 65537 + "\n", "rpc_response_too_large"),
                                ('{"id":1,"error":{"code":-32601,"message":"secret"}}\n', "rpc_unsupported"),
                                ('{"id":1,"error":{"code":401,"message":"unauthorized secret"}}\n', "rpc_authentication")):
            result, _ = self.rpc(payload)
            self.assertEqual(result.reason, reason)
            self.assertNotIn("secret", str(result))

    def test_notifications_and_cleanup_on_forced_kill(self):
        payload = '{"method":"notification","params":{"accountId":"secret"}}\n{"id":1,"result":{}}\n'
        payload += json.dumps({"id": 2, "result": response()}) + "\n"
        result, process = self.rpc(payload, wait_timeout=True)
        self.assertEqual(result, response())
        process.kill.assert_called_once()

    def test_read_phase_error_is_preserved(self):
        result, _ = self.rpc('{"id":1,"result":{}}\n{"id":2,"error":{"code":503,"message":"secret"}}\n')
        self.assertEqual((result.reason, result.phase, result.rpc_code), ("rpc_error", "read", 503))

    def test_timeout_is_bounded(self):
        with patch("ai_quota.provider.executable", return_value="codex-native"), \
             patch("ai_quota.provider.subprocess.Popen") as process, \
             patch("ai_quota.provider.queue.Queue") as messages:
            process.return_value.stdout.readline.return_value = ""
            messages.return_value.get.side_effect = queue.Empty
            with self.assertRaises(TelemetryError) as failure:
                read_rpc(timeout=.01)
        self.assertEqual(failure.exception.reason, "rpc_timeout")
