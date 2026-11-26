import unittest
from unittest.mock import patch

from ai_quota.engine import Policy, Project, decide
from ai_quota.provider import collect, parse_response

NOW = 1795680000
POLICY = Policy(20, 120, ("short", "weekly"), {"bat_lab": Project(4)})


def response(used=10, reset=NOW + 18000):
    return {"ordinaryUsageAllowed": True, "rateLimits": {
        "limitId": "codex", "primary": {"usedPercent": used, "resetsAt": reset, "windowDurationMins": 300},
        "secondary": {"usedPercent": 15, "resetsAt": NOW + 604800, "windowDurationMins": 10080}}}


class ProviderTests(unittest.TestCase):
    def test_percent_is_not_tokens(self):
        snap = parse_response(response(used=37), NOW)
        self.assertEqual(snap.windows[0].remaining_percent, 63)
        self.assertTrue(decide(POLICY, snap, NOW).allowed)

    def test_multibucket_does_not_fallback_to_unrelated_budget(self):
        data = response()
        data["rateLimitsByLimitId"] = {"other": data["rateLimits"]}
        self.assertIsNone(parse_response(data, NOW))
        data["rateLimitsByLimitId"]["codex"] = data["rateLimits"]
        self.assertIsNotNone(parse_response(data, NOW))

    def test_missing_or_malformed_is_unknown(self):
        for value in (None, {}, {"rateLimits": None}, {"rateLimits": {}},
                      response(True), response("0"), response(float("nan")),
                      response(-1), response(101), response(reset=None), response(reset=True)):
            with self.subTest(value=value):
                self.assertIsNone(parse_response(value, NOW))

    def test_backend_permission_is_not_inferred_from_percentages(self):
        for value in (None, False):
            data = response()
            data["ordinaryUsageAllowed"] = value
            self.assertIsNone(parse_response(data, NOW))
        data = response()
        data["rateLimits"]["spendControlReached"] = True
        self.assertIsNone(parse_response(data, NOW))

    def test_credits_never_bypass_included_limit(self):
        data = response(100)
        data["rateLimits"]["credits"] = {"unlimited": True, "balance": "1000"}
        self.assertEqual(decide(POLICY, parse_response(data, NOW), NOW).mode, "WAITING_FOR_QUOTA")

    def test_spend_control_adds_constraint(self):
        data = response()
        data["rateLimits"]["individualLimit"] = {"remainingPercent": 0, "resetsAt": NOW + 10000}
        self.assertEqual(decide(POLICY, parse_response(data, NOW), NOW).mode, "WAITING_FOR_QUOTA")

    def test_read_errors_fail_closed_without_model_call(self):
        for error in (OSError(), RuntimeError(), ValueError()):
            def broken():
                raise error
            self.assertIsNone(collect(now=NOW, rpc=broken, sleep=lambda _: None, diagnostic=lambda _: None))
        self.assertEqual(collect(now=NOW, rpc=response).observed_at, NOW)

    def test_rpc_only_requests_usage(self):
        from ai_quota.provider import read_rpc
        import io
        import json
        from unittest.mock import MagicMock
        process = MagicMock()
        process.stdin = io.StringIO()
        process.stdout = io.StringIO('{"id":1,"result":{}}\n' + json.dumps({"id":2,"result":response()}) + '\n')
        process.wait.return_value = 0
        # Preserve sent messages before finally closes the stream.
        sent = []
        process.stdin.close = lambda: sent.extend(json.loads(s) for s in process.stdin.getvalue().splitlines())
        with patch("ai_quota.provider.executable", return_value="codex-native"), \
             patch("ai_quota.provider.subprocess.Popen", return_value=process):
            self.assertEqual(read_rpc(), response())
        self.assertEqual([m["method"] for m in sent], ["initialize", "initialized", "account/rateLimits/read"])
