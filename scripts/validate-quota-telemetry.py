"""Three consecutive real usage reads; observation only, isolated temporary state.

No model/queue executor, persistent state, corpus or scientific controller access.
Each sample gets exactly one RPC attempt: retries cannot hide an intermittent read.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai_quota.engine import Manager, Policy, decide
from ai_quota.provider import collect, utc
from control_queue.controller import Queue


def run():
    root = Path(__file__).resolve().parents[1]
    policy = Policy.from_toml(root / "ai_quota/example.toml")
    mode = os.environ.get("BATLAB_QUOTA_MODE", "observation")
    if mode == "active":
        raise RuntimeError("Live telemetry validation requires observation mode")
    samples = []
    with tempfile.TemporaryDirectory(prefix="batlab-quota-validation-") as directory:
        state = Path(directory)
        quota = Manager(state / "quota.sqlite3", policy)
        inbox = state / "inbox"
        inbox.mkdir()
        requests = Queue(state / "queue.sqlite3")

        def must_not_execute(_):
            raise AssertionError("observation must never execute a model")

        for index in range(1, 4):
            before = time.time()
            snap = collect(attempts=1)
            current = time.time()
            if snap is None or decide(policy, snap, current).mode == "UNKNOWN":
                print("LIVE_QUOTA_VALIDATION: " + json.dumps({"validated": False, "failed_read": index}), flush=True)
                return 1
            if samples and snap.observed_at <= samples[-1]["observed_at"]:
                raise RuntimeError("Observation timestamps must increase")
            data = {"schema_version": 2, "request_id": "read-" + str(index),
                    "idempotency_key": "read-" + str(index), "task": "ai-review",
                    "parameters": {}, "observation": True}
            (inbox / (data["request_id"] + ".json")).write_text(json.dumps(data), encoding="utf-8")
            requests.ingest(inbox)
            requests.process_one(quota, must_not_execute, run_id="telemetry-validation",
                                 snapshot=lambda: snap, observation=True)
            event = requests.report()["journal"][-1]
            detail = json.loads(event["detail"])
            if event["kind"] != "OBSERVED" or detail["mode"] == "UNKNOWN":
                raise RuntimeError("Live queue telemetry was rejected")
            samples.append({"read": index, "observed_at": snap.observed_at,
                            "observed_at_utc": utc(snap.observed_at),
                            "queue_reason": detail["reason"], "queue_mode": detail["mode"],
                            "legacy_pre_read_clock_rejected": decide(policy, snap, before).mode == "UNKNOWN"})
            if index < 3:
                time.sleep(1)
        summary = quota.summary()
        if summary["sessions"] != 0 or summary["active"] != 0:
            raise RuntimeError("Validation must create zero reservations")
        result = {"validated": True, "consecutive_real_reads": len(samples),
                  "mode": "observation", "model_sessions": 0, "reservations": 0,
                  "samples": samples}
        encoded = json.dumps(result, indent=2)
        print("LIVE_QUOTA_VALIDATION: " + encoded, flush=True)
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
                out.write("### Real quota telemetry (no model)\n\n```json\n" + encoded + "\n```\n")
    return 0


if __name__ == "__main__":
    sys.exit(run())
