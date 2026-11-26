"""Trusted main inbox, full rescan on push and ten-minute schedule."""
import json
import os
from pathlib import Path
import sys
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai_quota.runtime import manager, state_directory
from control_queue.controller import Queue
from control_queue.executor import execute


def run():
    if os.environ.get("GITHUB_REF") != "refs/heads/main" or os.environ.get("GITHUB_EVENT_NAME") not in ("push", "schedule"):
        raise RuntimeError("Only trusted main push or schedule is permitted")
    root = Path(__file__).resolve().parents[1]
    state = state_directory()
    quota = manager()
    inbox = Queue(state / "requests.sqlite3")
    legacy = json.loads((root / "control/legacy-requests.json").read_text(encoding="utf-8"))
    inbox.ingest(root / "control/requests", legacy=legacy)
    run_id = os.environ["GITHUB_RUN_ID"] + ":" + os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    try:
        for _ in range(8):
            if not inbox.process_one(quota, lambda data: execute(data, state / "reports" / uuid.uuid4().hex),
                                     run_id=run_id,
                                     observation=os.environ.get("BATLAB_QUOTA_MODE", "observation") != "active"):
                break
    finally:
        report = {"requests": inbox.report(), "quota": quota.summary()}
        # Atomic replace; persistent journal remains canonical across crashes.
        temporary = state / (uuid.uuid4().hex + ".tmp")
        temporary.write_text(json.dumps(report, indent=2), encoding="utf-8")
        temporary.replace(state / "report.json")
        summary = {"states": report["requests"]["states"], "quota": report["quota"]}
        print("REQUEST_QUEUE_RESULT: " + json.dumps(summary), flush=True)
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
                out.write("### File request controller\n\n```json\n" + json.dumps(summary, indent=2) + "\n```\n")


if __name__ == "__main__":
    run()
