"""Run the production host inventory in PowerShell with fictional Windows observations."""
import json
import os
from pathlib import Path
import subprocess
import unittest

from scripts.p5_ft_d01_api import HOST_INVENTORY


CODE_MODE = "codex-code-mode-host.exe"
COMPUTER_USE = "codex-computer-use-swift.exe"
SANDBOX = "codex-windows-sandbox-service.exe"
HELPER_PID = 2_000_000_001
WORKER_PID = 2_000_000_002
PACKAGE_DIR = (
    os.environ.get("ProgramFiles", r"C:\Program Files")
    + r"\WindowsApps\OpenAI.Codex_1.2.3.4_x64__2p2nqsd0c76g0\app\resources"
)
PROFILE = os.environ.get("USERPROFILE", r"C:\Users\synthetic")
DAEMON_DIR = PROFILE + r"\.codex\packages\app-server-daemon\releases\0.172.0-x86_64-pc-windows-msvc\bin"
EXTENSION_DIR = PROFILE + r"\.vscode\extensions\openai.chatgpt-26.1120.50957-win32-x64\bin\windows-x86_64"

PROCESS_CREATED = "2026-11-29T09:00:00Z"
OWN_CREATED = "2026-11-29T09:02:00Z"
PROFILE_CREATED = "2026-11-29T09:00:00.123456Z"
PROFILE_START = "2026-11-29T20:00:00.1234567+11:00"
FILE_CREATED = "2026-11-29T08:59:00Z"
OPENAI_SUBJECT = 'CN="OpenAI OpCo, LLC", O="OpenAI OpCo, LLC", C=US'

HOST_FIXTURE = """
function Convert-ObservedTime($value) {
    $date = [datetime]::MinValue
    if ($value -is [string] -and [datetime]::TryParseExact(
        $value, 'yyyy-MM-ddTHH:mm:ss.FFFFFFFK',
        [System.Globalization.CultureInfo]::InvariantCulture,
        [System.Globalization.DateTimeStyles]::RoundtripKind, [ref]$date)) {
        return $date
    }
    return ,$value
}

function Get-CimInstance {
    param([string]$ClassName, [string]$Filter)
    switch ($ClassName) {
        'Win32_Process' {
            $processes = @($fixture.processes)
            if ($fixture.includeOwn) {
                $processes += [pscustomobject]@{
                    Name = 'powershell.exe'; ProcessId = $PID; ParentProcessId = $fixture.parentPid
                    CreationDate = $fixture.ownCreationDate
                }
            }
            foreach ($process in $processes) {
                # CIM exposes valid creation times as DateTime values.
                if ($null -ne $process.PSObject.Properties['CreationDate']) {
                    $process.CreationDate = Convert-ObservedTime $process.CreationDate
                }
                $process
            }
        }
        'Win32_Service' {
            if ($fixture.serviceError) { Write-Error 'Synthetic service query failure' }
            $fixture.services
        }
        default { throw "Unexpected CIM class $ClassName" }
    }
}

function Get-Process {
    [CmdletBinding()]
    param([int]$Id)
    $observation = $fixture.running
    if ($null -eq $observation -or $Id -ne $observation.lookupPid) { return }
    if ($observation.queryError) { throw 'Synthetic process query failure' }
    $running = [pscustomobject]@{
        Id = $observation.id
        StartTime = Convert-ObservedTime $observation.startTime
        HasExited = $observation.hasExited
        MainModule = [pscustomobject]@{ FileName = $observation.modulePath }
    }
    if ($observation.moduleError) {
        $running | Add-Member -Force -MemberType ScriptProperty -Name MainModule -Value {
            throw 'Synthetic module access denied'
        }
    }
    $running | Add-Member -MemberType ScriptMethod -Name Refresh -Value {
        if ($fixture.running.exitsOnRefresh) { $this.HasExited = $true }
        if ($fixture.running.startOnRefresh) {
            $this.StartTime = Convert-ObservedTime $fixture.running.startOnRefresh
        }
    }
    $running
}

$script:imageLocked = $false
function New-Object {
    [CmdletBinding()]
    param([string]$TypeName, [object[]]$ArgumentList)
    if ($TypeName -cne 'System.IO.FileStream' -or $ArgumentList.Count -ne 4 -or
        $ArgumentList[1] -ne [IO.FileMode]::Open -or $ArgumentList[2] -ne [IO.FileAccess]::Read -or
        $ArgumentList[3] -ne [IO.FileShare]::Read) {
        throw 'Unexpected synthetic image open parameters'
    }
    if ($fixture.image.openError -or $ArgumentList[0] -cne $fixture.image.path) {
        throw 'Synthetic image open failure'
    }
    $script:imageLocked = $true
    $handle = [pscustomobject]@{}
    $handle | Add-Member -MemberType ScriptMethod -Name Dispose -Value { $script:imageLocked = $false }
    $handle
}

function Get-Item {
    [CmdletBinding()]
    param([string]$LiteralPath, [switch]$Force)
    if (!$script:imageLocked -or $fixture.image.metadataError -or $LiteralPath -cne $fixture.image.path) {
        throw 'Synthetic file metadata access denied'
    }
    [pscustomobject]@{
        FullName = $fixture.image.path
        CreationTimeUtc = Convert-ObservedTime $fixture.image.created
        LastWriteTimeUtc = Convert-ObservedTime $fixture.image.modified
    }
}

function Get-AuthenticodeSignature {
    [CmdletBinding()]
    param([string]$LiteralPath)
    $signature = $fixture.signature
    if (!$script:imageLocked) { throw 'Synthetic signature check without an image lock' }
    if ($null -eq $signature -or $LiteralPath -cne $signature.path) { return }
    if ($signature.queryError) { Write-Error 'Synthetic signature query failure' }
    $certificate = $null
    if ($null -ne $signature.subject) {
        $certificate = [pscustomobject]@{
            SubjectName = [System.Security.Cryptography.X509Certificates.X500DistinguishedName]::new(
                $signature.subject)
        }
    }
    [pscustomobject]@{
        Status = [System.Management.Automation.SignatureStatus]$signature.status
        SignerCertificate = $certificate
    }
}
"""


