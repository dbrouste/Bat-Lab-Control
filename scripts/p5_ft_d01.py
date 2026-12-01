"""One bounded shared-queue cycle for FT-D01."""
import os
import json
import re
import sys
import subprocess
import time
import uuid

from ai_quota import runtime
from ai_quota.engine import Decision, Snapshot, decide
from control_queue.development import DevelopmentQueue, cycle_lock, resume_fingerprint, ft_d01_due, FT_D01_WAIT_LIMIT
from control_queue.schema import strict_json
from scripts.p4_source_worker import IsolationUnavailable, WorkerCommandFailed
from scripts.p5_ft_d01_acceptance import CASE_CONTRACT, HARNESS_SOURCE, accept, receipt_matches
from scripts.p5_ft_d01_api import HttpFailure, LiveAPI, RunnerWait, positive_id
from scripts.p5_ft_d01_scope import (
    BRANCH, DEFINITION, HARNESS, REQUIRED, SPEC, TASK_ID, Refused,
    check_directory, checked_stat, hashes, inventory, object_id, patch_paths,
    safe_name, validate_request,
)

IN_FLIGHT = {"RUNNING", "TESTING", "REPAIRING", "REVIEWING"}
TERMINAL = {"FAILED", "BLOCKED_HUMAN", "COMPLETED"}
MAX_GENERATIONS = 3
MAX_REVIEWS = 3
WAIT = 600
WAIT_LIMIT = FT_D01_WAIT_LIMIT
CI_LIMIT = 24 * 3600
REVIEW_FILE = "ft-d01-review.patch"


def write_snapshot(root, files, *, anchor):
    check_directory(root.parent, anchor=anchor)
    root.mkdir(exist_ok=False)
    for name, data in sorted(files.items()):
        safe_name(name)
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        check_directory(path.parent, anchor=anchor)
        with path.open("xb") as stream:
            stream.write(data)


def ordered_diff(baseline, current, changes):
    import difflib

    chunks = []
    for path in sorted(changes):
        before = baseline.get(path, b"").decode("utf-8-sig").splitlines(keepends=True)
        after = current[path].decode("utf-8-sig").splitlines(keepends=True)
        # Include explicit separators and original byte receipts for line-ending-only edits.
        chunks.append(f"\nFILE {path} SHA256 {hashes({path: current[path]})[path]}\n")
        chunks.extend(difflib.unified_diff(before, after, "a/" + path, "b/" + path))
    patch = "".join(chunks).encode("utf-8")
    if len(patch) > 512 * 1024:
        raise Refused("review patch exceeds bound")
    return patch


def review_approved(value):
    if type(value) is not str:
        return False
    try:
        result = strict_json(value)
    except (ValueError, RecursionError):
        return False
    return (type(result) is dict and set(result) == {"approved", "reason"}
            and result["approved"] is True and type(result["reason"]) is str
            and 0 < len(result["reason"]) <= 2000 and bool(result["reason"].strip()))


