"""Bounded, fail-closed Codex maintenance loop for Bat-Chirp-Laboratory.

Never edits local clones/datasets or scientific metrics. Executes on a dedicated
Windows runner account; Codex/test steps receive NO GitHub publishing credentials.
"""
from __future__ import annotations

import ast
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ai_quota.runtime import admission, ai_session, QuotaDeferred
from ai_quota.reasoning import Task, exec_argv

TARGET = "dbrouste/Bat-Chirp-Laboratory"
TARGET_BRANCH = "develop"
MAX_CYCLES = 5
MAX_RETRIES = 2
MAX_MINUTES = 120
# Narrow, *hard-coded* scope. The JSON config cannot expand it.
MODIFIABLE = frozenset({"laboratory/local_campaign.py", "laboratory/report.py"})
NEW_TEST_PATTERN = "tests/test_autonomy_*.py"
MAX_CHANGED = 5
MAX_ADDITIONS = 300
MAX_DELETIONS = 100
MAX_PLANNER_ATTEMPTS = 3  # Initial proposal plus two format-only retries.
# All benchmark/scoring/campaign logic is structurally immutable in auto-merge.
EDITABLE_CAMPAIGN_HELPERS = frozenset({"connect_db", "save_reports"})


class CandidateTestsFailed(RuntimeError):
    """Candidate failed regression tests; do not publish, but other goals may proceed."""


class CandidateReviewRejected(ValueError):
    """Independent reviewer rejected a candidate; do not publish."""


def goal_family(plan: dict) -> str | None:
    """Classify known incompatible output changes across word-order variants.

    Reject only the specific proposed atomic *file replacement* families:
    pre-existing regression tests intercept the original Path.write_text call
    and intentionally do not create real files. Do not ban unrelated ordering,
    validation, escaping, or generator fixes involving these report files.
    """
    goal = plan["goal"].casefold().strip()
    if "no further safe maintenance" in goal:
        return None
    whole = goal + " " + plan["reason"].casefold()
    # Codex may describe the technical replacement only in "reason" while
    # phrasing "goal" as preserving an existing report on write failure.
    atomic = any(re.search(pattern, whole) for pattern in (
        r"\batomic(?:ally|ity)?\b", r"\btemp(?:orary)?[-_ ]?file\b",
        r"\btempfile\b", r"\bos\.replace\b",
        r"\batomic[-_ ]?replace\b"))
    if not atomic:
        return None
    # The target file must be named by the proposed goal, not merely listed
    # in an unrelated reason. This avoids blocking independent report fixes.
    if (any(name in goal for name in (
            "campaign_summary.json", "campaign summary", "summary json",
            "json summary", "summary file"))
            and any(term in whole for term in ("save_reports", "local_campaign",
                                              "campaign_summary.json", "campaign summary"))):
        return "json_summary_atomic_replace"
    if ("html" in goal or "write_html" in goal) and any(
            term in whole for term in ("report.py", "write_html", "html report",
                                       "html", "report file")):
        return "html_report_atomic_replace"
    return None


def normalized_goal_tokens(goal: str) -> set[str]:
    """Stable light normalization for repeated proposals with reordered words."""
    words = re.findall(r"[a-z0-9_]+", goal.casefold())
    synonyms = {"atomically": "atomic", "atomicity": "atomic",
                "writing": "write", "writes": "write", "written": "write",
                "replacing": "replace", "replacement": "replace",
                "files": "file", "reports": "report",
                "failed": "fail", "failure": "fail",
                "errors": "error", "exceptions": "exception"}
    stop = {"the", "a", "an", "in", "on", "of", "at", "to", "for",
            "with", "and", "from", "after", "before", "that", "by",
            "make", "ensure", "fix", "add", "new", "tests", "test",
            "regression", "covering", "using", "via", "so", "when",
            "laboratory", "py"}
    return {synonyms.get(word, word) for word in words if word not in stop
            and not word.startswith("test_autonomy_")}


def equivalent_rejected_goal(goal: str, past_goal: str) -> bool:
    """Conservative same-purpose filter; never equate short vague proposals."""
    a, b = normalized_goal_tokens(goal), normalized_goal_tokens(past_goal)
    return bool(a and b and (a == b or (
        len(a & b) >= 4 and len(a & b) / len(a | b) >= 0.72)))