def process(name, *, path=None, command=None, pid=HELPER_PID, parent_pid=0, created=PROCESS_CREATED):
    return dict(Name=name, ProcessId=pid, ParentProcessId=parent_pid, ExecutablePath=path,
                CommandLine=command, CreationDate=created)


def sandbox_service(**overrides):
    fields = dict(Name="CodexSandboxService.OpenAI.Codex", ProcessId=HELPER_PID,
                  State="Running", PathName=f'"{PACKAGE_DIR}\\{SANDBOX}" --service')
    fields.update(overrides)
    return fields


def profile_observations(exe):
    return dict(
        running=dict(lookupPid=HELPER_PID, id=HELPER_PID, startTime=PROFILE_START,
                     hasExited=False, modulePath=exe),
        image=dict(path=exe, created=FILE_CREATED, modified=FILE_CREATED),
    )


@unittest.skipUnless(os.name == "nt", "FT-D01 host inventory uses Windows PowerShell")
class HostInventoryTests(unittest.TestCase):
    def assert_inventory(self, expected, *processes, services=(), service_error=False,
                         parent_pid=0, include_own=True, own_created=OWN_CREATED, signature=None,
                         running=None, image=None):
        fixture = json.dumps(dict(processes=processes, services=services, serviceError=service_error,
                                  parentPid=parent_pid, includeOwn=include_own, ownCreationDate=own_created,
                                  signature=signature, running=running, image=image))
        script = "$ErrorActionPreference = 'Stop'\n$fixture = ConvertFrom-Json -InputObject @'\n"
        script += fixture + "\n'@\n" + HOST_FIXTURE + HOST_INVENTORY
        run_script = (
            "[Console]::InputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)\n"
            "& ([scriptblock]::Create([Console]::In.ReadToEnd()))"
        )
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command", run_script],
            input=script, capture_output=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), expected, result.stderr)

    def test_known_package_helpers_clear(self):
        self.assert_inventory("CLEAR", *(
            process(name, path=f"{PACKAGE_DIR}\\{name}", pid=HELPER_PID + offset)
            for offset, name in enumerate((CODE_MODE, COMPUTER_USE, SANDBOX))
        ))

    def test_interactive_and_exec_cli_stay_busy(self):
        exe = f"{PACKAGE_DIR}\\codex.exe"
        for command in (f'"{exe}"', f'"{exe}" exec --ephemeral "synthetic app-server prompt"', None):
            with self.subTest(command=command):
                self.assert_inventory("BUSY", process("codex.exe", path=exe, command=command))

    def test_trusted_cli_server_modes_remain_clear(self):
        exe = f"{PACKAGE_DIR}\\codex.exe"
        for mode in ("app-server", "exec-server"):
            with self.subTest(mode=mode):
                self.assert_inventory("CLEAR", process("codex.exe", path=exe, command=f'"{exe}" {mode}'))

    def test_cli_server_mode_requires_trusted_path(self):
        for exe in (None, r"C:\synthetic\codex.exe"):
            with self.subTest(exe=exe):
                self.assert_inventory("BUSY", process("codex.exe", path=exe, command="codex.exe app-server"))

    def test_unknown_codex_name_stays_busy(self):
        for name in ("codex-unknown-helper.exe", "codex_unknown.exe", "codexUnknown.exe"):
            with self.subTest(name=name):
                self.assert_inventory("BUSY", process(name, path=f"{PACKAGE_DIR}\\{name}",
                                                      command=f"{name} app-server"))

    def test_helper_with_untrusted_path_stays_busy(self):
        for directory in (
            r"C:\synthetic\WindowsApps\OpenAI.Codex_1.2.3.4_x64__2p2nqsd0c76g0",
            PACKAGE_DIR.replace("OpenAI.Codex_", "OpenAI.Codex.Fake_"),
            PACKAGE_DIR.replace("2p2nqsd0c76g0", "0000000000000"),
            PACKAGE_DIR + r"\..\..\..\..\synthetic",
        ):
            with self.subTest(directory=directory):
                self.assert_inventory("BUSY", process(CODE_MODE, path=f"{directory}\\{CODE_MODE}",
                                                      command=f"{CODE_MODE} exec-server"))

    def test_sandbox_without_executable_path_can_be_proven_by_service(self):
        for service in (sandbox_service(), sandbox_service(PathName=f"{PACKAGE_DIR}\\{SANDBOX}")):
            with self.subTest(service=service):
                self.assert_inventory("CLEAR", process(SANDBOX), services=[service])

    def test_missing_process_metadata_stays_busy(self):
        for item in (process(COMPUTER_USE), process(SANDBOX), process(None),
                     process(CODE_MODE, path=f"{PACKAGE_DIR}\\{CODE_MODE}", pid=None)):
            with self.subTest(item=item):
                self.assert_inventory("BUSY", item)

    def test_wrong_or_unproven_service_stays_busy(self):
        for overrides in (
            dict(Name="CodexSandboxService.OpenAI.Codex.Other"),
            dict(Name="CodexSandboxService.Open\u00adAI.Codex"),
            dict(ProcessId=HELPER_PID + 1),
            dict(State="Stopped"),
            dict(State="Run\u00adning"),
            dict(PathName=None),
            dict(PathName=rf'"C:\synthetic\{SANDBOX}" --service'),
            dict(PathName=f'"{PACKAGE_DIR}\\{CODE_MODE}" "{PACKAGE_DIR}\\{SANDBOX}"'),
        ):
            with self.subTest(overrides=overrides):
                self.assert_inventory("BUSY", process(SANDBOX), services=[sandbox_service(**overrides)])
        impostor = SANDBOX.replace("sandbox", "sand\u00adbox")
        path = f"{PACKAGE_DIR}\\{impostor}"
        self.assert_inventory("BUSY", process(impostor, path=path))
        self.assert_inventory("BUSY", process(impostor), services=[sandbox_service(PathName=f'"{path}"')])

    def test_failed_or_ambiguous_service_lookup_stays_busy(self):
        self.assert_inventory("BUSY", process(SANDBOX), service_error=True)
        self.assert_inventory("BUSY", process(SANDBOX), services=[sandbox_service(), sandbox_service()])

    def test_service_cannot_override_an_untrusted_executable_path(self):
        self.assert_inventory("BUSY", process(SANDBOX, path=rf"C:\synthetic\{SANDBOX}"),
                              services=[sandbox_service()])

    def test_own_ancestry_is_excluded_and_other_runner_is_busy(self):
        own_worker = process("Runner.Worker.exe", pid=WORKER_PID)
        self.assert_inventory("CLEAR", own_worker, parent_pid=WORKER_PID)
        self.assert_inventory("BUSY", own_worker, process("Runner.Worker.exe"), parent_pid=WORKER_PID)

        shell = process("cmd.exe", parent_pid=WORKER_PID, created="2026-11-29T09:01:00Z")
        self.assert_inventory("CLEAR", own_worker, shell, parent_pid=HELPER_PID)
        reused_worker = dict(own_worker, CreationDate="2026-11-29T09:01:30Z")
        self.assert_inventory("BUSY", reused_worker, shell, parent_pid=HELPER_PID)
        reused_worker = dict(own_worker, CreationDate="2026-11-29T09:03:00Z")
        self.assert_inventory("BUSY", reused_worker, parent_pid=WORKER_PID)
        equal_birth = dict(own_worker, CreationDate=OWN_CREATED)
        self.assert_inventory("BUSY", equal_birth, parent_pid=WORKER_PID)

    def test_empty_snapshot_or_missing_own_process_stays_busy(self):
        self.assert_inventory("BUSY", include_own=False)
        self.assert_inventory("BUSY", process("unrelated.exe"), include_own=False)

    def test_malformed_or_incomplete_ancestry_stays_busy(self):
        for parent_pid in (None, "0", False, -1, 0.5, 2**32, WORKER_PID):
            with self.subTest(parent_pid=parent_pid):
                self.assert_inventory("BUSY", parent_pid=parent_pid)
        worker = process("Runner.Worker.exe", pid=WORKER_PID)
        for ancestor_parent in (HELPER_PID, WORKER_PID):
            with self.subTest(ancestor_parent=ancestor_parent):
                self.assert_inventory("BUSY", dict(worker, ParentProcessId=ancestor_parent), parent_pid=WORKER_PID)
        self.assert_inventory("BUSY", dict(worker, Name=None), parent_pid=WORKER_PID)
        self.assert_inventory("BUSY", dict(process("unrelated.exe"), ParentProcessId=None))
        for created in (None, "not-a-timestamp", 123):
            with self.subTest(created=created):
                self.assert_inventory("BUSY", worker, parent_pid=WORKER_PID, own_created=created)
                shell = process("cmd.exe", parent_pid=WORKER_PID, created=created)
                self.assert_inventory("BUSY", worker, shell, parent_pid=HELPER_PID)
        del worker["CreationDate"]
        self.assert_inventory("BUSY", worker, parent_pid=WORKER_PID)

    def test_duplicate_pid_cannot_hide_a_runner(self):
        worker = process("Runner.Worker.exe", pid=WORKER_PID)
        other = process("unrelated.exe", pid=WORKER_PID)
        self.assert_inventory("BUSY", other, worker, parent_pid=WORKER_PID)
        self.assert_inventory("BUSY", worker, other, parent_pid=WORKER_PID)
        self.assert_inventory("BUSY", other, other)

    def test_unknown_codex_ancestor_stays_busy(self):
        self.assert_inventory("BUSY", process("codex-unknown.exe"), parent_pid=HELPER_PID)

    def test_windows_idle_process_pid_zero_is_valid(self):
        idle = process("System Idle Process", pid=0)
        del idle["CreationDate"]
        worker = process("Runner.Worker.exe", pid=WORKER_PID)
        self.assert_inventory("CLEAR", idle, worker, parent_pid=WORKER_PID)

    def test_servers_require_exact_case_and_subcommand(self):
        exe = f"{PACKAGE_DIR}\\codex.exe"
        for mode in ("APP-SERVER", "App-Server", "EXEC-SERVER", "exec-Server", "app-server-extra"):
            with self.subTest(mode=mode):
                self.assert_inventory("BUSY", process("codex.exe", path=exe, command=f'"{exe}" {mode}'))

    def test_standard_profile_cli_installations(self):
        for directory in (DAEMON_DIR, EXTENSION_DIR):
            exe = f"{directory}\\codex.exe"
            proof = dict(path=exe, status="Valid", subject=OPENAI_SUBJECT)
            for args, expected in ((" app-server", "CLEAR"), (" exec-server --help", "CLEAR"),
                                   ("", "BUSY"), (' exec "app-server"', "BUSY"), (" APP-SERVER", "BUSY")):
                with self.subTest(directory=directory, args=args):
                    self.assert_inventory(expected, process("codex.exe", path=exe, command=f'"{exe}"{args}',
                                                            created=PROFILE_CREATED),
                                          signature=proof, **profile_observations(exe))
            self.assert_inventory("BUSY", process(CODE_MODE, path=f"{directory}\\{CODE_MODE}"))

    def test_profile_cli_installation_identity_must_match(self):
        for directory in (
            PROFILE + ".other" + DAEMON_DIR[len(PROFILE):],
            PROFILE + ".other" + EXTENSION_DIR[len(PROFILE):],
            DAEMON_DIR.replace("app-server-daemon", "other-daemon"),
            DAEMON_DIR.replace("0.172.0", "current"),
            DAEMON_DIR.replace("x86_64", "aarch64"),
            EXTENSION_DIR.replace("openai.chatgpt", "other.chatgpt"),
            EXTENSION_DIR.replace("openai.chatgpt", "openai.other"),
            EXTENSION_DIR.replace("26.1120.50957", "current"),
            EXTENSION_DIR.replace("win32-x64", "win32-arm64"),
            EXTENSION_DIR.replace("windows-x86_64", "windows-aarch64"),
        ):
            with self.subTest(directory=directory):
                exe = f"{directory}\\codex.exe"
                self.assert_inventory("BUSY", process("codex.exe", path=exe, command=f'"{exe}" app-server',
                                                      created=PROFILE_CREATED),
                                      signature=dict(path=exe, status="Valid", subject=OPENAI_SUBJECT),
                                      **profile_observations(exe))

        for directory in (DAEMON_DIR, EXTENSION_DIR):
            exe = f"{directory}\\codex.exe"
            proof = dict(path=exe, status="Valid", subject=OPENAI_SUBJECT)
            for invalid in (
                None,
                dict(proof, queryError=True),
                dict(proof, status="NotSigned", subject=None),
                dict(proof, status="HashMismatch"),
                dict(proof, status="NotTrusted"),
                dict(proof, subject=None),
                dict(proof, subject=OPENAI_SUBJECT.replace('CN="OpenAI OpCo, LLC"', 'CN="Other Publisher"')),
                dict(proof, subject=OPENAI_SUBJECT.replace('O="OpenAI OpCo, LLC"', 'O="Other Publisher"')),
                dict(proof, subject=OPENAI_SUBJECT.replace("OpCo", "Op\u00adCo")),
                dict(proof, subject=OPENAI_SUBJECT + ', O="Other Publisher"'),
                dict(proof, subject='CN="OpenAI OpCo, LLC", OU="Team, O=""OpenAI OpCo, LLC"""'),
            ):
                for mode in ("app-server", "exec-server"):
                    with self.subTest(directory=directory, mode=mode, signature=invalid):
                        self.assert_inventory("BUSY", process("codex.exe", path=exe, command=f'"{exe}" {mode}',
                                                              created=PROFILE_CREATED),
                                              signature=invalid, **profile_observations(exe))

        exe = f"{DAEMON_DIR}\\codex.exe"
        server = process("codex.exe", path=exe, command=f'"{exe}" app-server', created=PROFILE_CREATED)
        proof = dict(path=exe, status="Valid", subject=OPENAI_SUBJECT)
        observations = profile_observations(exe)
        for running in (
            None,
            dict(observations["running"], id=HELPER_PID + 1),
            dict(observations["running"], startTime="2026-11-29T09:00:00.123457Z"),
            dict(observations["running"], startTime=None),
            dict(observations["running"], modulePath=r"C:\synthetic\codex.exe"),
            dict(observations["running"], modulePath=exe.replace("codex.exe", "co\u00addex.exe")),
            dict(observations["running"], modulePath=None),
            dict(observations["running"], moduleError=True),
            dict(observations["running"], queryError=True),
            dict(observations["running"], hasExited=True),
            dict(observations["running"], exitsOnRefresh=True),
            dict(observations["running"], startOnRefresh="2026-11-29T09:00:00.1234568Z"),
        ):
            with self.subTest(running=running):
                self.assert_inventory("BUSY", server, signature=proof, running=running, image=observations["image"])
        for overrides in (
            dict(path=r"C:\synthetic\codex.exe"),
            dict(created="2026-11-29T09:01:00Z"),
            dict(modified="2026-11-29T09:00:00.1234568Z"),
            dict(modified=None),
            dict(openError=True),
            dict(metadataError=True),
        ):
            with self.subTest(image=overrides):
                image = dict(observations["image"], **overrides)
                self.assert_inventory("BUSY", server, signature=proof, running=observations["running"], image=image)
        self.assert_inventory("BUSY", dict(server, CreationDate=None), signature=proof, **observations)

    def test_ambiguous_cli_or_service_metadata_stays_busy(self):
        exe = f"{PACKAGE_DIR}\\codex.exe"
        command = f'"{exe}" app-server'
        self.assert_inventory("BUSY", process("codex.exe", path=[exe, None], command=command))
        self.assert_inventory("BUSY", process("codex.exe", path=exe, command=[command, "codex.exe exec"]))
        self.assert_inventory("BUSY", process(SANDBOX), services=[sandbox_service(ProcessId=[HELPER_PID, 0])])
