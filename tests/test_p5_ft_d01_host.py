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
PROGRAM_FILES = os.environ.get("ProgramFiles", r"C:\Program Files")
PACKAGE_DIR = (
    PROGRAM_FILES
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

HOST_FIXTURE = r"""
if ($fixture.culture) {
    [Threading.Thread]::CurrentThread.CurrentCulture = [Globalization.CultureInfo]::GetCultureInfo($fixture.culture)
}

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
        SafeHandle = $observation.handle
        MainModule = [pscustomobject]@{ FileName = $observation.modulePath; BaseAddress = $observation.moduleAddress }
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

$script:pathLocks = [Collections.Generic.List[object]]::new()
$script:imageOpens = 0
function Test-SyntheticDirectoryLock($path) {
    foreach ($handle in $script:pathLocks) {
        if ($handle.Directory -and !$handle.Closed -and $handle.Path -ceq $path) { return $true }
    }
    return $false
}

function Add-Type {
    [CmdletBinding()]
    param([string]$TypeDefinition)
    if ($TypeDefinition.Contains('class BatLabInventoryCommandLine')) {
        Microsoft.PowerShell.Utility\Add-Type -TypeDefinition $TypeDefinition
        return
    }
    if (!$TypeDefinition.Contains('class InventoryPathAccess')) {
        throw 'Unexpected native inventory dependency'
    }
}

function New-Object {
    [CmdletBinding()]
    param([string]$TypeName)
    if ($TypeName -cne 'FtD01.InventoryPathAccess') { throw 'Unexpected inventory object' }
    $native = [pscustomobject]@{}
    $native | Add-Member -MemberType ScriptMethod -Name Open -Value {
        param($path, $directory)
        $image = $fixture.image
        if ($directory) {
            if ($path -ceq $image.directoryOpenError) { throw 'Synthetic directory open failure' }
        } else {
            if ($image.openError -or $path -cne $image.path) { throw 'Synthetic image open failure' }
            $script:imageOpens++
        }
        $handle = [pscustomobject]@{ Path = $path; Directory = $directory; Closed = $false; Open = $script:imageOpens }
        $handle | Add-Member -MemberType ScriptMethod -Name Dispose -Value { $this.Closed = $true }
        $script:pathLocks.Add($handle)
        $handle
    }
    $native | Add-Member -MemberType ScriptMethod -Name Inspect -Value {
        param($handle, $directory)
        $image = $fixture.image
        if ($handle.Closed -or $handle.Directory -ne $directory) { throw 'Invalid synthetic handle' }
        $path = $handle.Path
        if ($directory) {
            $attributes = [IO.FileAttributes]::Directory
            if ($path -ceq $image.reparseAncestor) { $attributes = $attributes -bor [IO.FileAttributes]::ReparsePoint }
            $identity = if ($path -cne $image.missingAncestorIdentity) { 'directory:' + $path }
            if ($handle.Open -gt 2 -and $path -ceq $image.replacementAncestor) { $identity += ':replaced' }
            $finalPath = if ($path -ceq $image.redirectedAncestor) { 'C:\other-directory' } else { $path }
            return [pscustomobject]@{ FinalPath = $finalPath; Identity = $identity; Attributes = $attributes }
        }
        if ($image.metadataError) { throw 'Synthetic file metadata access denied' }
        $identity = $image.identity
        if ($handle.Open -eq 2 -and $image.lookupIdentity) { $identity = $image.lookupIdentity }
        if ($handle.Open -gt 2 -and $image.replacementIdentity) { $identity = $image.replacementIdentity }
        return [pscustomobject]@{
            FinalPath = $image.finalPath
            NtPath = $image.ntPath
            Identity = $identity
            Attributes = if ($image.reparseImage) { [IO.FileAttributes]::ReparsePoint } else { [IO.FileAttributes]::Normal }
            CreationTimeUtc = Convert-ObservedTime $image.created
            LastWriteTimeUtc = Convert-ObservedTime $image.modified
        }
    }
    $native | Add-Member -MemberType ScriptMethod -Name MappedImagePath -Value {
        param($process, $address)
        if ($process -ne 1 -or $address -ne 4096 -or $fixture.running.mappedPathError) {
            throw 'Synthetic mapped image query failure'
        }
        $fixture.running.mappedPath
    }
    $native
}

function Get-AuthenticodeSignature {
    [CmdletBinding()]
    param([string]$LiteralPath)
    $signature = $fixture.signature
    $image = @($script:pathLocks | Where-Object { !$_.Directory -and !$_.Closed -and $_.Path -ceq $LiteralPath })
    if ($image.Count -ne 1) { throw 'Synthetic signature check without an image lock' }
    if ($null -eq $signature -or $LiteralPath -cne $signature.path) { return }
    if ($signature.queryError) { Write-Error 'Synthetic signature query failure' }
    $status = $signature.status
    if ($signature.redirectAncestor -and !(Test-SyntheticDirectoryLock $signature.redirectAncestor)) {
        # An unpinned ancestor can redirect the signer to a different, signed image.
        $status = 'Valid'
    } else {
        $directory = [IO.Path]::GetDirectoryName($LiteralPath)
        while ($directory) {
            if (!(Test-SyntheticDirectoryLock $directory)) { throw 'Synthetic signature check without a directory lock' }
            $directory = [IO.Path]::GetDirectoryName($directory)
        }
    }
    $certificate = $null
    if ($null -ne $signature.subject) {
        $certificate = [pscustomobject]@{
            SubjectName = [System.Security.Cryptography.X509Certificates.X500DistinguishedName]::new(
                $signature.subject)
        }
    }
    [pscustomobject]@{
        Status = [System.Management.Automation.SignatureStatus]$status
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
    nt_path = r"\Device\HarddiskVolume123" + exe[2:]
    return dict(
        running=dict(lookupPid=HELPER_PID, id=HELPER_PID, startTime=PROFILE_START,
                     hasExited=False, handle=1, modulePath=exe, moduleAddress=4096, mappedPath=nt_path),
        image=dict(path=exe, finalPath=exe, ntPath=nt_path, identity="file:1",
                   created=FILE_CREATED, modified=FILE_CREATED),
    )


@unittest.skipUnless(os.name == "nt", "FT-D01 host inventory uses Windows PowerShell")
class HostInventoryTests(unittest.TestCase):
    def assert_inventory(self, expected, *processes, services=(), service_error=False,
                         parent_pid=0, include_own=True, own_created=OWN_CREATED, signature=None,
                         running=None, image=None, culture=None):
        fixture = json.dumps(dict(processes=processes, services=services, serviceError=service_error,
                                  parentPid=parent_pid, includeOwn=include_own, ownCreationDate=own_created,
                                  signature=signature, running=running, image=image, culture=culture))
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
            PACKAGE_DIR.replace("OpenAI", "OpenA\u0130"),
            PACKAGE_DIR.replace("WindowsApps", "W\u0130ndowsApps"),
            PACKAGE_DIR.replace("resources", "b\u0130n"),
            PACKAGE_DIR.replace("1.2.3.4", "\u0661.2.3.4"),
            PACKAGE_DIR.replace("2p2nqsd0c76g0", "0000000000000"),
            PACKAGE_DIR + r"\..\..\..\..\synthetic",
        ):
            with self.subTest(directory=directory):
                self.assert_inventory("BUSY", process(CODE_MODE, path=f"{directory}\\{CODE_MODE}",
                                                      command=f"{CODE_MODE} exec-server"), culture="en-US")

    def test_sandbox_without_executable_path_can_be_proven_by_service(self):
        for service in (sandbox_service(), sandbox_service(PathName=f'"{PACKAGE_DIR}\\{SANDBOX}"')):
            with self.subTest(service=service):
                self.assert_inventory("CLEAR", process(SANDBOX), services=[service])

    def test_missing_process_metadata_stays_busy(self):
        for item in (process(COMPUTER_USE), process(SANDBOX), process(None),
                     process(CODE_MODE, path=f"{PACKAGE_DIR}\\{CODE_MODE}", pid=None)):
            with self.subTest(item=item):
                self.assert_inventory("BUSY", item)

    def test_wrong_or_unproven_service_stays_busy(self):
        lookalike = PACKAGE_DIR.replace("OpenAI", "OpenA\u0130")
        for overrides in (
            dict(Name="CodexSandboxService.OpenAI.Codex.Other"),
            dict(Name="CodexSandboxService.Open\u00adAI.Codex"),
            dict(ProcessId=HELPER_PID + 1),
            dict(State="Stopped"),
            dict(State="Run\u00adning"),
            dict(PathName=None),
            dict(PathName=f'"{PACKAGE_DIR}\\{SANDBOX}"--service'),
            dict(PathName=f'"{lookalike}\\{SANDBOX}"'),
            dict(PathName=rf'"C:\synthetic\{SANDBOX}" --service'),
            dict(PathName=f'"{PACKAGE_DIR}\\{CODE_MODE}" "{PACKAGE_DIR}\\{SANDBOX}"'),
        ):
            with self.subTest(overrides=overrides):
                self.assert_inventory("BUSY", process(SANDBOX), services=[sandbox_service(**overrides)])
        spaced_directory = PACKAGE_DIR if " " in PROGRAM_FILES else r"C:\Program Files" + PACKAGE_DIR[len(PROGRAM_FILES):]
        ambiguous = sandbox_service(PathName=f"{spaced_directory}\\{SANDBOX}")
        self.assert_inventory("BUSY", process(SANDBOX), services=[ambiguous])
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
        for parent_pid in (None, "0", False, -1, 0.5, 2**32):
            with self.subTest(parent_pid=parent_pid):
                self.assert_inventory("BUSY", parent_pid=parent_pid)
        worker = process("Runner.Worker.exe", pid=WORKER_PID)
        for ancestor_parent in (WORKER_PID,):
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
            EXTENSION_DIR.replace("openai.chatgpt", "opena\u0130.chatgpt"),
            EXTENSION_DIR.replace("win32-x64", "w\u0130n32-x64"),
            DAEMON_DIR.replace("0.172.0", "0.17\u0662.0"),
            EXTENSION_DIR.replace("26.1120.50957", "current"),
            EXTENSION_DIR.replace("win32-x64", "win32-arm64"),
            EXTENSION_DIR.replace("windows-x86_64", "windows-aarch64"),
        ):
            with self.subTest(directory=directory):
                exe = f"{directory}\\codex.exe"
                self.assert_inventory("BUSY", process("codex.exe", path=exe, command=f'"{exe}" app-server',
                                                      created=PROFILE_CREATED),
                                      signature=dict(path=exe, status="Valid", subject=OPENAI_SUBJECT),
                                      culture="en-US", **profile_observations(exe))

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
            dict(observations["running"], moduleAddress=0),
            dict(observations["running"], handle=None),
            dict(observations["running"], mappedPath=None),
            dict(observations["running"], mappedPath=r"\Device\HarddiskVolume123\other\codex.exe"),
            dict(observations["running"], mappedPathError=True),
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
            dict(finalPath=r"C:\other\codex.exe"),
            dict(ntPath=None),
            dict(identity=None),
            dict(reparseImage=True),
            dict(reparseAncestor=DAEMON_DIR),
            dict(reparseAncestor=PROFILE + r"\.codex"),
            dict(redirectedAncestor=PROFILE + r"\.codex"),
            dict(missingAncestorIdentity=DAEMON_DIR),
            dict(directoryOpenError=DAEMON_DIR),
            dict(lookupIdentity="file:2"),
            dict(replacementIdentity="file:2"),
            dict(replacementAncestor=PROFILE + r"\.codex"),
        ):
            with self.subTest(image=overrides):
                image = dict(observations["image"], **overrides)
                self.assert_inventory("BUSY", server, signature=proof, running=observations["running"], image=image)
        redirected = dict(proof, status="NotSigned", redirectAncestor=PROFILE + r"\.codex")
        self.assert_inventory("BUSY", server, signature=redirected, **observations)
        self.assert_inventory("BUSY", dict(server, CreationDate=None), signature=proof, **observations)

    def test_ambiguous_cli_or_service_metadata_stays_busy(self):
        exe = f"{PACKAGE_DIR}\\codex.exe"
        command = f'"{exe}" app-server'
        self.assert_inventory("BUSY", process("codex.exe", path=[exe, None], command=command))
        self.assert_inventory("BUSY", process("codex.exe", path=exe, command=[command, "codex.exe exec"]))
        self.assert_inventory("BUSY", process(SANDBOX), services=[sandbox_service(ProcessId=[HELPER_PID, 0])])

    def test_exited_launcher_grants_no_unproved_worker_exemption(self):
        self.assert_inventory("CLEAR", parent_pid=HELPER_PID)
        self.assert_inventory("BUSY", process("Runner.Worker.exe"), parent_pid=WORKER_PID)
        self.assert_inventory("BUSY", process("codex.exe", command="codex.exe exec"), parent_pid=WORKER_PID)
        own = process("Runner.Worker.exe", pid=WORKER_PID, parent_pid=HELPER_PID)
        self.assert_inventory("CLEAR", own, parent_pid=WORKER_PID)
        other = process("Runner.Worker.exe", pid=HELPER_PID + 2)
        self.assert_inventory("BUSY", own, other, parent_pid=WORKER_PID)

    def test_global_configuration_arguments_use_native_windows_quoting(self):
        exe = f"{PACKAGE_DIR}\\codex.exe"
        for prefix in (("-c", 'title="C:\\synthetic\\two words"'),
                       ("-c", 'title="app-server"', "-c", "a=false"),
                       ("--config", "a=false"), ("--config=a=false",)):
            for mode in ("app-server", "exec-server"):
                with self.subTest(prefix=prefix, mode=mode):
                    command = subprocess.list2cmdline([exe, *prefix, mode, "--analytics-default-enabled"])
                    self.assert_inventory("CLEAR", process("codex.exe", path=exe, command=command))
        exe = f"{EXTENSION_DIR}\\codex.exe"
        proof = dict(path=exe, status="Valid", subject=OPENAI_SUBJECT)
        command = subprocess.list2cmdline([exe, "-c", 'title="two words"', "-c", "a=false", "app-server"])
        self.assert_inventory("CLEAR", process("codex.exe", path=exe, command=command, created=PROFILE_CREATED),
                              signature=proof, **profile_observations(exe))

    def test_configuration_values_cannot_impersonate_server_modes(self):
        exe = f"{PACKAGE_DIR}\\codex.exe"
        cases = (("-c", 'title="app-server"', "exec", "synthetic"),
                 ("--config=app-server", "exec", "synthetic"),
                 ("-c", "app-server"), ("-c",), ("--config=", "app-server"),
                 ("--unknown", "app-server"), ("--CONFIG", "a=false", "app-server"),
                 ("-C", "a=false", "app-server"), ("-c", "a=false", "APP-SERVER"))
        for args in cases:
            with self.subTest(args=args):
                command = subprocess.list2cmdline([exe, *args])
                self.assert_inventory("BUSY", process("codex.exe", path=exe, command=command))
        command = subprocess.list2cmdline([r"C:\synthetic\other.exe", "app-server"])
        self.assert_inventory("BUSY", process("codex.exe", path=exe, command=command))

    def test_runner_uses_only_native_windows_module_path(self):
        from unittest.mock import patch
        from scripts.p5_ft_d01_api import LiveAPI
        from scripts.p5_ft_d01_scope import CONTROL
        api = LiveAPI()
        runner = dict(id=21, name="NUCBOX_K8", status="online", busy=False,
                      labels=[dict(name=n) for n in ("self-hosted", "Windows", "X64", "batlab")])
        api.pages = lambda repo, endpoint, key=None, **kwargs: [runner] if endpoint == "/actions/runners" else []
        api.request = lambda repo, endpoint, **kwargs: dict(id=456, head_sha="a"*40,
                                                          path=".github/workflows/p5-ft-d01.yml")
        with patch.dict(os.environ, GITHUB_RUN_ID="456", GITHUB_SHA="a"*40, RUNNER_NAME="NUCBOX_K8",
                        PSModulePath=r"C:\synthetic\PowerShell7\Modules"):
            with patch("scripts.p5_ft_d01_api.subprocess.run",
                       return_value=subprocess.CompletedProcess([], 0, "CLEAR\n", "")) as command:
                api.runner()
            self.assertEqual(command.call_args.kwargs["env"]["PSModulePath"],
                             str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/Modules"))
            self.assertEqual(os.environ["PSModulePath"], r"C:\synthetic\PowerShell7\Modules")

    def test_long_drive_argv_must_name_the_same_trusted_image(self):
        for directory in (PACKAGE_DIR, DAEMON_DIR):
            exe = directory + "\\codex.exe"
            kwargs = {} if directory == PACKAGE_DIR else dict(
                signature=dict(path=exe, status="Valid", subject=OPENAI_SUBJECT),
                **profile_observations(exe))
            created = PROCESS_CREATED if directory == PACKAGE_DIR else PROFILE_CREATED
            for mode, expected in (("app-server", "CLEAR"), ("exec-server", "CLEAR"), ("exec", "BUSY")):
                with self.subTest(directory=directory, mode=mode):
                    command = subprocess.list2cmdline(["\\\\?\\" + exe, "-c", "a=false", mode])
                    self.assert_inventory(expected, process("codex.exe", path=exe, command=command,
                                                            created=created), **kwargs)
        exe = PACKAGE_DIR + "\\codex.exe"
        for alias in ("\\\\?\\C:\\synthetic\\codex.exe", "\\\\?\\UNC\\server\\codex.exe",
                      "\\\\.\\" + exe, "\\\\?\\" + PACKAGE_DIR + "\\..\\codex.exe"):
            with self.subTest(alias=alias):
                command = subprocess.list2cmdline([alias, "app-server"])
                self.assert_inventory("BUSY", process("codex.exe", path=exe, command=command))

    def test_doubled_quotes_cannot_hide_a_real_exec_subcommand(self):
        exe = PACKAGE_DIR + "\\codex.exe"
        for value in ('key=first"" exec-server', 'key=first"""" exec-server',
                      'key=first"" app-server', 'key=first""exec-server'):
            with self.subTest(value=value):
                command = '"' + exe + '" -c "' + value + '" exec synthetic'
                self.assert_inventory("BUSY", process("codex.exe", path=exe, command=command))
        command = subprocess.list2cmdline([exe, "-c", 'key="two words"', "app-server"])
        self.assert_inventory("CLEAR", process("codex.exe", path=exe, command=command))

    def test_argv_zero_quote_must_be_followed_by_a_separator(self):
        for directory in (PACKAGE_DIR, DAEMON_DIR, EXTENSION_DIR):
            exe = directory + "\\codex.exe"
            kwargs = {} if directory == PACKAGE_DIR else dict(
                signature=dict(path=exe, status="Valid", subject=OPENAI_SUBJECT),
                **profile_observations(exe))
            created = PROCESS_CREATED if directory == PACKAGE_DIR else PROFILE_CREATED
            for prefix in ("", "\\\\?\\"):
                for mode in ("app-server", "exec-server"):
                    with self.subTest(directory=directory, prefix=prefix, mode=mode):
                        command = '"' + prefix + exe + '"' + mode + " exec synthetic"
                        self.assert_inventory("BUSY", process("codex.exe", path=exe, command=command,
                                                             created=created), **kwargs)
        exe = PACKAGE_DIR + "\\codex.exe"
        self.assert_inventory("CLEAR", process("codex.exe", path=exe, command='"' + exe + '"\tapp-server'))

    def test_official_package_scoped_node_helper_is_not_a_model_session(self):
        tail = r"\cua_node\bin\node_modules\@oai\sky\bin\windows\swift\x64\codex-computer-use-swift.exe"
        self.assert_inventory("CLEAR", process(COMPUTER_USE, path=PACKAGE_DIR + tail))
        for path in (r"C:\synthetic" + tail,
                     PACKAGE_DIR + r"\@oai\..\codex-computer-use-swift.exe",
                     PACKAGE_DIR.replace("2p2nqsd0c76g0", "0000000000000") + tail):
            with self.subTest(path=path):
                self.assert_inventory("BUSY", process(COMPUTER_USE, path=path))