class Cycle:
    def __init__(self, api, queue, state, evidence):
        self.api = api
        self.queue = queue
        self.state = state
        self.e = evidence
        self.stage = "RUNNING"
        self.quota = None

    def save(self, state=None, *, reason=None, retry_at=0, **evidence):
        self.stage = state or self.stage
        self.e.update(evidence)
        self.queue.update(TASK_ID, self.stage, error=reason, retry_at=retry_at, evidence=self.e)

    def wait(self, state, reason, retry_at=0):
        self.save(state, reason=reason, retry_at=max(time.time() + WAIT, retry_at))

    def stop(self, reason):
        self.save("BLOCKED_HUMAN", reason=reason)

    def fail_stop(self, exc, operation, reason):
        """Receipt storage must never decide whether the task stays in flight."""
        if self.e.get("test_once") and self.e.get("candidate_stage") == "approved":
            self.e.update(candidate_stage="reviewed_pending", reviewed=False)
        try:
            if not self.e.get("failure"):
                self.failure(exc, operation)
        except Exception:
            pass
        finally:
            self.stop(reason)

    def test_refusal(self, exc, phase):
        """Bounded pre-claim evidence without changing task state or its nonce."""
        reasons = {
            "live issue authorization revoked": "authorization_revoked",
            "FT-D01 requires the deployed controller on main": "deployment_identity",
            "controller source differs from protected main": "controller_identity",
            "host worker inventory unavailable or busy": "host_busy",
            "required runner unavailable or busy": "runner_busy",
            "another maintenance run is active": "maintenance_busy",
            "runner job identity unavailable": "runner_identity",
            "legacy descendants not verified stopped": "descendants_uncertain",
            "legacy reservation not unambiguously closed in failure": "reservations_uncertain",
            "shared development worker busy": "development_busy",
            "FT-D01 test state changed or is ambiguous": "task_changed",
            "FT-D01 correction state changed or is ambiguous": "task_changed",
            "correction requires matching completed acceptance receipts": "acceptance_incomplete",
            "test request or expected state differs": "request_changed",
            "FT-D01 bounded cycle deadline expired": "task_deadline",
            "quota mode or active reservation refused": "quota_busy",
            "test source or remote state differs": "remote_changed",
        }
        data = {"version": 1, "phase": phase, "exception": type(exc).__name__[:64]}
        if isinstance(exc, runtime.QuotaDeferred):
            data["reason"] = "quota_unavailable"
        if isinstance(exc, (Refused, RunnerWait, ValueError)):
            data["reason"] = reasons.get(str(exc), "other_fixed_refusal")
        if isinstance(exc, HttpFailure):
            data["http_status"] = exc.status if type(exc.status) is int and 0 <= exc.status <= 599 else 0
            data["repository"] = exc.repo if exc.repo in {"dbrouste/Bat-Lab-Control", "dbrouste/Bat-Acoustic-Analyser", "dbrouste/bat_full_spectrum_processing"} else "unknown"
        try:
            directory = self.workdir()
            with (directory / "test-refusal.json").open("x", encoding="utf-8") as stream:
                json.dump(data, stream, sort_keys=True)
            data["directory"] = directory.name
        except Exception as error:
            data["receipt_error"] = type(error).__name__[:64]
        try:
            with self.queue.transaction() as db:
                self.queue.event(db, TASK_ID, "TEST_REFUSED", data, time.time())
        except Exception:
            data["journal_unavailable"] = True
        print("FT_D01_TEST_REFUSAL: " + json.dumps(data, sort_keys=True), flush=True)

    def failure(self, exc, operation, directory=None, *, cleanup_error=None):
        # No exception message, argv, stdout or stderr can enter this receipt.
        receipt = {"version": 1, "operation": operation, "stage": self.stage,
                   "exception": type(exc).__name__[:64],
                   "generations": self.e.get("generations", 0)}
        code = getattr(exc, "returncode", None)
        if type(code) is int and -(2**31) <= code < 2**32:
            receipt["exit_code"] = code
        def numeric(value):
            return value if type(value) is int and -(2**31) <= value < 2**32 else None
        if isinstance(exc, OSError):
            receipt["errno"] = numeric(exc.errno)
            receipt["winerror"] = numeric(getattr(exc, "winerror", None))
        if cleanup_error is not None:
            receipt["output_cleanup_errno"] = numeric(cleanup_error.errno)
            receipt["output_cleanup_winerror"] = numeric(getattr(cleanup_error, "winerror", None))
            receipt["output_confined"] = True
        from scripts.p5_ft_d01_api import ModelCommandFailed, ObservationCommandFailed
        if isinstance(exc, ModelCommandFailed):
            receipt["diagnostics"] = exc.diagnostics
        if isinstance(exc, ObservationCommandFailed):
            receipt["observation"] = exc.observation
        directory = directory or self.workdir()
        check_directory(directory, anchor=self.state)
        try:
            with (directory / "failure.json").open("x", encoding="utf-8") as stream:
                json.dump(receipt, stream, sort_keys=True)
        except OSError as error:
            receipt["receipt_io_error"] = type(error).__name__[:64]
        self.save(failure={"directory": directory.name, **receipt})

    def preflight(self):
        self.api.authorize()
        try:
            self.api.runner()
        except HttpFailure:
            raise RunnerWait("runner inventory request unavailable") from None

    def quota_preflight(self):
        if self.quota is not None:
            return
        self.quota = self.api.quota()
        if not self.api.quota_active() or self.quota.summary()["active"]:
            raise runtime.QuotaDeferred(Decision(False, "BUSY", "quota mode or reservation refused"))
        snap = self.api.snapshot()
        decision = decide(self.quota.policy, snap, time.time())
        if not decision.allowed:
            self.quota.record_snapshot(snap)
            raise runtime.QuotaDeferred(decision)

    def workdir(self):
        parent = self.state / TASK_ID
        parent.mkdir(exist_ok=True)
        check_directory(parent, anchor=self.state)
        path = parent / uuid.uuid4().hex
        path.mkdir(exist_ok=False)
        return path

    def inventory(self, root, *, worker_temp=False):
        return inventory(root, worker_temp=worker_temp, anchor=self.state)

    def write_snapshot(self, root, files):
        write_snapshot(root, files, anchor=self.state)

    def restore(self, field, expected):
        directory = self.e[field]
        if not re.fullmatch("[0-9a-f]{32}", directory):
            raise Refused("invalid snapshot identity")
        files = self.inventory(self.state / TASK_ID / directory / "receipt")
        if hashes(files) != expected:
            raise Refused("saved source digest differs")
        return files

    def baseline(self):
        if "baseline" in self.e:
            return self.restore("baseline_dir", self.e["baseline"])
        if self.api.ref_target() != (None, None):
            raise Refused("reserved target branch or PR already exists")
        self.api.authorize()
        base, upstream, files = self.api.source()
        directory = self.workdir()
        self.write_snapshot(directory / "receipt", files)
        original = hashes(self.inventory(directory / "receipt"))
        if original != hashes(files):
            raise Refused("baseline export digest differs")
        self.save(base=object_id(base), upstream=object_id(upstream),
                  baseline=original, baseline_dir=directory.name, branch=BRANCH)
        return files

    def stage_source(self, directory, files):
        source = directory / "source"
        upstream = directory / "upstream"
        target_files = {path: data for path, data in files.items()
                        if not path.startswith("upstream/")}
        upstream_files = {path.removeprefix("upstream/"): data for path, data in files.items()
                          if path.startswith("upstream/")}
        self.write_snapshot(source, target_files)
        self.write_snapshot(upstream, upstream_files)
        return source, self.api.worker(source, directory)

    def staged_files(self, source):
        files = self.inventory(source, worker_temp=True)
        if any(path.startswith("upstream/") for path in files):
            raise Refused("unexpected upstream inside writable source")
        files.update({"upstream/" + path: data for path, data in
                      self.inventory(source.parent / "upstream").items()})
        return files

    def review_snapshot(self, baseline, files, changed):
        return {**files, HARNESS: HARNESS_SOURCE,
                REVIEW_FILE: ordered_diff(baseline, files, changed)}

    def repair_deadline(self):
        if self.e.get("repair_once") and not ft_d01_due({"evidence": self.e, "retry_at": 0}, time.time()):
            raise Refused("FT-D01 bounded cycle deadline expired")

    def model(self, worker, directory, prompt, *, review=False):
        count = "reviews" if review else "generations"
        limit = MAX_REVIEWS if review else MAX_GENERATIONS
        if self.e.get(count, 0) >= limit:
            raise Refused("bounded AI attempts exhausted")
        self.preflight()
        snap = self.api.snapshot()
        # The shared admission API treats None as a request to read again.
        # Represent a failed read explicitly so this turn remains fail-closed.
        if snap is None:
            snap = Snapshot(time.time(), ())
        self.repair_deadline()
        with runtime.admission("FT-D01:" + ("review" if review else "generation"),
                               quota=self.quota, snapshot=snap,
                               observation=not self.api.quota_active()):
            self.repair_deadline()
            self.save(**{count: self.e.get(count, 0) + 1})
            # CLI final messages are private host output, never source/receipt
            # artifacts. MXC denies this home even to a writable model worker.
            private = directory / "codex-home"
            private.mkdir(exist_ok=True)
            check_directory(private, anchor=self.state)
            output = private / ("review.json" if review else "generation.txt")
            returned = False
            try:
                self.repair_deadline()
                result = worker.generate(prompt, output, review=review)
                returned = True
                output.unlink(missing_ok=True)
                return result
            except BaseException as exc:
                cleanup_error = exc if returned and isinstance(exc, OSError) else None
                try:
                    output.unlink(missing_ok=True)
                except OSError as error:
                    cleanup_error = error  # Confined outside all source exports.
                try:
                    self.failure(exc, "review" if review else "generation", directory,
                                 cleanup_error=cleanup_error)
                except Exception:
                    pass  # Never mask an uncertain timeout before admission sees it.
                raise

    def generate(self, baseline, previous):
        self.quota_preflight()
        generation = self.e.get("generations", 0)
        if generation >= MAX_GENERATIONS:
            raise Refused("bounded code repairs exhausted")
        self.preflight()
        directory = self.workdir()
        source, worker = self.stage_source(directory, previous)
        try:
            self.preflight()
            worker.probe(review=True)
            worker.probe()
            if hashes(self.staged_files(source)) != hashes(previous):
                raise Refused("write probe changed source")
            action = self.e.get("repair_reason")
            repair = {
                "tests": "Repair the previous synthetic-test failure and finish the fixed task.",
                "review": "Address the independent review refusal. Recheck the full task.",
                "ci": "Correct the failing fixed CI workflow regressions in the previous candidate.",
                "incomplete": "Complete the required source and executable regression tests.",
            }.get(action, "Implement the fixed task.")
            if self.e.get("repair_once"):
                feedback = self.e["repair_once"]["previous"]["review_outcome"]["reason"]
                repair += ("\nAddress this bounded review feedback within the fixed scope only; "
                           "add executable synthetic regressions for both defects: " + json.dumps(feedback))
            self.save("REPAIRING" if generation else "RUNNING")
            output = self.model(worker, directory, SPEC + "\n" + CASE_CONTRACT + "\n" + repair)
            files = self.staged_files(source)
            changed = patch_paths(hashes(baseline), hashes(files))
            if output == "SCOPE_UNAVAILABLE":
                raise Refused("exact evidence unavailable in fixed source scope")
            publication = self.e.get("publications", [])
            repeats_failed_head = (publication and
                                   hashes({path: files[path] for path in changed})
                                   == publication[-1]["patch"])
            directory = self.workdir()
            self.write_snapshot(directory / "receipt", files)
            self.save(candidate=hashes(files), candidate_dir=directory.name,
                      candidate_stage=("test" if REQUIRED | {"bat_analyser/window.py"} <= changed
                                       and not repeats_failed_head else "repair"),
                      tests=None, reviewed=None,
                      repair_reason="ci" if repeats_failed_head else "incomplete")
            return files
        finally:
            if sys.exc_info()[0] is not None:
                try:
                    worker.close()
                except Exception:
                    pass  # Preserve the original uncertain-worker exception.
            else:
                worker.close()

    def test_and_review(self, baseline, files):
        self.repair_deadline()
        if self.e["candidate_stage"] == "review":
            self.quota_preflight()
        self.preflight()
        directory = self.workdir()
        changed = patch_paths(hashes(baseline), hashes(files))
        tested = self.review_snapshot(baseline, files, changed)
        expected = hashes(tested)
        source, worker = self.stage_source(directory, tested)
        if self.e.get("repair_once"):
            worker.before_observation = self.repair_deadline

        def unchanged():
            if hashes(self.staged_files(source)) != expected:
                raise Refused("source digest changed during test or review")

        def authorize_observation():
            self.api.authorize()
            self.repair_deadline()

        try:
            if (self.e["candidate_stage"] == "test"
                    or not receipt_matches(self.e.get("tests"), expected)):
                self.preflight()
                self.save("TESTING")
                worker.probe(review=True)
                unchanged()
                self.repair_deadline()
                try:
                    results = {"acceptance": accept(worker, source, expected,
                                                    authorize=authorize_observation)}
                except WorkerCommandFailed as exc:
                    unchanged()
                    if self.e.get("test_once"):
                        self.failure(exc, "acceptance", directory)
                    self.save(candidate_stage="repair", repair_reason="tests")
                    return
                unchanged()
                if self.e.get("test_once"):
                    self.save(acceptance_checkpoint=dict(results))
                suites = [("test_tracker_evidence.py", 4), ("test_tracker_evidence_ui.py", 3)]
                for pattern, minimum in suites:
                    self.api.authorize()
                    self.repair_deadline()
                    try:
                        result = worker.run_tests(pattern)
                    except WorkerCommandFailed as exc:
                        unchanged()
                        if self.e.get("test_once"):
                            self.failure(exc, "supplemental_tests", directory)
                        self.save(candidate_stage="repair", repair_reason="tests")
                        return
                    unchanged()
                    count = result.get("tests")
                    if (type(count) is not int or not minimum <= count <= 1000
                            or any(type(result.get(key)) is not int or result[key] != 0
                                   for key in ("failures", "errors", "skipped"))):
                        self.save(candidate_stage="repair", repair_reason="tests")
                        return
                    results[pattern] = count
                    if self.e.get("test_once"):
                        self.save(acceptance_checkpoint=dict(results))
                self.save(candidate_stage="review", tests=results)
            self.quota_preflight()
            self.preflight()
            self.save("REVIEWING")
            worker.probe(review=True)
            unchanged()
            review = self.model(worker, directory, (
                SPEC + "\n" + CASE_CONTRACT +
                "\nIndependently review the complete exact diff in ft-d01-review.patch and the "
                "corresponding files and synthetic tests. Verify functional and numerical "
                "identity and trace cleanup against pinned upstream. Read only. Refuse "
                "unproved evidence or weak tests. Return only JSON with an approved boolean "
                "and a short nonempty reason."
            ), review=True)
            unchanged()
            if self.e.get("test_once"):
                try:
                    decision = strict_json(review)
                    if (type(decision) is dict and set(decision) == {"approved", "reason"}
                            and type(decision["approved"]) is bool and type(decision["reason"]) is str
                            and 0 < len(decision["reason"]) <= 2000 and decision["reason"].strip()):
                        # Private structured decision; never emitted to Actions.
                        self.save(review_outcome=decision)
                except (ValueError, RecursionError):
                    pass
            self.repair_deadline()
            if (not review_approved(review) or self.e.get("test_once")
                    and not review_approved(json.dumps(self.e.get("review_outcome")))):
                self.save(candidate_stage="repair", repair_reason="review", reviewed=False)
                return
            patch = hashes({path: files[path] for path in changed})
            if self.e.get("test_once"):
                self.save(candidate_stage="reviewed_pending", reviewed=False,
                          review_pending={"directory": directory.name, "patch": patch})
            else:
                self.save(candidate_stage="approved", reviewed=True, reviewed_dir=directory.name, patch=patch)
        finally:
            if sys.exc_info()[0] is not None:
                try:
                    worker.close()
                except Exception:
                    pass
            else:
                worker.close()
        if self.e.get("test_once"):
            unchanged()

    def remark(self, key, text):
        if not self.e.get(key):
            self.api.authorize()
            self.save(**{key: True})
            try:
                self.api.comment(text)
            except HttpFailure:
                self.save(reason="issue status comment delivery unconfirmed")

    def publish(self, baseline, files):
        self.preflight()
        old = self.e.get("head")
        number = self.e.get("pr")
        if self.api.base() != self.e["base"] or self.api.ref_target() != (old, number):
            raise Refused("base, reserved branch or PR moved; renewed review required")
        if number:
            pr = self.api.pull(number)
            if pr["state"] != "open" or pr["head"]["sha"] != old:
                raise Refused("existing PR cannot be updated safely")
        if not self.e.get("reviewed") or not self.e.get("tests"):
            raise Refused("missing exact test and review receipts")
        if hashes(files) != self.e["candidate"]:
            raise Refused("candidate contents changed before publication")
        changes = patch_paths(hashes(baseline), hashes(files))
        reviewed_dir = self.e.get("reviewed_dir", "")
        if not re.fullmatch("[0-9a-f]{32}", reviewed_dir):
            raise Refused("missing reviewed snapshot identity")
        reviewed_source = self.state / TASK_ID / reviewed_dir / "source"
        expected = hashes(self.review_snapshot(baseline, files, changes))
        if hashes(self.staged_files(reviewed_source)) != expected:
            raise Refused("reviewed snapshot changed before publication")
        if not receipt_matches(self.e["tests"], expected):
            raise Refused("missing supervised acceptance for reviewed source")
        patch = {path: files[path] for path in changes}
        if hashes(patch) != self.e["patch"]:
            raise Refused("tested patch digest differs")
        base = self.e["base"]
        self.api.authorize()
        self.save(target_policy_available_at_publication=self.api.policy() is not None)
        if old is None:
            self.save(intent="prepare commit")
            commit = object_id(self.api.prepare_commit(base, base, patch))
            self.api.confirm_content(commit, base, self.e["patch"], parent=base)
            self.api.authorize()
            if self.api.base() != base or self.api.ref_target() != (None, None):
                raise Refused("base, reserved branch or PR moved before publication")
            self.save(intent="create branch", intended_head=commit)
            self.api.publish_ref(commit)
        else:
            previous = self.e["publications"][-1]
            if previous["head"] != old or previous["base"] != base:
                raise Refused("previous exact publication receipt missing")
            if previous["patch"] == self.e["patch"]:
                raise Refused("corrective candidate repeats the failed head contents")
            delta = set(previous["patch"]) | set(patch)
            additions = {path: files[path] for path in delta if path in files}
            self.save(intent="conditionally advance branch", intended_head=None, previous_head=old)
            commit = object_id(self.api.advance_ref(old, additions, delta - files.keys()))
            self.save(intended_head=commit)
            self.api.confirm_content(commit, base, self.e["patch"], parent=old)
        if self.api.ref_target() != (commit, number):
            raise Refused("published branch identity unconfirmed")
        self.api.authorize()
        if number is None:
            self.save(intent="open PR")
            pr = self.api.open_pr()
            number = positive_id(pr["number"])
            if pr["head"]["sha"] != commit or pr["state"] != "open":
                raise Refused("created PR head differs")
        if self.api.ref_target() != (commit, number):
            raise Refused("published PR identity unconfirmed")
        self.api.authorize()
        if self.api.base() != base:
            raise Refused("target base moved before CI dispatch")
        dispatched_at = int(time.time()) - 3
        self.save(intent="dispatch CI", head=commit, pr=number, dispatch_at=dispatched_at,
                  target_policy_verified=False)
        self.api.dispatch()
        publications = [*self.e.get("publications", []),
                        {"head": commit, "base": base, "pr": number, "patch": self.e["patch"],
                         "tests": self.e["tests"], "reviewed": True}]
        self.save(intent=None, candidate_stage="published", ci_runs=[], publications=publications)
        self.remark("publication_note_" + str(self.e["generations"]),
                    f"FT-D01 PR #{number} head {commit}. Synthetic target and controller acceptance "
                    "tests passed, and independent source review approved. Awaiting exact-head "
                    "CI and protected develop verification.")
        self.wait("WAITING_FOR_RUNNER", "awaiting exact-head target CI")

    def supervise(self):
        self.preflight()
        head, number, base = self.e["head"], self.e["pr"], self.e["base"]
        receipt = self.e["publications"][-1]
        if (not self.e.get("reviewed") or not self.e.get("tests", {}).get("acceptance")
                or receipt != {"head": head, "base": base, "pr": number, "patch": self.e["patch"],
                               "tests": self.e["tests"], "reviewed": True}):
            raise Refused("exact published head lacks test and review receipts")
        pr = self.api.pull(number)
        if pr["head"]["sha"] != head:
            raise Refused("PR head moved; renewed testing and review required")
        if pr.get("merged") is not True:
            if self.api.ref_target() != (head, number) or pr["state"] != "open":
                raise Refused("published branch or PR changed")
            if self.api.base() != base:
                raise Refused("target base moved; renewed testing and review required")
        result, runs, checks, _ = self.api.ci(head, self.e["dispatch_at"])
        self.save(ci_runs=runs, ci_result=result)
        if result == "failed":
            if pr.get("merged") or self.e.get("generations", 0) >= MAX_GENERATIONS:
                raise Refused("exact-head CI failed and corrective budget exhausted")
            self.save(candidate_stage="repair", repair_reason="ci")
            self.wait("WAITING_FOR_RUNNER", "exact-head CI failed; bounded correction scheduled")
            return
        now = time.time()
        if result != "passed":
            if now - self.e["dispatch_at"] > CI_LIMIT:
                raise Refused("exact-head CI evidence deadline expired")
            self.wait("WAITING_FOR_RUNNER", "awaiting exact-head target CI")
            return
        self.api.authorize()
        policy = self.api.policy()
        if policy is None:
            self.remark("policy_note", f"FT-D01 PR #{number} head {head} passed exact-head CI. "
                        "Protected develop policy is unavailable; owner validation is needed.")
            raise Refused("target protection unavailable; reviewed PR awaits owner validation")
        required, approvals = policy
        self.save(target_policy_verified=True, required_checks=sorted(required))
        succeeded = {check["name"] for check in checks
                     if check.get("head_sha") == head and check.get("conclusion") == "success"
                     and check.get("status") == "completed"
                     and (check.get("app") or {}).get("id") == 15368}
        if not required <= succeeded or self.api.approvals(number, head) < approvals:
            if now - self.e["dispatch_at"] > WAIT_LIMIT:
                raise Refused("required target checks or GitHub approvals deadline expired")
            self.wait("WAITING_FOR_RUNNER", "awaiting required protected target checks or reviews")
            return
        self.api.authorize()
        if pr.get("merged") is not True:
            if self.api.base() != base or self.api.ref_target() != (head, number):
                raise Refused("target refs moved before protected merge")
            self.save(intent="merge exact head")
            self.api.merge(number, head)
            pr = self.api.pull(number)
        if pr["head"]["sha"] != head or not self.api.merged(pr, base, self.e["patch"]):
            raise Refused("exact protected merge could not be established")
        merged = object_id(pr["merge_commit_sha"])
        self.save(intent=None, merge=merged)
        self.remark("completion_note", f"FT-D01 PR #{number}, reviewed head {head}, "
                    f"verified protected develop commit {merged}. Synthetic tests, independent "
                    "review, and exact-head CI passed.")
        self.save("COMPLETED")

    def execute(self):
        if self.e.get("intent"):
            raise Refused("remote write unconfirmed; reconcile reserved branch and exact content")
        if time.time() - self.e.get("started", time.time()) > WAIT_LIMIT:
            raise Refused("FT-D01 bounded cycle deadline expired")
        self.preflight()
        if self.e.get("candidate_stage") == "published":
            self.supervise()
            return
        baseline = self.baseline()
        if self.api.base() != self.e["base"]:
            raise Refused("target base moved; renewed snapshot and review required")
        if self.api.ref_target() != (self.e.get("head"), self.e.get("pr")):
            raise Refused("target branch or PR moved; renewed review required")
        candidate = (self.restore("candidate_dir", self.e["candidate"])
                     if self.e.get("candidate") else baseline)
        with runtime.ai_session():
            for _ in range(MAX_GENERATIONS + 1):
                stage = self.e.get("candidate_stage")
                if stage == "approved":
                    break
                if stage in {None, "repair"}:
                    candidate = self.generate(baseline, candidate)
                    if self.e.get("resume_once"):
                        self.stop("single recovery candidate registered; no further recovery cycles authorized")
                        return
                if self.e["candidate_stage"] in {"test", "review"}:
                    self.test_and_review(baseline, candidate)
            else:
                raise Refused("bounded controller attempts exhausted")
        self.publish(baseline, candidate)


