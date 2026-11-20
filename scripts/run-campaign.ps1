# Orchestrate up to 5 + 10 autonomous cycles without increasing the hard per-run cap.
# The second and third batches are only permitted after the preceding batch
# completes with all five candidates validated and merged.
param([switch]$Staged, [switch]$ResumeThree)

$ErrorActionPreference = 'Stop'
$python = Join-Path $env:BATLAB_REPO_PATH '.venv\Scripts\python.exe'
$agent = Join-Path $PSScriptRoot 'run-autonomous.py'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Laboratory Python environment unavailable.'
}
if (-not (Test-Path -LiteralPath $agent -PathType Leaf)) {
    throw 'Autonomous controller unavailable.'
}
if (-not $env:GITHUB_RUN_ID -or -not $env:RUNNER_TEMP) {
    throw 'Campaign must run in GitHub Actions.'
}
if (-not $env:BATLAB_PUSH_TOKEN) {
    throw 'BATLAB_PUSH_TOKEN is missing.'
}
$policy = Get-Content -LiteralPath (Join-Path $PSScriptRoot '..\control\autonomy-policy.json') -Raw | ConvertFrom-Json
if ($policy.enabled -ne $true -or $policy.max_cycles -ne 5) {
    throw 'Campaign requires policy enabled with exactly 5 cycles per batch.'
}

function Invoke-AutonomyBatch {
    param([Parameter(Mandatory=$true)][string]$Name, [int]$Required = 5)
    $env:BATLAB_BATCH = $Name
    if ($Required -eq 3 -and $Name -eq 'resume-3') {
        $env:BATLAB_RESUME_THREE = '44815813468:12'
    } else {
        Remove-Item Env:BATLAB_RESUME_THREE -ErrorAction SilentlyContinue
    }
    $stdout = Join-Path $env:RUNNER_TEMP ("batlab-" + $env:GITHUB_RUN_ID + "-" + $Name + ".stdout.log")
    $stderr = Join-Path $env:RUNNER_TEMP ("batlab-" + $env:GITHUB_RUN_ID + "-" + $Name + ".stderr.log")
    Write-Host "AUTONOMY_CAMPAIGN_START: $Name"
    $argument = '-B "' + $agent + '"'
    $process = Start-Process -FilePath $python -ArgumentList $argument -WorkingDirectory (Get-Location).Path -PassThru -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    $clock = [System.Diagnostics.Stopwatch]::StartNew()
    $nextCheck = 30
    do {
        Start-Sleep -Seconds 15
        $process.Refresh()
        if (-not $process.HasExited -and $clock.Elapsed.TotalMinutes -ge $nextCheck) {
            $minutes = [math]::Floor($clock.Elapsed.TotalMinutes)
            Write-Host "AUTONOMY_30MIN_CHECK: batch=$Name process=running elapsed_minutes=$minutes"
            if ($env:GITHUB_STEP_SUMMARY) {
                Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY -Value ("- 30-minute check: " + $Name + " still running (" + $minutes + " min).")
            }
            $nextCheck += 30
        }
    } while (-not $process.HasExited)
    $clock.Stop()
    $process.WaitForExit()
    if (Test-Path -LiteralPath $stdout) {
        Get-Content -LiteralPath $stdout | ForEach-Object { Write-Host $_ }
    }
    if (Test-Path -LiteralPath $stderr) {
        Get-Content -LiteralPath $stderr | ForEach-Object { Write-Host $_ }
    }
    # Some Windows PowerShell Start-Process handles expose a null ExitCode
    # despite a completed child. Always decode the structured report before
    # deciding whether this batch is eligible for promotion.
    $exitCode = $process.ExitCode
    $resultLines = @(Get-Content -LiteralPath $stdout | Where-Object { $_.StartsWith('AUTONOMY_RESULT: ') })
    if ($resultLines.Count -ne 1) {
        throw "AUTONOMY_CAMPAIGN_FAILED: $Name missing or duplicate structured result."
    }
    $payload = $resultLines[0].Substring('AUTONOMY_RESULT: '.Length) | ConvertFrom-Json
    if ($payload.batch -ne $Name -or $payload.run_id -ne $env:GITHUB_RUN_ID) {
        throw "AUTONOMY_CAMPAIGN_FAILED: result provenance mismatch for $Name."
    }
    $merged = [int]$payload.merged_cycles
    $rejected = [int]$payload.rejected_cycles
    $count = @($payload.attempts).Count
    Write-Host "AUTONOMY_CAMPAIGN_RESULT: batch=$Name status=$($payload.status) merged=$merged rejected=$rejected attempted=$count"
    if ($null -ne $exitCode -and $exitCode -ne 0) {
        throw "AUTONOMY_CAMPAIGN_FAILED: $Name controller returned code $exitCode; no further batches will run."
    }
    if ($null -eq $exitCode) {
        Write-Host "AUTONOMY_CAMPAIGN_NOTE: $Name child exit code unavailable; strict structured 5/5 result required."
    }
    if ($env:GITHUB_STEP_SUMMARY) {
        Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY -Value ("- " + $Name + ": " + $payload.status + ", merged=" + $merged + ", rejected=" + $rejected + ", attempts=" + $count + ".")
    }
    # Fail closed for any candidate rejection, skipped work, timeout, or incomplete stage.
    if ($payload.status -ne 'max_cycles_reached' -or $merged -ne $Required -or $rejected -ne 0 -or $count -ne $Required) {
        throw "AUTONOMY_CAMPAIGN_STOP: $Name was not 5/5 clean; promotion to next batch is forbidden."
    }
    foreach ($attempt in $payload.attempts) {
        if ($attempt.status -ne 'merged_develop' -or -not $attempt.pr) {
            throw "AUTONOMY_CAMPAIGN_STOP: $Name has an unmerged or unverifiable cycle."
        }
    }
    Write-Host "AUTONOMY_CAMPAIGN_PASS: $Name $Required/$Required"
}

if ($env:GITHUB_STEP_SUMMARY) {
    Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY -Value '## Autonomous maintenance campaign'
    Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY -Value ('Staged continuation (5 then 10): ' + $Staged.IsPresent)
}

if ($ResumeThree) {
    if ($Staged) { throw 'ResumeThree and Staged are mutually exclusive.' }
    Invoke-AutonomyBatch -Name 'resume-3' -Required 3
    Write-Host 'AUTONOMY_CAMPAIGN_COMPLETE: resumed 3/3; historical 12/15 must be independently verified.'
} else {
    Invoke-AutonomyBatch -Name 'trial-5'
    if ($Staged) {
        Invoke-AutonomyBatch -Name 'extend-1'
        Invoke-AutonomyBatch -Name 'extend-2'
    }
    Write-Host 'AUTONOMY_CAMPAIGN_COMPLETE: all required batches passed'
}
