param(
    [Parameter(Mandatory=$true)]
    [ValidateSet('pilot','full')]
    [string]$Scope
)
$ErrorActionPreference = 'Stop'
$beforeSha = 'cc925d2e2e1c542be78488454e6819b759101bee'
$afterSha = '7ec740313af65a2c10f4926bc1a233c4aaa4ed70'
$runId = $env:GITHUB_RUN_ID
$report = [ordered]@{
    schema_version = 1
    mode = 'geometry-calibration-comparison'
    scope = $Scope
    status = 'failed'
    before_sha = $beforeSha
    after_sha = $afterSha
    processing_sha = $null
    result_dir = $null
    error = $null
}
$originalPyPath = $env:PYTHONPATH
$originalNoUserSite = $env:PYTHONNOUSERSITE
$exitCode = 1

try {
    if ($runId -notmatch '^\d+$') { throw 'Only GitHub Actions may run this comparison.' }
    if (-not $env:BATLAB_REPO_PATH) { throw 'BATLAB_REPO_PATH is required.' }

    $toolboxRoot = Split-Path -Parent $env:BATLAB_REPO_PATH
    $pythonDir = Split-Path -Parent $toolboxRoot
    $dataRoot = Join-Path $pythonDir 'Python-data'
    $dataset = Join-Path $dataRoot 'dataset-v1'
    $processing = Join-Path $toolboxRoot 'bat_full_spectrum_processing'
    $python = Join-Path $env:BATLAB_REPO_PATH '.venv\Scripts\python.exe'

    if (-not (Test-Path (Join-Path $dataset 'manifest.csv') -PathType Leaf)) {
        throw 'Frozen dataset-v1 calibration manifest was not found.'
    }
    if (-not (Test-Path $python -PathType Leaf)) {
        throw 'Existing laboratory virtualenv Python was not found.'
    }
    if (-not (Test-Path (Join-Path $processing 'benchmark\reassignment_detector_seeds.py') -PathType Leaf)) {
        throw 'External bat_full_spectrum_processing checkout was not found.'
    }

    # Outputs are isolated from the corpus, and persist on the user's PC.
    $resultDir = Join-Path $dataRoot "lab-geometry-comparisons\run-$runId"
    $report.result_dir = $resultDir
    if (Test-Path -LiteralPath $resultDir) { throw 'Output directory exists; refusing overwrite.' }
    New-Item -ItemType Directory -Force -Path $resultDir | Out-Null

    $workRoot = Join-Path $env:RUNNER_TEMP "batlab-geometry-$runId"
    New-Item -ItemType Directory -Force -Path $workRoot | Out-Null
    $processingSnapshot = Join-Path $workRoot 'processing'
    # Reuse one identical committed detector snapshot for before and after.
    & git clone --quiet --no-tags $processing $processingSnapshot
    if ($LASTEXITCODE -ne 0) { throw 'Could not snapshot the external detector checkout.' }
    $report.processing_sha = (& git -C $processingSnapshot rev-parse HEAD).Trim()
    if ($LASTEXITCODE -ne 0) { throw 'Could not identify external detector revision.' }

    $env:PYTHONNOUSERSITE = '1'
    foreach ($version in @('before','after')) {
        $sha = if ($version -eq 'before') { $beforeSha } else { $afterSha }
        $source = Join-Path $workRoot $version
        & git clone --quiet --depth 15 --no-tags --branch develop 'https://github.com/dbrouste/Bat-Chirp-Laboratory.git' $source
        if ($LASTEXITCODE -ne 0) { throw "Failed to clone laboratory for $version." }
        & git -C $source checkout --quiet --detach $sha
        if ($LASTEXITCODE -ne 0) { throw "Pinned $version SHA is not reachable." }
        $actual = (& git -C $source rev-parse HEAD).Trim()
        if ($actual -ne $sha) { throw "Unexpected $version commit." }

        $outDir = Join-Path $resultDir $version
        $arguments = @('-m','laboratory','--dataset',$dataset,'--out',$outDir,
                       '--processing-root',$processingSnapshot,'--workers','4')
        if ($Scope -eq 'pilot') {
            $arguments += @('--max-files','3')
        } else {
            $arguments += '--include-reviewed-negatives'
        }
        Write-Host "GEOMETRY_BENCHMARK_START: version=$version scope=$Scope source_sha=$sha processing_sha=$($report.processing_sha)"
        $env:PYTHONPATH = $source
        Push-Location -LiteralPath $source
        try {
            & $python @arguments
            if ($LASTEXITCODE -ne 0) { throw "Benchmark $version failed with exit code $LASTEXITCODE." }
        }
        finally { Pop-Location }
        $file = Join-Path $outDir 'report.json'
        if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
            throw "Benchmark $version did not produce a report."
        }
    }
    $env:PYTHONPATH = $null
    $comparisonFile = Join-Path $resultDir 'comparison.json'
    & $python '.\scripts\compare_geometry_reports.py' (Join-Path $resultDir 'before\report.json') (Join-Path $resultDir 'after\report.json') $comparisonFile
    if ($LASTEXITCODE -ne 0) { throw 'The paired comparison failed comparability checks.' }
    $report.status = 'complete'
    $exitCode = 0
}
catch {
    $report.error = $_.Exception.Message
    Write-Host "GEOMETRY_COMPARISON_ERROR: $($report.error)"
}
finally {
    $env:PYTHONPATH = $originalPyPath
    $env:PYTHONNOUSERSITE = $originalNoUserSite
    Write-Host "GEOMETRY_RUN_SUMMARY: $($report | ConvertTo-Json -Compress -Depth 5)"
    if ($env:GITHUB_STEP_SUMMARY) {
        '### Bat Lab geometry calibration comparison' | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        "- Scope: $Scope" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        "- Status: $($report.status)" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        "- Laboratory before: $beforeSha" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        "- Laboratory after: $afterSha" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        "- External detector SHA: $($report.processing_sha)" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        "- Dataset: frozen calibration only" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        "- Output: $($report.result_dir)" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        if ($report.error) { "- Error: $($report.error)" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY }
    }
}
exit $exitCode
