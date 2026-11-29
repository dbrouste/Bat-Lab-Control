"""Trusted GitHub, runner and source adapters for the fixed FT-D01 cycle."""
import base64
from collections import Counter
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

from ai_quota import runtime
from ai_quota.reasoning import Task, exec_argv
from scripts.p4_policy import validate_protection
from scripts.p4_source_worker import IsolationUnavailable, SourceWorker, WorkerCommandFailed
from scripts.p5_ft_d01_scope import (
    ALLOWED, BASE, BRANCH, CONTROL, HARNESS, ISSUES, MAX_FILE, MAX_FILES, MAX_TOTAL,
    TARGET, UPSTREAM, Refused, check_directory, checked_stat, issue_matches,
    object_id, safe_name, selected, sha, synthetic_test,
)
from scripts.p5_ft_d01_ci import expected_jobs, passed_steps
from scripts.p5_ft_d01_driver import TRACKER_HASH

ROOT = Path(__file__).resolve().parents[1]
CONTROLLER_FILES = (
    "scripts/p5_ft_d01.py", "scripts/p5_ft_d01_scope.py", "scripts/p5_ft_d01_api.py",
    "scripts/p5_ft_d01_driver.py", "scripts/p5_ft_d01_acceptance.py", "scripts/p5_ft_d01_ci.py", "scripts/run-p5-ft-d01.py",
    "scripts/p4_policy.py", "scripts/p4_source_worker.py", "control_queue/development.py",
    "control_queue/controller.py", "control_queue/schema.py", "ai_quota/runtime.py",
    "ai_quota/provider.py", "ai_quota/engine.py", "ai_quota/example.toml",
    ".github/workflows/p5-ft-d01.yml",
    "tests/test_p5_ft_d01.py", "tests/test_p5_ft_d01_acceptance.py", "scripts/audit_workflows.py",
)
RUNNER = "NUCBOX_K8"
RUNNER_ID = 21
WORKFLOW = "tests.yml"
HOST_INVENTORY = r"""
$ErrorActionPreference = 'Stop'
$items = @(Get-CimInstance Win32_Process)
$programFiles = [Environment]::GetFolderPath('ProgramFiles')
$userProfile = [Environment]::GetFolderPath('UserProfile')
# Match the package full name, including the OpenAI publisher ID.
$packagePath = [regex]::Escape($programFiles) +
    '\\WindowsApps\\OpenAI\.Codex_(?:[0-9]+\.){3}[0-9]+_(?:x86|x64|arm|arm64|neutral)__2p2nqsd0c76g0' +
    '(?:\\[A-Za-z0-9_.-]*[A-Za-z0-9_-])*\\'
$profileCli = '\A' + [regex]::Escape($userProfile) + '(?:' +
    '\\\.codex\\packages\\app-server-daemon\\releases\\(?:[0-9]+\.){2}[0-9]+-x86_64-pc-windows-msvc\\bin|' +
    '\\\.vscode\\extensions\\openai\.chatgpt-(?:[0-9]+\.){2}[0-9]+-win32-x64\\bin\\windows-x86_64)\\codex\.exe\z'
$serverCommand = '\A(?:"[^"]+"|[^\s"]+)[ \t]+(?:app-server|exec-server)(?:[ \t]|\z)'
$sandboxServiceBinary = 'codex-windows-sandbox-service.exe'
$packageHelpers = [Collections.Generic.HashSet[string]]::new(
    [string[]]@('codex-code-mode-host.exe', 'codex-computer-use-swift.exe', $sandboxServiceBinary),
    [StringComparer]::OrdinalIgnoreCase)

function Test-ProcessId($value) {
    ($value -is [uint32] -or $value -is [int] -or $value -is [long]) -and
        $value -ge 0 -and $value -le [uint32]::MaxValue
}

function Test-OpenAIPublisher($path) {
    try {
        $signatures = @(Get-AuthenticodeSignature -LiteralPath $path -ErrorAction Stop)
        if ($signatures.Count -ne 1 -or
            $signatures[0].Status -ne [System.Management.Automation.SignatureStatus]::Valid -or
            $null -eq $signatures[0].SignerCertificate) { return $false }
        $subject = $signatures[0].SignerCertificate.SubjectName.Decode(
            [System.Security.Cryptography.X509Certificates.X500DistinguishedNameFlags]::UseCommas)
    } catch {
        return $false
    }

    # Read whole X.500 attributes so quoted values cannot impersonate CN or O fields.
    $fields = [regex]::Matches($subject, '\G(?:\A|, | \+ )(?<key>[^=,+"\s]+)=(?<value>"(?:[^"]|"")*"|[^",+]*)(?=,| \+ |\z)')
    if ($fields.Count -eq 0) { return $false }
    $last = $fields[$fields.Count - 1]
    if ($last.Index + $last.Length -ne $subject.Length) { return $false }

    $publisher = @{}
    foreach ($field in $fields) {
        $key = $field.Groups['key'].Value
        if ($key -cnotin 'CN', 'O') { continue }
        if ($publisher.ContainsKey($key) -or ![string]::Equals(
            $field.Groups['value'].Value, '"OpenAI OpCo, LLC"', [StringComparison]::Ordinal)) {
            return $false
        }
        $publisher[$key] = $true
    }
    return $publisher.Count -eq 2
}

function Test-ProfileServer($item) {
    $creation = $item.CreationDate
    if ($creation -isnot [datetime] -or $creation -eq [datetime]::MinValue -or
        $creation -eq [datetime]::MaxValue) { return $false }

    $image = $null
    try {
        $path = [IO.Path]::GetFullPath($item.ExecutablePath)
        if (![string]::Equals($path, $item.ExecutablePath, [StringComparison]::OrdinalIgnoreCase)) {
            return $false
        }
        $processes = @(Get-Process -Id $item.ProcessId -ErrorAction Stop)
        if ($processes.Count -ne 1) { return $false }
        $running = $processes[0]
        $exited = $running.HasExited
        if (!(Test-ProcessId $running.Id) -or $running.Id -ne $item.ProcessId -or
            $exited -isnot [bool] -or $exited) { return $false }
        $start = $running.StartTime
        if ($start -isnot [datetime] -or $start -eq [datetime]::MinValue -or
            $start -eq [datetime]::MaxValue) { return $false }

        $start = $start.ToUniversalTime()
        $cimTicks = $creation.ToUniversalTime().Ticks
        # CIM records microseconds while Process.StartTime can retain 100 ns ticks.
        if (($start.Ticks - ($start.Ticks % 10)) -ne ($cimTicks - ($cimTicks % 10))) {
            return $false
        }
        $modulePath = $running.MainModule.FileName
        if ($modulePath -isnot [string] -or
            ![string]::Equals($path, $modulePath, [StringComparison]::OrdinalIgnoreCase)) {
            return $false
        }

        # Keep the image readable by Authenticode while excluding writers and deletes.
        $image = New-Object -TypeName System.IO.FileStream -ArgumentList @(
            $path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read) -ErrorAction Stop
        $file = Get-Item -LiteralPath $path -Force -ErrorAction Stop
        if ($null -eq $image -or $file.FullName -isnot [string] -or
            ![string]::Equals($path, $file.FullName, [StringComparison]::OrdinalIgnoreCase)) {
            return $false
        }
        foreach ($stamp in @($file.CreationTimeUtc, $file.LastWriteTimeUtc)) {
            if ($stamp -isnot [datetime] -or $stamp -le [datetime]::FromFileTimeUtc(0) -or
                $stamp -gt $start) { return $false }
        }
        if (!(Test-OpenAIPublisher $path)) { return $false }

        # Recheck the birth time without using the Process object's cached data.
        $running.Refresh()
        $finalStart = $running.StartTime
        $exited = $running.HasExited
        return ($finalStart -is [datetime] -and $finalStart.ToUniversalTime() -eq $start -and
            $exited -is [bool] -and !$exited)
    } catch {
        return $false
    } finally {
        if ($null -ne $image) { $image.Dispose() }
    }
}

$byPid = @{}
foreach ($item in $items) {
    if ($item.Name -isnot [string] -or [string]::IsNullOrWhiteSpace($item.Name) -or
        !(Test-ProcessId $item.ProcessId) -or !(Test-ProcessId $item.ParentProcessId)) {
        Write-Output 'BUSY'; exit
    }
    $itemPid = [long]$item.ProcessId
    if ($byPid.ContainsKey($itemPid)) { Write-Output 'BUSY'; exit }
    $byPid[$itemPid] = $item
}

$own = @{}
$cursor = [long]$PID
$childCreation = $null
# PID 0 may appear in the snapshot and also marks the end of ancestry.
while ($cursor -ne 0) {
    if (!$byPid.ContainsKey($cursor) -or $own.ContainsKey($cursor)) { Write-Output 'BUSY'; exit }
    $ancestor = $byPid[$cursor]
    $creation = $ancestor.CreationDate
    if ($creation -isnot [datetime] -or $creation -eq [datetime]::MinValue -or
        $creation -eq [datetime]::MaxValue) { Write-Output 'BUSY'; exit }
    $creation = $creation.ToUniversalTime()
    if ($null -ne $childCreation -and $creation -ge $childCreation) { Write-Output 'BUSY'; exit }
    $own[$cursor] = $true
    $childCreation = $creation
    $cursor = [long]$ancestor.ParentProcessId
}
foreach ($item in $items) {
    if ($item.Name -ieq 'Runner.Worker.exe' -and !$own.ContainsKey([long]$item.ProcessId)) {
        Write-Output 'BUSY'; exit
    }
    if ($item.Name -inotmatch '^codex') { continue }

    if ($item.ProcessId -gt 0) {
        $binary = $packagePath + [regex]::Escape($item.Name)
        if ($item.ExecutablePath -is [string]) {
            $inPackage = $programFiles -and $item.ExecutablePath -imatch ('\A' + $binary + '\z')
            if ($inPackage -and $packageHelpers.Contains($item.Name)) { continue }
            if ($item.Name -imatch '\Acodex(?:\.exe)?\z' -and
                $item.CommandLine -is [string] -and $item.CommandLine -cmatch $serverCommand -and
                ($inPackage -or ($userProfile -and $item.Name -ieq 'codex.exe' -and
                    $item.ExecutablePath -imatch $profileCli -and
                    (Test-ProfileServer $item)))) {
                continue
            }
        }

        if ($programFiles -and [string]::Equals($item.Name, $sandboxServiceBinary,
            [StringComparison]::OrdinalIgnoreCase) -and $null -eq $item.ExecutablePath) {
            try {
                $services = @(Get-CimInstance Win32_Service -Filter "ProcessId = $([uint32]$item.ProcessId)")
            } catch {
                Write-Output 'BUSY'; exit
            }
            $servicePath = '\A(?:"' + $binary + '"|' + $binary + ')(?:[ \t]|\z)'
            if ($services.Count -eq 1 -and (Test-ProcessId $services[0].ProcessId) -and
                $services[0].ProcessId -eq $item.ProcessId -and $services[0].Name -is [string] -and
                [string]::Equals($services[0].Name, 'CodexSandboxService.OpenAI.Codex',
                    [StringComparison]::OrdinalIgnoreCase) -and $services[0].State -is [string] -and
                [string]::Equals($services[0].State, 'Running', [StringComparison]::OrdinalIgnoreCase) -and
                $services[0].PathName -is [string] -and $services[0].PathName -imatch $servicePath) {
                continue
            }
        }
    }
    Write-Output 'BUSY'; exit
}
Write-Output 'CLEAR'
"""


