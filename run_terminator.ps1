$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = @('.venv\Scripts\python.exe', '.venv_win\Scripts\python.exe') |
    ForEach-Object { Join-Path $PSScriptRoot $_ } |
    Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
    Select-Object -First 1
if (-not $python) {
    $python = (Get-Command python -CommandType Application).Source
}
& $python -m terminator @args
exit $LASTEXITCODE
