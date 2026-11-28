"""P4 autonomous bounded R&D cycle on a dedicated Windows runner.

Each invocation attempts ONE predeclared scientific *diagnostic* task. It never
edits the detector, benchmark scorer, corpus or P3. Any failure halts the
queue via an open private GitHub issue (P4_AUTONOMY_BLOCKED).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai_quota.runtime import admission, ai_session, QuotaDeferred

OWNER_REPO = "dbrouste/Bat-Lab-Control"
STOP_TITLE = "P4_AUTONOMY_BLOCKED — intervention humaine"
TASKS = (
    {
        "id": "p43k",
        "script": "scripts/p43k_ridge_orientation.py",
        "test": "tests/test_p43k_ridge_orientation.py",
        "goal": (
            "P4.3k: add a read-only diagnostic for local ridge orientation/curvature "
            "support of the 20 frozen manual/V4 paired trajectories in five calibration "
            "WAV copies. Use existing p43f and p43i helpers. Compare observed STFT "
            "ridge orientation over time, not just brightness. Keep missing samples "
            "unknown. Provide --project and --output, produce summary.json and a per-case "
            "CSV. Summary status p43k_orientation_descriptive_only; exact 20 cases, "
            "5 WAV, 12 human freq_start flags, p3_opened=false, v4_modified=false, "
            "review_modified=false, scientific_merge_authorized=false. Fixed parameters, "
            "synthetic tests including a harmonic and an echo."
        ),
    },
    {
        "id": "p43l",
        "script": "scripts/p43l_synthetic_decoys.py",
        "test": "tests/test_p43l_synthetic_decoys.py",
        "goal": (
            "P4.3l: build a self-contained synthetic-only scientific stress suite "
            "for chirp-ridge choice under harmonics, delayed echoes, multiple crossing "
            "chirps and narrowband interference. Use fixed seeds and predeclared "
            "parameters, vary one feature at a time. Do not import or modify the "
            "production detector, do not read real WAV, P3, or original annotations. "
            "Provide --output, generate summary.json and CSV with reproducible "
            "per-case results. Summary status p43l_synthetic_decoys_descriptive_only, "
            "p3_opened=false, v4_modified=false, scientific_merge_authorized=false. "
            "Include synthetic tests proving traceability and fail-closed behavior. "
            "Never claim this tests the actual V4 detector."
        ),
    },
    {
        "id": "p43m",
        "script": "scripts/p43m_harmonic_identifiability.py",
        "test": "tests/test_p43m_harmonic_identifiability.py",
        "goal": (
            "P4.3m: create a SYNTHETIC-ONLY read-only harmonic-identity experiment. "
            "Construct deterministic chirps with simultaneous fundamental plus "
            "second/third harmonic at controlled amplitudes and independent "
            "candidate ridges. Quantify where local brightness and continuity "
            "alone cannot identify the fundamental. Include matched observations "
            "at harmonic ratios and explicitly ambiguous cases without inventing "
            "a ground-truth acoustic inference. Expose --output generating "
            "summary.json and per-case CSV, fixed seed, documented limitations, "
            "scientific reproducibility tests. Status "
            "p43m_harmonic_identifiability_descriptive_only; p3_opened=false, "
            "v4_modified=false, scientific_merge_authorized=false. "
            "Never import production detector or open recordings/annotations."
        ),
    },
    {
        "id": "p43n",
        "script": "scripts/p43n_echo_separation.py",
        "test": "tests/test_p43n_echo_separation.py",
        "goal": (
            "P4.3n: build a deterministic synthetic-only test bench for delayed "
            "attenuated echoes of a frequency-modulated ultrasonic chirp. "
            "Vary echo delay and decay in a small predeclared factorial grid, "
            "measure time-frequency overlap, ridge ambiguity and start/end "
            "support separately, including no-echo controls and near-zero-delay "
            "cases. Explicitly identify unresolved echo/original ambiguity; "
            "no automatic waveform correction or detector modification. "
            "Implement --output generating summary.json and CSV plus synthetic "
            "regression tests. Status p43n_echo_separation_descriptive_only; "
            "p3_opened=false, v4_modified=false, scientific_merge_authorized=false. "
            "Never read P3, real WAVs, original labels or the V4 detector."
        ),
    },
    {
        "id": "p43o",
        "script": "scripts/p43o_crossing_ridge_association.py",
        "test": "tests/test_p43o_crossing_ridge_association.py",
        "goal": (
            "P4.3o: study chirp-trajectory association at crossings using only "
            "fixed-seed synthetic descending frequency-modulated chirps. "
            "Include crossing and noncrossing controls, unequal amplitudes, "
            "different slopes, and intermittent support, with source-identity "
            "ground truth from synthesis. Compare at least two simple "
            "nonproduction ridge-linking costs and report switches/unknown "
            "tracks and coverage, retaining uncertainty. Do not use production "
            "detector or real corpus. Implement --output with summary.json/CSV "
            "and deterministic tests. Status "
            "p43o_crossing_ridge_association_descriptive_only; "
            "p3_opened=false, v4_modified=false, scientific_merge_authorized=false."
        ),
    },
    {
        "id": "p43p",
        "script": "scripts/p43p_synthetic_robustness.py",
        "test": "tests/test_p43p_synthetic_robustness.py",
        "goal": (
            "P4.3p: build a fixed-seed synthetic-only sensitivity audit for "
            "a generic local ridge support diagnostic (NOT the V4 detector): "
            "vary STFT window, noise power, FM slope, call amplitude, and "
            "candidate frequency offset individually using predeclared values. "
            "Measure missing observations as unknown rather than negative, "
            "summarize per-group variance and identify configurations where "
            "the evidence is unstable without tuning a production threshold. "
            "Use --output to create summary.json/CSV and synthetic repeatability "
            "tests. Status p43p_synthetic_robustness_descriptive_only; "
            "p3_opened=false, v4_modified=false, scientific_merge_authorized=false. "
            "No real WAV/JSON, P3, V4 imports or detector modifications."
        ),
    },
    {
        "id": "p43q",
        "script": "scripts/p43q_benchmark_protocol.py",
        "test": "tests/test_p43q_benchmark_protocol.py",
        "goal": (
            "P4.3q: build a PURE SOURCE-ONLY proposal validator for a future "
            "controlled calibration benchmark; do not run any scientific "
            "evaluation or modify V4. Validate a synthetic manifest schema "
            "which distinguishes a positive WAV with partial manual chirp "
            "coverage from a reviewed no_chirp negative WAV, guards against "
            "WAV-group leakage and prohibits use of P3 or source label edits. "
            "Demonstrate refusal of unsafe/conflicting synthetic protocols "
            "and produce a descriptive protocol template and example via "
            "--output summary.json/CSV. Status "
            "p43q_benchmark_protocol_descriptive_only; "
            "p3_opened=false, v4_modified=false, scientific_merge_authorized=false. "
            "Do not open real WAV, P3, or actual human annotations."
        ),
    },
    {
        "id": "p44a",
        "script": "scripts/p44a_evidence_inventory.py",
        "test": "tests/test_p44a_evidence_inventory.py",
        "goal": ("P4.4a: Consolidate the already checked-in P4.3k–q diagnostic SOURCE and tests, without opening data files. Produce a reproducible evidence inventory with module names, fixed synthetic limitations, and explicitly unknown real-world effectiveness. Calculate a machine-readable comparison matrix of diagnostic assumptions and failure mechanisms, with traceable source-relative references. No claimed detector performance. CLI --output writes summary.json and CSV; tests verify required modules and fail closed on absent sources. Status p44a_evidence_inventory_descriptive_only; p3_opened=false, v4_modified=false, scientific_merge_authorized=false."),
    },
    {
        "id": "p44b",
        "script": "scripts/p44b_isolated_ridge_candidates.py",
        "test": "tests/test_p44b_isolated_ridge_candidates.py",
        "goal": ("P4.4b: Build a genuinely experimental SYNTHETIC-ONLY comparison of two alternative nonproduction ridge linking methods on deterministic constructed chirps with harmonics, echoes, and crossings, with fixed parameter grid and abstention on ambiguity. Include source identity ground truth only from synthesis; report coverage, identity switches and uncertainty by scenario, not V4 detection performance. CLI --output produces summary.json/CSV with tests. Do not import or alter detector, P3, or annotations. Status p44b_isolated_ridge_candidates_descriptive_only; p3_opened=false, v4_modified=false, scientific_merge_authorized=false."),
    },
    {
        "id": "p44c",
        "script": "scripts/p44c_calibration_readiness.py",
        "test": "tests/test_p44c_calibration_readiness.py",
        "goal": ("P4.4c: Implement a SOURCE-ONLY calibration readiness/protocol validator using fictional fixtures. Define explicit provenance, mutually exclusive reviewed no_chirp WAV versus partially annotated positive WAV, session/group leakage prevention, frozen baseline identifier and preregistered paired metrics with missing outcomes tracked as unknown. Do not open actual calibration recordings, labels, P3 or run any detector comparison. Produce summary.json and CSV via --output, deterministic tests and fail-closed examples. Report limitations and that controlled real-data evaluation requires separately approved access and protocol. Status p44c_calibration_readiness_descriptive_only; p3_opened=false, v4_modified=false, scientific_merge_authorized=false."),
    },
    {
        "id": "p44d",
        "script": "scripts/p44d_residual_error_triage.py",
        "test": "tests/test_p44d_residual_error_triage.py",
        "goal": ("P4.4d: Build a SYNTHETIC-ONLY error triage tool for crossing, echo, harmonic dominance, frequency start/end offsets and noise using deterministic fictional cases. Rank review priority without touching or creating real labels, with auditable tie breaking and separate unresolvable/unknown category, not a claim about real V4 failures. CLI --output writes summary.json/CSV; fixed seed and regression tests. Status p44d_residual_error_triage_descriptive_only; p3_opened=false, v4_modified=false, scientific_merge_authorized=false."),
    },
    {
        "id": "p44e",
        "script": "scripts/p44e_decision_gate.py",
        "test": "tests/test_p44e_decision_gate.py",
        "goal": ("P4.4e: Produce a SOURCE-ONLY preregistration and research decision gate for whether to pursue a subsequent human-approved real-calibration benchmark. Validate fictional metrics and preserve explicit no_chirp negatives, partial annotation rules, held-out P3 embargo, baseline V4 immutability, stop/go outcome requiring human authorization. No automatic promotion or production changes. CLI --output writes summary.json/CSV with tests of fail-closed policy and no metrics fabrication. Status p44e_decision_gate_descriptive_only; p3_opened=false, v4_modified=false, scientific_merge_authorized=false."),
    },
    {
        "id": "p45a",
        "script": "scripts/p45a_v4_reference_benchmark.py",
        "test": "tests/test_p45a_v4_reference_benchmark.py",
        "goal": ("P4.5a: issue #112 authorizes ONLY a frozen V4 reference benchmark on "
                 "explicitly approved calibration and validation recordings. Never access P3, "
                 "discover datasets, tune parameters, compare variants, or modify V4/annotations. "
                 "Require a SHA-pinned scoped protocol and authenticated session/review evidence. "
                 "Partial positives never establish precision; unknowns never become negatives. "
                 "Report session uncertainty and exclusions. No P4.5b-d execution or promotion."),
    },
)


def run_cmd(args, cwd=None, env=None, timeout=300, stdin=None):
    p = subprocess.run(args, cwd=cwd, env=env, input=stdin, text=True,
                       encoding="utf-8", errors="replace", capture_output=True,
                       timeout=timeout)
    if p.returncode:
        raise RuntimeError(f"{args[0]} failed ({p.returncode}): "
                           f"{p.stdout[-1200:]} {p.stderr[-1200:]}")
    return p.stdout.strip()


def git(repo, *args, env=None):
    return run_cmd(["git", "-C", str(repo), *args], env=env, timeout=120)


def request(method, endpoint, payload=None):
    token = os.environ["GH_P4_CONTROL_TOKEN"]
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    url = "https://api.github.com/repos/" + OWNER_REPO + endpoint
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "batlab-p4-bounded-autonomy",
        "Content-Type": "application/json",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
        return json.loads(raw) if raw else {}


def already_blocked():
    issues = request("GET", "/issues?state=open&per_page=100")
    return next((x for x in issues if x.get("title") == STOP_TITLE), None)


def block(reason):
    existing = already_blocked()
    if existing:
        print("P4_AUTONOMY_PAUSED:", existing["html_url"], flush=True)
        return
    cleaned = str(reason).replace(os.environ.get("GH_P4_CONTROL_TOKEN", ""), "<redacted>")
    body = ("Automated P4 development was paused safely. No further scheduled "
            "development will start while this issue remains open.\n\n"
            "**Reason:** " + cleaned[-1700:] + "\n\n"
            "Please review the last P4 runner job and close this issue to "
            "resume only after resolving the blocker. "
            "P3 and baseline V4 are never touched by this controller.")
    issue = request("POST", "/issues", {"title": STOP_TITLE, "body": body})
    print("P4_AUTONOMY_HUMAN_REQUIRED:", issue["html_url"], flush=True)


def task_needed(task):
    if task["id"] == "p45a":
        # Source presence is not evidence that the real benchmark ran.
        state = os.environ.get("BATLAB_CONTROL_STATE_DIR")
        if not state:
            return True
        receipt = Path(state) / "p45a" / "completed.json"
        if not receipt.is_file():
            return True
        result = json.loads(receipt.read_text(encoding="utf-8"))
        if (result.get("status") != "p45a_v4_reference_descriptive_only"
                or result.get("protocol_sha256") != os.environ.get("BATLAB_P45A_PROTOCOL_SHA256")
                or result.get("scientific_merge_authorized") is not False):
            raise ValueError("P4.5a completion receipt/configuration drift; human review required")
        return False
    try:
        response = request("GET", "/contents/" + task["script"] + "?ref=main")
        return False if response.get("type") == "file" else True
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return True
        raise


def codex_env():
    # NEVER give GitHub publishing permissions or dataset paths to Codex/pytest.
    blocked = ("GH_", "GITHUB_", "BATLAB_", "AWS_", "AZURE_", "GOOGLE_")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(blocked)
           and not k.upper().endswith(("_TOKEN", "_SECRET", "_PASSWORD", "_API_KEY"))}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def invoke_codex(repo, prompt, out, *, sandbox="workspace-write", timeout=900):
    if len(prompt) > 12000:
        raise ValueError("AI prompt exceeds bounded context")
    cli = shutil.which("codex")
    if not cli:
        raise RuntimeError("Codex CLI not on Windows runner PATH")
    with admission("p4-" + sandbox):
        run_cmd([cli, "exec", "--sandbox", sandbox,
                 "--output-last-message", str(out), "-"],
                cwd=repo, env=codex_env(), stdin=prompt, timeout=timeout)
    return out.read_text(encoding="utf-8-sig").strip()


class PatchTooLarge(ValueError):
    pass


def assert_only_expected_new_files(repo, task, initial_head):
    if git(repo, "rev-parse", "HEAD") != initial_head:
        raise ValueError("Codex moved HEAD; abort")
    raw = git(repo, "status", "--porcelain=v1", "--untracked-files=all")
    expected = {task["script"], task["test"]}
    observed = set()
    for line in raw.splitlines():
        if not line.startswith("?? "):
            raise ValueError("Codex changed a tracked or protected file: " + line[:180])
        observed.add(line[3:].replace("\\", "/"))
    if observed != expected:
        raise ValueError(f"Expected only {sorted(expected)}, got {sorted(observed)}")
    total = 0
    for path in expected:
        item = repo / path
        if not item.is_file() or item.is_symlink():
            raise ValueError("Unexpected generated file type")
        data = item.read_bytes()
        if b"\0" in data:
            raise ValueError("Binary generated file")
        total += len(data)
    if total > 45000:
        raise PatchTooLarge("Generated patch exceeds 45 kB safety limit")


def tests(repo, python, task, out_dir):
    if task["id"] == "p45a":
        raise ValueError("p45a_v4_reference_descriptive_only requires the separately authorized execution path")
    run_cmd([str(python), "-B", "-m", "unittest", "discover",
             "-s", "tests", "-p", Path(task["test"]).name, "-v"],
            cwd=repo, env=codex_env(), timeout=180)
    # Existing scientific contract regressions must continue passing.
    for pattern in ("test_p43f_v4_start_acoustic.py",
                    "test_p43g_v4_window_sensitivity.py",
                    "test_p43h_v4_regional_crest.py",
                    "test_p43i_j_automatic.py"):
        run_cmd([str(python), "-B", "-m", "unittest", "discover",
                 "-s", "tests", "-p", pattern, "-v"],
                cwd=repo, env=codex_env(), timeout=180)
    out_dir.mkdir(parents=True, exist_ok=False)
    output = out_dir / "diagnostic"
    if task["id"] == "p43k":
        lab = Path(os.environ["BATLAB_REPO_PATH"])
        project = lab.parent.parent / "Python-data" / "lab-scientific-experiments" / "p43b-positive-paired-review-45084468299"
        require = project / "human_decisions.csv"
        if not require.is_file():
            raise RuntimeError("Frozen P4.3b review input unavailable on runner")
        cmd = [str(python), "-B", "-m",
               "scripts.p43k_ridge_orientation",
               "--project", str(project), "--output", str(output)]
    else:
        # Additional predeclared studies are synthetic/source-only. Never
        # use a fallback that re-executes P4.3l for a new task ID.
        if task["id"] not in ("p43l", "p43m", "p43n", "p43o", "p43p", "p43q", "p44a", "p44b", "p44c", "p44d", "p44e"):
            raise ValueError("Unrecognized task; no diagnostic execution")
        cmd = [str(python), "-B", "-m",
               task["script"][:-3].replace("/", "."), "--output", str(output)]
    run_cmd(cmd, cwd=repo, env=codex_env(), timeout=180)
    report = json.loads((output / "summary.json").read_text(encoding="utf-8"))
    if report.get("status") != {
        "p43k": "p43k_orientation_descriptive_only",
        "p43l": "p43l_synthetic_decoys_descriptive_only",
        "p43m": "p43m_harmonic_identifiability_descriptive_only",
        "p43n": "p43n_echo_separation_descriptive_only",
        "p43o": "p43o_crossing_ridge_association_descriptive_only",
        "p43p": "p43p_synthetic_robustness_descriptive_only",
        "p43q": "p43q_benchmark_protocol_descriptive_only",
        "p44a": "p44a_evidence_inventory_descriptive_only",
        "p44b": "p44b_isolated_ridge_candidates_descriptive_only",
        "p44c": "p44c_calibration_readiness_descriptive_only",
        "p44d": "p44d_residual_error_triage_descriptive_only",
        "p44e": "p44e_decision_gate_descriptive_only"}[task["id"]]:
        raise ValueError("Diagnostic status does not match declared research task")
    if any(report.get(k) is not False for k in
           ("p3_opened", "v4_modified", "scientific_merge_authorized")):
        raise ValueError("Protected science contract missing or violated")
    if task["id"] == "p43k" and (
            report.get("review_cases") != 20
            or report.get("source_calibration_wavs") != 5
            or report.get("human_start_flags") != 12
            or report.get("review_modified") is not False):
        raise ValueError("Frozen case/sample identity contract violated")
    if task["id"] == "p43q" and (
            report.get("synthetic_only") is not True
            or any(report.get(k) is not False for k in (
                "human_annotations_opened", "original_annotations_opened",
                "external_project_opened", "real_wav_opened", "review_modified",
                "production_detector_imported_or_executed", "scientific_evaluation_run"))
            or (report.get("synthetic_cases"), report.get("accepted_protocols"),
                report.get("rejected_protocols")) != (11, 1, 10)):
        raise ValueError("P4.3q source-only fixture contract missing or violated")
    return report


def push_and_merge(repo, task, base):
    # Publishing creds are only used after both testing and independent review.
    token = os.environ["GH_P4_CONTROL_TOKEN"]
    branch = f"autonomy/p4-{task['id']}-{os.environ['GITHUB_RUN_ID']}"
    git(repo, "add", "--", task["script"], task["test"])
    git(repo, "diff", "--cached", "--check")
    git(repo, "-c", "user.name=batlab-p4-autonomy",
        "-c", "user.email=batlab-p4-autonomy@users.noreply.github.com",
        "commit", "-m", f"research({task['id']}): guarded descriptive diagnostics")
    head = git(repo, "rev-parse", "HEAD")
    with tempfile.TemporaryDirectory(prefix="p4-auth-") as tmp:
        helper = Path(tmp) / "askpass.cmd"
        helper.write_text('@echo off\r\necho %1 | findstr /I "Username" >nul\r\n'
                          'if not errorlevel 1 (echo x-access-token& exit /b 0)\r\n'
                          'echo %GH_P4_CONTROL_TOKEN%\r\n', encoding="ascii")
        env = os.environ.copy()
        env["GIT_ASKPASS"] = str(helper)
        env["GIT_TERMINAL_PROMPT"] = "0"
        git(repo, "-c", "credential.helper=", "push",
            "origin", "HEAD:refs/heads/" + branch, env=env)
    pr = request("POST", "/pulls", {
        "title": f"[P4] {task['id']} frozen descriptive evidence",
        "body": ("Autonomous restricted diagnostic. Exact two-new-files gate, "
                 "synthetic tests, regression tests, real frozen-input guard "
                 "where applicable, independent read-only Codex review. "
                 "No production detector, no P3, no promotion of scientific thresholds."),
        "head": branch, "base": "main"})
    latest = request("GET", "/branches/main")["commit"]["sha"]
    if latest != base or pr["head"]["sha"] != head:
        raise RuntimeError("Main advanced or PR SHA mismatch; PR left open for inspection")
    merged = request("PUT", f"/pulls/{pr['number']}/merge", {
        "merge_method": "squash", "sha": head})
    if not merged.get("merged"):
        raise RuntimeError("P4 PR failed to merge; manual review required")
    return pr["html_url"]



def continue_bounded_backlog(completed_task_id):
    """On success only, queue exactly one next predeclared task.

    repository_dispatch is a GitHub-supported workflow trigger even when
    authenticated with the workflow GITHUB_TOKEN, unlike a normal push.
    The same workflow concurrency group keeps the next job serialized.
    """
    if already_blocked():
        return
    next_task = next((x for x in TASKS if task_needed(x)), None)
    if next_task is None:
        block("All P4.3k–P4.4e preapproved studies and bounded P4.5a are complete. "
              "A human scientific decision is required before P4.5b-d, a V4 detector "
              "variant or any further benchmark. No further safe preapproved tasks.")
        return
    request("POST", "/dispatches", {
        "event_type": "p4-continue-safe",
        "client_payload": {
            "completed_task": completed_task_id,
            "next_task": next_task["id"],
            "origin_run": os.environ["GITHUB_RUN_ID"],
        },
    })
    print("P4_AUTONOMY_NEXT_QUEUED:", next_task["id"], flush=True)



def require_approved_scientific_review(review):
    """Fail closed on reviewer refusal, exposing only a bounded explanation."""
    # Preserve the independent scientific veto. Report its reason so
    # the next intervention can address the specific concern, not retry
    # blindly; never publish the whole untrusted Codex response.
    try:
        verdict = json.loads(review)
    except (ValueError, TypeError) as exc:
        raise RuntimeError(
            "Independent reviewer returned malformed JSON; "
            "no scientific publishing authorized"
        ) from exc
    if (not isinstance(verdict, dict)
            or set(verdict) != {"approved", "reason"}
            or type(verdict.get("approved")) is not bool
            or not isinstance(verdict.get("reason"), str)
            or len(verdict["reason"].strip()) < 25):
        raise RuntimeError(
            "Independent reviewer returned invalid verdict schema; "
            "no scientific publishing authorized"
        )
    if verdict["approved"] is not True:
        reason = re.sub(r"[\r\n\t]+", " ", verdict["reason"]).strip()
        token = os.environ.get("GH_P4_CONTROL_TOKEN")
        if token:
            reason = reason.replace(token, "<redacted>")
        raise RuntimeError(
            "Independent scientific reviewer vetoed P4 task: "
            + reason[:700]
        )




def replay_completed_protocol():
    """Reverify merged P4.3q via the same cadence tests and independent veto.

    No generation, Git mutation or publishing occurs on this completion path.
    The finite-backlog stop is recorded only after successful verification.
    """
    root = Path(__file__).resolve().parents[1]
    task = next(t for t in TASKS if t["id"] == "p43q")
    py = Path(os.environ["BATLAB_REPO_PATH"]) / ".venv" / "Scripts" / "python.exe"
    if not py.is_file():
        raise RuntimeError("Runner laboratory Python not installed")
    before = {name: (root / name).read_bytes() for name in (task["script"], task["test"])}
    with tempfile.TemporaryDirectory(prefix="batlab-p43q-replay-") as tmp:
        output = Path(tmp)
        report = tests(root, py, task, output / "verification")
        review = invoke_codex(root,
            "Independently review scripts/p43q_benchmark_protocol.py and "
            "tests/test_p43q_benchmark_protocol.py against the P4.3q task in "
            "scripts/run-p4-cadence.py and issue #93's veto: absolutely no external "
            "P4.3b project, human labels, real data or P3 may be opened. "
            "Inspect source only; do not read external files, run network, edit "
            "files or evaluate V4. Check partial-positive versus reviewed-no_chirp "
            "semantics, group leakage, metrics, uncertainty and meaningful security "
            "tests. Reject fabricated scientific results or weakened safeguards. "
            "Return ONLY JSON with approved (boolean) and reason (specific explanation).",
            output / "review.json", sandbox="read-only", timeout=360)
        require_approved_scientific_review(review)
        if before != {name: (root / name).read_bytes() for name in before}:
            raise RuntimeError("Independent completion review modified files")
        print("P4_AUTONOMY_VERIFIED: p43q " + json.dumps({
            "run_id": os.environ.get("GITHUB_RUN_ID"), "status": report["status"],
            "synthetic_cases": report["synthetic_cases"],
            "accepted_protocols": report["accepted_protocols"],
            "rejected_protocols": report["rejected_protocols"],
            "independent_review": json.loads(review)}, sort_keys=True), flush=True)


def run_p45a(root, python, task):
    """Execute reviewed implementation once; never generate/repair scientific code.

    #112 is a separate authorization. Existing task prompts and allowlists do
    not grant real-data access to any P4.3/P4.4 diagnostic.
    """
    required = ("BATLAB_P45A_PROTOCOL", "BATLAB_P45A_PROTOCOL_SHA256",
                "BATLAB_P45A_DATASET", "BATLAB_P45A_PROCESSING", "BATLAB_P45A_GEOMETRY",
                "BATLAB_CONTROL_STATE_DIR")
    if any(not os.environ.get(k) for k in required):
        raise ValueError("P4.5a requires explicit approved scope, source pins and persistent state; no discovery/fallback")
    if not all((root / task[k]).is_file() for k in ("script", "test")):
        raise ValueError("P4.5a implementation must be installed by a separate technical PR")
    from scripts.p45a_v4_reference_benchmark import (
        STATUS, execute, unredirected, validate_protocol, sha256, fingerprint,
        read_verified_json,
    )
    # No protocol/WAV/annotation read before scope identity checks.
    protocol = unredirected(Path(os.environ["BATLAB_P45A_PROTOCOL"]))
    dataset = unredirected(Path(os.environ["BATLAB_P45A_DATASET"]))
    scope_sha = os.environ["BATLAB_P45A_PROTOCOL_SHA256"]
    fingerprint(scope_sha)
    if protocol.name != "p45a_protocol.json" or protocol.is_relative_to(dataset):
        raise ValueError("P4.5a scoped protocol identity mismatch")
    validate_protocol(read_verified_json(protocol, scope_sha))
    state = unredirected(Path(os.environ["BATLAB_CONTROL_STATE_DIR"]) / "p45a")
    if state.exists():
        raise ValueError("P4.5a already attempted; no automatic replay after failure/partial execution")
    before = {name: sha256(root / name) for name in (task["script"], task["test"])}
    for pattern in (Path(task["test"]).name, "test_p43f_v4_start_acoustic.py",
                    "test_p43g_v4_window_sensitivity.py", "test_p43h_v4_regional_crest.py", "test_p43i_j_automatic.py"):
        run_cmd([str(python), "-B", "-m", "unittest", "discover", "-s", "tests", "-p", pattern, "-v"],
                cwd=root, env=codex_env(), timeout=180)
    with tempfile.TemporaryDirectory(prefix="p45a-review-") as tmp:
        review = invoke_codex(root,
            "Independently review ONLY source files " + task["script"] + " and " + task["test"] +
            " against the p45a task in scripts/run-p4-cadence.py and issue #112's bounded authorization: "
            "calibration/validation only, P3 embargo, immutable actual V4, explicit SHA-pinned scope, "
            "session/content split isolation, partial-positive and exhaustive no_chirp semantics, "
            "missingness, exclusions, session uncertainty, no precision/specificity fabrication, "
            "no P4.5b-d or automatic scientific promotion. Do not open datasets, protocol files, "
            "external files or network; do not edit anything. Return ONLY JSON with approved (boolean) "
            "and reason (specific explanation).", Path(tmp) / "review.json", sandbox="read-only", timeout=360)
        require_approved_scientific_review(review)
    if before != {name: sha256(root / name) for name in before}:
        raise ValueError("P4.5a independent review changed source")
    # An exclusive persistent reservation precedes any real data access. A
    # crash leaves this directory in place and forces human adjudication.
    state.mkdir(parents=False, exist_ok=False)
    started = dict(task="p45a", protocol_sha256=scope_sha, source_sha256=before,
                   run_id=os.environ.get("GITHUB_RUN_ID"), independent_review=json.loads(review))
    with (state / "started.json").open("x", encoding="utf-8") as handle:
        json.dump(started, handle)
    report = execute(protocol, scope_sha, dataset,
                     Path(os.environ["BATLAB_P45A_PROCESSING"]), Path(os.environ["BATLAB_P45A_GEOMETRY"]),
                     state / "report")
    if report.get("status") != STATUS or any(report.get(k) is not False for k in (
            "p3_opened", "v4_modified", "annotations_modified", "manifest_modified",
            "scientific_merge_authorized", "variant_comparison_run")):
        raise ValueError("P4.5a protected science report contract violated")
    with (state / "completed.json").open("x", encoding="utf-8") as handle:
        json.dump(dict(status=STATUS, protocol_sha256=scope_sha, result_sha256=report["result_sha256"],
                       scientific_merge_authorized=False), handle)
    print("P4_AUTONOMY_VERIFIED: p45a " + report["result_sha256"], flush=True)
    continue_bounded_backlog("p45a")


def run():
    existing = already_blocked()
    if existing:
        print("P4_AUTONOMY_PAUSED:", existing["html_url"])
        return
    task = next((x for x in TASKS if task_needed(x)), None)
    if task is None:
        block("All P4.3k–P4.4e preapproved studies and bounded P4.5a are complete. "
              "A human scientific decision is required before P4.5b-d or further evaluation.")
        return
    root = Path(__file__).resolve().parents[1]
    py = Path(os.environ["BATLAB_REPO_PATH"]) / ".venv" / "Scripts" / "python.exe"
    if not py.is_file():
        raise RuntimeError("Runner laboratory Python not installed")
    if task["id"] == "p45a":
        run_p45a(root, py, task)
        return
    with tempfile.TemporaryDirectory(prefix="batlab-p4-") as tmp:
        work = Path(tmp)
        repo = work / "controller"
        run_cmd(["git", "clone", "--quiet", "--local", str(root), str(repo)])
        base = git(repo, "rev-parse", "HEAD")
        require_clean = git(repo, "status", "--porcelain")
        if require_clean:
            raise RuntimeError("Local source checkout was not clean")
        # Clone --local sometimes replaces origin with a local repo path.
        git(repo, "remote", "set-url", "origin",
            "https://github.com/" + OWNER_REPO + ".git")
        # Distinguish the frozen real-calibration task from subsequent
        # synthetic-only tasks. The old generic prompt erroneously told
        # synthetic P4.3q to validate external P4.3b WAV/manifest files.
        frozen_input_requirements = (
            "At runtime the read-only diagnostic MUST accept the frozen P4.3b "
            "calibration --project path OUTSIDE the source checkout and write "
            "--output to a NEW external report directory. Validate the project "
            "through frozen manifest hashes; reject unknown source files and "
            "unsafe path traversal, but NEVER restrict the approved calibration "
            "project to be inside the code checkout. Do not forge summary "
            "fields: validate sample membership/hashes through existing helpers. "
            "Validate the project with existing helpers. "
            if task["id"] == "p43k" else
            "This task is strictly synthetic/source-only: NEVER open the frozen "
            "P4.3b calibration project, real WAV, human labels, or external "
            "datasets. Do not request --project. Generate only reproducible "
            "synthetic cases and use --output for generated reports. "
        )
        prompt = (
            "Implement exactly one constrained SCIENTIFIC READ-ONLY research task "
            "inside this private controller source clone. You may CREATE only "
            f"{task['script']} and {task['test']}; do not edit anything else. "
            "During Codex development do not access files outside this source checkout, "
            "do not run git/network, do not install packages, never alter P3 or V4. "
            + frozen_input_requirements +
            "The work must be a genuine diagnostic, not stub data or placeholders. "
            "Run as a module from the cloned controller source and import only "
            "portable available libraries; provide synthetic data factories, "
            "actual measured calculations, tests and explicit uncertainty. "
            "Keep the combined two files at or below 45000 bytes. "
            "Respect fixed seeds and expose important limits. "
            "TASK: " + task["goal"])
        print("P4_AUTONOMY_CODEX_STARTED:", task["id"],
              "timeout_seconds=900", flush=True)
        try:
            invoke_codex(repo, prompt, work / "dev.txt", timeout=900)
        except subprocess.TimeoutExpired as exc:
            # Explicit stage/task diagnostics; no infinite retry, no bypass
            # of independent review, scope checks, or scientific gates.
            raise RuntimeError(
                f"Codex initial generation timeout for {task['id']} "
                f"after {exc.timeout}s; inspect runner Codex availability "
                "and task-scoped prompt; no scientific files published"
            ) from exc
        # One initial test and at most two *same-scope* repair attempts.
        # Never auto-repair a security/file-scope violation or reviewer veto.
        for attempt in range(3):
            try:
                assert_only_expected_new_files(repo, task, base)
                tests(repo, py, task, work / f"attempt-{attempt}")
                break
            except (RuntimeError, PatchTooLarge) as failure:
                if attempt == 2:
                    raise RuntimeError(
                        "P4 validation still failing after two bounded repairs: "
                        + str(failure)[-1300:]) from failure
                diagnosis = str(failure)[-1500:]
                print("P4_AUTONOMY_TEST_REPAIR:", task["id"],
                      f"attempt={attempt + 1}", flush=True)
                repair_prompt = (
                    "The previous generated diagnostic FAILED verification. "
                    "Repair only the two already-generated files: "
                    f"{task['script']} and {task['test']}. "
                    "Do not change anything else, do not weaken or remove "
                    "scientific contracts, do not fabricate evidence, do not "
                    "access P3 or production detector. "
                    + frozen_input_requirements +
                    "Keep the combined two files at or below 45000 bytes; "
                    "reuse existing helpers and remove duplication, not tests. "
                    "Fix the actual root cause and keep regression tests. "
                    "Failure excerpt: " + diagnosis)
                invoke_codex(repo, repair_prompt,
                             work / f"repair-{attempt + 1}.txt",
                             timeout=900)
        before = [(repo / f).read_bytes() for f in (task["script"], task["test"])]
        review = invoke_codex(
            repo,
            "Independently inspect the two new untracked files "
            f"{task['script']} and {task['test']}. "
            "Reject unverifiable claims, fabricated outputs, disabled checks, "
            "P3 or baseline detector access, unapproved file writes, accidental "
            "human-label changes or missing scientific limitations. "
            "Do not edit files. Return ONLY JSON with keys approved (boolean) "
            "and reason (specific explanation).",
            work / "review.json", sandbox="read-only", timeout=360)
        require_approved_scientific_review(review)
        assert_only_expected_new_files(repo, task, base)
        after = [(repo / f).read_bytes() for f in (task["script"], task["test"])]
        if before != after:
            raise RuntimeError("Independent review modified files")
        url = push_and_merge(repo, task, base)
        print("P4_AUTONOMY_MERGED:", task["id"], url, flush=True)
        continue_bounded_backlog(task["id"])


def technical_checks():
    """Explicit source-only lane; no scientific dispatch or AI admission."""
    root = Path(__file__).resolve().parents[1]
    # Fixed test entrypoint, never accept caller-supplied paths or commands.
    # Isolated Python ignores PYTHONPATH and user site packages.
    subprocess.run(
        [sys.executable, "-I", "-B", "-m", "unittest", "discover",
         "-s", str(root / "tests"), "-p", "test_p45b_features.py", "-v"],
        cwd=root, check=True, timeout=120,
    )
    print("P4_TECHNICAL_CHECKS_PASSED: p45b", flush=True)


def technical_development():
    """One bounded source-only task; never call the scientific dispatcher."""
    root = Path(__file__).resolve().parents[1]
    # Only the explicitly authorized synthetic preflight contract is eligible.
    task = {
        "id": "p45b-preflight",
        "script": "scripts/p45b_preflight.py",
        "test": "tests/test_p45b_preflight.py",
    }
    if not os.environ.get("BATLAB_CONTROL_STATE_DIR"):
        raise ValueError("Technical development requires persistent state")
    if os.environ.get("BATLAB_QUOTA_MODE") != "active":
        print("P4_TECHNICAL_WAIT: active quota enforcement required", flush=True)
        return
    authorization = request("GET", "/issues/124")
    blocker = already_blocked()
    if (authorization.get("state") != "open" or not blocker
            or blocker.get("number") != 123):
        print("P4_TECHNICAL_WAIT: authorization or blocker identity changed", flush=True)
        return
    if (root / task["script"]).exists() or (root / task["test"]).exists():
        print("P4_TECHNICAL_WAIT: preflight source already present; review required", flush=True)
        return
    # Reserve once, before AI generation. Failure or quota deferral after
    # reservation requires review, not repeated generation every ten minutes.
    state = Path(os.environ["BATLAB_CONTROL_STATE_DIR"]) / "p45b-technical-preflight"
    if state.exists():
        print("P4_TECHNICAL_WAIT: existing attempt requires review", flush=True)
        return
    with admission("p45b-technical-preflight"):
        state.mkdir(exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="p45b-source-") as tmp:
        work = Path(tmp)
        repo = work / "controller"
        run_cmd(["git", "clone", "--quiet", "--local", str(root), str(repo)])
        base = git(repo, "rev-parse", "HEAD")
        git(repo, "remote", "set-url", "origin", "https://github.com/" + OWNER_REPO + ".git")
        invoke_codex(repo,
            "Create only scripts/p45b_preflight.py and tests/test_p45b_preflight.py. "
            "Implement a pure in-memory synthetic contract validator for P4.5b: "
            "calibration only, 184 exhaustive negative WAV, 653 events, 153 matched "
            "positive references, explicit provenance and P4.5a result pin "
            "bc357be196809f7f19504981ba55cb45fc352c53cae63bd8eb7edf2d1a9988d0. "
            "Reject unknown fields, partitions, duplicate IDs, missing provenance "
            "and mismatched counts. No file or network access in generated validator; "
            "no real data, P3, V4 imports, external paths, subprocesses or benchmark. "
            "Use standard library and synthetic unittest fixtures only. "
            "Do not edit existing files or access anything outside source checkout.",
            work / "dev.txt")
        assert_only_expected_new_files(repo, task, base)
        run_cmd([sys.executable, "-I", "-B", "-m", "unittest", "discover",
                 "-s", "tests", "-p", "test_p45b_preflight.py", "-v"],
                cwd=repo, env=codex_env(), timeout=120)
        before = [(repo / task[k]).read_bytes() for k in ("script", "test")]
        review = invoke_codex(repo,
            "Review only scripts/p45b_preflight.py and tests/test_p45b_preflight.py. "
            "Reject any real data access, external I/O, scientific execution, "
            "weak validation, or invented evidence. Check calibration-only counts "
            "and provenance. No edits, network or external files. Return ONLY JSON "
            "with approved boolean and specific reason.",
            work / "review.json", sandbox="read-only", timeout=360)
        require_approved_scientific_review(review)
        assert_only_expected_new_files(repo, task, base)
        if before != [(repo / task[k]).read_bytes() for k in ("script", "test")]:
            raise ValueError("Technical review changed files")
        # Persist reviewed source for explicit PR publication; no automatic
        # scientific dispatch or merge from this initial technical lane.
        for k in ("script", "test"):
            (state / Path(task[k]).name).write_bytes((repo / task[k]).read_bytes())
        (state / "review.json").write_text(review, encoding="utf-8")
        print("P4_TECHNICAL_REVIEWED: p45b-preflight", flush=True)


if __name__ == "__main__":
    # This lane is intentionally outside the scientific blocker and AI session.
    # It cannot select tasks, publish changes, or invoke the scientific runner.
    if sys.argv[1:] == ["--technical-checks"]:
        technical_checks()
        sys.exit(0)
    if sys.argv[1:] == ["--technical-development"]:
        try:
            with ai_session():
                technical_development()
        except QuotaDeferred:
            pass
        sys.exit(0)
    if sys.argv[1:]:
        sys.exit("Unknown cadence mode; no execution")
    try:
        with ai_session():
            run()
    except QuotaDeferred:
        # Normal scheduler wait: no repair loop, blocker issue or scientific run.
        sys.exit(0)
    except Exception as exc:
        print("P4_AUTONOMY_STOP_REASON:", repr(exc)[:1600], file=sys.stderr)
        try:
            block(str(exc))
        except Exception as issue_error:
            print("P4_AUTONOMY_CANNOT_CREATE_STOP_ISSUE:", repr(issue_error),
                  file=sys.stderr)
        sys.exit(1)