class HttpFailure(Exception):
    def __init__(self, status, repo=None):
        self.repo = repo
        self.status = status
        super().__init__("GitHub request refused")


class RunnerWait(Exception):
    pass


class EvidenceWorker(SourceWorker):
    """Use the original MXC worker with one additional read grant."""

    def configure(self, *, review=False):
        super().configure(review=review)
        config = self.home / "config.toml"
        source = config.read_text(encoding="utf-8")
        boundary = "[permissions.p4-source.network]"
        if source.count(boundary) != 1:
            raise IsolationUnavailable("source sandbox profile layout differs")
        upstream = self.directory / "upstream"
        grant = json.dumps(str(upstream)) + ' = "read"\n'
        config.write_text(source.replace(boundary, grant + boundary), encoding="utf-8")

    def probe(self, *, review=False):
        super().probe(review=review)
        self.verified = False
        upstream = self.directory / "upstream"
        tracker = upstream / "bat_analysis" / "reassignment_tracking.py"
        program = """import pathlib, sys
root, tracker = map(pathlib.Path, sys.argv[1:])
assert tracker.read_bytes()
for path, mode in ((tracker, 'r+b'), (root/'synthetic-write-canary', 'xb'),
                   (tracker.parent/'synthetic-write-canary', 'xb')):
    try:
        with path.open(mode):
            pass
    except PermissionError:
        continue
    raise SystemExit(31)
print('UPSTREAM_READ')
"""
        try:
            result = self.command([sys.executable, "-I", "-B", "-c", program, upstream, tracker],
                                  timeout=60)
        except WorkerCommandFailed:
            raise IsolationUnavailable("upstream read-only sandbox probe failed") from None
        if result.strip() != "UPSTREAM_READ":
            raise IsolationUnavailable("upstream read-only sandbox probe failed")
        self.verified = True

    def run_observation(self, args):
        if not self.verified:
            raise IsolationUnavailable("source sandbox has not passed its probe")
        result = subprocess.run(
            [self.cli, "sandbox", "-P", "p4-source", "-C", str(self.repo),
             "--", *map(str, args)], cwd=self.repo, env=self.env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=120)
        if result.returncode != 0:
            raise WorkerCommandFailed("isolated diagnostic process failed")

    def generate(self, prompt, output, *, review=False, timeout=900):
        if not self.verified:
            raise IsolationUnavailable("source sandbox has not passed its probes")
        if len(prompt) > 12000:
            raise ValueError("prompt exceeds bound")
        # Fresh source exports deliberately contain no Git metadata.
        command = exec_argv(self.cli, Task.REVIEW if review else Task.ALGORITHM, "--strict-config", "--ephemeral", "--ignore-rules",
                   "--skip-git-repo-check", "--output-last-message", str(output), "-")
        result = subprocess.run(command, input=prompt, cwd=self.repo, env=self.env,
                                capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        if result.returncode:
            raise WorkerCommandFailed("isolated FT-D01 model command failed")
        return Path(output).read_text(encoding="utf-8-sig").strip()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def encoded(value):
    return urllib.parse.quote(str(value), safe="")


def positive_id(value):
    if type(value) is not int or not 0 < value < 10**18:
        raise Refused("invalid GitHub numeric identity")
    return value


def runner_available(runners, jobs):
    expected = [runner for runner in runners
                if str(runner.get("name", "")).casefold() == RUNNER.casefold()
                or runner.get("id") == RUNNER_ID]
    if len(expected) != 1:
        return False
    runner = expected[0]
    if (runner.get("name", "").casefold() != RUNNER.casefold()
            or runner.get("id") != RUNNER_ID or runner.get("status") != "online"
            or not {"self-hosted", "windows", "x64", "batlab"} <= {
                str(label.get("name", "")).casefold() for label in runner.get("labels", [])
            } or type(runner.get("busy")) is not bool):
        return False
    if not runner["busy"]:
        return True
    matching = [job for job in jobs if job.get("status") == "in_progress"
                and job.get("runner_id") == RUNNER_ID
                and str(job.get("runner_name", "")).casefold() == RUNNER.casefold()]
    return len(matching) == 1 and matching[0].get("name") == "ft-d01"


class LiveAPI:
    def __init__(self, *, policy_token=None):
        self.control_token = os.environ.get("GH_P4_CONTROL_TOKEN")
        self.policy_token = (os.environ.get("GH_P4_POLICY_READ_TOKEN")
                             if policy_token is None else policy_token)
        self.target_token = os.environ.get("GH_P5_ANALYSER_TOKEN")
        self.opener = urllib.request.build_opener(NoRedirect())

    def state(self):
        return check_directory(runtime.state_directory())

    def quota(self):
        quota = runtime.manager()
        if quota.policy.reserve_percent != 20:
            raise Refused("reserve20 quota policy required")
        return quota

    def snapshot(self):
        return runtime.collect(attempts=1)

    def quota_active(self):
        return os.environ.get("BATLAB_QUOTA_MODE") == "active"

    def worker(self, source, directory):
        worker = EvidenceWorker(source, directory)
        worker.env["QT_QPA_PLATFORM"] = "offscreen"
        return worker

    def request(self, repo, endpoint, *, method="GET", data=None, policy=False, missing=False,
                graphql=False):
        token = (self.policy_token if policy else self.control_token if repo == CONTROL
                 else self.target_token if repo == TARGET else None)
        if repo != UPSTREAM and not token:
            raise Refused("required GitHub credential unavailable")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = "Bearer " + token
        body = None
        if data is not None:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
        url = "https://api.github.com/graphql" if graphql else "https://api.github.com/repos/" + repo + endpoint
        req = urllib.request.Request(url,
                                     data=body, headers=headers, method=method)
        try:
            with self.opener.open(req, timeout=25) as response:
                raw = response.read(12 * 1024 * 1024 + 1)
                if len(raw) > 12 * 1024 * 1024:
                    raise Refused("GitHub response exceeds bound")
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            if missing and exc.code == 404:
                return None
            raise HttpFailure(exc.code, repo) from None
        except (urllib.error.URLError, OSError, ValueError) as exc:
            if isinstance(exc, Refused):
                raise
            raise HttpFailure(0, repo) from None

    def pages(self, repo, endpoint, key=None, **kwargs):
        join = "&" if "?" in endpoint else "?"
        values = []
        for page in range(1, 11):
            result = self.request(repo, f"{endpoint}{join}per_page=100&page={page}", **kwargs)
            rows = result if key is None else result[key]
            if type(rows) is not list:
                raise Refused("invalid GitHub pagination")
            values.extend(rows)
            if len(rows) < 100:
                if key and result.get("total_count", len(values)) > len(values):
                    raise Refused("incomplete GitHub pagination")
                return values
        raise Refused("GitHub pagination bound exceeded")

    def ref(self, repo, branch, *, missing=False):
        result = self.request(repo, "/git/ref/heads/" + encoded(branch), missing=missing)
        if result is None:
            return None
        if result.get("ref") != "refs/heads/" + branch or result["object"]["type"] != "commit":
            raise Refused("unexpected branch identity")
        return object_id(result["object"]["sha"])

    def authorize(self):
        for repo, number, digest in ISSUES:
            if not issue_matches(self.request(repo, f"/issues/{number}"), number, digest):
                raise Refused("live issue authorization revoked")
        main = self.ref(CONTROL, "main")
        if (os.environ.get("GITHUB_REPOSITORY") != CONTROL
                or os.environ.get("GITHUB_REF") != "refs/heads/main"
                or os.environ.get("GITHUB_SHA") != main
                or os.environ.get("GITHUB_EVENT_NAME") not in {"schedule", "workflow_dispatch"}):
            raise Refused("FT-D01 requires the deployed controller on main")
        validate_protection(self.request(CONTROL, "/branches/main/protection", policy=True))
        if getattr(self, "_verified_main", None) != main:
            self._main_files = {}
        for path in CONTROLLER_FILES:
            if path not in self._main_files:
                row = self.request(CONTROL, "/contents/" + path + "?ref=" + main)
                if row["type"] != "file" or row["path"] != path:
                    raise Refused("controller source identity unavailable")
                self._main_files[path] = self.blob(row, object_id(row["sha"])).replace(b"\r\n", b"\n")
            local = ROOT / path
            check_directory(local.parent)
            checked_stat(local)
            if local.read_bytes().replace(b"\r\n", b"\n") != self._main_files[path]:
                raise Refused("controller source differs from protected main")
        self._verified_main = main

    def runner(self):
        try:
            runners = self.pages(CONTROL, "/actions/runners", "runners")
        except HttpFailure as exc:
            if exc.status not in {401, 403, 404}:
                raise
            runners = self.pages(CONTROL, "/actions/runners", "runners", policy=True)
        run_id = os.environ.get("GITHUB_RUN_ID", "")
        if not re.fullmatch(r"[1-9][0-9]{0,17}", run_id):
            raise RunnerWait("runner job identity unavailable")
        run = self.request(CONTROL, "/actions/runs/" + run_id)
        if (run.get("id") != int(run_id) or run.get("head_sha") != os.environ.get("GITHUB_SHA")
                or run.get("path") != ".github/workflows/p5-ft-d01.yml"
                or str(os.environ.get("RUNNER_NAME", "")).casefold() != RUNNER.casefold()):
            raise RunnerWait("runner job identity unavailable")
        jobs = self.pages(CONTROL, "/actions/runs/" + run_id + "/jobs?filter=latest", "jobs")
        if not runner_available(runners, jobs):
            raise RunnerWait("required runner unavailable or busy")
        for status in ("in_progress", "queued", "pending", "waiting", "requested"):
            runs = self.pages(CONTROL, "/actions/runs?status=" + status, "workflow_runs")
            for other in runs:
                if other.get("id") == int(run_id):
                    continue
                path = other.get("path", "")
                if not isinstance(path, str) or not path.startswith(".github/workflows/"):
                    raise RunnerWait("maintenance run identity unavailable")
                if status == "in_progress" and re.search(
                        r"p4|p5|maintenance|cadence|autonom", path, re.IGNORECASE):
                    if path != ".github/workflows/p4-cadence-contracts.yml":
                        raise RunnerWait("another maintenance run is active")
        if os.name != "nt":
            raise RunnerWait("Windows runner inventory unavailable")
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", HOST_INVENTORY],
            capture_output=True, timeout=30, text=True,
        )
        if result.returncode or result.stdout.strip() != "CLEAR":
            raise RunnerWait("host worker inventory unavailable or busy")

    def blob(self, row, oid):
        if (row.get("encoding") != "base64" or type(row.get("size")) is not int
                or not 0 <= row["size"] <= MAX_FILE):
            raise Refused("unsupported source blob")
        data = base64.b64decode("".join(row["content"].split()), validate=True)
        if (len(data) != row["size"]
                or hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest() != oid):
            raise Refused("source blob digest mismatch")
        return data

    def tree(self, repo, oid):
        result = self.request(repo, "/git/trees/" + object_id(oid))
        if result.get("truncated") is not False or result.get("sha") != oid:
            raise Refused("source tree incomplete or inconsistent")
        return result["tree"]

    def snapshot_files(self, repo, commit, *, upstream=False):
        row = self.request(repo, "/git/commits/" + object_id(commit))
        if row.get("sha") != commit:
            raise Refused("source commit identity differs")
        roots = self.tree(repo, object_id(row["tree"]["sha"]))
        directories = {"bat_analysis"} if upstream else {"bat_analyser", "tests"}
        chosen = []
        for entry in roots:
            name = entry["path"]
            if name in directories:
                if entry["type"] != "tree" or entry["mode"] != "040000":
                    raise Refused("source directory is not a tree")
                for child in self.tree(repo, object_id(entry["sha"])):
                    path = name + "/" + child["path"]
                    if selected(path, upstream):
                        chosen.append((path, child))
            elif selected(name, upstream):
                chosen.append((name, entry))
        output, seen, total = {}, set(), 0
        for path, entry in chosen:
            safe_name(path)
            if path.casefold() in seen or len(seen) >= MAX_FILES:
                raise Refused("source tree boundary exceeded")
            seen.add(path.casefold())
            if entry["mode"] != "100644" or entry["type"] != "blob":
                raise Refused("source path is not a regular blob")
            oid = object_id(entry["sha"])
            data = self.blob(self.request(repo, "/git/blobs/" + oid), oid)
            total += len(data)
            if total > MAX_TOTAL:
                raise Refused("source tree size exceeded")
            if path.startswith("tests/"):
                if path.casefold() == HARNESS.casefold():
                    raise Refused("reserved controller test path already exists")
                if not synthetic_test(data):
                    if path in ALLOWED:
                        raise Refused("existing evidence test has unverified synthetic provenance")
                    continue
            output[path] = data
        required = ({"bat_analysis/reassignment_tracking.py"} if upstream
                    else {"main.py", "requirements.txt", "bat_analyser/window.py"})
        if not required <= output.keys():
            raise Refused("required source modules unavailable")
        return output

    def source(self):
        base = self.ref(TARGET, BASE)
        default = self.request(UPSTREAM, "").get("default_branch")
        if type(default) is not str or not re.fullmatch(r"[A-Za-z0-9_/-]{1,100}", default):
            raise Refused("upstream default branch unavailable")
        upstream = self.ref(UPSTREAM, default)
        self.workflow_jobs(base)
        files = self.snapshot_files(TARGET, base)
        files.update({"upstream/" + path: data for path, data in
                      self.snapshot_files(UPSTREAM, upstream, upstream=True).items()})
        if sha(files["upstream/bat_analysis/reassignment_tracking.py"]) != TRACKER_HASH:
            raise Refused("unrecognized pinned V4 tracker")
        return base, upstream, files

    def pulls(self):
        query = "?state=all&head=" + encoded("dbrouste:" + BRANCH)
        items = self.pages(TARGET, "/pulls" + query)
        if len(items) > 1:
            raise Refused("multiple PRs at the reserved branch")
        return self.pull(positive_id(items[0]["number"])) if items else None

    def base(self):
        return self.ref(TARGET, BASE)

    def ref_target(self):
        head = self.ref(TARGET, BRANCH, missing=True)
        pr = self.pulls()
        return head, pr["number"] if pr is not None else None

    def pull(self, number):
        pr = self.request(TARGET, "/pulls/" + str(positive_id(number)))
        if (pr.get("number") != number or pr["base"]["ref"] != BASE
                or pr["head"]["ref"] != BRANCH
                or (pr["base"].get("repo") or {}).get("full_name") != TARGET
                or (pr["head"].get("repo") or {}).get("full_name") != TARGET):
            raise Refused("PR repository or branch differs")
        object_id(pr["head"]["sha"])
        return pr

    def prepare_commit(self, base, parent, patch):
        if not patch or not patch.keys() <= ALLOWED:
            raise Refused("invalid publication patch")
        base_commit = self.request(TARGET, "/git/commits/" + object_id(base))
        tree = self.request(TARGET, "/git/trees", method="POST", data={
            "base_tree": object_id(base_commit["tree"]["sha"]),
            "tree": [{"path": path, "mode": "100644", "type": "blob",
                      "sha": object_id(self.request(TARGET, "/git/blobs", method="POST", data={
                          "content": base64.b64encode(data).decode("ascii"),
                          "encoding": "base64",
                      })["sha"])} for path, data in sorted(patch.items())],
        })
        commit = self.request(TARGET, "/git/commits", method="POST", data={
            "message": "FT-D01: exact selected-chirp tracker evidence",
            "tree": object_id(tree["sha"]), "parents": [object_id(parent)],
        })
        return object_id(commit["sha"])

    def confirm_content(self, commit, base, patch, parent=None):
        row = self.request(TARGET, "/git/commits/" + object_id(commit))
        base_row = self.request(TARGET, "/git/commits/" + object_id(base))
        if (row.get("sha") != commit or base_row.get("sha") != base
                or (parent and [p["sha"] for p in row["parents"]] != [parent])):
            raise Refused("publication commit ancestry differs")
        old_tree = object_id(base_row["tree"]["sha"])
        new_tree = object_id(row["tree"]["sha"])
        self.confirm_tree(old_tree, new_tree, patch)

    def confirm_tree(self, old, new, patch):
        def entries(oid):
            return {row["path"]: row for row in self.tree(TARGET, oid)} if oid else {}

        def identity(row):
            return tuple(row[key] for key in ("sha", "mode", "type"))

        before, after = entries(old), entries(new)
        if before.keys() - after.keys():
            raise Refused("publication tree deletes existing source")
        groups = {}
        for path, expected in patch.items():
            name, _, rest = path.partition("/")
            groups.setdefault(name, {})[rest] = expected
        for name, row in after.items():
            previous = before.get(name)
            if name not in groups:
                if previous is None or identity(row) != identity(previous):
                    raise Refused("publication tree contains unrelated changes")
                continue
            children = groups.pop(name)
            oid = object_id(row["sha"])
            if "" in children:
                if row["type"] != "blob" or row["mode"] != "100644":
                    raise Refused("publication file mode differs")
                data = self.blob(self.request(TARGET, "/git/blobs/" + oid), oid)
                if hashlib.sha256(data).hexdigest() != children[""]:
                    raise Refused("publication file digest differs")
            else:
                if row["type"] != "tree" or row["mode"] != "040000":
                    raise Refused("publication directory mode differs")
                self.confirm_tree(object_id(previous["sha"]) if previous else None, oid, children)
        if groups:
            raise Refused("publication tree missing required files")

    def publish_ref(self, commit):
        if self.ref(TARGET, BRANCH, missing=True) is not None:
            raise Refused("reserved branch moved")
        self.request(TARGET, "/git/refs", method="POST",
                     data={"ref": "refs/heads/" + BRANCH, "sha": object_id(commit)})

    def advance_ref(self, old, additions, deletions):
        # Unlike a REST fast-forward, expectedHeadOid also detects a concurrent
        # rewind of the branch between inspection and mutation.
        if (not additions or not additions.keys() <= ALLOWED or not deletions <= ALLOWED
                or additions.keys() & deletions):
            raise Refused("invalid corrective publication patch")
        result = self.request(TARGET, "", graphql=True, method="POST", data={
            "query": "mutation($input: CreateCommitOnBranchInput!) { "
                     "createCommitOnBranch(input: $input) { commit { oid } } }",
            "variables": {"input": {
                "branch": {"repositoryNameWithOwner": TARGET, "branchName": BRANCH},
                "expectedHeadOid": object_id(old),
                "message": {"headline": "FT-D01: correct exact evidence regressions"},
                "fileChanges": {
                    "additions": [{"path": path, "contents": base64.b64encode(data).decode("ascii")}
                                  for path, data in sorted(additions.items())],
                    "deletions": [{"path": path} for path in sorted(deletions)],
                },
            }},
        })
        if result.get("errors"):
            raise Refused("conditional corrective publication unconfirmed")
        return object_id(result["data"]["createCommitOnBranch"]["commit"]["oid"])

    def open_pr(self):
        row = self.request(TARGET, "/pulls", method="POST", data={
            "title": "FT-D01: exact V4 tracker evidence",
            "head": BRANCH, "base": BASE,
            "body": "Fixed FT-D01 source-only change. Refs #25. Synthetic tests and independent "
                    "review precede publication. Integration requires protected develop policy and CI.",
        })
        return self.pull(positive_id(row["number"]))

    def dispatch(self):
        self.request(TARGET, "/actions/workflows/" + WORKFLOW + "/dispatches",
                     method="POST", data={"ref": BRANCH})

    def workflow_jobs(self, head):
        path = ".github/workflows/" + WORKFLOW
        row = self.request(TARGET, "/contents/" + path + "?ref=" + object_id(head))
        if row.get("type") != "file" or row.get("path") != path or row.get("target") is not None:
            raise Refused("fixed target workflow is not a source file")
        return expected_jobs(self.blob(row, object_id(row["sha"])))

    def ci(self, head, dispatched_at):
        head = object_id(head)
        runs = self.pages(TARGET, "/actions/workflows/" + WORKFLOW + "/runs?head_sha=" + head,
                          "workflow_runs")
        relevant = []
        for run in runs:
            if (run.get("head_sha") != head or run.get("event") != "workflow_dispatch"
                    or run.get("head_branch") != BRANCH
                    or run.get("path") != ".github/workflows/tests.yml"):
                continue
            created = datetime.fromisoformat(run["created_at"].replace("Z", "+00:00"))
            if created.timestamp() >= dispatched_at:
                relevant.append(run)
        checks = self.pages(TARGET, "/commits/" + head + "/check-runs?filter=latest", "check_runs")
        statuses = self.pages(TARGET, "/commits/" + head + "/statuses")
        if (any(check.get("head_sha") != head for check in checks)
                or any(check.get("status") == "completed"
                       and check.get("conclusion") not in {"success", "neutral", "skipped"}
                       for check in checks)):
            return "failed", [], checks, statuses
        latest_status = {}
        for status in statuses:
            latest_status.setdefault(status["context"], status["state"])
        if {"error", "failure"} & set(latest_status.values()):
            return "failed", [], checks, statuses
        if not relevant:
            return "pending", [], checks, statuses
        expected = self.workflow_jobs(head)
        run_ids = []
        pending = any(check.get("status") != "completed" for check in checks)
        pending |= "pending" in latest_status.values()
        for run in relevant:
            run_id = positive_id(run["id"])
            run_ids.append(run_id)
            attempt = positive_id(run.get("run_attempt"))
            jobs = self.pages(TARGET, f"/actions/runs/{run_id}/attempts/{attempt}/jobs", "jobs")
            names = Counter(job.get("name") for job in jobs)
            job_ids = {positive_id(job.get("id")) for job in jobs}
            completed = run["status"] == "completed"
            if (len(job_ids) != len(jobs) or names - Counter(expected.keys())
                    or (completed and (run.get("conclusion") != "success"
                                       or names != Counter(expected.keys())))):
                return "failed", run_ids, checks, statuses
            for job in jobs:
                job_completed = job.get("status") == "completed"
                if (job.get("head_sha") != head or job.get("run_id") != run_id
                        or job.get("run_attempt") != attempt or (completed and not job_completed)
                        or (job_completed and (job.get("conclusion") != "success"
                                               or not passed_steps(job, expected[job["name"]])))):
                    return "failed", run_ids, checks, statuses
            pending |= run["status"] != "completed" or any(j["status"] != "completed" for j in jobs)
        return ("pending" if pending else "passed"), run_ids, checks, statuses

    def policy(self):
        try:
            policy = self.request(TARGET, "/branches/develop/protection")
        except (HttpFailure, Refused):
            return None
        required = policy.get("required_status_checks") or {}
        checks = required.get("checks") or []
        reviews = policy.get("required_pull_request_reviews") or {}
        bypass = reviews.get("bypass_pull_request_allowances") or {}
        count = reviews.get("required_approving_review_count")
        if (required.get("strict") is not True or not checks
                or any(type(check.get("context")) is not str or check.get("app_id") != 15368
                       for check in checks)
                or set(required.get("contexts", [])) != {check["context"] for check in checks}
                or any((policy.get(key) or {}).get("enabled") is not expected for key, expected in (
                    ("enforce_admins", True), ("allow_force_pushes", False), ("allow_deletions", False)))
                or reviews.get("dismiss_stale_reviews") is not True
                or type(count) is not int or not 0 <= count <= 10 or any(bypass.values())):
            return None
        return frozenset(check["context"] for check in checks), count

    def approvals(self, number, head):
        latest = {}
        for review in self.pages(TARGET, f"/pulls/{positive_id(number)}/reviews"):
            actor = (review.get("user") or {}).get("login")
            if actor and review.get("state") in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}:
                latest[actor] = review
        if any(review["state"] == "CHANGES_REQUESTED" for review in latest.values()):
            return 0
        return sum(review["state"] == "APPROVED" and review.get("commit_id") == head
                   and review.get("author_association") in {"OWNER", "MEMBER", "COLLABORATOR"}
                   for review in latest.values())

    def merge(self, number, head):
        result = self.request(TARGET, f"/pulls/{positive_id(number)}/merge", method="PUT",
                              data={"sha": head, "merge_method": "squash"})
        if result.get("merged") is not True:
            raise Refused("protected merge did not complete")

    def merged(self, pr, base, patch):
        if pr.get("merged") is not True:
            return False
        merge = object_id(pr["merge_commit_sha"])
        self.confirm_content(merge, base, patch, parent=base)
        current = self.ref(TARGET, BASE)
        if current != merge:
            comparison = self.request(TARGET, "/compare/" + merge + "..." + current)
            if ((comparison.get("merge_base_commit") or {}).get("sha") != merge
                    or comparison.get("status") not in {"ahead", "identical"}):
                raise Refused("verified merge absent from protected develop")
        return True

    def comment(self, message):
        for repo, number, _ in ISSUES:
            self.request(repo, f"/issues/{number}/comments", method="POST", data={"body": message})
