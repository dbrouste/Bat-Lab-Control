"""One bounded, restartable source-only development task per cadence cycle."""
import hashlib
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error

from ai_quota.runtime import admission, QuotaDeferred, state_directory
from control_queue.development import DevelopmentQueue, cycle_lock
from scripts.p4_authorization import authorize, verified_approval
from scripts.p4_source_worker import SourceWorker, IsolationUnavailable, WorkerCommandFailed
from scripts.p4_policy import REQUIRED_CHECKS, validate_protection


class DeploymentBlocked(ValueError):
    """Fixed controller-owned diagnostic, safe to persist for human recovery."""

PREFLIGHT = dict(
    id="p45b-preflight-v1", description="Pure in-memory P4.5b scoped preflight",
    priority=100, dependencies=[], permissions=["source_development", "synthetic_tests", "source_review"],
    success=["trusted synthetic acceptance tests", "independent exact-patch review", "Windows CI", "merged PR"],
    script="scripts/p45b_preflight.py", test="tests/test_p45b_preflight.py")

PROMPT = """Create only scripts/p45b_preflight.py and tests/test_p45b_preflight.py.
Implement validate(protocol, evidence) as a pure in-memory validator (raise
ValueError on refusal, return a descriptive receipt on success). No filesystem,
network, imports from production, dynamic code or subprocesses. Standard library
only. Never read corpus, P3, validation, original annotations or manifests.
Schema version 1: protocol has exactly schema_version, reference_run,
reference_result_sha256, records. Run is integer 46079218969 and result SHA is
bc357be196809f7f19504981ba55cb45fc352c53cae63bd8eb7edf2d1a9988d0.
Each record has exactly id, partition, coverage, session, wav, wav_sha256,
annotation_sha256, provenance, negative_event_ids, matched_reference_ids.
Only partition calibration, coverage exhaustive_no_chirp or partial_positive.
Wav is a nonempty POSIX relative .wav file under calibration/, with no empty,
dot, parent, colon, backslash or control characters.
Reject Windows device names, reserved characters and trailing spaces/dots in
components; compare casefolded WAV paths to reject Windows path aliases.
IDs/session/provenance are nonempty strings. SHA values are lowercase 64 hex. No duplicate record IDs,
WAVs, event IDs or reference IDs. Negative records have no matched references;
positive records have no negative events and at least one matched reference.
Exactly 184 negative WAVs, total 653 negative event IDs, 153 matched reference
IDs in positive comparator records. Never infer negatives from partial labels.
Evidence is a TRUSTED controller input, never model self-attestation: a mapping
with exactly reference_run, reference_result_sha256, records; its records mapping
is keyed by record id, with exactly session,wav,wav_sha256,annotation_sha256,
coverage,provenance,partition,negative_event_ids,matched_reference_ids for each.
Require exact one-to-one equality to evidence (including every event/reference),
no extra/missing entries. Evidence is supplied externally; the pure validator
does not authenticate its acquisition or authorize real corpus access.
Reject unknown/missing fields, bool masquerading as int, invalid types and
nonfinite values. Receipt must include negative_wavs=184, negative_events=653,
matched_references=153, real_execution_authorized=False. Add synthetic tests,
including unsafe paths, forged provenance and wrong per-record event counts.
Combined files <=45000 bytes. Do not edit any existing source or run Git.
"""


def patch_digest(repo, task):
    value = hashlib.sha256()
    for key in ("script", "test"):
        path = repo / task[key]
        # Reject reparse points, hard links and redirected ancestor directories.
        for item in (path, *path.parents):
            if item == repo.parent:
                break
            if item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()):
                raise ValueError("redirected generated path")
        if not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("nonregular generated path")
        value.update(task[key].encode() + b"\0" + path.read_bytes())
    return value.hexdigest()


def check_patch(api, repo, task, base):
    api.assert_only_expected_new_files(repo, task, base)
    ignored = api.git(repo, "ls-files", "--others", "--ignored", "--exclude-standard")
    if ignored:
        raise ValueError("generated ignored files are forbidden")
    return patch_digest(repo, task)


