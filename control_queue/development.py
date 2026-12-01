"""Durable development tasks; controller-owned definitions, no executable payloads.

Shares the existing queue's SQLite transaction boundary. Workers must hold the
OS lock for the entire cycle, including publication and supervision operations.
"""
from contextlib import contextmanager
import json
import hashlib
import os
import re
import sqlite3
from pathlib import Path
import time

from .controller import Queue
from .schema import digest

STATES = frozenset(("PENDING", "READY", "RUNNING", "TESTING", "REPAIRING",
                    "REVIEWING", "WAITING_FOR_QUOTA", "WAITING_FOR_RUNNER",
                    "BLOCKED_HUMAN", "COMPLETED", "FAILED"))
FT_D01_WAIT_LIMIT = 7 * 86400


def ft_d01_due(record, now):
    started = record.get("evidence", {}).get("started")
    retry = record.get("retry_at")
    return (type(started) in (float, int) and 0 < started <= now
            and now - started <= FT_D01_WAIT_LIMIT
            and type(retry) in (float, int) and 0 <= retry <= now)


def resume_fingerprint(record):
    return hashlib.sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()


def _hex(value, size):
    return type(value) is str and re.fullmatch("[0-9a-f]{%d}" % size, value) is not None


def _ft_claim(value):
    return (type(value) is dict and set(value) == {"expected", "at", "reconciled"}
            and _hex(value["expected"], 64)
            and type(value["at"]) in (float, int) and 0 < value["at"] <= time.time()
            and type(value["reconciled"]) is dict
            and set(value["reconciled"]) == {"reservation", "finished", "descendants", "outcome", "remote"}
            and _hex(value["reconciled"]["reservation"], 32)
            and type(value["reconciled"]["finished"]) in (float, int)
            and 0 < value["reconciled"]["finished"] <= value["at"]
            and value["reconciled"]["descendants"] == "stopped"
            and value["reconciled"]["outcome"] == "success"
            and value["reconciled"]["remote"] == "absent")


def _ft_fresh_reconciliation(e, expected, reconciliation, now):
    return (type(reconciliation) is dict and set(reconciliation) == {"at", "reconciled"}
            and _ft_claim({"expected": expected, **reconciliation})
            and e["test_once"]["at"] < reconciliation["at"] <= now
            and now - reconciliation["at"] <= 120
            and reconciliation["reconciled"] == e["test_once"]["reconciled"])


def _ft_unpublished(e):
    publications = e.get("publications")
    allowed = {"acceptance_checkpoint", "base", "baseline", "baseline_dir", "branch", "candidate",
               "candidate_dir", "candidate_stage", "failure", "generations", "owner_updated_permissions_at",
               "reference_retry", "repair_reason", "resume_once", "review_outcome", "reviewed", "reviews",
               "started", "startup_failure_reconciled", "test_once", "tests", "upstream", "publications"}
    return (set(e) <= allowed and "repair_once" not in e and e.get("failure") is None
            and e.get("reviewed") is False
            and (publications is None or type(publications) is list and not publications)
            and all(e.get(k) is None for k in ("intent", "pr", "head", "review_pending",
                                               "reviewed_dir", "patch", "intended_head", "merge")))


