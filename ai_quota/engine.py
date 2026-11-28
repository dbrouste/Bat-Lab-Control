"""Provider-independent quota admission policy. Python 3.11+, standard library."""
from dataclasses import dataclass
from pathlib import Path
import math
import sqlite3
import time
import tomllib
import uuid
from contextlib import contextmanager


def number(value):
    return type(value) in (int, float) and math.isfinite(value)


@dataclass(frozen=True)
class Window:
    name: str
    remaining_percent: float
    resets_at: float


@dataclass(frozen=True)
class Snapshot:
    observed_at: float
    windows: tuple[Window, ...]


@dataclass(frozen=True)
class Decision:
    allowed: bool
    mode: str
    reason: str
    retry_at: float | None = None
    reservation: str | None = None


@dataclass(frozen=True)
class Project:
    max_sessions_24h: int
    min_interval_seconds: int = 600
    priority: int = 0


@dataclass(frozen=True)
class Policy:
    reserve_percent: float
    max_snapshot_age: int
    required_windows: tuple[str, ...]
    projects: dict[str, Project]
    overdrive_until: float = 0

    def overdrive(self, now):
        return now < self.overdrive_until

    def __post_init__(self):
        if not number(self.overdrive_until) or self.overdrive_until < 0:
            raise ValueError("invalid overdrive expiry")
        if not number(self.reserve_percent) or not (0 <= self.reserve_percent < 100):
            raise ValueError("reserve_percent must be in [0, 100)")
        if type(self.max_snapshot_age) is not int or self.max_snapshot_age <= 0:
            raise ValueError("invalid snapshot age")
        if (not isinstance(self.required_windows, (tuple, list)) or not self.required_windows
                or any(type(w) is not str or not w for w in self.required_windows)
                or len(set(self.required_windows)) != len(self.required_windows)):
            raise ValueError("required windows must be unique and nonempty")
        if not isinstance(self.projects, dict) or not self.projects:
            raise ValueError("configure at least one project")
        for name, p in self.projects.items():
            if type(name) is not str or not name or not isinstance(p, Project) or type(p.max_sessions_24h) is not int or p.max_sessions_24h < 1:
                raise ValueError("invalid project budget")
            if type(p.min_interval_seconds) is not int or p.min_interval_seconds < 600:
                raise ValueError("minimum interval is 600 seconds")
            if type(p.priority) is not int or p.priority not in (0, 1, 2):
                raise ValueError("invalid project priority")

    @classmethod
    def from_toml(cls, path):
        with open(path, "rb") as f:
            config = tomllib.load(f)
        return cls(**config["policy"], projects={
            name: Project(**values) for name, values in config["projects"].items()
        })


def decide(policy: Policy, snapshot: Snapshot | None, now: float) -> Decision:
    """Pure policy, independent of storage, provider and project."""
    if not number(now) or not isinstance(snapshot, Snapshot) or not number(snapshot.observed_at) or not 0 <= now - snapshot.observed_at <= policy.max_snapshot_age:
        return Decision(False, "UNKNOWN", "missing, future or stale quota telemetry")
    if not isinstance(snapshot.windows, (tuple, list)) or any(
            not isinstance(w, Window) or type(w.name) is not str or not w.name
            for w in snapshot.windows):
        return Decision(False, "UNKNOWN", "invalid quota windows")
    names = [w.name for w in snapshot.windows]
    if len(set(names)) != len(names) or not set(policy.required_windows) <= set(names):
        return Decision(False, "UNKNOWN", "missing or duplicate quota windows")
    for w in snapshot.windows:
        if not number(w.remaining_percent) or not 0 <= w.remaining_percent <= 100 or not number(w.resets_at):
            return Decision(False, "UNKNOWN", "invalid quota telemetry")
        if w.resets_at <= now:
            return Decision(False, "UNKNOWN", "renewal must be observed, not assumed")
    reserve = 0 if policy.overdrive(now) else policy.reserve_percent
    exhausted = [w for w in snapshot.windows if w.remaining_percent <= reserve]
    if exhausted:
        return Decision(False, "WAITING_FOR_QUOTA", "provider quota exhausted" if reserve == 0 else "personal reserve reached",
                        max(w.resets_at for w in exhausted))
    if policy.overdrive(now):
        return Decision(True, "OVERDRIVE", "explicit operator override")
    usable = min((w.remaining_percent - policy.reserve_percent) /
                 (100 - policy.reserve_percent) * 100 for w in snapshot.windows)
    mode = "NORMAL" if usable >= 60 else "ECONOMY" if usable >= 30 else "RESTRICTED" if usable >= 10 else "CRITICAL"
    return Decision(True, mode, "quota admission candidate")