def run_cycle(api=None, *, resume_request=None, test_request=None, repair_request=None):
    """Run exactly one fixed FT-D01 cycle using the shared development lock."""
    api = LiveAPI() if api is None else api
    trusted_state = api.state()
    state = check_directory(trusted_state, anchor=trusted_state)
    database = state / "development.sqlite3"
    lock_path = state / "p4-development.lock"
    # lexists detects dangling links too.
    for path in (database, lock_path):
        if os.path.lexists(path):
            checked_stat(path)
    with cycle_lock(lock_path) as locked:
        if not locked:
            return "LOCK_UNAVAILABLE"
        queue = DevelopmentQueue(database)
        try:
            queue.register(DEFINITION)
        except ValueError:
            with queue.transaction() as db:
                queue.event(db, TASK_ID, "REFUSED", {"reason": "task definition collision"}, time.time())
            return "DEFINITION_COLLISION"
        record = queue.get(TASK_ID)
        resumed = False
        testing = False
        repairing = False
        if record["state"] in IN_FLIGHT:
            cycle = Cycle(api, queue, state, record["evidence"])
            if not record["evidence"].get("resume_once"):
                cycle.stop("interrupted FT-D01; reconcile descendants, quota and remote intent")
                return cycle.stage
            validating = bool(record["evidence"].get("test_once"))
            cycle.fail_stop(InterruptedError(), "interrupted_validation" if validating else "interrupted_recovery",
                            "interrupted FT-D01 validation; reconcile descendants and quota; no automatic retry" if validating
                            else "interrupted single recovery; reconcile descendants and quota; no automatic retry")
            return cycle.stage
        # Decode operator configuration only after interrupted claims are stopped.
        if repair_request is not None:
            if (resume_request is not None or test_request is not None
                    or type(repair_request) is not str or len(repair_request) > 64):
                return "REQUEST_REFUSED"
            test_request = repair_request
            repairing = True
        if (test_request is not None and (type(test_request) is not str or len(test_request) > 64)
                or resume_request is not None and test_request is not None):
            return "REQUEST_REFUSED"
        if type(resume_request) is str:
            if len(resume_request) > 256:
                return "REQUEST_REFUSED"
            try:
                resume_request = strict_json(resume_request)
            except (ValueError, RecursionError):
                return "REQUEST_REFUSED"
            if type(resume_request) is not dict:
                return "REQUEST_REFUSED"
        if test_request is not None:
            claimed = False
            phase = "request"
            cycle = Cycle(api, queue, state, record["evidence"])
            try:
                if (resume_request is not None or type(test_request) is not str
                        or not re.fullmatch("[0-9a-f]{64}", test_request)
                        or resume_fingerprint(record) != test_request):
                    raise Refused("test request or expected state differs")
                phase = "authorization"
                api.authorize()
                phase = "runner"
                api.runner()
                phase = "deadline"
                if (repairing and not ft_d01_due(record, time.time())
                        or not repairing and time.time() - cycle.e.get("started", 0) > WAIT_LIMIT):
                    raise Refused("FT-D01 bounded cycle deadline expired")
                phase = "quota"
                if not api.quota_active() or api.quota().summary()["active"]:
                    raise Refused("quota mode or active reservation refused")
                phase = "baseline"
                baseline = cycle.restore("baseline_dir", cycle.e["baseline"])
                phase = "candidate"
                candidate = cycle.restore("candidate_dir", cycle.e["candidate"])
                phase = "scope"
                patch_paths(hashes(baseline), hashes(candidate))
                if repairing:
                    expected = hashes(cycle.review_snapshot(baseline, candidate,
                                                           patch_paths(hashes(baseline), hashes(candidate))))
                    if (not receipt_matches(cycle.e.get("tests"), expected)
                            or cycle.e.get("acceptance_checkpoint") != cycle.e.get("tests")):
                        raise Refused("correction requires matching completed acceptance receipts")
                    phase = "quota"
                    cycle.quota_preflight()
                    # Reuse every admission rule without reserving a session:
                    # cadence, pacing, project budget, priority and freshness.
                    decision = cycle.quota.acquire("bat_lab", "FT-D01:repair-preflight",
                                                   api.snapshot(), necessary=True, observation=True)
                    if decision.reason != "observation: would admit":
                        raise runtime.QuotaDeferred(decision)
                observed_at = time.time()
                phase = "remote"
                if api.base() != cycle.e["base"] or api.ref_target() != (None, None):
                    raise Refused("test source or remote state differs")
                phase = "descendants"
                proof = api.reconcile_candidate(state / TASK_ID / cycle.e["candidate_dir"])
                phase = "rehash"
                cycle.restore("baseline_dir", cycle.e["baseline"])
                cycle.restore("candidate_dir", cycle.e["candidate"])
                reconciliation = {"at": observed_at if repairing else time.time(), "reconciled": proof}
                phase = "claim"
                if repairing:
                    record = queue.repair_ft_d01(test_request, reconciliation)
                    claimed = True
                    cycle.e = record["evidence"]
                else:
                    queue.test_ft_d01(test_request, reconciliation)
                    claimed = True
                    cycle.e["test_once"] = {"expected": test_request, **reconciliation}
                    record = queue.get(TASK_ID)
                resumed = testing = True
            except (Exception, runtime.QuotaDeferred) as exc:
                if claimed:
                    cycle.fail_stop(exc, "validation_claim", "FT-D01 validation claim interrupted; no automatic retry")
                    return cycle.stage
                cycle.test_refusal(exc, phase)
                return "TEST_REFUSED"
        if resume_request is not None:
            try:
                cycle = Cycle(api, queue, state, record["evidence"])
                if (type(resume_request) is not dict or set(resume_request) != {"expected", "attempt", "source"}
                        or any(not isinstance(resume_request[k], str) for k in resume_request)
                        or not re.fullmatch("[0-9a-f]{64}", resume_request["expected"])
                        or not re.fullmatch("[0-9a-f]{64}", resume_request["source"])
                        or not re.fullmatch("[0-9a-f]{32}", resume_request["attempt"])
                        or resume_fingerprint(record) != resume_request["expected"]):
                    raise Refused("resume request or expected state differs")
                cycle.preflight()
                cycle.quota_preflight()
                baseline = cycle.restore("baseline_dir", cycle.e["baseline"])
                directory = state / TASK_ID / resume_request["attempt"]
                partial = cycle.staged_files(directory / "source")
                patch_paths(hashes(baseline), hashes(partial))
                from control_queue.schema import digest
                if (digest(hashes(partial)) != resume_request["source"]
                        or api.base() != cycle.e["base"] or api.ref_target() != (None, None)):
                    raise Refused("resume source or remote state differs")
                proof = api.reconcile_attempt(directory)
                if digest(hashes(cycle.staged_files(directory / "source"))) != resume_request["source"]:
                    raise Refused("partial source moved during reconciliation")
                queue.resume_ft_d01(resume_request["expected"],
                                    {**resume_request, "at": time.time(), "candidate_only": True,
                                     "reconciled": proof})
                record = queue.get(TASK_ID)
                resumed = True
            except (Exception, runtime.QuotaDeferred):
                # Failed reconciliation never changes the terminal record.
                return "RESUME_REFUSED"
        if record["state"] in TERMINAL:
            return record["state"]
        cycle = Cycle(api, queue, state, record["evidence"])
        if record["retry_at"] > time.time():
            return record["state"]
        if not resumed and not queue.claim(lambda task: task["id"] == TASK_ID):
            with queue.transaction() as db:
                queue.event(db, TASK_ID, "REFUSED", {"reason": "shared development worker busy"},
                            time.time())
            return "SHARED_WORKER_BUSY"
        try:
            if "started" not in cycle.e:
                cycle.save(started=time.time())
            if testing:
                baseline = cycle.restore("baseline_dir", cycle.e["baseline"])
                candidate = cycle.restore("candidate_dir", cycle.e["candidate"])
                with runtime.ai_session():
                    if repairing:
                        cycle.repair_deadline()
                        previous = cycle.e["repair_once"]["previous"]
                        candidate = cycle.generate(baseline, candidate)
                        if (cycle.e.get("candidate_stage") != "test"
                                or cycle.e["candidate"] == previous["candidate"]):
                            raise Refused("single correction produced no complete changed candidate")
                        Cycle(api, queue, state, previous).restore("candidate_dir", previous["candidate"])
                        cycle.repair_deadline()
                    cycle.test_and_review(baseline, candidate)
                if repairing:
                    Cycle(api, queue, state, previous).restore("candidate_dir", previous["candidate"])
                cycle.restore("baseline_dir", cycle.e["baseline"])
                cycle.restore("candidate_dir", cycle.e["candidate"])
                cycle.repair_deadline()
                if cycle.e.get("candidate_stage") == "reviewed_pending":
                    pending = cycle.e["review_pending"]
                    if repairing:
                        cycle.e = queue.approve_ft_d01_repair(cycle.e)
                        cycle.stage = "BLOCKED_HUMAN"
                    else:
                        cycle.save("BLOCKED_HUMAN", reason="FT-D01 candidate validated; awaiting FT-D01-PR",
                                   candidate_stage="approved", reviewed=True, reviewed_dir=pending["directory"],
                                   patch=pending["patch"], review_pending=None)
                else:
                    cycle.stop("FT-D01 validation failed; inspect test/review receipts")
            else:
                cycle.execute()
        except runtime.QuotaDeferred as exc:
            if cycle.e.get("resume_once"):
                cycle.fail_stop(exc, "quota", "FT-D01 validation quota deferred; existing receipts retained" if testing
                                else "single recovery quota admission deferred; no automatic retry")
            else:
                cycle.wait("WAITING_FOR_QUOTA", "quota admission deferred", exc.decision.retry_at or 0)
        except (RunnerWait, IsolationUnavailable) as exc:
            if cycle.e.get("resume_once"):
                cycle.fail_stop(exc, "isolation_or_runner", "FT-D01 validation runner unavailable; no automatic retry" if testing
                                else "single recovery runner unavailable; no automatic retry")
            else:
                cycle.wait("WAITING_FOR_RUNNER", "runner or MXC source boundary unavailable")
        except (subprocess.TimeoutExpired, KeyboardInterrupt, SystemExit) as exc:
            cycle.fail_stop(exc, "cycle", "worker termination unverified; reconcile descendants and quota")
        except HttpFailure as exc:
            repository = exc.repo if exc.repo in {"dbrouste/Bat-Lab-Control", "dbrouste/Bat-Acoustic-Analyser", "dbrouste/bat_full_spectrum_processing"} else "unknown repository"
            reason = "remote write unconfirmed; reconcile stable branch and exact content" if cycle.e.get("intent") else f"GitHub request failed: {repository}; HTTP {exc.status}"
            if cycle.e.get("resume_once"):
                cycle.fail_stop(exc, "github", reason)
            else:
                cycle.stop(reason)
        except Refused as exc:
            if cycle.e.get("resume_once"):
                cycle.fail_stop(exc, "contract", str(exc))
            else:
                cycle.stop(str(exc))
        except Exception as exc:
            cycle.fail_stop(exc, "cycle", "remote write unconfirmed; reconcile stable branch and exact content"
                            if cycle.e.get("intent") else "controller operation failed; inspect fixed stage")
        return cycle.stage