def _ft_repair_history(e):
    tests, retry = e.get("tests"), e.get("reference_retry")
    if (type(tests) is not dict or set(tests) != {"acceptance", "test_tracker_evidence.py", "test_tracker_evidence_ui.py"}
            or type(e.get("acceptance_checkpoint")) is not dict
            or json.dumps(tests, sort_keys=True) != json.dumps(e["acceptance_checkpoint"], sort_keys=True)
            or type(retry) is not dict
            or set(retry) != {"previous_test", "failure", "candidate_dir"}
            or not _ft_claim(retry["previous_test"]) or not _ft_claim(e.get("test_once"))
            or retry["previous_test"]["expected"] == e["test_once"]["expected"]
            or retry["previous_test"]["at"] >= e["test_once"]["at"]
            or retry["previous_test"]["reconciled"] != e["test_once"]["reconciled"]
            or type(e.get("started")) not in (float, int)
            or not 0 < e["started"] <= retry["previous_test"]["reconciled"]["finished"]
            or retry["candidate_dir"] != e.get("candidate_dir")
            or not _ft_resume(e.get("resume_once"), e.get("started"), e["test_once"])):
        return False
    failure = retry["failure"]
    if (type(failure) is not dict
            or set(failure) != {"directory", "exception", "exit_code", "generations", "observation", "operation", "stage", "version"}
            or failure.get("exception") != "ObservationCommandFailed"
            or failure.get("operation") != "acceptance" or failure.get("observation") != "reference"
            or type(failure.get("exit_code")) is not int or failure["exit_code"] != 1
            or type(failure.get("generations")) is not int or failure["generations"] != 2
            or failure.get("stage") != "TESTING" or type(failure.get("version")) is not int or failure["version"] != 1
            or not _hex(failure.get("directory"), 32)):
        return False
    for name, minimum in (("test_tracker_evidence.py", 4), ("test_tracker_evidence_ui.py", 3)):
        if type(tests[name]) is not int or not minimum <= tests[name] <= 1000:
            return False
    acceptance = tests["acceptance"]
    return (type(acceptance) is dict and set(acceptance) == {"version", "snapshot", "reference", "native"}
            and type(acceptance["version"]) is int and acceptance["version"] > 0
            and all(_hex(acceptance[k], 64) for k in ("snapshot", "reference", "native"))
            and all(_hex(e.get(k), 32) for k in ("candidate_dir", "baseline_dir"))
            and all(type(e.get(k)) is dict and bool(e[k])
                    and all(type(n) is str and _hex(h, 64) for n, h in e[k].items())
                    for k in ("baseline", "candidate")))


def _ft_resume(value, started, test):
    if (type(value) is not dict or set(value) != {"expected", "attempt", "source", "at", "candidate_only", "reconciled"}
            or value["candidate_only"] is not True or not _hex(value["expected"],64)
            or not _hex(value["attempt"],32) or not _hex(value["source"],64)
            or type(started) not in (int,float) or type(value["at"]) not in (int,float)
            or type(value["reconciled"]) is not dict):
        return False
    proof=value["reconciled"]
    return (set(proof)=={"reservation","finished","outcome","descendants","remote"}
            and _hex(proof["reservation"],32) and type(proof["finished"]) in (int,float)
            and proof["outcome"]=="failure" and proof["descendants"]=="stopped" and proof["remote"]=="absent"
            and 0 < started <= proof["finished"] < value["at"] <= test["reconciled"]["finished"]
            and proof["reservation"] != test["reconciled"]["reservation"])