def blocked_goal_reason(plan: dict, rejected_goals: list[str]) -> str | None:
    """Block incompatible file-write families and near-duplicate rejected goals."""
    goal = plan["goal"].casefold().strip()
    if "no further safe maintenance" in goal:
        return None
    family = goal_family(plan)
    if family == "html_report_atomic_replace":
        return ("HTML atomic replacement is quarantined until the in-memory "
                "worker report regression fixtures are reviewed")
    if family == "json_summary_atomic_replace":
        return ("JSON campaign-summary atomic replacement is quarantined until "
                "tests/test_autonomy_report_iterables.py supports temporary "
                "file creation/replacement")
    if any(equivalent_rejected_goal(plan["goal"], value)
           for value in rejected_goals):
        return "A semantically equivalent proposal was already rejected in this run"
    return None


def command(args: list[str], *, cwd: Path | None = None, env: dict | None = None,
            input_text: str | None = None, timeout: int = 240) -> str:
    result = subprocess.run(args, cwd=cwd, env=env, input=input_text,
                            capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=timeout, check=False)
    if result.returncode:
        raise RuntimeError(f"{args[0]} ({result.returncode}): {result.stdout[-1500:]} {result.stderr[-1500:]}")
    return result.stdout.rstrip("\r\n")


def git(repo: Path, *args: str, env: dict | None = None) -> str:
    return command(["git", "-C", str(repo), *args], env=env, timeout=90)


def safe_env() -> dict[str, str]:
    """No token, GitHub context, corpus pointers or publishing credentials to Codex/tests."""
    prefixes = ("BATLAB_", "GITHUB_", "GH_", "CHIRP_", "AWS_", "AZURE_", "GOOGLE_", "OPENAI_API_KEY")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(prefixes)
           and not k.upper().endswith(("_TOKEN", "_SECRET", "_PASSWORD", "_API_KEY"))}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def changed_files(repo: Path) -> tuple[list[str], list[str]]:
    # Parsing git porcelain with -z supports paths with spaces, even renames.
    raw = command(["git", "-C", str(repo), "status", "--porcelain=v1", "-z", "--untracked-files=all"])
    paths, new_tests = [], []
    entries = raw.split("\0")
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if not entry:
            continue
        code, name = entry[:2], entry[3:].replace("\\", "/")
        if code in ("R ", " R", "C ", " C") or "D" in code or "U" in code:
            raise ValueError("Rename, deletion or conflict is forbidden")
        if ".." in Path(name).parts or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
            raise ValueError(f"Unsafe path: {name}")
        if code == "??" and fnmatch.fnmatchcase(name, NEW_TEST_PATTERN):
            if not re.fullmatch(r"tests/test_autonomy_[a-zA-Z0-9_]+\.py", name):
                raise ValueError(f"Invalid test filename: {name}")
            new_tests.append(name)
        elif code not in (" M", "M ") or name not in MODIFIABLE:
            raise ValueError(f"Change not allowlisted: {code} {name}")
        paths.append(name)
        if "R" in code or "C" in code:
            i += 1
    if not paths or not new_tests:
        raise ValueError("Each change must include a new regression test and a production fix")
    if len(paths) > MAX_CHANGED:
        raise ValueError("Too many changed files")
    command(["git", "-C", str(repo), "diff", "--check"])
    counts = command(["git", "-C", str(repo), "diff", "--numstat"])
    adds = dels = 0
    for line in counts.splitlines():
        a, d, _ = line.split("\t", 2)
        if not a.isdecimal() or not d.isdecimal():
            raise ValueError("Binary change rejected")
        adds += int(a)
        dels += int(d)
    # New test files are untracked and absent from git diff --numstat.
    for name in new_tests:
        content = (repo / name).read_bytes()
        if len(content) > 20_000 or b"\0" in content:
            raise ValueError("New test is too large or binary")
        adds += content.count(b"\n") + 1
    if adds > MAX_ADDITIONS or dels > MAX_DELETIONS:
        raise ValueError("Diff exceeds patch budget")
    return sorted(paths), sorted(new_tests)


