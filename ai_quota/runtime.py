"""Common admission boundary for existing controllers and PowerShell callers."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import time
import subprocess

from .engine import Manager, Policy
from .provider import collect


class QuotaDeferred(BaseException):
    """Not a repairable model/code failure: bypass existing retry loops."""
    def __init__(self, decision):
        self.decision = decision
        super().__init__(decision.reason)


def state_directory():
    configured = os.environ.get("BATLAB_CONTROL_STATE_DIR")
    if configured:
        path = Path(configured)
    else:
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            raise RuntimeError("Configure an absolute BATLAB_CONTROL_STATE_DIR")
        path = Path(base) / "BatLabControl"
    root = Path(__file__).resolve().parents[1]
    if not path.is_absolute() or path.resolve().is_relative_to(root):
        raise RuntimeError("State must be absolute and outside the checkout")
    path.mkdir(parents=True, exist_ok=True)
    return path


def manager():
    policy = Path(os.environ.get("BATLAB_QUOTA_POLICY", Path(__file__).with_name("example.toml")))
    return Manager(state_directory() / "quota.sqlite3", Policy.from_toml(policy))


def emit(decision):
    status = "OBSERVING" if decision.reason == "observation: would admit" else "WAITING_FOR_QUOTA"
    value = {"status": status, "mode": decision.mode,
             "reason": decision.reason, "retry_at": decision.retry_at}
    print("QUOTA_DECISION: " + json.dumps(value), flush=True)


@contextmanager
def admission(task, *, quota=None, snapshot=None, observation=None):
    quota = manager() if quota is None else quota
    if observation is None:
        observation = os.environ.get("BATLAB_QUOTA_MODE", "observation") != "active"
    snapshot = collect() if snapshot is None else snapshot
    quota.record_snapshot(snapshot)
    d = quota.acquire("bat_lab", task, snapshot, necessary=True, observation=observation)
    if not d.allowed or not d.reservation:
        emit(d)
        raise QuotaDeferred(d)
    try:
        yield d
    except (KeyboardInterrupt, SystemExit, subprocess.TimeoutExpired):
        # A descendant may still be running. Preserve reservation for recovery.
        raise
    except BaseException:
        quota.finish(d.reservation, "failure")
        raise
    else:
        quota.finish(d.reservation, "success")
