# Share everything: push the code, then publish a data snapshot if the index changed since the last one.
#   .\scripts\share.ps1          core data (database + index): enough to run the API
#   .\scripts\share.ps1 -Full    also the raw page/PDF captures (to re-index from scratch)
param([switch]$Full)
# Native tools (git, uv) write progress to stderr; judge success by exit codes, not stderr.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot

Push-Location $root
try {
    $dirty = git status --porcelain --untracked-files=normal
    if ($dirty) { Write-Host "Uncommitted changes (commit them first if they should be shared):"; $dirty | Select-Object -First 15 }
    Write-Host "== Pushing code"
    git push 2>&1 | ForEach-Object { "$_" }
    if ($LASTEXITCODE -ne 0) { throw "git push failed" }
} finally { Pop-Location }

Push-Location (Join-Path $root "backend")
try {
    Write-Host "== Publishing data snapshot (skipped if unchanged)"
    $snapArgs = @("run", "--no-sync", "saarthi", "snapshot", "publish")
    if ($Full) { $snapArgs += "--full" }
    & uv @snapArgs 2>&1 | ForEach-Object { "$_" }
    if ($LASTEXITCODE -ne 0) { throw "snapshot publish failed" }
} finally { Pop-Location }