def protect_scientific_code(repo: Path, baseline_sha: str) -> None:
    """AST-check that Codex changed no scientific or campaign logic.

    In local_campaign.py ONLY connect_db/save_reports helper bodies may vary;
    everything else (imports, constants, scores, thresholds, run logic) is frozen.
    """
    path = "laboratory/local_campaign.py"
    baseline = git(repo, "show", f"{baseline_sha}:{path}")
    candidate = (repo / path).read_text(encoding="utf-8")

    def protected_ast(source: str) -> list[str]:
        tree = ast.parse(source)
        return [ast.dump(node, include_attributes=False) for node in tree.body
                if not (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and node.name in EDITABLE_CAMPAIGN_HELPERS)]

    if protected_ast(baseline) != protected_ast(candidate):
        raise ValueError("Protected campaign/scoring logic changed; human review required")


def require_review_approval(raw: str) -> str:
    """Require a well-formed, affirmative independent review; keep refusal reason."""
    try:
        decision = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError("Independent review returned invalid JSON; see review log") from exc
    if (not isinstance(decision, dict)
            or set(decision) != {"approved", "reason"}
            or type(decision["approved"]) is not bool
            or not isinstance(decision["reason"], str)
            or not 12 <= len(decision["reason"]) <= 600):
        raise ValueError("Independent review returned invalid schema or reason; see review log")
    if not decision["approved"]:
        raise CandidateReviewRejected("Independent review rejected change: " + decision["reason"])
    return decision["reason"]


def file_fingerprints(repo: Path, files: list[str]) -> dict[str, str]:
    """Detect same-path modifications by tests or the read-only reviewer."""
    return {name: hashlib.sha256((repo / name).read_bytes()).hexdigest()
            for name in files}


def parse_plan(raw: str) -> dict:
    """Fail closed on invalid content, but accept one complete JSON code fence."""
    source = raw.strip()
    fence = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", source,
                         re.IGNORECASE)
    if fence is not None:
        source = fence.group(1)
    try:
        obj = json.loads(source)
    except json.JSONDecodeError as exc:
        raise ValueError("Planner did not produce valid JSON; expected a single JSON object") from exc
    if not isinstance(obj, dict):
        raise ValueError("Invalid planner schema: expected a JSON object")
    if set(obj) != {"goal", "reason"}:
        raise ValueError("Invalid planner schema: expected exactly keys goal and reason")
    for name in ("goal", "reason"):
        value = obj[name]
        if (not isinstance(value, str) or not 12 <= len(value) <= 300
                or any(ord(c) < 32 for c in value)):
            raise ValueError(f"Invalid planner schema: {name} must have 12..300 "
                             "printable characters")
    return obj


def plan_with_retry(repo: Path, prompt: str, cycle_dir: Path,
                    record: dict, rejected_goals: list[str] | None = None) -> dict:
    """Only retry bad output formatting; no invented plan or relaxed safety gate."""
    errors: list[str] = []
    for attempt in range(MAX_PLANNER_ATTEMPTS):
        output = cycle_dir / f"plan-{attempt}.json"
        try:
            response = codex(repo, prompt, output, "read-only", 240)
        except subprocess.TimeoutExpired:
            # Planner runs in READ-ONLY mode and cannot publish. Retry only
            # its transient timeout; no schema relaxation, patch approval,
            # or change to an existing working tree is permitted.
            record.setdefault("planner_timeout_attempts", []).append(attempt + 1)
            print(f"AUTONOMY_PLANNER_TIMEOUT_{attempt + 1}: read-only Codex exceeded 240s", flush=True)
            if attempt == MAX_PLANNER_ATTEMPTS - 1:
                raise
            continue
        try:
            plan = parse_plan(response)
        except ValueError as error:
            errors.append(str(error))
            record["planner_format_errors"] = errors[:]
            print(f"AUTONOMY_PLANNER_RETRY_{attempt + 1}: {str(error)}", flush=True)
            if attempt == MAX_PLANNER_ATTEMPTS - 1:
                raise ValueError("Planner failed strict schema after "
                                 f"{MAX_PLANNER_ATTEMPTS} attempts: {str(error)}") from error
            prompt += (
                "\nYour last reply was rejected: " + str(error)
                + "\nReply with ONE short JSON object ONLY, no commentary, "
                'with exactly two string properties: {"goal": "A specific safe '
                'maintenance fix in 25..180 characters", "reason": '
                '"A concrete technical justification in 25..180 characters"}. '
                "If no useful safe task is left, goal must be "
                '"No further safe maintenance changes" and reason must explain why. '
                "Do not propose any changes to scoring, thresholds, test data, "
                "corpus, scientific protocols, or existing tests."
            )
            continue
        reason = blocked_goal_reason(plan, rejected_goals or [])
        if reason:
            record.setdefault("planner_blocked_reasons", []).append(reason)
            print(f"AUTONOMY_PLANNER_BLOCKED_{attempt + 1}: {reason}", flush=True)
            if attempt == MAX_PLANNER_ATTEMPTS - 1:
                raise ValueError("Planner exhausted safe alternatives: " + reason)
            prompt += (
                "\nYour proposed goal is not currently eligible: " + reason
                + "\nChoose a DIFFERENT safe maintenance task that is compatible "
                "with all existing worker regression tests, or return the goal "
                '"No further safe maintenance changes" with a specific reason. '
                "Do not disable or edit existing tests."
            )
            continue
        record["planner_attempts"] = attempt + 1
        return plan
    raise AssertionError("Unreachable planner loop")


