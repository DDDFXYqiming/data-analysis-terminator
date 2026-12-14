$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    $py = Join-Path $root '.venv_win\Scripts\python.exe'
    & $py -m ruff check .
    & $py -m ruff format --check .
    & $py -m mypy src/terminator
    & $py -m pytest tests -q
    Write-Host '[OK] All checks passed.'
} finally {
    Pop-Location
}
