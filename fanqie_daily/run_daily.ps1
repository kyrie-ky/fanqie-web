$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$PythonExe = Join-Path $Root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $PythonExe)) {
    Write-Error 'Missing .venv. Follow README.md installation steps first.'
    exit 1
}
try {
    Set-Location -LiteralPath $Root
    & $PythonExe -X utf8 (Join-Path $Root 'fanqie_daily.py') run --extra-targets (Join-Path $Root 'config\extra_targets.json')
    exit $LASTEXITCODE
} catch {
    Write-Error $_
    exit 1
}
