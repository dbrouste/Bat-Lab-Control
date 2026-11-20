param()

$ErrorActionPreference = 'Stop'
$allowed = @('smoke','geometry','all','codex-review','baseline-verify','baseline-fix-check','worker-fix-check','geometry-scale-check','geometry-match-check','geometry-develop-check','geometry-compare-pilot','geometry-compare-full','triage-missed-calibration','replay-missed-candidates','matcher-threshold-sensitivity','high-snr-stage-audit','candidate-width-nms-screen','candidate-morphology','morphology-gate-screen','candidate-rescue-hybrid','hybrid-review-queue','morphology-native-review-build')
$cwd = (Get-Location).Path
$reportDir = Join-Path $env:RUNNER_TEMP ("chat-command-" + $env:GITHUB_RUN_ID)
New-Item -ItemType Directory -Force -Path $reportDir | Out-Null
$state = [ordered]@{
    schema_version = 1
    kind = 'chat-control'
    mode = $null
    request_file = $null
    status = 'failed'
    baseline_sha = $null
    test_exit_code = $null
    message = $null
}

try {
    if ($env:GITHUB_EVENT_NAME -ne 'push' -or $env:GITHUB_REF -ne 'refs/heads/main') {
        throw 'Only a push on the private control main branch can trigger this workflow.'
    }
    [string[]]$added = @(& git diff --name-only --diff-filter=A 'HEAD^' HEAD -- 'control/requests/')
    if ($LASTEXITCODE -ne 0) { throw 'Could not inspect triggering commit.' }
    $added = @($added | Where-Object { $_ -and $_.Trim() })
    if ($added.Count -ne 1) { throw 'Expected exactly one newly created command file in the triggering commit.' }
    $requestPath = $added[0].Replace('\','/')
    if ($requestPath -notmatch '^control/requests/[a-z0-9_-]+[.]json$') {
        throw 'Invalid command file name.'
    }
    $request = Get-Content -Raw -LiteralPath $requestPath | ConvertFrom-Json
    [string[]]$keys = @($request.PSObject.Properties.Name)
    if (@($keys | Where-Object { $_ -notin @('schema_version','mode','note') }).Count -gt 0) {
        throw 'Command has unsupported fields.'
    }
    if ($request.schema_version -ne 1 -or $request.mode -notin $allowed) {
        throw 'Unsupported command schema or mode.'
    }
    $mode = [string]$request.mode
    $state.mode = $mode
    $state.request_file = $requestPath
    Write-Host "CHAT_COMMAND: file=$requestPath mode=$mode"

    if ($mode -eq 'morphology-native-review-build') {
        $python = Join-Path $env:BATLAB_REPO_PATH '.venv\Scripts\python.exe'
        $toolbox = Split-Path -Parent $env:BATLAB_REPO_PATH
        $dataRoot = Join-Path (Split-Path -Parent $toolbox) 'Python-data'
        $runRoot = Join-Path $dataRoot 'lab-geometry-comparisons\run-44668877700'
        $queue = Join-Path $runRoot 'hybrid-review-queue-v1\hybrid_cases_for_review.csv'
        $dataset = Join-Path $dataRoot 'dataset-v1'
        $output = Join-Path $runRoot 'hybrid-review-native-v1'
        if (-not (Test-Path $python -PathType Leaf)) { throw 'Python venv is missing' }
        if (-not (Test-Path $queue -PathType Leaf)) { throw 'Pinned human review queue is missing' }
        if (-not (Test-Path (Join-Path $dataset 'manifest.csv') -PathType Leaf)) { throw 'Frozen dataset manifest missing' }
        if (Test-Path $output) { throw 'Refuse to overwrite an existing native review project' }
        $analyserSha = '360ea326ad0a91c84c1495e78aa1f158fb830e65'
        $work = Join-Path $env:RUNNER_TEMP "batlab-morphology-review-$env:GITHUB_RUN_ID"
        New-Item -ItemType Directory -Force -Path $work | Out-Null
        $analyser = Join-Path $work 'analyser'
        & git clone --quiet --no-tags --depth 15 --branch develop 'https://github.com/dbrouste/Bat-Acoustic-Analyser.git' $analyser
        if ($LASTEXITCODE -ne 0) { throw 'Could not clone native analyser' }
        & git -C $analyser checkout --quiet --detach $analyserSha
        if ($LASTEXITCODE -ne 0 -or (& git -C $analyser rev-parse HEAD).Trim() -ne $analyserSha) {
            throw 'Could not pin native analyser version'
        }
        $oldPythonPath = $env:PYTHONPATH
        $oldQtPlatform = $env:QT_QPA_PLATFORM
        $oldPytestPlugins = $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD
        try {
            $env:PYTHONPATH = $analyser
            $env:QT_QPA_PLATFORM = 'offscreen'
            $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = '1'
            Push-Location -LiteralPath $analyser
            try {
                & $python -B -m pytest -q tests/test_scientific_review.py -k morphology_queue_import
                if ($LASTEXITCODE -ne 0) { throw 'Native morphology importer synthetic regression failed' }
            }
            finally { Pop-Location }
            & $python -B (Join-Path $cwd 'scripts\build_native_morphology_review.py') $queue $dataset $output
            if ($LASTEXITCODE -ne 0) { throw 'Native morphology export failed' }
            & $python -B (Join-Path $cwd 'scripts\validate_native_morphology_review.py') $output $analyser
            $state.test_exit_code = $LASTEXITCODE
            if ($LASTEXITCODE -ne 0) { throw 'Real native morphology project failed importer validation' }
            $state.status = 'passed'
        }
        finally {
            $env:PYTHONPATH = $oldPythonPath
            $env:QT_QPA_PLATFORM = $oldQtPlatform
            $env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = $oldPytestPlugins
        }
    }
    elseif ($mode -eq 'hybrid-review-queue') {
        $python = Join-Path $env:BATLAB_REPO_PATH '.venv\Scripts\python.exe'
        $dataRoot = Join-Path (Split-Path -Parent (Split-Path -Parent $env:BATLAB_REPO_PATH)) 'Python-data'
        $root = Join-Path $dataRoot 'lab-geometry-comparisons\run-44668877700'
        $morph = Join-Path $root 'candidate-morphology-v1'
        $hybrid = Join-Path $root 'candidate-hybrid-screen-v1'
        $out = Join-Path $root 'hybrid-review-queue-v1'
        if (-not (Test-Path $python -PathType Leaf)) { throw 'Python venv missing' }
        if (-not (Test-Path (Join-Path $morph 'summary.json') -PathType Leaf)) { throw 'Morphology summary missing' }
        if (-not (Test-Path (Join-Path $hybrid 'summary.json') -PathType Leaf)) { throw 'Hybrid summary missing' }
        & $python -B (Join-Path $cwd 'scripts\build_hybrid_review_queue.py') $morph $hybrid $out
        $state.test_exit_code = $LASTEXITCODE
        if ($LASTEXITCODE -ne 0) { throw "Human review queue export failed ($LASTEXITCODE)" }
        $state.status = 'passed'
    }
    elseif ($mode -eq 'candidate-rescue-hybrid') {
        $python = Join-Path $env:BATLAB_REPO_PATH '.venv\Scripts\python.exe'
        $toolbox = Split-Path -Parent $env:BATLAB_REPO_PATH
        $dataRoot = Join-Path (Split-Path -Parent $toolbox) 'Python-data'
        $source = Join-Path $dataRoot 'lab-geometry-comparisons\run-44668877700\after\report.json'
        $dataset = Join-Path $dataRoot 'dataset-v1'
        $output = Join-Path $dataRoot 'lab-geometry-comparisons\run-44668877700\candidate-hybrid-screen-v1'
        $processing = Join-Path $toolbox 'bat_full_spectrum_processing'
        if (-not (Test-Path $source -PathType Leaf)) { throw 'Pinned report missing' }
        if (-not (Test-Path $python -PathType Leaf)) { throw 'Lab Python missing' }
        if (-not (Test-Path (Join-Path $dataset 'manifest.csv') -PathType Leaf)) { throw 'Manifest missing' }
        $labSha = '7ec740313af65a2c10f4926bc1a233c4aaa4ed70'
        $processingSha = 'db919efb8db0bca3692385383762b50e9cd3ae16'
        $work = Join-Path $env:RUNNER_TEMP "batlab-candidate-hybrid-$env:GITHUB_RUN_ID"
        New-Item -ItemType Directory -Force -Path $work | Out-Null
        $lab = Join-Path $work 'laboratory'
        $detector = Join-Path $work 'detector'
        & git clone --quiet --no-tags --depth 15 --branch develop 'https://github.com/dbrouste/Bat-Chirp-Laboratory.git' $lab
        if ($LASTEXITCODE -ne 0) { throw 'Could not clone laboratory' }
        & git -C $lab checkout --quiet --detach $labSha
        if ($LASTEXITCODE -ne 0 -or (& git -C $lab rev-parse HEAD).Trim() -ne $labSha) { throw 'Could not pin lab' }
        & git clone --quiet --no-tags $processing $detector
        if ($LASTEXITCODE -ne 0) { throw 'Could not clone external processing' }
        & git -C $detector checkout --quiet --detach $processingSha
        if ($LASTEXITCODE -ne 0 -or (& git -C $detector rev-parse HEAD).Trim() -ne $processingSha) { throw 'Could not pin processing' }
        & $python -B (Join-Path $cwd 'scripts\screen_candidate_rescue_hybrid.py') --report $source --dataset $dataset --lab $lab --processing $detector --output $output
        $state.test_exit_code = $LASTEXITCODE
        if ($LASTEXITCODE -ne 0) { throw "Hybrid screen failed ($LASTEXITCODE)" }
        $state.status = 'passed'
    }
    elseif ($mode -eq 'morphology-gate-screen') {
        $python = Join-Path $env:BATLAB_REPO_PATH '.venv\Scripts\python.exe'
        $dataRoot = Join-Path (Split-Path -Parent (Split-Path -Parent $env:BATLAB_REPO_PATH)) 'Python-data'
        $parent = Join-Path $dataRoot 'lab-geometry-comparisons\run-44668877700'
        $source = Join-Path $parent 'candidate-morphology-v1'
        $output = Join-Path $parent 'morphology-gates-v1'
        if (-not (Test-Path (Join-Path $source 'summary.json') -PathType Leaf)) { throw 'Morphology summary missing' }
        if (-not (Test-Path (Join-Path $source 'candidate_morphology_individual.csv') -PathType Leaf)) { throw 'Morphology individual file missing' }
        & $python -B (Join-Path $cwd 'scripts\screen_morphology_rules.py') $source $output
        $state.test_exit_code = $LASTEXITCODE
        if ($LASTEXITCODE -ne 0) { throw "Morphology threshold screen failed ($LASTEXITCODE)" }
        $state.status = 'passed'
    }
    elseif ($mode -in @('replay-missed-candidates','matcher-threshold-sensitivity','high-snr-stage-audit','candidate-width-nms-screen','candidate-morphology')) {
        $python = Join-Path $env:BATLAB_REPO_PATH '.venv\Scripts\python.exe'
        $toolbox = Split-Path -Parent $env:BATLAB_REPO_PATH
        $dataRoot = Join-Path (Split-Path -Parent $toolbox) 'Python-data'
        $dataset = Join-Path $dataRoot 'dataset-v1'
        $source = Join-Path $dataRoot 'lab-geometry-comparisons\run-44668877700\after\report.json'
        $output = Join-Path $dataRoot 'lab-geometry-comparisons\run-44668877700\candidate-gates-v1'
        if ($mode -eq 'matcher-threshold-sensitivity') {
            $output = Join-Path $dataRoot 'lab-geometry-comparisons\run-44668877700\candidate-gates-sensitivity-v1'
        }
        if ($mode -eq 'high-snr-stage-audit') {
            $output = Join-Path $dataRoot 'lab-geometry-comparisons\run-44668877700\high-snr-stage-audit-v1'
        }
        if ($mode -eq 'candidate-width-nms-screen') {
            $output = Join-Path $dataRoot 'lab-geometry-comparisons\run-44668877700\candidate-width-nms-screen-v1'
        }
        if ($mode -eq 'candidate-morphology') {
            $output = Join-Path $dataRoot 'lab-geometry-comparisons\run-44668877700\candidate-morphology-v1'
        }
        $processing = Join-Path $toolbox 'bat_full_spectrum_processing'
        if (-not (Test-Path $source -PathType Leaf)) { throw 'Pinned calibration report missing' }
        if (-not (Test-Path $python -PathType Leaf)) { throw 'Python venv missing' }
        if (-not (Test-Path (Join-Path $dataset 'manifest.csv') -PathType Leaf)) { throw 'Calibration manifest missing' }
        if (-not (Test-Path (Join-Path $processing 'benchmark\reassignment_detector_seeds.py') -PathType Leaf)) { throw 'Detector source missing' }

        $labSha = '7ec740313af65a2c10f4926bc1a233c4aaa4ed70'
        $processingSha = 'db919efb8db0bca3692385383762b50e9cd3ae16'
        $work = Join-Path $env:RUNNER_TEMP "batlab-candidate-replay-$env:GITHUB_RUN_ID"
        New-Item -ItemType Directory -Force -Path $work | Out-Null
        $lab = Join-Path $work 'laboratory'
        $detector = Join-Path $work 'detector'
        & git clone --quiet --no-tags --depth 15 --branch develop 'https://github.com/dbrouste/Bat-Chirp-Laboratory.git' $lab
        if ($LASTEXITCODE -ne 0) { throw 'Could not clone laboratory' }
        & git -C $lab checkout --quiet --detach $labSha
        if ($LASTEXITCODE -ne 0 -or (& git -C $lab rev-parse HEAD).Trim() -ne $labSha) { throw 'Could not pin laboratory revision' }
        & git clone --quiet --no-tags $processing $detector
        if ($LASTEXITCODE -ne 0) { throw 'Could not snapshot detector' }
        & git -C $detector checkout --quiet --detach $processingSha
        if ($LASTEXITCODE -ne 0 -or (& git -C $detector rev-parse HEAD).Trim() -ne $processingSha) { throw 'Could not pin detector revision' }

        $extra = @()
        if ($mode -eq 'matcher-threshold-sensitivity') { $extra += '--sensitivity' }
        if ($mode -eq 'high-snr-stage-audit') { $extra += '--stage-audit' }
        if ($mode -eq 'candidate-morphology') {
            & $python -B (Join-Path $cwd 'scripts\compare_candidate_morphology.py') --report $source --dataset $dataset --lab $lab --processing $detector --output $output
        } elseif ($mode -eq 'candidate-width-nms-screen') {
            & $python -B (Join-Path $cwd 'scripts\screen_candidate_variants.py') --report $source --dataset $dataset --lab $lab --processing $detector --output $output
        } else {
            & $python -B (Join-Path $cwd 'scripts\replay_missed_candidates.py') --report $source --dataset $dataset --lab $lab --processing $detector --output $output @extra
        }
        $state.test_exit_code = $LASTEXITCODE
        if ($LASTEXITCODE -ne 0) { throw "Exact candidate replay failed ($LASTEXITCODE)" }
        $state.status = 'passed'
        Write-Host 'CHIRP_CANDIDATE_GATE_LOCAL_OUTPUT: candidate-gates-v1 beside after/report.json'
    }
    elseif ($mode -eq 'triage-missed-calibration') {
        # Read ONLY the previously verified calibration benchmark report.
        # The full raw case queues are saved locally, not uploaded to GitHub.
        $python = Join-Path $env:BATLAB_REPO_PATH '.venv\Scripts\python.exe'
        $dataRoot = Join-Path (Split-Path -Parent (Split-Path -Parent $env:BATLAB_REPO_PATH)) 'Python-data'
        $source = Join-Path $dataRoot 'lab-geometry-comparisons\run-44668877700\after\report.json'
        $output = Join-Path $dataRoot 'lab-geometry-comparisons\run-44668877700\diagnostic-v1'
        if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Lab Python not available' }
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw 'Calibration source report missing' }
        & $python -B (Join-Path $cwd 'scripts\triage_calibration.py') $source $output
        $state.test_exit_code = $LASTEXITCODE
        if ($LASTEXITCODE -ne 0) { throw "Calibration report triage failed ($LASTEXITCODE)" }
        $state.status = 'passed'
        Write-Host 'CHIRP_MISS_TRIAGE_LOCAL_OUTPUT: diagnostic-v1 beside after/report.json'
    }
    elseif ($mode -in @('geometry-compare-pilot','geometry-compare-full')) {
        $scope = if ($mode -eq 'geometry-compare-pilot') { 'pilot' } else { 'full' }
        & (Join-Path $cwd 'scripts\compare-geometry-calibration.ps1') -Scope $scope
        $state.test_exit_code = $LASTEXITCODE
        if ($LASTEXITCODE -ne 0) { throw "Geometry calibration comparison failed ($LASTEXITCODE)." }
        $state.status = 'passed'
    }
    elseif ($mode -in @('baseline-verify','baseline-fix-check','worker-fix-check','geometry-scale-check','geometry-match-check','geometry-develop-check')) {
        # This SHA is the source commit of draft PR #2. Never use the unverified
        # working tree for this comparison and never modify the user's local clone.
        $ref = 'develop'
        $expected = '91f4922757c381418011ffe4a89b021778f5c846'
        if ($mode -eq 'baseline-fix-check') {
            $ref = 'fix/local-campaign-test-expectation-20261120'
            $expected = '9f1ca2b6eada91ce751bbe71df5a735639bcdd92'
        }
        elseif ($mode -eq 'worker-fix-check') {
            $ref = 'fix/incomplete-worker-scores-20261120'
            $expected = 'ec7f1b93328623e8a2babbfa5853974aced0c810'
        }
        elseif ($mode -eq 'geometry-scale-check') {
            $ref = 'fix/continuous-geometry-normalization-20261120'
            $expected = '96dea7e7b1ba8a217a5b6c599db6ef8636653223'
        }
        elseif ($mode -eq 'geometry-match-check') {
            $ref = 'fix/ordered-normal-matching-20261120'
            $expected = '2d014692e81d39ba4829e312cdbdb8d787b71ec7'
        }
        elseif ($mode -eq 'geometry-develop-check') {
            $ref = 'develop'
            $expected = '7ec740313af65a2c10f4926bc1a233c4aaa4ed70'
        }
        $work = Join-Path $reportDir 'laboratory-baseline'
        $python = Join-Path $env:BATLAB_REPO_PATH '.venv\Scripts\python.exe'
        if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
            throw 'Existing lab venv is missing.'
        }
        & git clone --quiet --depth 1 --no-tags --branch $ref 'https://github.com/dbrouste/Bat-Chirp-Laboratory.git' $work
        if ($LASTEXITCODE -ne 0) { throw 'Failed to clone baseline source.' }
        Push-Location -LiteralPath $work
        try {
            $headSha = (& git rev-parse HEAD).Trim()
            $state.baseline_sha = $headSha
            if ($headSha -ne $expected) {
                throw "Baseline commit moved; expected $expected, got $headSha"
            }
            Write-Host "BASELINE_SHA: $headSha"
            if ($mode -eq 'geometry-develop-check') {
                & $python -m pytest -q tests/test_shared_geometry.py tests/test_review_geometry_regressions.py tests/test_transverse_ridge.py
                $targetExit = $LASTEXITCODE
                Write-Host "GEOMETRY_DEVELOP_TARGETED_EXIT: $targetExit"
                if ($targetExit -ne 0) { throw "Merged geometry regression tests failed ($targetExit)." }
                & $python -m pytest -q tests
            }
            elseif ($mode -eq 'geometry-match-check') {
                & $python -m pytest -q tests/test_shared_geometry.py tests/test_review_geometry_regressions.py tests/test_laboratory.py
                $targetExit = $LASTEXITCODE
                Write-Host "GEOMETRY_MATCH_TARGETED_EXIT: $targetExit"
                if ($targetExit -ne 0) { throw "Ordered normal matching targeted tests failed ($targetExit)." }
                & $python -m pytest -q tests
            }
            elseif ($mode -eq 'geometry-scale-check') {
                & $python -m pytest -q tests/test_shared_geometry.py tests/test_transverse_ridge.py tests/test_review_geometry_regressions.py -k 'not test_ordered_intersections_preserve_attainable_full_coverage'
                $targetExit = $LASTEXITCODE
                Write-Host "GEOMETRY_SCALE_TARGETED_EXIT: $targetExit"
                if ($targetExit -ne 0) { throw "Continuous-scale targeted tests failed ($targetExit)." }
                & $python -m pytest -q tests -k 'not test_ordered_intersections_preserve_attainable_full_coverage'
            }
            elseif ($mode -eq 'worker-fix-check') {
                & $python -m pytest -q tests/test_review_worker_regressions.py tests/test_laboratory.py
                $targetExit = $LASTEXITCODE
                Write-Host "WORKER_TARGETED_EXIT: $targetExit"
                if ($targetExit -ne 0) { throw "Worker regression tests failed ($targetExit)." }
                & $python -m pytest -q tests '--ignore=tests/test_review_geometry_regressions.py'
            }
            elseif ($mode -eq 'baseline-fix-check') {
                & $python -m pytest -q tests/test_local_campaign.py
            }
            else {
                & $python -m pytest -q 'tests/test_local_campaign.py::test_threshold_sweep_reuses_scores_without_reanalysis'
            }
            $state.test_exit_code = $LASTEXITCODE
            if ($LASTEXITCODE -eq 0) {
                $state.status = 'baseline-test-passed'
            }
            elseif ($LASTEXITCODE -eq 1) {
                $state.status = 'baseline-test-failed'
            }
            else {
                throw "Pytest failed unexpectedly with exit code $LASTEXITCODE"
            }
        }
        finally { Pop-Location }
        Write-Host "BASELINE_RESULT: $($state.status)"
    }
    else {
        & (Join-Path $cwd 'scripts\run-agent.ps1') -Mode $mode -ReportDir (Join-Path $reportDir 'lab-report')
        $state.test_exit_code = $LASTEXITCODE
        if ($LASTEXITCODE -ne 0) { throw "Existing runner mode '$mode' failed with exit code $LASTEXITCODE." }
        $state.status = 'passed'
    }
}
catch {
    $state.message = $_.Exception.Message
    Write-Host "CHAT_COMMAND_ERROR: $($state.message)"
}
finally {
    $stateFile = Join-Path $reportDir 'command-result.json'
    $state | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $stateFile -Encoding UTF8
    Write-Host "CHAT_COMMAND_RESULT: $($state | ConvertTo-Json -Compress -Depth 5)"
    if ($env:GITHUB_STEP_SUMMARY) {
        '### Bat Lab chat control' | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        "- Request: $($state.request_file)" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        "- Mode: $($state.mode)" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        "- Status: $($state.status)" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        "- Baseline SHA: $($state.baseline_sha)" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        "- Test exit code: $($state.test_exit_code)" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY
        if ($state.message) { "- Error: $($state.message)" | Add-Content -LiteralPath $env:GITHUB_STEP_SUMMARY }
    }
}
if ($state.status -eq 'failed') { exit 1 }
exit 0
