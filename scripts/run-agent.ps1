param(
    [ValidateSet('smoke', 'geometry', 'all', 'codex-review')]
    [string]$Mode = 'smoke',
    [string]$ReportDir = $env:RUNNER_TEMP
)
$ErrorActionPreference = 'Stop'
if (-not $ReportDir) { $ReportDir = Join-Path $env:TEMP 'bat-lab-reports' }
New-Item -ItemType Directory -Force -Path $ReportDir | Out-Null
$reportFile = Join-Path $ReportDir 'lab-run.json'
$report = [ordered]@{
    schema_version = 1
    mode = $Mode
    status = 'failed'
    started_utc = [DateTime]::UtcNow.ToString('o')
    completed_utc = $null
    runner_name = $env:RUNNER_NAME
    commit = $null
    error = $null
    reports = @()
}
$code = 1
try {
    if ([string]::IsNullOrWhiteSpace($env:BATLAB_REPO_PATH)) {
        throw 'Variable BATLAB_REPO_PATH absente'
    }
    $repo = $env:BATLAB_REPO_PATH
    if (-not (Test-Path -LiteralPath $repo -PathType Container)) {
        throw 'Clone local Bat-Chirp-Laboratory introuvable'
    }
    $python = Join-Path $repo '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        throw 'Python .venv introuvable dans le clone local'
    }
    Push-Location -LiteralPath $repo
    try {
        $report.commit = (& git rev-parse HEAD).Trim()
        if ($LASTEXITCODE -ne 0) { throw 'git rev-parse HEAD a echoue' }
        & $python --version
        if ($LASTEXITCODE -ne 0) { throw 'Python ne fonctionne pas' }
        $junitArg = '--junitxml=' + (Join-Path $ReportDir 'pytest.xml')
        if ($Mode -eq 'smoke') {
            & $python -m pytest -q tests/test_shared_geometry.py $junitArg
            if ($LASTEXITCODE -ne 0) { throw "Smoke tests failed ($LASTEXITCODE)" }
            $report.reports += 'pytest.xml'
        }
        elseif ($Mode -eq 'geometry' -or $Mode -eq 'all') {
            [string[]]$targets = if ($Mode -eq 'all') { @('tests') } else { @('tests/test_shared_geometry.py', 'tests/test_transverse_ridge.py') }
            & $python -m pytest -q @targets $junitArg
            if ($LASTEXITCODE -ne 0) { throw "Tests failed ($LASTEXITCODE)" }
            $report.reports += 'pytest.xml'
        }
        elseif ($Mode -eq 'codex-review') {
            $codex = Get-Command codex -ErrorAction SilentlyContinue
            if (-not $codex) { throw 'codex CLI absent du PATH du compte runner' }
            $prompt = @'
Examine uniquement le code du depot courant pour identifier les 3 principaux risques techniques
dans le pipeline de detection et de score geometrique de chirps.
NE MODIFIE AUCUN FICHIER. Ne lance aucun traitement de fichiers WAV.
Donne les chemins de fichiers, un diagnostic concret et une proposition de tests pour chaque risque.
Ne divulgue aucune information de configuration locale, identifiant ou chemin personnel.
'@
            $review = Join-Path $ReportDir 'codex-review.md'
            $prompt | & $python -B (Join-Path $PSScriptRoot 'guarded-codex.py') --sandbox read-only --output $review
            if ($LASTEXITCODE -eq 75) {
                $report.status = 'WAITING_FOR_QUOTA'
                $code = 0
                $global:LASTEXITCODE = 0
                return
            }
            if ($LASTEXITCODE -ne 0) { throw "Codex review failed ($LASTEXITCODE)" }
            if (-not (Test-Path -LiteralPath $review)) { throw 'Codex n a pas produit de rapport' }
            $report.reports += 'codex-review.md'
        }
        $report.status = 'passed'
        $code = 0
    }
    finally { Pop-Location }
}
catch {
    $report.error = $_.Exception.Message
    Write-Error -Message $report.error -ErrorAction Continue
}
finally {
    $report.completed_utc = [DateTime]::UtcNow.ToString('o')
    $report | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $reportFile -Encoding UTF8
    Write-Host "Rapport : $reportFile"
    if ($env:GITHUB_STEP_SUMMARY) {
        "### Bat Lab Control" | Add-Content $env:GITHUB_STEP_SUMMARY
        "- Mode: $Mode" | Add-Content $env:GITHUB_STEP_SUMMARY
        "- Status: $($report.status)" | Add-Content $env:GITHUB_STEP_SUMMARY
        "- Commit: $($report.commit)" | Add-Content $env:GITHUB_STEP_SUMMARY
        if ($report.error) { "- Error: $($report.error)" | Add-Content $env:GITHUB_STEP_SUMMARY }
    }
}
exit $code
