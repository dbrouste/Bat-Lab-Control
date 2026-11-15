param(
    [ValidateSet('smoke', 'geometry', 'all')]
    [string]$Suite = 'smoke'
)

$ErrorActionPreference = 'Stop'

if ([string]::IsNullOrWhiteSpace($env:BATLAB_REPO_PATH)) {
    throw 'Configurer BATLAB_REPO_PATH dans Settings > Secrets and variables > Actions > Variables.'
}

$repoPath = $env:BATLAB_REPO_PATH
if (-not (Test-Path -LiteralPath $repoPath -PathType Container)) {
    throw "Repertoire Bat-Chirp-Laboratory introuvable : $repoPath"
}

$python = Join-Path $repoPath '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Environnement Python introuvable : $python. Creer .venv et installer requirements.txt, -e . et pytest."
}

switch ($Suite) {
    'smoke' {
        $pytestArgs = @('tests/test_shared_geometry.py')
    }
    'geometry' {
        $pytestArgs = @('tests/test_shared_geometry.py', 'tests/test_transverse_ridge.py')
    }
    'all' {
        $pytestArgs = @('tests')
    }
    default {
        throw "Jeu de tests non autorise : $Suite"
    }
}

Write-Host "Bat Lab : suite=$Suite"
Write-Host "Clone local : $repoPath"
Write-Host "Python : $python"

Push-Location -LiteralPath $repoPath
try {
    & $python -m pytest --version
    if ($LASTEXITCODE -ne 0) {
        throw 'Pytest non installe dans .venv.'
    }
    & $python -m pytest -q @pytestArgs
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        throw "Tests en echec (code $code)."
    }
    Write-Host "Tests termines avec succes : $Suite"
}
finally {
    Pop-Location
}
