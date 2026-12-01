"""Trusted GitHub, runner and source adapters for the fixed FT-D01 cycle."""
import base64
from contextlib import closing
from collections import Counter
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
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
    "tests/test_p5_ft_d01.py", "tests/test_p5_ft_d01_acceptance.py", "tests/test_p5_ft_d01_resume.py", "tests/test_p5_ft_d01_gate.py", "scripts/audit_workflows.py",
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
$packagePath = '\A\\WindowsApps\\OpenAI\.Codex_(?:[0-9]+\.){3}[0-9]+_(?:x86|x64|arm|arm64|neutral)__2p2nqsd0c76g0' +
    '(?:\\[A-Za-z0-9_.@-]*[A-Za-z0-9_-])*\\'
$profileCli = '\A(?:' +
    '\\\.codex\\packages\\app-server-daemon\\releases\\(?:[0-9]+\.){2}[0-9]+-x86_64-pc-windows-msvc\\bin|' +
    '\\\.vscode\\extensions\\openai\.chatgpt-(?:[0-9]+\.){2}[0-9]+-win32-x64\\bin\\windows-x86_64)\\codex\.exe\z'
$installationOptions = [Text.RegularExpressions.RegexOptions]'IgnoreCase, CultureInvariant'
$serviceCommand = '\A(?:"(?<path>[^"]+)"|(?<path>[^"\s]+))(?:[ \t]|\z)'
$sandboxServiceBinary = 'codex-windows-sandbox-service.exe'
$packageHelpers = [Collections.Generic.HashSet[string]]::new(
    [string[]]@('codex-code-mode-host.exe', 'codex-computer-use-swift.exe', $sandboxServiceBinary),
    [StringComparer]::OrdinalIgnoreCase)

