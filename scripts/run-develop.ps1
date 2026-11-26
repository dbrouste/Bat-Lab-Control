param(
    [Parameter(Mandatory=$true)]
    [string]$ReportDir
)
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path $ReportDir | Out-Null
$work = Join-Path $ReportDir 'source'
$branch = "codex/regression-tests-$env:GITHUB_RUN_ID"
$summary = Join-Path $ReportDir 'development-summary.json'
$state = [ordered]@{
    schema_version = 1
    mode = 'codex-develop'
    status = 'failed'
    run_id = $env:GITHUB_RUN_ID
    branch = $branch
    source_branch = 'develop'
    source_sha = $null
    changed_files = @()
    tests_exit_code = $null
    published = $false
    error = $null
}
$exitCode = 1
$askpass = $null
try {
    if (-not $env:GITHUB_RUN_ID -or $env:GITHUB_RUN_ID -notmatch '^\d+$') {
        throw 'This script must run inside GitHub Actions.'
    }
    if ([string]::IsNullOrWhiteSpace($env:BATLAB_PUSH_TOKEN)) {
        throw 'Configure BATLAB_PUSH_TOKEN as a GitHub Actions secret with Contents: Read and write on Bat-Chirp-Laboratory.'
    }
    # Keep the publishing credential out of the Codex and pytest subprocess environments.
    $pushToken = $env:BATLAB_PUSH_TOKEN
    Remove-Item Env:BATLAB_PUSH_TOKEN -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $work) { throw 'Fresh work directory already exists.' }
    & git clone --quiet --no-tags --depth 1 --branch develop 'https://github.com/dbrouste/Bat-Chirp-Laboratory.git' $work
    if ($LASTEXITCODE -ne 0) { throw 'Could not clone laboratory develop.' }
    Push-Location -LiteralPath $work
    try {
        $state.source_sha = (& git rev-parse HEAD).Trim()
        & git switch -c $branch
        if ($LASTEXITCODE -ne 0) { throw 'Could not create isolated branch.' }

        $prompt = @'
Mission unique : ajouter des tests de non-regression, sans modifier le code de production.
Trois hypotheses provenant de la revue technique :
1. Dans la mesure transverse, la normalisation temporelle semble discontinue lorsque
   le rapport de pente traverse environ 1 kHz/ms. Construire un test synthetique
   comparant des pentes proches de part et d'autre du seuil.
2. Un appariement glouton des intersections des normales peut reduire artificiellement
   la couverture. Construire un cas synthetique avec plusieurs intersections valides.
3. Lorsqu'un worker echoue, ses references risquent d'etre absentes du denominateur
   d'un score partiel. Tester le statut incomplet et la presentation des scores
   en cas d'echec d'un worker puis de tous les workers.

Ne modifier ou creer que des fichiers sous tests/ (fichiers .py).
Ne modifier ni implementation, ni configuration, ni dependances.
Ne lire aucun fichier audio ni donnees personnelles ou externes au depot clone.
Preferer des tests precis reproduisant un risque; un test peut echouer si le bug existe.
Ne pas maquiller un echec en assouplissant les assertions.
Ne pas faire de git commit, git push, install, ni appel reseau.
Documenter dans le message final les tests ajoutes et les ecarts observes.
'@
        $review = Join-Path $ReportDir 'codex-development.md'
        $python = Join-Path $env:BATLAB_REPO_PATH '.venv\Scripts\python.exe'
        $prompt | & $python -B (Join-Path $PSScriptRoot 'guarded-codex.py') --sandbox workspace-write --output $review
        if ($LASTEXITCODE -eq 75) {
            $state.status = 'WAITING_FOR_QUOTA'
            $exitCode = 0
            $global:LASTEXITCODE = 0
            return
        }
        if ($LASTEXITCODE -ne 0) { throw "Codex failed with exit code $LASTEXITCODE" }

        [string[]]$modified = @(& git diff --name-only --diff-filter=ACMRT HEAD)
        [string[]]$deleted = @(& git diff --name-only --diff-filter=D HEAD)
        [string[]]$untracked = @(& git ls-files --others --exclude-standard)
        [string[]]$changed = @($modified + $deleted + $untracked | Where-Object { $_ -and $_.Trim() } | Sort-Object -Unique)
        if ($changed.Count -eq 0) { throw 'Codex did not produce any changed files.' }
        foreach ($file in $changed) {
            $normalized = $file.Replace('\\','/')
            if ($normalized -notmatch '^tests/[A-Za-z0-9_./-]+\.py$' -or $normalized.Contains('..')) {
                throw "Changes outside allowlisted tests/*.py detected: $file"
            }
            if ($deleted -contains $file) { throw "Deleting tests is forbidden: $file" }
        }
        $state.changed_files = @($changed)

        $python = Join-Path $env:BATLAB_REPO_PATH '.venv\Scripts\python.exe'
        if (-not (Test-Path -LiteralPath $python)) { throw 'Lab Python venv is missing.' }
        & $python -m pytest -q tests
        $state.tests_exit_code = $LASTEXITCODE
        Write-Host "Full test exit code: $($state.tests_exit_code) (regression tests may intentionally fail)."

        # Allow only explicitly vetted tests to be committed.
        & git add -- tests
        if ($LASTEXITCODE -ne 0) { throw 'Could not stage tests.' }
        & git diff --cached --check
        if ($LASTEXITCODE -ne 0) { throw 'Diff check failed.' }
        & git -c user.name='bat-lab-runner' -c user.email='bat-lab-runner@users.noreply.github.com' commit -m 'test: codex risk regression cases'
        if ($LASTEXITCODE -ne 0) { throw 'Could not commit tests.' }

        # A dedicated ephemeral askpass helper avoids embedding the credential in URL or commands.
        $askpass = Join-Path $ReportDir 'git-askpass.cmd'
        Set-Content -LiteralPath $askpass -Encoding Ascii -Value @(
            '@echo off',
            'echo %1 | findstr /I "Username" >nul',
            'if not errorlevel 1 (echo x-access-token& exit /b 0)',
            'echo %BATLAB_PUSH_TOKEN%'
        )
        $env:BATLAB_PUSH_TOKEN = $pushToken
        $env:GIT_ASKPASS = $askpass
        $env:GIT_TERMINAL_PROMPT = '0'
        & git -c credential.helper= push --quiet 'https://github.com/dbrouste/Bat-Chirp-Laboratory.git' "HEAD:refs/heads/$branch"
        if ($LASTEXITCODE -ne 0) { throw 'Could not push isolated branch; verify token permissions.' }
        $state.published = $true
        $state.status = if ($state.tests_exit_code -eq 0) { 'passed' } else { 'regressions-detected' }
        $exitCode = 0
        Write-Host "Published branch: $branch"
        Write-Host "Changed test files: $($changed -join ', ')"
    }
    finally { Pop-Location }
}
catch {
    $state.error = $_.Exception.Message
    Write-Host "Development failed: $($state.error)"
}
finally {
    Remove-Item Env:BATLAB_PUSH_TOKEN -ErrorAction SilentlyContinue
    Remove-Item Env:GIT_ASKPASS -ErrorAction SilentlyContinue
    Remove-Item Env:GIT_TERMINAL_PROMPT -ErrorAction SilentlyContinue
    if ($askpass -and (Test-Path -LiteralPath $askpass)) { Remove-Item -LiteralPath $askpass -Force }
    $state | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $summary -Encoding UTF8
    Write-Host "LAB_AGENT_SUMMARY: $($state | ConvertTo-Json -Compress -Depth 6)"
    if ($env:GITHUB_STEP_SUMMARY) {
        "### Codex regression-test experiment" | Add-Content $env:GITHUB_STEP_SUMMARY
        "- Status: $($state.status)" | Add-Content $env:GITHUB_STEP_SUMMARY
        "- Source SHA: $($state.source_sha)" | Add-Content $env:GITHUB_STEP_SUMMARY
        "- Branch: $branch" | Add-Content $env:GITHUB_STEP_SUMMARY
        "- Test exit code: $($state.tests_exit_code)" | Add-Content $env:GITHUB_STEP_SUMMARY
        "- Published: $($state.published)" | Add-Content $env:GITHUB_STEP_SUMMARY
        if ($state.error) { "- Error: $($state.error)" | Add-Content $env:GITHUB_STEP_SUMMARY }
    }
}
exit $exitCode