def approval(api, action, **evidence):
    issue = api.request("GET", "/issues/124")
    return authorize("p45b", action, approval_open=verified_approval(issue), **evidence).allowed


def require_permission(api, action):
    if not approval(api, action):
        raise DeploymentBlocked("task authorization unavailable or revoked for " + action)


def require_policy(api):
    token = os.environ.get("GH_P4_POLICY_READ_TOKEN")
    if not token:
        raise DeploymentBlocked("missing GH_P4_POLICY_READ_TOKEN with Administration read permission")
    try:
        validate_protection(api.request("GET", "/branches/main/protection", token=token))
    except ValueError as exc:
        raise DeploymentBlocked(str(exc)) from None


def reconcile_parent(api, queue, task, root, evidence):
    """Complete the bootstrap only from an actually merged identical parent PR."""
    if patch_digest(root, task) != evidence["patch_sha256"]:
        raise DeploymentBlocked("integrated bootstrap source differs from independently reviewed patch")
    parent = api.request("GET", "/pulls/125")
    if not parent.get("merged"):
        queue.update(task["id"], "WAITING_FOR_RUNNER", error="parent PR 125 not merged", retry_at=time.time() + 600)
        return
    if (parent.get("base", {}).get("ref") != "main"
            or parent.get("head", {}).get("repo", {}).get("full_name") != api.OWNER_REPO
            or not parent.get("merge_commit_sha")):
        raise DeploymentBlocked("bootstrap parent identity mismatch")
    require_policy(api)
    original_merge = parent["merge_commit_sha"]
    # A protected corrective PR may supersede the bootstrap bytes after an
    # actual reviewer veto. Verify the reviewed bytes in today's protected main,
    # retaining proof that the original parent was merged into that history.
    merge = api.request('GET','/branches/main')['commit']['sha']
    comparison = api.request("GET", "/compare/" + original_merge + "..." + merge)
    if comparison.get("status") not in ("identical", "ahead"):
        raise DeploymentBlocked("bootstrap merge is not in protected main")
    for key in ("script", "test"):
        remote = api.request("GET", "/contents/" + task[key] + "?ref=" + merge)
        if remote.get("encoding") != "base64" or base64.b64decode(remote["content"]) != (root / task[key]).read_bytes():
            raise DeploymentBlocked("merged bootstrap bytes differ from reviewed source")
    require_permission(api, "source_review")
    queue.update(task["id"], "COMPLETED", evidence={"parent_pr": 125, "merge_commit": merge,'original_merge_commit':original_merge,
                 "completion": "verified identical bootstrap source in protected main"})