function Test-ServerCommand($command, $path) {
    try {
        if (!('BatLabInventoryCommandLine' -as [type])) {
            Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class BatLabInventoryCommandLine {
    [DllImport("shell32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    private static extern IntPtr CommandLineToArgvW(string command, out int count);
    [DllImport("kernel32.dll")]
    private static extern IntPtr LocalFree(IntPtr value);
    public static string[] Parse(string command) {
        if (String.IsNullOrEmpty(command) || command.Length > 32767) throw new ArgumentException();
        // Rust uses modern CRT quoting, not Shell32's doubled-quote rules:
        // https://github.com/rust-lang/rust/blob/main/library/std/src/sys/args/windows.rs
        // Reject the ambiguous syntax rather than infer a server from its contents.
        for (int i=0; i+1<command.Length; i++) {
            if (command[i] != '"' || command[i+1] != '"') continue;
            int slashes=0;
            for (int j=i-1; j>=0 && command[j]=='\\'; j--) slashes++;
            if (slashes % 2 == 0) throw new ArgumentException();
        }
        // Restrict argv[0] to a single conventional token. Shell32 may split
        // a suffix after its closing quote differently from the modern CRT.
        if (command[0] == '"') {
            int end = command.IndexOf('"', 1);
            if (end <= 1 || end+1 >= command.Length ||
                (command[end+1] != ' ' && command[end+1] != '\t')) throw new ArgumentException();
        } else {
            int end = command.IndexOfAny(new char[] {' ', '\t'});
            if (end <= 0 || command.Substring(0, end).IndexOf('"') >= 0) throw new ArgumentException();
        }
        int count;
        IntPtr pointer = CommandLineToArgvW(command, out count);
        if (pointer == IntPtr.Zero) throw new InvalidOperationException();
        try {
            if (count < 2 || count > 128) throw new ArgumentException();
            string[] args = new string[count];
            for (int i=0; i<count; i++) args[i] = Marshal.PtrToStringUni(Marshal.ReadIntPtr(pointer, i*IntPtr.Size));
            return args;
        } finally { LocalFree(pointer); }
    }
}
"@
        }
        $arguments = [BatLabInventoryCommandLine]::Parse($command)
        $executable = $arguments[0]
        # Accept the DOS spelling of the same Win32 long drive path, never
        # UNC/device aliases or traversal to a different executable.
        if ($executable.StartsWith('\\?\', [StringComparison]::Ordinal) -and
            $executable.Substring(4) -cmatch '\A[A-Za-z]:\\') {
            $executable = $executable.Substring(4)
        }
        if (![string]::Equals($executable, $path, [StringComparison]::OrdinalIgnoreCase)) { return $false }
        $index = 1
        while ($index -lt $arguments.Length) {
            $argument = $arguments[$index]
            if ([string]::Equals($argument, '-c', [StringComparison]::Ordinal) -or
                [string]::Equals($argument, '--config', [StringComparison]::Ordinal)) {
                if ($index + 1 -ge $arguments.Length -or [string]::IsNullOrEmpty($arguments[$index + 1])) { return $false }
                $index += 2
                continue
            }
            if ($argument.StartsWith('--config=', [StringComparison]::Ordinal)) {
                if ($argument.Length -le 9) { return $false }
                $index++
                continue
            }
            return ([string]::Equals($argument, 'app-server', [StringComparison]::Ordinal) -or
                [string]::Equals($argument, 'exec-server', [StringComparison]::Ordinal))
        }
        return $false
    } catch { return $false }
}

function Test-ProcessId($value) {
    ($value -is [uint32] -or $value -is [int] -or $value -is [long]) -and
        $value -ge 0 -and $value -le [uint32]::MaxValue
}

function Test-InstallationPath($path, $root, $pattern) {
    if (!$root -or !$path.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { return $false }
    $suffix = $path.Substring($root.Length)
    return ($suffix -cnotmatch '[^\x20-\x7e]' -and [regex]::IsMatch($suffix, $pattern, $installationOptions))
}

$script:inventoryPathAccess = $null
function Get-InventoryPathAccess {
    if ($null -eq $script:inventoryPathAccess) {
        Add-Type -TypeDefinition @"
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Win32.SafeHandles;

namespace FtD01 {
    public sealed class InventoryPathAccess {
        private const uint ReadDataAndAttributes = 0x81;
        private const uint ShareRead = 1;
        private const uint OpenExisting = 3;
        private const uint BackupSemantics = 0x02000000;
        private const uint OpenReparsePoint = 0x00200000;
        private const uint VolumeNameNt = 2;
        private const int FileIdInfo = 18;

        [StructLayout(LayoutKind.Sequential)]
        private struct FileTime {
            public uint Low, High;

            public DateTime ToUtc() {
                return DateTime.FromFileTimeUtc(((long)High << 32) | Low);
            }
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct FileInfo {
            public uint Attributes;
            public FileTime Creation, Access, Write;
            public uint VolumeSerial, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct FileId {
            public ulong VolumeSerial, Low, High;
        }

        public sealed class PathInfo {
            public string FinalPath, NtPath, Identity;
            public uint Attributes;
            public DateTime CreationTimeUtc, LastWriteTimeUtc;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
        private static extern SafeFileHandle CreateFileW(string path, uint access, uint share,
            IntPtr security, uint creation, uint flags, IntPtr template);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
        private static extern uint GetFinalPathNameByHandleW(SafeFileHandle handle, StringBuilder path,
            uint capacity, uint flags);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetFileInformationByHandle(SafeFileHandle handle, out FileInfo info);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool GetFileInformationByHandleEx(SafeFileHandle handle, int kind,
            out FileId id, uint size);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
        private static extern uint K32GetMappedFileNameW(SafeProcessHandle process, IntPtr address,
            StringBuilder path, uint capacity);

        public SafeFileHandle Open(string path, bool directory) {
            // Read data/list directory so sharing checks apply. Exclude write and delete access
            // while the handle is held, and open the component itself if it is a reparse point.
            uint flags = OpenReparsePoint | (directory ? BackupSemantics : 0);
            SafeFileHandle handle = CreateFileW(path, ReadDataAndAttributes, ShareRead, IntPtr.Zero,
                OpenExisting, flags, IntPtr.Zero);
            if (handle.IsInvalid) {
                int error = Marshal.GetLastWin32Error();
                handle.Dispose();
                throw new Win32Exception(error);
            }
            return handle;
        }

        private static string GetFinalPath(SafeFileHandle handle, uint flags) {
            var path = new StringBuilder(32768);
            uint length = GetFinalPathNameByHandleW(handle, path, (uint)path.Capacity, flags);
            if (length == 0 || length >= path.Capacity) {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            return path.ToString();
        }

        public PathInfo Inspect(SafeFileHandle handle, bool directory) {
            FileInfo info;
            FileId id;
            if (!GetFileInformationByHandle(handle, out info) ||
                !GetFileInformationByHandleEx(handle, FileIdInfo, out id, (uint)Marshal.SizeOf(typeof(FileId)))) {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            string finalPath = GetFinalPath(handle, 0);
            if (!finalPath.StartsWith(@"\\?\", StringComparison.Ordinal) ||
                id.VolumeSerial == 0 || (id.Low == 0 && id.High == 0)) {
                throw new InvalidOperationException("Unavailable file identity");
            }
            return new PathInfo {
                FinalPath = finalPath.Substring(4),
                NtPath = directory ? null : GetFinalPath(handle, VolumeNameNt),
                Identity = String.Format("{0:X16}:{1:X16}{2:X16}", id.VolumeSerial, id.High, id.Low),
                Attributes = info.Attributes,
                CreationTimeUtc = info.Creation.ToUtc(),
                LastWriteTimeUtc = info.Write.ToUtc()
            };
        }

        public string MappedImagePath(SafeProcessHandle process, IntPtr address) {
            var path = new StringBuilder(32768);
            uint length = K32GetMappedFileNameW(process, address, path, (uint)path.Capacity);
            if (length == 0 || length >= path.Capacity) {
                throw new Win32Exception(Marshal.GetLastWin32Error());
            }
            return path.ToString();
        }
    }
}
"@ -ErrorAction Stop
        $script:inventoryPathAccess = New-Object -TypeName FtD01.InventoryPathAccess -ErrorAction Stop
    }
    return $script:inventoryPathAccess
}

function Test-InventoryPath($info, $path, $directory) {
    return ($null -ne $info -and $info.Identity -is [string] -and $info.Identity.Length -gt 0 -and
        $null -ne $info.Attributes -and !($info.Attributes -band [IO.FileAttributes]::ReparsePoint) -and
        [bool]($info.Attributes -band [IO.FileAttributes]::Directory) -eq $directory -and
        [string]::Equals($info.FinalPath, $path, [StringComparison]::OrdinalIgnoreCase))
}

function Test-PinnedPath($native, $expected, $directory) {
    $path = $expected.FinalPath
    $lookup = $native.Open($path, $directory)
    if ($null -eq $lookup) { return $false }
    try {
        $info = $native.Inspect($lookup, $directory)
        return ((Test-InventoryPath $info $path $directory) -and
            [string]::Equals($info.Identity, $expected.Identity, [StringComparison]::Ordinal) -and
            ($directory -or ([string]::Equals($info.NtPath, $expected.NtPath, [StringComparison]::Ordinal) -and
                $info.CreationTimeUtc -eq $expected.CreationTimeUtc -and
                $info.LastWriteTimeUtc -eq $expected.LastWriteTimeUtc)))
    } finally {
        $lookup.Dispose()
    }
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

    $locked = [Collections.Generic.List[object]]::new()
    $directories = [Collections.Generic.List[object]]::new()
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
        $module = $running.MainModule
        if ($module.FileName -isnot [string] -or
            ![string]::Equals($path, $module.FileName, [StringComparison]::OrdinalIgnoreCase)) {
            return $false
        }

        $root = [IO.Path]::GetPathRoot($path)
        if ($root -cnotmatch '\A[A-Za-z]:\\\z') { return $false }
        $native = Get-InventoryPathAccess
        $components = $path.Substring($root.Length).Split([char]'\')
        $target = $root
        # Keep a read-only share on each component from the volume root down.
        # The locks keep the ancestor identities stable through Authenticode's pathname lookup.
        for ($i = 0; $i -le $components.Length; $i++) {
            if ($i -gt 0) { $target = [IO.Path]::Combine($target, $components[$i - 1]) }
            $directory = $i -lt $components.Length
            $handle = $native.Open($target, $directory)
            if ($null -eq $handle) { return $false }
            $locked.Add($handle)
            $image = $native.Inspect($handle, $directory)
            if (!(Test-InventoryPath $image $target $directory)) { return $false }
            if ($directory) { $directories.Add($image) }
        }

        $processHandle = $running.SafeHandle
        if ($null -eq $processHandle -or [IntPtr]$module.BaseAddress -eq [IntPtr]::Zero -or
            [string]::IsNullOrEmpty($image.NtPath) -or
            ![string]::Equals($native.MappedImagePath($processHandle, $module.BaseAddress),
                $image.NtPath, [StringComparison]::Ordinal)) {
            return $false
        }
        foreach ($stamp in @($image.CreationTimeUtc, $image.LastWriteTimeUtc)) {
            if ($stamp -isnot [datetime] -or $stamp -le [datetime]::FromFileTimeUtc(0) -or
                $stamp -gt $start) { return $false }
        }

        # Authenticode opens the canonical pathname while every directory and the image
        # are pinned. Verify that a pathname lookup reaches the same file on both sides.
        if (!(Test-PinnedPath $native $image $false) -or !(Test-OpenAIPublisher $image.FinalPath) -or
            !(Test-PinnedPath $native $image $false)) { return $false }
        foreach ($directory in $directories) {
            if (!(Test-PinnedPath $native $directory $true)) { return $false }
        }

        # Recheck the birth time without using the Process object's cached data.
        $running.Refresh()
        $finalStart = $running.StartTime
        $exited = $running.HasExited
        return ($finalStart -is [datetime] -and $finalStart.ToUniversalTime() -eq $start -and
            $exited -is [bool] -and !$exited)
    } catch {
        return $false
    } finally {
        for ($i = $locked.Count - 1; $i -ge 0; $i--) { $locked[$i].Dispose() }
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
    if (!$byPid.ContainsKey($cursor)) {
        # Launchers may have exited. Exempt only the ancestors already proved;
        # an absent PID grants no exemption to any process in this snapshot.
        if ($own.Count -eq 0) { Write-Output 'BUSY'; exit }
        break
    }
    if ($own.ContainsKey($cursor)) { Write-Output 'BUSY'; exit }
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
    if (!$item.Name.StartsWith('codex', [StringComparison]::OrdinalIgnoreCase)) { continue }

    if ($item.ProcessId -gt 0) {
        $binary = $packagePath + [regex]::Escape($item.Name) + '\z'
        if ($item.ExecutablePath -is [string]) {
            $inPackage = Test-InstallationPath $item.ExecutablePath $programFiles $binary
            if ($inPackage -and $packageHelpers.Contains($item.Name)) { continue }
            $isCliExe = [string]::Equals($item.Name, 'codex.exe', [StringComparison]::OrdinalIgnoreCase)
            if (($isCliExe -or [string]::Equals($item.Name, 'codex', [StringComparison]::OrdinalIgnoreCase)) -and
                $item.CommandLine -is [string] -and (Test-ServerCommand $item.CommandLine $item.ExecutablePath) -and
                ($inPackage -or ($isCliExe -and (Test-InstallationPath $item.ExecutablePath $userProfile $profileCli) -and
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
            if ($services.Count -eq 1 -and (Test-ProcessId $services[0].ProcessId) -and
                $services[0].ProcessId -eq $item.ProcessId -and $services[0].Name -is [string] -and
                [string]::Equals($services[0].Name, 'CodexSandboxService.OpenAI.Codex',
                    [StringComparison]::OrdinalIgnoreCase) -and $services[0].State -is [string] -and
                [string]::Equals($services[0].State, 'Running', [StringComparison]::OrdinalIgnoreCase) -and
                $services[0].PathName -is [string]) {
                $serviceImage = [regex]::Match($services[0].PathName, $serviceCommand)
                $servicePath = $serviceImage.Groups['path'].Value
                if ($serviceImage.Success -and (Test-InstallationPath $servicePath $programFiles $binary)) {
                    continue
                }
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


def recovery_quiescent(snapshot, started):
    """Every live post-generation process must have a complete older lineage.

    Orphans/PID reuse cannot be excused by a missing attempt string. A live
    sandbox-service child is uncertain even when the service predates the turn.
    Command lines never leave the native collector.
    """
    if (type(snapshot) is not dict or set(snapshot) != {"own", "items"}
            or type(snapshot["own"]) is not int or type(snapshot["items"]) is not list
            or not 0 < len(snapshot["items"]) <= 8192):
        return False
    processes = {}
    for row in snapshot["items"]:
        if (type(row) is not dict or set(row) != {"pid", "parent", "born", "name", "associated"}
                or any(type(row[k]) is not int or not 0 <= row[k] < 2**32 for k in ("pid", "parent"))
                or row["pid"] in processes or type(row["associated"]) is not bool
                or type(row["name"]) is not str):
            return False
        if row["pid"] == 0 and row["born"] is None:
            row = {**row, "born": 0}
        if type(row["born"]) not in (int, float) or not math.isfinite(row["born"]) or row["born"] < 0:
            return False
        processes[row["pid"]] = row
    own, cursor = set(), snapshot["own"]
    while cursor in processes and cursor not in own:
        own.add(cursor)
        child = processes[cursor]
        if child["born"] < started:
            break
        parent = processes.get(child["parent"])
        if not parent or parent["born"] >= child["born"]:
            return False
        cursor = parent["pid"]
    else:
        return False
    for row in processes.values():
        if row["associated"] and row["pid"] not in own:
            return False
        if row["born"] < started:
            continue
        seen = set()
        while row["pid"] not in own:
            if row["pid"] in seen:
                return False
            seen.add(row["pid"])
            if row["name"].lower() == "codex-windows-sandbox-service.exe":
                return False
            if row["pid"] == 0:
                break
            parent = processes.get(row["parent"])
            if not parent:
                # A pre-existing orphan cannot be a descendant of this turn.
                # Trace every available older intermediary first so a live
                # sandbox service can never hide behind an age cutoff.
                if row["born"] < started:
                    break
                return False
            if parent["born"] >= row["born"]:
                if row["born"] < started:
                    # Its original parent exited and this PID was reused. The
                    # pre-admission process is an old orphan, not a turn child.
                    break
                return False
            row = parent
    return True


class ModelCommandFailed(WorkerCommandFailed):
    """Fixed diagnostics only: never retain model stdout/stderr or command text."""

    def __init__(self, returncode, stderr):
        self.returncode = returncode
        text = (stderr or "")[-32768:].lower()
        markers = {
            "authentication": ("unauthorized", "authentication", "401", "sign in", "login"),
            "quota": ("usage limit", "rate limit", "quota", "429"),
            "configuration": ("invalid config", "error parsing", "unexpected argument", "unsupported", "not supported"),
            "transport": ("stream disconnected", "connection", "network", "502", "503"),
            "isolation": ("access is denied", "permission denied", "sandbox"),
        }
        self.diagnostics = [key for key, values in markers.items() if any(v in text for v in values)]
        super().__init__("isolated FT-D01 model command failed")


class ObservationCommandFailed(WorkerCommandFailed):
    def __init__(self, returncode, mode=None):
        self.returncode = returncode
        self.observation = mode if mode in {"reference", "candidate", "native"} else "unknown"
        super().__init__("isolated observation process failed")


class EvidenceWorker(SourceWorker):
    """Pinned upstream reads and one private observation-output enclave."""

    def configure(self, *, review=False):
        self.verified = False
        self.read_only = None
        self._configured_review = None
        super().configure(review=review)
        artifacts = self.directory / "observations"
        check_directory(self.directory, anchor=self.directory)
        artifacts.mkdir(exist_ok=True)
        check_directory(artifacts, anchor=self.directory)
        if any(not self.env.get(key) or Path(self.env[key]).resolve() != self.temp.resolve()
               for key in ("TEMP", "TMP")):
            raise IsolationUnavailable("private TEMP binding differs")
        self.artifacts = artifacts
        config = self.home / "config.toml"
        source = config.read_text(encoding="utf-8")
        boundary = "[permissions.p4-source.network]"
        if source.count(boundary) != 1:
            raise IsolationUnavailable("source sandbox profile layout differs")
        upstream = self.directory / "upstream"
        grant = (json.dumps(str(upstream)) + ' = "read"\n'
                 + json.dumps(str(artifacts)) + ' = "write"\n')
        config.write_text(source.replace(boundary, grant + boundary), encoding="utf-8")
        self._configured_review = bool(review)

    def probe(self, *, review=False):
        self.verified = False
        self.read_only = None
        self._configured_review = None
        try:
            super().probe(review=review)
        finally:
            self.verified = False
        if self._configured_review is not bool(review):
            raise IsolationUnavailable("source probe profile mode differs")
        upstream = self.directory / "upstream"
        tracker = upstream / "bat_analysis" / "reassignment_tracking.py"
        artifacts = self.artifacts
        denied_temp = self.temp / "synthetic-denied-temp.txt"
        denied_temp.write_text("fictional-private-temp", encoding="utf-8")
        program = """import pathlib, sys
root, tracker, artifacts, denied_temp = map(pathlib.Path, sys.argv[1:])
assert tracker.read_bytes()
canary = artifacts/'synthetic-artifact.txt'
canary.write_text('fictional-artifact')
assert canary.read_text() == 'fictional-artifact'
canary.unlink()
try:
    denied_temp.read_bytes()
except PermissionError:
    pass
else:
    raise SystemExit(32)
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
        succeeded = False
        try:
            result = self.command([sys.executable, "-I", "-B", "-c", program, upstream, tracker,
                                   artifacts, denied_temp], timeout=60)
            if result.strip() != "UPSTREAM_READ":
                raise IsolationUnavailable("upstream read-only sandbox probe failed")
            succeeded = True
        except WorkerCommandFailed:
            raise IsolationUnavailable("upstream read-only sandbox probe failed") from None
        finally:
            try:
                denied_temp.unlink(missing_ok=True)
            except BaseException:
                if succeeded:
                    raise
        self.read_only = bool(review)
        self.verified = True

    def artifact_args(self, args):
        """Route Python fixtures to the explicit enclave, without rebinding TEMP."""
        if (not hasattr(self, "artifacts") or len(args) < 4
                or Path(args[0]).resolve() != Path(sys.executable).resolve()
                or list(args[1:3]) != ["-I", "-B"]):
            return args
        is_code = args[3] == "-c"
        if is_code and len(args) < 5:
            raise IsolationUnavailable("missing trusted Python program")
        program = args[4] if is_code else args[3]
        tail = args[5:] if is_code else args[4:]
        bootstrap = """import sys,runpy,tempfile
tempfile.tempdir=sys.argv[1]
mode,program=sys.argv[2:4]
sys.argv=[('-c' if mode=='code' else program),*sys.argv[4:]]
if mode=='code':
    exec(compile(program,'<trusted-wrapper>','exec'))
else:
    runpy.run_path(program,run_name='__main__')
"""
        return [*args[:3], "-c", bootstrap, str(self.artifacts),
                "code" if is_code else "script", str(program), *tail]

    def command(self, args, *, timeout=120):
        return super().command(self.artifact_args(args), timeout=timeout)

    def run_observation(self, args):
        if not self.verified or getattr(self, "read_only", None) is not True:
            raise IsolationUnavailable("verified read-only source sandbox required")
        result = subprocess.run(
            [self.cli, "sandbox", "-P", "p4-source", "-C", str(self.repo),
             "--", *map(str, self.artifact_args(args))], cwd=self.repo, env=self.env,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=120)
        if result.returncode != 0:
            raise ObservationCommandFailed(result.returncode, args[4] if len(args) > 4 else None)

    def run_tests(self, pattern):
        if not self.verified or getattr(self, "read_only", None) is not True:
            raise IsolationUnavailable("verified read-only source sandbox required")
        return super().run_tests(pattern)

    def generate(self, prompt, output, *, review=False, timeout=900):
        if not self.verified:
            raise IsolationUnavailable("source sandbox has not passed its probes")
        if getattr(self, "read_only", None) is not bool(review):
            raise IsolationUnavailable("verified source profile mode differs")
        if len(prompt) > 12000:
            raise ValueError("prompt exceeds bound")
        # Fresh source exports deliberately contain no Git metadata.
        command = exec_argv(self.cli, Task.REVIEW if review else Task.ALGORITHM, "--strict-config", "--ephemeral", "--ignore-rules",
                   "--skip-git-repo-check", "--output-last-message", str(output), "-")
        result = subprocess.run(command, input=prompt, cwd=self.repo, env=self.env,
                                capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        if result.returncode:
            raise ModelCommandFailed(result.returncode, result.stderr)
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

    def reconcile_attempt(self, directory):
        """Read-only proof for the single legacy generation; runner() ran first."""
        if checked_stat(directory / "generation.txt").st_size != 0:
            raise Refused("legacy generation output changed")
        return self.reconcile_generations(directory, candidate=False)

    def reconcile_candidate(self, directory):
        return self.reconcile_generations(directory, candidate=True)

    def reconcile_generations(self, directory, *, candidate):
        database = self.quota().database
        checked_stat(Path(database))
        with closing(sqlite3.connect(Path(database).as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute("SELECT id,started,finished,outcome FROM sessions WHERE task='FT-D01:generation' ORDER BY started").fetchall()
            active = db.execute("SELECT COUNT(*) FROM sessions WHERE finished IS NULL").fetchone()[0]
        if (active or len(rows) != (2 if candidate else 1)
                or any(r[2] is None for r in rows)
                or [r[3] for r in rows] != (["failure", "success"] if candidate else ["failure"])):
            raise Refused("legacy reservation not unambiguously closed in failure")
        row = rows[-1]
        # Prove lineage for every process born since admission, including
        # non-Python orphans with no attempt identity in their command line.
        program = r'''
$ErrorActionPreference = 'Stop'
$items = @(Get-CimInstance Win32_Process)
$attempt = 'ATTEMPT_ID'
$rows = @($items | ForEach-Object {
    $born = $null
    if ($null -ne $_.CreationDate) {
        $born = ($_.CreationDate.ToUniversalTime() - [datetime]::new(1970,1,1,0,0,0,[DateTimeKind]::Utc)).TotalSeconds
    }
    @{pid=[long]$_.ProcessId; parent=[long]$_.ParentProcessId; born=$born; name=$_.Name;
      associated=[bool]($_.CommandLine -and $_.CommandLine.IndexOf($attempt, [StringComparison]::OrdinalIgnoreCase) -ge 0)}
})
@{own=[long]$PID; items=$rows} | ConvertTo-Json -Compress -Depth 4
'''
        if not re.fullmatch("[0-9a-f]{32}", directory.name):
            raise Refused("invalid legacy attempt")
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command",
                                 program.replace("ATTEMPT_ID", directory.name)],
                                capture_output=True, text=True, timeout=30,
                                env={**os.environ, "PSModulePath": str(shell.parent / "Modules")})
        if result.returncode or len(result.stdout) > 1024 * 1024:
            raise Refused("legacy descendants not verified stopped")
        try:
            clear = recovery_quiescent(json.loads(result.stdout), row[1])
        except (ValueError, TypeError, RecursionError):
            clear = False
        if not clear:
            raise Refused("legacy descendants not verified stopped")
        return {"reservation": row[0], "finished": row[2], "outcome": row[3],
                "descendants": "stopped", "remote": "absent"}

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
            env={**os.environ, "PSModulePath": str(shell.parent / "Modules")},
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