def api(token: str, method: str, route: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request("https://api.github.com/repos/" + TARGET + route,
          data=data, method=method, headers={"Authorization": f"Bearer {token}",
          "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
          "User-Agent": "batlab-autonomous-v1", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as response:
        return json.loads(response.read())


def codex(repo: Path, prompt: str, output: Path, sandbox: str, timeout: int) -> str:
    if len(prompt) > 12000:
        raise ValueError("AI prompt exceeds bounded context")
    cli = shutil.which("codex")
    if not cli:
        raise RuntimeError("Codex CLI unavailable to the runner account")
    with admission("maintenance-" + sandbox):
        command(exec_argv(cli, Task.REVIEW if sandbox == "read-only" else Task.MAINTENANCE,
                         "--sandbox", sandbox, "--output-last-message", str(output), "-"),
                cwd=repo, env=safe_env(), input_text=prompt, timeout=timeout)
    return output.read_text(encoding="utf-8-sig").strip()


def reject_brittle_generated_test_metadata(repo: Path, new_tests: list[str]) -> None:
    """Prevent generated tests from asserting unstable filesystem access times.

    A source-only Windows regression fixture may read a file between snapshots;
    the access itself may change st_atime even though contents are untouched.
    Comparisons of full os.stat_result are thus not valid preservation checks.
    Use read_bytes()/hashlib instead. This applies to NEW generated tests only.
    """
    for relative in new_tests:
        target = repo / relative
        tree = ast.parse(target.read_text(encoding="utf-8"), filename=relative)
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in (
                "st_atime", "st_atime_ns",
            ):
                raise CandidateTestsFailed(
                    "Generated regression tests cannot inspect filesystem access "
                    "times; compare file bytes or SHA-256 instead: " + relative
                )
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == "stat" and not node.args and not node.keywords:
                    raise CandidateTestsFailed(
                        "Generated regression tests cannot compare full Path.stat() "
                        "metadata (Windows access times are unstable); use "
                        "read_bytes()/SHA-256 instead: " + relative
                    )
                if (node.func.attr in ("stat", "fstat") and
                        isinstance(node.func.value, ast.Name) and
                        node.func.value.id == "os"):
                    raise CandidateTestsFailed(
                        "Generated regression tests cannot compare os.stat metadata; "
                        "use byte fingerprints instead: " + relative
                    )


def pytest_failure_diagnostic(output: str) -> str:
    """Concise diagnostic for Codex retries, not the full potentially sensitive log."""
    lines = output.splitlines()
    relevant = [
        line.strip() for line in lines
        if re.match(r"^(?:FAILED |ERROR |E\s+|=+ .* (?:FAILURES|ERRORS)|"
                    r".* (?:AssertionError|AttributeError|TypeError|ValueError):)", line.strip())
    ]
    if not relevant:
        relevant = [line.strip() for line in lines[-12:] if line.strip()]
    # Never forward arbitrary full pytest logs or absolute Windows user paths.
    excerpt = "\n".join(relevant[-12:])[:1600]
    excerpt = re.sub(r"(?i)[A-Z]:[/\\][^\s,:;]+", "<local-path>", excerpt)
    return excerpt or "No diagnostic detail emitted by pytest"


def pytest(repo: Path, python: str, output: Path, *, candidate: bool = False) -> None:
    # Reuse existing .venv, no install / lock file changes / dataset path required.
    # Isolate pytest tmp_path files from the guarded source checkout.
    # Each test invocation uses a unique path in the runner cycle directory.
    test_temp = output.parent / (output.stem + "-pytest-tmp")
    if test_temp.exists():
        raise RuntimeError(f"Pytest temporary directory already exists: {test_temp}")
    result = subprocess.run([python, "-B", "-m", "pytest", "-q",
                             "--basetemp", str(test_temp), "tests"], cwd=repo,
                env=safe_env(), text=True, capture_output=True, encoding="utf-8",
                errors="replace", timeout=900, check=False)
    output.write_text(result.stdout[-40000:] + "\n" + result.stderr[-4000:], encoding="utf-8")
    if result.returncode:
        diagnostic = pytest_failure_diagnostic(result.stdout + "\n" + result.stderr)
        error_type = CandidateTestsFailed if candidate else RuntimeError
        raise error_type(f"pytest failed ({result.returncode}): {diagnostic}")


def publish(repo: Path, token: str, branch: str, base_sha: str, goal: str,
            files: list[str], summary: Path) -> str:
    # PR authorizations require Contents R/W and Pull requests R/W on TARGET.
    for path in files:
        git(repo, "add", "--", path)
    git(repo, "diff", "--cached", "--check")
    git(repo, "-c", "user.name=batlab-autonomy", "-c",
        "user.email=batlab-autonomy@users.noreply.github.com", "commit",
        "-m", "fix: guarded autonomous maintenance")
    head = git(repo, "rev-parse", "HEAD")
    # The push token is exposed only to git push and the API client; never Codex/pytest.
    # GIT_ASKPASS script in runner temp is deleted even on failure.
    with tempfile.TemporaryDirectory(prefix="batlab-auth-") as directory:
        helper = Path(directory) / "askpass.cmd"
        helper.write_text('@echo off\r\necho %1 | findstr /I "Username" >nul\r\nif not errorlevel 1 (echo x-access-token& exit /b 0)\r\necho %BATLAB_PUSH_TOKEN%\r\n', encoding="ascii")
        push_env = os.environ.copy()
        push_env.update({"GIT_ASKPASS": str(helper), "GIT_TERMINAL_PROMPT": "0",
                         "BATLAB_PUSH_TOKEN": token})
        git(repo, "-c", "credential.helper=", "push", "origin", f"HEAD:refs/heads/{branch}", env=push_env)
    pr = api(token, "POST", "/pulls", {"title": f"[autonomy] {goal[:100]}",
           "body": "Automated maintenance only. Hard allowlist, new regression test and full pytest pass. "
                   "No scientific criteria, corpus, labels or held-out test used. See runner logs.\n\n"
                   + "Changed files: " + ", ".join(files), "head": branch, "base": TARGET_BRANCH})
    number = pr["number"]
    summary.write_text(json.dumps({"pr": pr["html_url"], "head": head,
                                   "base": base_sha, "files": files}, indent=2), encoding="utf-8")
    latest = api(token, "GET", f"/branches/{TARGET_BRANCH}")["commit"]["sha"]
    if latest != base_sha:
        raise RuntimeError(f"develop advanced: left PR #{number} open; will not merge stale code")
    if pr["head"]["sha"] != head or pr["base"]["sha"] != base_sha:
        raise RuntimeError("PR SHA mismatch; review required")
    merged = api(token, "PUT", f"/pulls/{number}/merge",
                 {"merge_method": "squash", "sha": head, "commit_title": "fix: guarded autonomous maintenance"})
    if not merged.get("merged"):
        raise RuntimeError(f"PR #{number} not merged")
    return pr["html_url"]


def validated_batch() -> str:
    """Optional unique stage name, keeps the true Actions run ID for audit."""
    name = os.getenv("BATLAB_BATCH", "")
    if name and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,23}", name):
        raise ValueError("Invalid BATLAB_BATCH; allowed lowercase alphanumeric/hyphens")
    return name


def run() -> int:
    root = Path(__file__).resolve().parents[1]
    config = json.loads((root / "control" / "autonomy-policy.json").read_text(encoding="utf-8"))
    if set(config) != {"schema", "enabled", "max_cycles", "max_retries"} or config["schema"] != 1:
        raise ValueError("Unexpected control policy")
    if config["enabled"] is not True:
        print("AUTONOMY_DISABLED: policy kill switch")
        return 0
    cycles, retries = config["max_cycles"], config["max_retries"]
    # Explicit continuation of the audited 12/15 campaign only; no global cap increase.
    resume = os.getenv("BATLAB_RESUME_THREE", "")
    if resume:
        if resume != "44815813468:12" or validated_batch() != "resume-3":
            raise ValueError("Unrecognized or mismatched campaign resume request")
        cycles = 3
    resume_two = os.getenv("BATLAB_RESUME_TWO", "")
    if resume_two:
        if resume or resume_two != "45324523730:3" or validated_batch() != "resume-2":
            raise ValueError("Unrecognized or mismatched two-cycle continuation")
        # The original 5-cycle campaign already merged 3 verified PRs.
        # This continuation is strictly limited to the remaining TWO.
        cycles = 2
    if type(cycles) is not int or not 1 <= cycles <= MAX_CYCLES:
        raise ValueError("max_cycles exceeds hard limit")
    if type(retries) is not int or not 0 <= retries <= MAX_RETRIES:
        raise ValueError("max_retries exceeds hard limit")
    token = os.getenv("BATLAB_PUSH_TOKEN", "")
    lab_path = Path(os.getenv("BATLAB_REPO_PATH", ""))
    py = lab_path / ".venv" / "Scripts" / "python.exe"
    if not token or not py.is_file():
        raise RuntimeError("Missing BATLAB_PUSH_TOKEN or laboratory Python .venv")
    if not shutil.which("codex"):
        raise RuntimeError("Codex CLI must be installed for the runner account")
    run_id = os.environ.get("GITHUB_RUN_ID", "manual")
    if not re.fullmatch(r"\d+", run_id):
        raise ValueError("Only GitHub Actions may publish")
    batch = validated_batch()
    suffix = f"-{batch}" if batch else ""
    base_dir = Path(os.environ.get("RUNNER_TEMP", tempfile.gettempdir())) / f"batlab-autonomy-{run_id}{suffix}"
    base_dir.mkdir(parents=True, exist_ok=False)
    summary_path = base_dir / "summary.json"
    report = {"schema": 1, "run_id": run_id, "batch": batch,
              "started_utc": datetime.now(timezone.utc).isoformat(),
              "status": "running", "attempts": []}
    deadline = time.monotonic() + MAX_MINUTES * 60
    completed = []
    if resume_two:
        # Prevent the planner from proposing any of the 3 previously
        # merged maintenance fixes a second time.
        for number in (47, 48, 49):
            pr = api(token, "GET", f"/pulls/{number}")
            if not (pr.get("merged") is True and pr.get("base", {}).get("ref") == TARGET_BRANCH):
                raise RuntimeError("Original 3-cycle campaign has not merged as expected")
        completed = [
            "Reject UNIQUE(threshold, region) on threshold_results in laboratory/local_campaign.py connect_db",
            "Reject UNIQUE(scenario, region) on threshold_results in laboratory/local_campaign.py connect_db",
            "Reject UNIQUE(threshold) on threshold_results in laboratory/local_campaign.py connect_db",
        ]
        report["resumed_from"] = "45324523730"
        report["previously_merged_cycles"] = 3
    rejected_goals: list[str] = []
    try:
        for index in range(1, cycles + 1):
            if time.monotonic() >= deadline - 1200:
                report["status"] = "time_budget_exhausted"
                break
            cycle_dir = base_dir / f"cycle-{index:02d}"
            cycle_dir.mkdir()
            repo = cycle_dir / "laboratory"
            command(["git", "clone", "--quiet", "--depth", "1", "--branch", TARGET_BRANCH,
                     "https://github.com/" + TARGET + ".git", str(repo)], timeout=180)
            base_sha = git(repo, "rev-parse", "HEAD")
            record = {"cycle": index, "base": base_sha, "status": "started"}
            report["attempts"].append(record)
            try:
                pytest(repo, str(py), cycle_dir / "baseline-tests.log")
                plan = plan_with_retry(repo, """Read this source-only checkout. Propose ONE small, demonstrable MAINTENANCE bug fix in
laboratory/local_campaign.py or laboratory/report.py, backed by a NEW test file named
tests/test_autonomy_*.py. In local_campaign.py ONLY connect_db and save_reports may change. Do not modify scoring definitions, benchmarks, datasets,
WAVs, annotations, scientific acceptance thresholds, or evaluation protocols.
Do not propose work already completed. Previously completed goals: """
                      + json.dumps(completed) + """\nReturn ONLY a JSON object with EXACT keys goal and reason. Each value MUST be a plain string
between 25 and 180 characters. No Markdown, no code fences, no preamble. If no safe
useful task remains, choose goal "No further safe maintenance changes" and give a
specific explanation in reason. Never propose atomic HTML writing in
laboratory/report.py: the existing worker regression fixture virtualizes file
writes and cannot safely validate a temporary-file replacement. Choose an
alternative task or report no safe work.""", cycle_dir, record, rejected_goals)
                if git(repo, "rev-parse", "HEAD") != base_sha or git(repo, "status", "--porcelain"):
                    raise ValueError("Read-only planning altered the checkout")
                record["plan"] = plan
                if "no further safe maintenance" in plan["goal"].lower():
                    record["status"] = "no_more_safe_work"
                    break
                prompt = ("Fix the following narrow maintenance issue in this isolated source-only checkout: "
                          + plan["goal"] + ". Reason: " + plan["reason"] + "\n"
                          "Edit ONLY laboratory/report.py or helper connect_db/save_reports in "
                          "laboratory/local_campaign.py, and CREATE at least "
                          "one NEW test at tests/test_autonomy_*.py. Do not modify any existing test. "
                          "No edits to evaluation metrics, scoring, dataset, manifest, labels, thresholds, "
                          "calibration/test split, Git metadata, dependency files or CI. "
                          "No network calls, package installs, git operations, or reading WAV/JSON. "
                          "Do not change code solely to make tests pass. Keep patch tiny and precise. "
                          "For byte preservation tests, hash/read file bytes. NEVER compare "
                          "Path.stat() or os.stat() snapshots, st_atime or st_atime_ns: "
                          "Windows access timestamps can change when files are read.")
                base_prompt = prompt
                for attempt in range(retries + 1):
                    try:
                        codex(repo, prompt, cycle_dir / f"codex-{attempt}.md", "workspace-write", 720)
                        if git(repo, "rev-parse", "HEAD") != base_sha:
                            raise ValueError("Codex moved Git HEAD")
                        files, new_tests = changed_files(repo)
                        reject_brittle_generated_test_metadata(repo, new_tests)
                        protect_scientific_code(repo, base_sha)
                        before_tests = file_fingerprints(repo, files)
                        pytest(repo, str(py), cycle_dir / f"candidate-tests-{attempt}.log",
                               candidate=True)
                        # Tests can change the working tree; verify it again.
                        if git(repo, "rev-parse", "HEAD") != base_sha:
                            raise ValueError("Tests moved Git HEAD")
                        checked_files, checked_tests = changed_files(repo)
                        if (checked_files, checked_tests) != (files, new_tests):
                            raise ValueError("File set changed during tests")
                        if file_fingerprints(repo, files) != before_tests:
                            raise ValueError("Candidate files modified by tests")
                        protect_scientific_code(repo, base_sha)
                        # New regression files are untracked, hence invisible to
                        # `git diff`. Explicitly direct the reviewer to read them.
                        review_text = codex(repo,
                            "Independent READ-ONLY review. Inspect the actual changed code "
                            "and explicitly OPEN these newly created, untracked test files: "
                            + ", ".join(new_tests) + ". Untracked files do not appear in git diff. "
                            "Verify the tests assert the real failure, the fix is correct, "
                            "no scientific scores, thresholds or protocols changed, and "
                            "all edits stay in the approved scope. Do not modify anything. "
                            "Return ONLY JSON with exactly two fields: "
                            '{"approved": true or false, "reason": "a concrete explanation of at least 12 characters"}. '
                            "Reject if uncertain; do NOT approve merely because pytest passed.",
                            cycle_dir / f"review-{attempt}.json", "read-only", 240)
                        reason = require_review_approval(review_text)
                        # Review must not modify the tree or change its base.
                        if git(repo, "rev-parse", "HEAD") != base_sha:
                            raise ValueError("Review moved Git HEAD")
                        final_files, final_tests = changed_files(repo)
                        if (final_files, final_tests) != (files, new_tests):
                            raise ValueError("File set changed during independent review")
                        if file_fingerprints(repo, files) != before_tests:
                            raise ValueError("Candidate files modified by independent review")
                        protect_scientific_code(repo, base_sha)
                        record["review"] = reason
                        record["files"] = files
                        break
                    except Exception as error:
                        record["last_error"] = str(error)[:1800]
                        print(f"AUTONOMY_ATTEMPT_{attempt}_ERROR: {record['last_error']}", flush=True)
                        if attempt == retries or time.monotonic() > deadline - 900:
                            raise
                        # Only repair/retest with the same original task and
                        # unchanged hard safety gates; never override a rejection.
                        prompt = (base_prompt + "\nIndependent review or validation rejected "
                                  "the previous patch: " + str(error)[:1800]
                                  + "\nCorrect the concrete problem, then rerun checks. "
                                  "Do not delete, weaken, or edit existing tests; do not "
                                  "change any file outside the original allowlist.")
                branch = f"autonomy/maintenance-{run_id}{suffix}-{index}"
                pr_url = publish(repo, token, branch, base_sha, plan["goal"], files,
                                 cycle_dir / "pr.json")
                record.update({"status": "merged_develop", "pr": pr_url})
                completed.append(plan["goal"])
            except (CandidateTestsFailed, CandidateReviewRejected) as exc:
                # A regression or reviewer refusal vetoes THIS patch, not
                # every independent maintenance task. A fresh clone and green
                # baseline are mandatory at the beginning of the next cycle.
                record.update({"status": "rejected_candidate", "error": str(exc)[:1200]})
                if isinstance(record.get("plan"), dict):
                    rejected_goals.append(record["plan"]["goal"])
                print(f"AUTONOMY_CYCLE_REJECTED_{index}: {str(exc)[:500]}", flush=True)
                continue
            except Exception as exc:
                # Fail closed for policy breaches, git mutation, unexpected I/O,
                # and any baseline failure: NEVER silently skip such failures.
                record.update({"status": "stopped_for_review", "error": str(exc)[:1200]})
                report["status"] = "stopped_for_review"
                break
        else:
            if rejected_goals:
                report["status"] = ("partial_success" if completed
                                    else "no_accepted_candidates")
            else:
                report["status"] = "max_cycles_reached"
        if report["status"] == "running":
            report["status"] = "completed"
    except QuotaDeferred:
        report["status"] = "WAITING_FOR_QUOTA"
    finally:
        report["finished_utc"] = datetime.now(timezone.utc).isoformat()
        report["merged_cycles"] = sum(
            item["status"] == "merged_develop" for item in report["attempts"])
        report["rejected_cycles"] = sum(
            item["status"] == "rejected_candidate" for item in report["attempts"])
        summary_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print("AUTONOMY_RESULT: " + json.dumps(report, ensure_ascii=False))
        summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary_file:
            with open(summary_file, "a", encoding="utf-8") as f:
                f.write("## Bat Lab autonomous maintenance\n\n")
                f.write(f"Status: **{report['status']}**. Cycles: {len(report['attempts'])}.\n\n")
                for item in report["attempts"]:
                    f.write(f"- Cycle {item['cycle']}: {item['status']} "
                            f"{item.get('pr', '')} {item.get('error', '')[:250]}\n")
    return 0 if report["status"] in (
        "completed", "max_cycles_reached", "partial_success", "time_budget_exhausted", "WAITING_FOR_QUOTA"
    ) else 1


if __name__ == "__main__":
    try:
        with ai_session():
            result = run()
        sys.exit(result)
    except QuotaDeferred:
        sys.exit(0)
    except Exception as exc:
        print("AUTONOMY_FATAL:", str(exc), file=sys.stderr)
        sys.exit(1)
