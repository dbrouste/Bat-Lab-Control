"""Crash-safe at-most-once execution. A RUNNING record never expires silently."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time

from ai_quota.provider import collect
from .schema import IDENTIFIER, digest, validate


class Queue:
    def __init__(self, database):
        self.database = str(database)
        with self.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS requests (
                  id TEXT PRIMARY KEY, effect_key TEXT UNIQUE NOT NULL,
                  digest TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL,
                  retry_at REAL NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
                  run_id TEXT, result TEXT);
                CREATE UNIQUE INDEX IF NOT EXISTS one_running ON requests((1)) WHERE state='RUNNING';
                CREATE TABLE IF NOT EXISTS sources (
                  path TEXT PRIMARY KEY, hash TEXT NOT NULL, status TEXT NOT NULL, request_id TEXT);
                CREATE TABLE IF NOT EXISTS identities (
                  id TEXT PRIMARY KEY, digest TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS journal (
                  seq INTEGER PRIMARY KEY, at REAL NOT NULL, request_id TEXT,
                  kind TEXT NOT NULL, detail TEXT NOT NULL);
            """)

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.database, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def event(self, db, request_id, kind, detail, now):
        # Details are controller-owned, never raw JSON, prompts, stdout or secrets.
        previous = db.execute("SELECT kind,detail,at FROM journal WHERE request_id IS ? ORDER BY seq DESC LIMIT 1",
                              (request_id,)).fetchone()
        encoded = json.dumps(detail, sort_keys=True)
        if previous and previous["kind"] == kind:
            old_detail = json.loads(previous["detail"])
            if kind in ("WAITING_FOR_QUOTA", "OBSERVING"):
                old_detail.pop("retry_at", None)
                comparable = {k: v for k, v in detail.items() if k != "retry_at"}
                if old_detail == comparable:
                    return
            elif previous["detail"] == encoded:
                return
        db.execute("INSERT INTO journal(at,request_id,kind,detail) VALUES (?,?,?,?)",
                   (now, request_id, kind, encoded))

    def ingest(self, directory, *, legacy=None, now=None):
        now = time.time() if now is None else now
        directory = Path(directory)
        legacy = {} if legacy is None else legacy
        if directory.is_symlink():
            raise ValueError("request directory must not be a symlink")
        # Scan the whole durable inbox: GitHub may coalesce/drop pending pushes.
        for path in sorted(directory.glob("*.json")):
            name = path.name
            try:
                if path.is_symlink() or not path.is_file() or not re.fullmatch(IDENTIFIER + r"\.json", name):
                    raise ValueError("unsafe request path")
                if path.stat().st_size > 16384:
                    raise ValueError("request exceeds 16 KiB")
                raw = path.read_bytes()
                # Git's Windows checkout can convert LF to CRLF. Identity must
                # survive runner/OS changes without replaying historical files.
                file_hash = hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()
                with self.transaction() as db:
                    old = db.execute("SELECT * FROM sources WHERE path=?", (name,)).fetchone()
                    if old:
                        if old["hash"] != file_hash:
                            self.event(db, old["request_id"], "REJECTED_MUTATION", {"file": name}, now)
                        continue
                    if legacy.get(name) == file_hash:
                        db.execute("INSERT INTO sources VALUES (?,?,?,NULL)", (name, file_hash, "LEGACY_ARCHIVED"))
                        self.event(db, None, "LEGACY_ARCHIVED", {"file": name}, now)
                        continue
                    try:
                        data = validate(raw)
                    except (ValueError, UnicodeError, RecursionError):
                        db.execute("INSERT INTO sources VALUES (?,?,?,NULL)", (name, file_hash, "REJECTED"))
                        self.event(db, None, "REJECTED", {"file": name, "reason": "invalid schema"}, now)
                        continue
                    identity = data["request_id"]
                    effect = digest(data)
                    existing = db.execute("SELECT * FROM requests WHERE id=? OR effect_key=?",
                                          (identity, data["idempotency_key"])).fetchall()
                    alias = db.execute("SELECT digest FROM identities WHERE id=?", (identity,)).fetchone()
                    status = "ACCEPTED"
                    if alias and alias["digest"] != effect:
                        status = "REJECTED_CONFLICT"
                    elif existing:
                        status = "DUPLICATE" if all(r["digest"] == effect for r in existing) else "REJECTED_CONFLICT"
                    else:
                        db.execute("INSERT INTO requests(id,effect_key,digest,payload,state) VALUES (?,?,?,?,?)",
                                   (identity, data["idempotency_key"], effect, json.dumps(data), "PENDING"))
                    if status in ("ACCEPTED", "DUPLICATE"):
                        db.execute("INSERT OR IGNORE INTO identities VALUES (?,?)", (identity, effect))
                    db.execute("INSERT INTO sources VALUES (?,?,?,?)", (name, file_hash, status, identity))
                    self.event(db, identity, status, {"file": name, "digest": effect}, now)
            except (ValueError, OSError):
                with self.transaction() as db:
                    self.event(db, None, "REJECTED", {"file": name, "reason": "unsafe or unreadable path"}, now)

    def process_one(self, quota, execute, *, run_id, snapshot=collect, observation=True, now=None):
        live_clock = now is None
        now = time.time() if now is None else now
        reservation = None
        # Claim and quota admission are serialized with all other queue workers.
        # Crash between the two databases leaves quota locked, never double-runs.
        with self.transaction() as db:
            if db.execute("SELECT 1 FROM requests WHERE state='RUNNING'").fetchone():
                return False
            row = db.execute("SELECT * FROM requests WHERE state IN ('PENDING','WAITING_FOR_QUOTA','OBSERVING') AND retry_at<=? ORDER BY rowid LIMIT 1", (now,)).fetchone()
            if row is None:
                return False
            data = json.loads(row["payload"])
            identity = row["id"]
            if data["observation"] and data["task"] != "ai-review":
                db.execute("UPDATE requests SET state='OBSERVED' WHERE id=?", (identity,))
                self.event(db, identity, "OBSERVED", {"task": data["task"], "would_execute": True}, now)
                return True
            if data["task"] == "ai-review":
                snap = snapshot()
                # Collection completes after the queue scan. Compare its receipt
                # timestamp with the current clock, never the pre-RPC scan time.
                if live_clock:
                    now = time.time()
                quota.record_snapshot(snap)
                decision = quota.acquire("bat_lab", "request:" + identity, snap,
                                         necessary=True, observation=observation or data["observation"], now=now)
                if data["observation"]:
                    db.execute("UPDATE requests SET state='OBSERVED' WHERE id=?", (identity,))
                    self.event(db, identity, "OBSERVED", {"task": data["task"], "mode": decision.mode,
                               "reason": decision.reason, "would_admit": decision.reason == "observation: would admit"}, now)
                    return True
                if not decision.allowed or not decision.reservation:
                    state = "OBSERVING" if decision.reason == "observation: would admit" else "WAITING_FOR_QUOTA"
                    retry = max(now + 600, decision.retry_at or 0)
                    db.execute("UPDATE requests SET state=?,retry_at=? WHERE id=?", (state, retry, identity))
                    self.event(db, identity, state, {"mode": decision.mode, "reason": decision.reason, "retry_at": retry}, now)
                    return True
                reservation = decision.reservation
            db.execute("UPDATE requests SET state='RUNNING',attempts=attempts+1,run_id=? WHERE id=?", (run_id, identity))
            self.event(db, identity, "RUNNING", {"run_id": run_id, "reservation": reservation, "task": data["task"]}, now)
        # No retries of an effect once it has started; failures are terminal.
        outcome = "failure"
        try:
            result = execute(data)
            if type(result) is not int:
                raise ValueError("executor must return an exit code")
            outcome = "success" if result == 0 else "failure"
        except Exception:
            result = -1
        except BaseException:
            # Interrupted/unknown worker lifetime: retain RUNNING and reservation.
            raise
        else:
            pass
        if reservation:
            quota.finish(reservation, outcome, now=max(now, time.time()))
        with self.transaction() as db:
            state = "SUCCEEDED" if outcome == "success" else "FAILED"
            db.execute("UPDATE requests SET state=?,result=? WHERE id=?", (state, str(result), identity))
            self.event(db, identity, state, {"run_id": run_id, "exit_code": result}, now)
        return True

    def report(self):
        with self.transaction() as db:
            return {"states": dict(db.execute("SELECT state,COUNT(*) FROM requests GROUP BY state")),
                    "sources": dict(db.execute("SELECT status,COUNT(*) FROM sources GROUP BY status")),
                    "runs": [dict(r) for r in db.execute("SELECT id,state,attempts,run_id,result,retry_at FROM requests")],
                    "journal": [dict(r) for r in db.execute("SELECT * FROM journal ORDER BY seq")]}
