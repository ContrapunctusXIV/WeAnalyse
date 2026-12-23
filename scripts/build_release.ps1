param([switch]$SkipSmoke)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv-release\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) {
    python -m venv "$Root\.venv-release"
}
& $Python -m pip install -e "$Root[wechat4,reader]" -r "$Root\packaging\requirements-release.txt"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$Arguments = @("$Root\scripts\build_release.py")
if ($SkipSmoke) { $Arguments += "--skip-smoke" }
& $Python @Arguments
exit $LASTEXITCODE
