"""Durable development tasks; controller-owned definitions, no executable payloads.

Shares the existing queue's SQLite transaction boundary. Workers must hold the
OS lock for the entire cycle, including publication and supervision operations.
"""
from contextlib import contextmanager
import json
import hashlib
import os
from pathlib import Path
import time

from .controller import Queue
from .schema import digest

STATES = frozenset(("PENDING", "READY", "RUNNING", "TESTING", "REPAIRING",
                    "REVIEWING", "WAITING_FOR_QUOTA", "WAITING_FOR_RUNNER",
                    "BLOCKED_HUMAN", "COMPLETED", "FAILED"))


def resume_fingerprint(record):
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


class DevelopmentQueue(Queue):
    def __init__(self, database):
        super().__init__(database)
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS development_tasks (
                id TEXT PRIMARY KEY, definition TEXT NOT NULL, digest TEXT NOT NULL,
                state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                retry_at REAL NOT NULL DEFAULT 0, last_error TEXT,
                evidence TEXT NOT NULL DEFAULT '{}')""")
            db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_development_worker
                ON development_tasks((1)) WHERE state IN
                ('RUNNING','TESTING','REPAIRING','REVIEWING')""")

    def register(self, task):
        required = {"id", "description", "priority", "dependencies", "permissions", "success"}
        if (not required <= task.keys() or type(task["priority"]) is not int
                or not task["success"] or not task["permissions"]):
            raise ValueError("incomplete task definition")
        encoded = json.dumps(task, sort_keys=True)
        identity = digest(task)
        with self.transaction() as db:
            old = db.execute("SELECT digest FROM development_tasks WHERE id=?", (task["id"],)).fetchone()
            if old and old["digest"] != identity:
                raise ValueError("task definition drift requires a new task id")
            db.execute("INSERT OR IGNORE INTO development_tasks(id,definition,digest,state) VALUES (?,?,?,'PENDING')",
                       (task["id"], encoded, identity))

    def get(self, identity):
        with self.transaction() as db:
            row = db.execute("SELECT * FROM development_tasks WHERE id=?", (identity,)).fetchone()
            if row is None:
                raise KeyError(identity)
            result = dict(row)
            result["definition"] = json.loads(result["definition"])
            result["evidence"] = json.loads(result["evidence"])
            return result

    def claim(self, allowed, *, now=None):
        now = time.time() if now is None else now
        with self.transaction() as db:
            if db.execute("SELECT 1 FROM development_tasks WHERE state IN ('RUNNING','TESTING','REPAIRING','REVIEWING')").fetchone():
                return None
            completed = {r[0] for r in db.execute("SELECT id FROM development_tasks WHERE state='COMPLETED'")}
            rows = db.execute("SELECT * FROM development_tasks WHERE state IN ('PENDING','READY','WAITING_FOR_QUOTA','WAITING_FOR_RUNNER') AND retry_at<=?", (now,)).fetchall()
            rows = sorted(rows, key=lambda r: (-json.loads(r["definition"])["priority"], r["id"]))
            for row in rows:
                task = json.loads(row["definition"])
                if not set(task["dependencies"]) <= completed or not allowed(task):
                    continue
                db.execute("UPDATE development_tasks SET state='RUNNING',attempts=attempts+1 WHERE id=?", (row["id"],))
                self.event(db, row["id"], "RUNNING", {}, now)
                return task
        return None

    def update(self, identity, state, *, error=None, retry_at=0, evidence=None):
        if state not in STATES:
            raise ValueError("unknown development state")
        with self.transaction() as db:
            row = db.execute("SELECT state,evidence FROM development_tasks WHERE id=?", (identity,)).fetchone()
            if row is None:
                raise KeyError(identity)
            if row["state"] == "COMPLETED":
                raise ValueError("completed tasks are immutable")
            merged = json.loads(row["evidence"])
            merged.update(evidence or {})
            db.execute("UPDATE development_tasks SET state=?,retry_at=?,last_error=?,evidence=? WHERE id=?",
                       (state, retry_at, error, json.dumps(merged, sort_keys=True), identity))
            self.event(db, identity, state, {"error": error}, time.time())

    def recover(self):
        # Only call while holding cycle_lock. A dead controller can leave child
        # processes alive; never restart an uncertain AI worker automatically.
        with self.transaction() as db:
            db.execute("UPDATE development_tasks SET state='BLOCKED_HUMAN',last_error='interrupted worker; verify descendants and quota reservation' WHERE state IN ('RUNNING','TESTING','REPAIRING','REVIEWING')")

    def resume_ft_d01(self, expected, reconciliation):
        """One explicit CAS transition, called only under the shared cycle lock."""
        with self.transaction() as db:
            row = db.execute("SELECT * FROM development_tasks WHERE id='FT-D01'").fetchone()
            record = dict(row) if row else {}
            for key in ("definition", "evidence"):
                if key in record:
                    record[key] = json.loads(record[key])
            evidence = record.get("evidence", {})
            if (resume_fingerprint(record) != expected or record.get("state") != "BLOCKED_HUMAN"
                    or record.get("last_error") != "controller operation failed; inspect fixed stage"
                    or evidence.get("generations") != 1
                    or any(evidence.get(k) for k in ("candidate", "reviews", "intent", "pr", "head", "publications", "resume_once", "failure"))):
                raise ValueError("FT-D01 resume state changed or is ambiguous")
            if db.execute("SELECT 1 FROM development_tasks WHERE state IN ('RUNNING','TESTING','REPAIRING','REVIEWING')").fetchone():
                raise ValueError("shared development worker busy")
            evidence["resume_once"] = reconciliation
            db.execute("UPDATE development_tasks SET state='RUNNING',attempts=attempts+1,evidence=? WHERE id='FT-D01'",
                       (json.dumps(evidence, sort_keys=True),))
            self.event(db, "FT-D01", "RESUME_ONCE", reconciliation, time.time())

    def test_ft_d01(self, expected, reconciliation):
        """Atomically claim only the candidate left by the explicit recovery."""
        with self.transaction() as db:
            row = db.execute("SELECT * FROM development_tasks WHERE id='FT-D01'").fetchone()
            record = dict(row) if row else {}
            for key in ("definition", "evidence"):
                if key in record:
                    record[key] = json.loads(record[key])
            e = record.get("evidence", {})
            initial = (record.get("last_error") == "single recovery candidate registered; no further recovery cycles authorized"
                       and e.get("candidate_stage") == "test" and not e.get("test_once")
                       and not e.get("failure") and not e.get("reference_retry"))
            failure = e.get("failure") or {}
            reference_retry = (record.get("last_error") == "FT-D01 validation failed; inspect test/review receipts"
                               and e.get("candidate_stage") == "repair" and e.get("repair_reason") == "tests"
                               and bool(e.get("test_once")) and not e.get("reference_retry")
                               and failure.get("exception") == "ObservationCommandFailed"
                               and failure.get("operation") == "acceptance" and failure.get("observation") == "reference"
                               and failure.get("exit_code") == 1 and not e.get("acceptance_checkpoint"))
            if (resume_fingerprint(record) != expected or record.get("state") != "BLOCKED_HUMAN"
                    or not (initial or reference_retry) or e.get("generations") != 2
                    or not e.get("candidate") or not e.get("resume_once")
                    or any(e.get(k) for k in ("reviews", "intent", "pr", "head", "publications", "tests", "reviewed"))):
                raise ValueError("FT-D01 test state changed or is ambiguous")
            if db.execute("SELECT 1 FROM development_tasks WHERE state IN ('RUNNING','TESTING','REPAIRING','REVIEWING')").fetchone():
                raise ValueError("shared development worker busy")
            if reference_retry:
                e["reference_retry"] = {"previous_test": e["test_once"], "failure": failure,
                                        "candidate_dir": e["candidate_dir"]}
                e.update(failure=None, candidate_stage="test")
            e["test_once"] = {"expected": expected, **reconciliation}
            db.execute("UPDATE development_tasks SET state='RUNNING',attempts=attempts+1,evidence=? WHERE id='FT-D01'",
                       (json.dumps(e, sort_keys=True),))
            self.event(db, "FT-D01", "TEST_REFERENCE_RETRY" if reference_retry else "TEST_ONCE", e["test_once"], time.time())

    def repair_ft_d01(self, expected, reconciliation):
        """One last correction after a tested, explicitly rejected candidate."""
        with self.transaction() as db:
            row = db.execute("SELECT * FROM development_tasks WHERE id='FT-D01'").fetchone()
            record = dict(row) if row else {}
            for key in ("definition", "evidence"):
                if key in record:
                    record[key] = json.loads(record[key])
            e = record.get("evidence", {})
            review = e.get("review_outcome")
            if (resume_fingerprint(record) != expected or record.get("state") != "BLOCKED_HUMAN"
                    or record.get("last_error") != "FT-D01 validation failed; inspect test/review receipts"
                    or e.get("candidate_stage") != "repair" or e.get("repair_reason") != "review"
                    or e.get("generations") != 2 or e.get("reviews") != 1
                    or not all(e.get(k) for k in ("candidate", "candidate_dir", "baseline", "baseline_dir",
                                                "resume_once", "test_once", "reference_retry", "tests", "acceptance_checkpoint"))
                    or type(review) is not dict or set(review) != {"approved", "reason"}
                    or review["approved"] is not False or type(review["reason"]) is not str
                    or not 0 < len(review["reason"]) <= 2000
                    or any(e.get(k) for k in ("repair_once", "failure", "intent", "pr", "head", "publications",
                                            "reviewed", "review_pending", "reviewed_dir", "patch"))):
                raise ValueError("FT-D01 correction state changed or is ambiguous")
            if db.execute("SELECT 1 FROM development_tasks WHERE state IN ('RUNNING','TESTING','REPAIRING','REVIEWING')").fetchone():
                raise ValueError("shared development worker busy")
            previous = {k: e.get(k) for k in ("candidate", "candidate_dir", "tests", "acceptance_checkpoint",
                                               "review_outcome", "test_once", "generations", "reviews")}
            e["repair_once"] = {"expected": expected, **reconciliation, "previous": previous}
            e.update(test_once={"expected": expected, **reconciliation}, tests=None,
                     acceptance_checkpoint=None, review_outcome=None, reviewed=False)
            db.execute("UPDATE development_tasks SET state='RUNNING',attempts=attempts+1,evidence=? WHERE id='FT-D01'",
                       (json.dumps(e, sort_keys=True),))
            self.event(db, "FT-D01", "REPAIR_ONCE", e["repair_once"], time.time())


@contextmanager
def cycle_lock(path):
    """Kernel-owned lock, automatically released on controller death."""
    handle = Path(path).open("a+b")
    locked = False
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                locked = True
            except OSError:
                pass
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
            except BlockingIOError:
                pass
        yield locked
    finally:
        if locked:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()