class Manager:
    """One shared LOCAL SQLite database per provider/account, all clients cooperate.

    An active reservation never expires silently: recover only after verifying the
    worker stopped. A caller MUST finish in finally, and MUST NOT invoke a provider
    without an allowed decision and reservation. External/manual calls are not locked.
    """
    def __init__(self, database: str | Path, policy: Policy):
        self.database = str(database)
        self.policy = policy
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, project TEXT NOT NULL, task TEXT NOT NULL,
                started REAL NOT NULL, finished REAL, outcome TEXT,
                mode TEXT NOT NULL, tokens INTEGER)""")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_active ON sessions ((1)) WHERE finished IS NULL")
            db.execute("""CREATE TABLE IF NOT EXISTS events (
                at REAL NOT NULL, project TEXT NOT NULL, task TEXT NOT NULL,
                mode TEXT NOT NULL, reason TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS observations (
                at REAL NOT NULL, name TEXT NOT NULL, remaining REAL, resets REAL,
                PRIMARY KEY(at, name))""")
            db.execute("""CREATE TABLE IF NOT EXISTS decision_counts (
                project TEXT, task TEXT, mode TEXT, reason TEXT, count INTEGER NOT NULL,
                PRIMARY KEY(project, task, mode, reason))""")

    @contextmanager
    def _transaction(self):
        db = sqlite3.connect(self.database, timeout=10, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _record(self, db, project, task, d, now):
        db.execute("""INSERT INTO decision_counts VALUES (?,?,?,?,1)
            ON CONFLICT(project,task,mode,reason) DO UPDATE SET count=count+1""",
                   (project, task, d.mode, d.reason))
        previous = db.execute("SELECT at,mode,reason FROM events WHERE project=? AND task=? ORDER BY at DESC LIMIT 1",
                              (project, task)).fetchone()
        if previous is None or previous[1:] != (d.mode, d.reason) or now - previous[0] >= 600:
            db.execute("INSERT INTO events VALUES (?,?,?,?,?)",
                       (now, project, task, d.mode, d.reason))
        return d

    def record_decision(self, project, task, decision):
        """Audit a live recheck inside an already reserved controller session."""
        with self._transaction() as db:
            self._record(db, project, task, decision, time.time())

    def acquire(self, project: str, task: str, snapshot: Snapshot | None,
                *, necessary: bool, priority: int = 0,
                observation: bool = True, now: float | None = None) -> Decision:
        """Priority: 0 routine, 1 important, 2 critical. No implicit bypass."""
        now = time.time() if now is None else now
        if (not number(now) or type(task) is not str or not task
                or type(priority) is not int or priority not in (0, 1, 2)
                or type(necessary) is not bool or type(observation) is not bool):
            raise ValueError("invalid request")
        if project not in self.policy.projects:
            raise ValueError("unconfigured project")
        p = self.policy.projects[project]
        priority = max(priority, p.priority)
        with self._transaction() as db:
            def record(d):
                return self._record(db, project, task, d, now)
            if not necessary:
                return record(Decision(False, "LOCAL_ONLY", "no AI necessary"))
            d = decide(self.policy, snapshot, now)
            if not d.allowed:
                return record(d)
            if db.execute("SELECT 1 FROM sessions WHERE finished IS NULL").fetchone():
                return record(Decision(False, "BUSY", "another reservation is active"))
            last = db.execute("SELECT MAX(finished) FROM sessions").fetchone()[0]
            if last is not None and snapshot.observed_at <= last:
                return record(Decision(False, "UNKNOWN", "fresh quota reading required after previous session"))
            if (d.mode == "CRITICAL" and priority < 2) or (d.mode == "RESTRICTED" and priority < 1):
                return record(Decision(False, d.mode, "task priority insufficient", min(w.resets_at for w in snapshot.windows)))
            base_interval = {"NORMAL": 600, "ECONOMY": 1200, "RESTRICTED": 3600, "CRITICAL": 14400, "OVERDRIVE": 600}[d.mode]
            # Slow down when remaining headroom is smaller than fraction of a
            # nominal window remaining. Nominal durations are intentionally
            # not inferred from provider names; conservative horizon cap.
            pacing = max(math.ceil(min(w.resets_at - now, 604800) /
                         max(1, (w.remaining_percent - self.policy.reserve_percent) * 2))
                         for w in snapshot.windows)
            interval = base_interval if d.mode == "OVERDRIVE" else max(base_interval, pacing)
            global_start = db.execute("SELECT MAX(started) FROM sessions").fetchone()[0]
            project_start = db.execute("SELECT MAX(started) FROM sessions WHERE project=?", (project,)).fetchone()[0]
            deadlines = [now]
            if global_start is not None:
                deadlines.append(global_start + interval)
            if project_start is not None:
                deadlines.append(project_start + p.min_interval_seconds)
            recent = db.execute("SELECT started FROM sessions WHERE project=? AND started>? ORDER BY started",
                                (project, now - 86400)).fetchall()
            if len(recent) >= p.max_sessions_24h:
                deadlines.append(recent[len(recent)-p.max_sessions_24h][0] + 86400)
            retry = max(deadlines)
            if retry > now:
                return record(Decision(False, d.mode, "cadence or project budget", retry))
            if observation:
                return record(Decision(False, d.mode, "observation: would admit"))
            reservation = uuid.uuid4().hex
            db.execute("INSERT INTO sessions VALUES (?,?,?,?,NULL,NULL,?,NULL)",
                       (reservation, project, task, now, d.mode))
            return record(Decision(True, d.mode, "reserved", reservation=reservation))

    def finish(self, reservation: str, outcome: str, *, tokens: int | None = None,
               now: float | None = None):
        now = time.time() if now is None else now
        if outcome not in ("success", "failure", "quota_exhausted", "cancelled", "recovered"):
            raise ValueError("invalid outcome")
        if tokens is not None and (type(tokens) is not int or tokens < 0):
            raise ValueError("invalid token count")
        if not number(now):
            raise ValueError("invalid time")
        with self._transaction() as db:
            changed = db.execute("UPDATE sessions SET finished=?, outcome=?, tokens=? WHERE id=? AND finished IS NULL AND started<=?",
                                 (now, outcome, tokens, reservation, now)).rowcount
            if changed != 1:
                raise ValueError("unknown, already finished, or invalid reservation")

    def record_snapshot(self, snapshot):
        """Persist normalized quota fields only, never account IDs or raw RPC."""
        now = time.time()
        valid = decide(self.policy, snapshot, now).mode != "UNKNOWN"
        with self._transaction() as db:
            db.execute("DELETE FROM observations WHERE at<?", (now - 90 * 86400,))
            if not valid:
                db.execute("INSERT OR IGNORE INTO observations VALUES (?,?,NULL,NULL)", (now, "UNKNOWN"))
            else:
                db.executemany("INSERT OR IGNORE INTO observations VALUES (?,?,?,?)",
                               [(snapshot.observed_at, w.name, w.remaining_percent, w.resets_at)
                                for w in snapshot.windows])

    def summary(self):
        with self._transaction() as db:
            return {
                "sessions": db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0],
                "reported_tokens": db.execute("SELECT SUM(tokens) FROM sessions").fetchone()[0],
                "sessions_with_token_data": db.execute("SELECT COUNT(tokens) FROM sessions").fetchone()[0],
                "active": db.execute("SELECT COUNT(*) FROM sessions WHERE finished IS NULL").fetchone()[0],
                "last_finished": db.execute("SELECT MAX(finished) FROM sessions").fetchone()[0],
                "decisions": dict(db.execute("SELECT reason, COUNT(*) FROM events GROUP BY reason")),
                "quota_observations": db.execute("SELECT COUNT(DISTINCT at) FROM observations").fetchone()[0],
                "avoided_ai_calls": db.execute("SELECT COALESCE(SUM(count),0) FROM decision_counts WHERE reason!='reserved' AND mode!='LOCAL_ONLY'").fetchone()[0],
            }
