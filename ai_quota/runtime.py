"""Common admission boundary for existing controllers and PowerShell callers."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from contextvars import ContextVar
import json
import os
from pathlib import Path
import time
import subprocess

from .engine import Decision, Manager, Policy, decide
from .provider import collect


class QuotaDeferred(BaseException):
    """Not a repairable model/code failure: bypass existing retry loops."""
    def __init__(self, decision):
        self.decision = decision
        super().__init__(decision.reason)


_session = ContextVar("quota_session", default=None)


@contextmanager
def ai_session():
    """One lazily admitted bounded controller cycle, including its review.

    Deterministic preflights run before the first admission. Cadence is between
    sessions, not between development and review within the same reservation.
    """
    if _session.get() is not None:
        raise RuntimeError("nested AI sessions are forbidden")
    state = {"quota": None, "decision": None, "calls": 0, "uncertain": False}
    token = _session.set(state)
    outcome, uncertain = "success", False
    try:
        yield
    except (KeyboardInterrupt, SystemExit, subprocess.TimeoutExpired):
        uncertain = True
        raise
    except BaseException:
        outcome = "failure"
        raise
    finally:
        _session.reset(token)
        if state["decision"] is not None and not uncertain and not state["uncertain"]:
            state["quota"].finish(state["decision"].reservation, outcome)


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
    config = Policy.from_toml(policy)
    # Trusted operator configuration only; never accept request parameters.
    expiry = os.environ.get("BATLAB_QUOTA_OVERDRIVE_UNTIL")
    if expiry is not None:
        try:
            # An unset repository variable expands to an empty string in Actions.
            # Clearing it explicitly disables the override, including TOML expiry.
            if not expiry.strip():
                config = replace(config, overdrive_until=0)
            else:
                parsed = datetime.fromisoformat(expiry.strip().replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    raise ValueError("timezone required")
                config = replace(config, overdrive_until=parsed.timestamp())
        except (ValueError, OverflowError):
            raise ValueError("Invalid BATLAB_QUOTA_OVERDRIVE_UNTIL; use an offset-aware ISO timestamp") from None
    return Manager(state_directory() / "quota.sqlite3", config)


def emit(decision):
    status = "OBSERVING" if decision.reason == "observation: would admit" else "WAITING_FOR_QUOTA"
    value = {"status": status, "mode": decision.mode,
             "reason": decision.reason, "retry_at": decision.retry_at}
    print("QUOTA_DECISION: " + json.dumps(value), flush=True)


@contextmanager
def admission(task, *, quota=None, snapshot=None, observation=None):
    session = _session.get()
    quota = (session["quota"] if session and session["quota"] is not None else manager()) if quota is None else quota
    if observation is None:
        observation = os.environ.get("BATLAB_QUOTA_MODE", "observation") != "active"
    snapshot = collect() if snapshot is None else snapshot
    quota.record_snapshot(snapshot)
    if session and session["decision"] is not None:
        # Recheck live quota before each turn, retaining the same atomic account
        # reservation across development/repair/review. Do not reapply inter-session
        # cadence or try to acquire a second reservation against our own lock.
        d = decide(quota.policy, snapshot, time.time())
        priority = quota.policy.projects["bat_lab"].priority
        if d.allowed and ((d.mode == "RESTRICTED" and priority < 1) or (d.mode == "CRITICAL" and priority < 2)):
            d = Decision(False, d.mode, "task priority insufficient")
        if observation:
            d = Decision(False, d.mode, "observation: would admit")
        if session["calls"] >= 8:
            d = Decision(False, "BOUNDED", "session call limit reached")
        if session["uncertain"]:
            d = Decision(False, "BUSY", "previous worker termination is unverified")
        if d.allowed:
            d = Decision(True, d.mode, "reserved", reservation=session["decision"].reservation)
        quota.record_decision("bat_lab", task, d)
    else:
        d = quota.acquire("bat_lab", task, snapshot, necessary=True, observation=observation)
    if not d.allowed or not d.reservation:
        emit(d)
        raise QuotaDeferred(d)
    if session is not None:
        session.update(quota=quota, decision=d, calls=session["calls"] + 1)
        # ai_session owns release, including failure and uncertain-worker handling.
        try:
            yield d
        except (KeyboardInterrupt, SystemExit, subprocess.TimeoutExpired):
            # Existing controllers can catch/translate timeouts. Keep this latch
            # even if they subsequently return normally or try a repair.
            session["uncertain"] = True
            raise
        return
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