def publish(api, repo, task, base, evidence):
    if not approval(api, "technical_merge", independent_review=True, tests_verified=True):
        raise ValueError("technical publication authorization revoked")
    if check_patch(api, repo, task, base) != evidence["patch_sha256"]:
        raise ValueError("patch changed after testing/review")
    api.git(repo, "add", "--", task["script"], task["test"])
    api.git(repo, "diff", "--cached", "--check")
    api.git(repo, "-c", "user.name=batlab-p4-autonomy", "-c",
            "user.email=batlab-p4-autonomy@users.noreply.github.com", "commit", "-m",
            "feat(p45b): add independently reviewed scoped preflight")
    head = api.git(repo, "rev-parse", "HEAD")
    # Stable branch identity lets a restart reconcile a published PR without
    # submitting a duplicate request or generating a second patch.
    branch = "autonomy/technical-" + task["id"]
    # Git credentials are scoped to this trusted controller operation only.
    token = os.environ["GH_P4_CONTROL_TOKEN"]
    import base64
    header = base64.b64encode(("x-access-token:" + token).encode()).decode()
    env = api.codex_env()
    env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="http.https://github.com/.extraheader",
               GIT_CONFIG_VALUE_0="AUTHORIZATION: basic " + header, GIT_TERMINAL_PROMPT="0")
    api.git(repo, "-c", "credential.helper=", "push", "origin", "HEAD:refs/heads/" + branch, env=env)
    prs = api.request("GET", "/pulls?state=all&head=dbrouste:" + branch)
    if prs:
        pr = prs[0]
    else:
        pr = api.request("POST", "/pulls", dict(
            title="P4.5b: pure scoped calibration preflight", head=branch, base="main",
            body="Source-only preflight. Synthetic tests and independent ephemeral review passed. "
                 "Patch SHA-256: " + evidence["patch_sha256"] + ". No real corpus accessed; #123 remains open."))
    if pr["head"]["sha"] != head:
        raise ValueError("published PR identity drift")
    # Explicit dispatch is supported with GITHUB_TOKEN and avoids PR-event
    # suppression/approval. The workflow pins and verifies this exact commit.
    for workflow in ("p4-cadence-contracts.yml", "workflow-security.yml"):
        api.request("POST", "/actions/workflows/" + workflow + "/dispatches",
                    dict(ref=branch, inputs={"reviewed_sha": head}))
    return dict(commit=head, pr=pr["number"], pr_url=pr["html_url"], base=base, ci_dispatched=True)


def finish_publication(api, queue, task, evidence):
    pr = api.request("GET", "/pulls/" + str(evidence["pr"]))
    if pr["head"]["sha"] != evidence["commit"]:
        raise ValueError("PR head no longer matches tested/reviewed commit")
    if pr.get("merged"):
        queue.update(task["id"], "COMPLETED", evidence={"merge_commit": pr["merge_commit_sha"]})
        return
    if pr.get("state") != "open":
        raise ValueError("technical PR closed without merge")
    checks = api.request("GET", "/commits/" + evidence["commit"] + "/check-runs?per_page=100")
    runs = checks.get("check_runs", [])
    required = [r for r in runs if r.get("name") in REQUIRED_CHECKS
                and r.get("app", {}).get("slug") == "github-actions"]
    if {r.get("name") for r in required} != REQUIRED_CHECKS or any(r.get("status") != "completed" for r in runs):
        queue.update(task["id"], "WAITING_FOR_RUNNER", retry_at=time.time() + 600)
        return
    if any(r.get("conclusion") not in ("success", "skipped", "neutral") for r in runs) or any(r.get("conclusion") != "success" for r in required):
        raise ValueError("Windows CI rejected the reviewed commit")
    if api.request("GET", "/branches/main")["commit"]["sha"] != evidence["base"]:
        raise ValueError("main advanced; renewed tests and independent review required")
    # The REST merge endpoint has a head-SHA guard but no base-SHA guard. Strict
    # server-side protection is required to close the check/merge race, including
    # for an administrator's token. Never silently downgrade this requirement.
    require_policy(api)
    if not approval(api, "technical_merge", independent_review=True, tests_verified=True):
        raise ValueError("technical merge authorization revoked")
    result = api.request("PUT", "/pulls/" + str(evidence["pr"]) + "/merge",
                         dict(sha=evidence["commit"], merge_method="squash"))
    if not result.get("merged"):
        raise ValueError("technical merge refused")
    queue.update(task["id"], "COMPLETED", evidence={"merge_commit": result["sha"], "windows_ci": "success"})