class DevelopmentQueue(Queue):
    @contextmanager
    def exclusive_transaction(self):
        """FT-D01 deadline-sensitive writes must exclude commit-blocking readers."""
        db = sqlite3.connect(self.database, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN EXCLUSIVE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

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
        with self.exclusive_transaction() as db:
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
                    or not ft_d01_due(record, time.time())
                    or type(e.get("generations")) is not int or e["generations"] != 2
                    or type(e.get("reviews")) is not int or e["reviews"] != 1
                    or not _ft_repair_history(e)
                    or not _ft_fresh_reconciliation(e, expected, reconciliation, time.time())
                    or type(review) is not dict or set(review) != {"approved", "reason"}
                    or review["approved"] is not False or type(review["reason"]) is not str
                    or not 0 < len(review["reason"]) <= 2000 or not review["reason"].strip()
                    or not _ft_unpublished(e)):
                raise ValueError("FT-D01 correction state changed or is ambiguous")
            resumes = db.execute("SELECT detail FROM journal WHERE request_id='FT-D01' AND kind='RESUME_ONCE'").fetchall()
            if len(resumes) != 1 or json.loads(resumes[0][0]) != e["resume_once"]:
                raise ValueError("FT-D01 original recovery receipt differs from journal")
            # Rebuild the same trusted review snapshot inside the CAS transaction.
            # Lazy imports avoid a module cycle; this uses only bounded inventory,
            # pinned harness and diff assembly, never models or source execution.
            from scripts.p5_ft_d01 import Cycle
            from scripts.p5_ft_d01_scope import hashes, patch_paths
            from scripts.p5_ft_d01_acceptance import receipt_matches
            cycle = Cycle(None, self, Path(self.database).parent, e)
            baseline = cycle.restore("baseline_dir", e["baseline"])
            candidate = cycle.restore("candidate_dir", e["candidate"])
            snapshot = hashes(cycle.review_snapshot(baseline, candidate,
                                                    patch_paths(hashes(baseline), hashes(candidate))))
            if not receipt_matches(e["tests"], snapshot):
                raise ValueError("FT-D01 correction source receipt differs")
            if db.execute("SELECT 1 FROM development_tasks WHERE state IN ('RUNNING','TESTING','REPAIRING','REVIEWING')").fetchone():
                raise ValueError("shared development worker busy")
            if (not ft_d01_due(record, time.time())
                    or not _ft_fresh_reconciliation(e, expected, reconciliation, time.time())):
                raise ValueError("FT-D01 correction reconciliation or deadline expired")
            previous = {k: e.get(k) for k in ("candidate", "candidate_dir", "tests", "acceptance_checkpoint",
                                               "review_outcome", "test_once", "generations", "reviews")}
            e["repair_once"] = {"expected": expected, **reconciliation, "previous": previous}
            e.update(test_once={"expected": expected, **reconciliation}, tests=None,
                     acceptance_checkpoint=None, review_outcome=None, reviewed=False)
            db.execute("UPDATE development_tasks SET state='RUNNING',attempts=attempts+1,evidence=? WHERE id='FT-D01'",
                       (json.dumps(e, sort_keys=True),))
            self.event(db, "FT-D01", "REPAIR_ONCE", e["repair_once"], time.time())
            return {**record, "state": "RUNNING", "attempts": record["attempts"] + 1, "evidence": e}


    def approve_ft_d01_repair(self, expected):
        """Publish validation only after taking the database write lock."""
        from scripts.p5_ft_d01 import review_approved
        from scripts.p5_ft_d01_scope import Refused
        with self.exclusive_transaction() as db:
            row = db.execute("SELECT * FROM development_tasks WHERE id='FT-D01'").fetchone()
            record = dict(row) if row else {}
            e = json.loads(record.get("evidence", "{}"))
            record["evidence"] = e
            if (record.get("state") != "REVIEWING" or e != expected
                    or not e.get("repair_once") or e.get("candidate_stage") != "reviewed_pending"
                    or type(e.get("generations")) is not int or e["generations"] != 3
                    or type(e.get("reviews")) is not int or e["reviews"] != 2
                    or e.get("reviewed") is not False
                    or e.get("failure") is not None
                    or not review_approved(json.dumps(e.get("review_outcome")))):
                raise Refused("FT-D01 final correction approval state differs")
            claims = db.execute("SELECT detail FROM journal WHERE request_id='FT-D01' AND kind='REPAIR_ONCE'").fetchall()
            if len(claims) != 1 or json.loads(claims[0][0]) != e["repair_once"]:
                raise Refused("FT-D01 final correction claim differs from journal")
            pending = e["review_pending"]
            if not _hex(pending.get("directory"),32) or type(pending.get("patch")) is not dict:
                raise Refused("FT-D01 final correction approval receipt differs")
            e.update(candidate_stage="approved", reviewed=True, reviewed_dir=pending["directory"],
                     patch=pending["patch"], review_pending=None)
            payload = json.dumps(e, sort_keys=True)
            if not ft_d01_due(record, time.time()):
                raise Refused("FT-D01 bounded cycle deadline expired")
            reason = "FT-D01 candidate validated; awaiting FT-D01-PR"
            db.execute("UPDATE development_tasks SET state='BLOCKED_HUMAN',retry_at=0,last_error=?,evidence=? WHERE id='FT-D01'",
                       (reason,payload))
            self.event(db,"FT-D01","BLOCKED_HUMAN",{"error":reason},time.time())
            if not ft_d01_due(record, time.time()):
                raise Refused("FT-D01 bounded cycle deadline expired")
            return e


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