def run_cycle(api, *, publish_enabled=True):
    state = state_directory()
    with cycle_lock(state / "p4-development.lock") as locked:
        if not locked:
            print("P4_TECHNICAL_WAIT: another supervisor owns the development lock", flush=True)
            return
        queue = DevelopmentQueue(state / "development.sqlite3")
        queue.register(PREFLIGHT)
        queue.recover()
        try:
            task = queue.claim(lambda t: t["id"] == PREFLIGHT["id"] and
                               all(approval(api, action) for action in t["permissions"]))
        except (urllib.error.URLError, TimeoutError):
            row = queue.get(PREFLIGHT["id"])
            if row["state"] != "COMPLETED":
                queue.update(PREFLIGHT["id"], "WAITING_FOR_RUNNER", error="authorization service unavailable",
                             retry_at=time.time() + 600)
            return
        if task is None:
            print("P4_TECHNICAL_IDLE: no eligible authorized task", flush=True)
            return
        identity = task["id"]
        worker = None
        try:
            row = queue.get(identity)
            evidence = row["evidence"]
            if "pr" in evidence:
                if not publish_enabled:
                    queue.update(identity, "WAITING_FOR_RUNNER", error="publication disabled for controller bootstrap")
                    return
                finish_publication(api, queue, task, evidence)
                return
            if os.environ.get("BATLAB_QUOTA_MODE") != "active":
                queue.update(identity, "WAITING_FOR_QUOTA", error="active quota mode required", retry_at=time.time() + 600)
                return
            work = state / identity
            repo = work / "controller"
            root = Path(api.__file__).resolve().parents[1]
            if evidence.get("stage") == "publish":
                if not publish_enabled:
                    queue.update(identity, "WAITING_FOR_RUNNER", error="reviewed source awaiting parent controller PR")
                    return
                # No new AI session for an already tested and reviewed patch.
                if (root / task["script"]).exists():
                    if (evidence.get("independent_review") or {}).get("approved") is not True:
                        raise DeploymentBlocked("bootstrap requires exact-patch independent approval")
                    reconcile_parent(api, queue, task, root, evidence)
                    return
                evidence.update(publish(api, repo, task, evidence["base"], evidence))
                queue.update(identity, "WAITING_FOR_RUNNER", evidence=evidence, retry_at=time.time() + 600)
                return
            if not evidence:
                if (root / task["script"]).exists() or work.exists():
                    raise ValueError("existing source/workspace requires reconciliation")
                work.mkdir()
                api.run_cmd(["git", "clone", "--quiet", "--no-hardlinks", str(root), str(repo)])
                base = api.git(repo, "rev-parse", "HEAD")
                api.git(repo, "remote", "set-url", "origin", "https://github.com/" + api.OWNER_REPO + ".git")
                evidence = {"base": base, "stage": "generate"}
                queue.update(identity, "RUNNING", evidence=evidence)
            base = evidence["base"]
            # No model session before a real, deterministic sandbox probe.
            worker_dir = work / ("worker-" + str(row["attempts"]))
            worker = SourceWorker(repo, worker_dir)
            worker.probe()
            if evidence["stage"] == "generate":
                require_permission(api, "source_development")
                with admission(identity + ":generate"):
                    worker.generate(PROMPT, worker_dir / "generation.txt")
                evidence["stage"] = "test"
                queue.update(identity, "TESTING", evidence=evidence)
            for repair in range(3):
                worker.clean_temp()
                before = check_patch(api, repo, task, base)
                worker.temp.mkdir()
                worker.probe(review=True)
                require_permission(api, "synthetic_tests")
                queue.update(identity, "TESTING")
                try:
                    # Include controller-owned acceptance tests; generated tests
                    # alone cannot establish compliance with the requested task.
                    test_results = {}
                    for pattern in ("test_p45b_preflight_contract.py", "test_p45b_preflight.py"):
                        test_results[pattern] = worker.run_tests(pattern)
                    break
                except WorkerCommandFailed as failure:
                    # Distinguish test failures only after sandbox probe passes.
                    repairs = evidence.get("repairs", 0)
                    if repairs >= 2:
                        raise RuntimeError("synthetic tests failed after two repairs")
                    queue.update(identity, "REPAIRING")
                    worker.probe(review=False)
                    require_permission(api, "source_development")
                    with admission(identity + ":repair"):
                        evidence["repairs"] = repairs + 1
                        queue.update(identity, "REPAIRING", evidence=evidence)
                        worker.generate(PROMPT + "\nRepair only the two generated files. Retain all refusal contracts. "
                                        "Verification failure: " + str(failure)[-1500:],
                                        worker_dir / ("repair-%d.txt" % repair))
            worker.clean_temp()
            tested = check_patch(api, repo, task, base)
            if before != tested:
                raise ValueError("tests modified source")
            queue.update(identity, "REVIEWING", evidence={"patch_sha256": tested,
                         "tests": test_results})
            worker.temp.mkdir()
            worker.verified = False
            worker.probe(review=True)
            require_permission(api, "source_review")
            with admission(identity + ":review"):
                review = worker.generate(
                    "Independently review scripts/p45b_preflight.py and tests/test_p45b_preflight.py. "
                    "Check the complete specification below and the controller-owned acceptance tests. "
                    "Reject weak validation, I/O, scope escapes, fabricated provenance or evidence. "
                    "Do not edit source. Return ONLY JSON with approved boolean and reason.\n" + PROMPT,
                    worker_dir / "review.json", review=True, timeout=360)
            api.require_approved_scientific_review(review)
            worker.clean_temp()
            if check_patch(api, repo, task, base) != tested:
                raise ValueError("independent review modified tested source")
            evidence.update(stage="publish", patch_sha256=tested,
                            independent_review=json.loads(review), tests=test_results)
            queue.update(identity, "REVIEWING", evidence=evidence)
            if not publish_enabled:
                # Bootstrap the controller PR itself: retain real tested/reviewed
                # source for integration into its parent PR, without inventing a
                # publication or completion receipt. Production cadence publishes.
                queue.update(identity, "WAITING_FOR_RUNNER", error="reviewed source awaiting parent controller PR")
                return
            # A crash during publication remains BLOCKED_HUMAN, never creates a
            # second PR. Quota waits occur only before this deterministic stage.
            if (root / task['script']).exists():
                reconcile_parent(api, queue, task, root, evidence)
                return
            evidence.update(publish(api, repo, task, base, evidence))
            queue.update(identity, "WAITING_FOR_RUNNER", evidence=evidence, retry_at=time.time() + 600)
        except QuotaDeferred as exc:
            queue.update(identity, "WAITING_FOR_QUOTA", error=exc.decision.reason,
                         retry_at=exc.decision.retry_at or time.time() + 600)
        except IsolationUnavailable:
            queue.update(identity, "WAITING_FOR_RUNNER", error="source isolation unavailable", retry_at=time.time() + 600)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 404, 422):
                queue.update(identity, "BLOCKED_HUMAN", error="GitHub permission or configuration refusal: HTTP " + str(exc.code))
                raise
            queue.update(identity, "WAITING_FOR_RUNNER", error="GitHub service temporarily unavailable",
                         retry_at=time.time() + 600)
        except urllib.error.URLError:
            # Publication may have reached GitHub despite a lost response.
            # Reconcile its stable branch/PR before any further mutation.
            current = queue.get(identity)["evidence"]
            uncertain_publish = current.get("stage") == "publish" and "pr" not in current
            queue.update(identity, "BLOCKED_HUMAN" if uncertain_publish else "WAITING_FOR_RUNNER",
                         error="GitHub request unavailable; reconcile any uncertain publication",
                         retry_at=time.time() + 600)
        except subprocess.TimeoutExpired:
            queue.update(identity, "BLOCKED_HUMAN", error="worker timeout; verify descendants before recovery")
            raise
        except DeploymentBlocked as exc:
            queue.update(identity, "BLOCKED_HUMAN", error=str(exc))
            raise
        except (ValueError, RuntimeError, OSError, KeyError) as exc:
            # Fixed class name only: avoid secrets and arbitrary worker output.
            queue.update(identity, "BLOCKED_HUMAN", error=type(exc).__name__)
            raise
        finally:
            if worker is not None:
                worker.close()
                if worker.temp.exists() and queue.get(identity)["state"] != "BLOCKED_HUMAN":
                    worker.clean_temp()
