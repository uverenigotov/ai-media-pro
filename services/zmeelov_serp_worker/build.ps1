$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "../..")).Path
$stage = Join-Path $env:TEMP ("zmeelov-serp-worker-" + [guid]::NewGuid().ToString("N"))
$archive = Join-Path $repoRoot "zmeelov-serp-worker.zip"

New-Item -ItemType Directory -Path $stage | Out-Null
try {
    Copy-Item (Join-Path $PSScriptRoot "index.py") $stage
    Copy-Item (Join-Path $PSScriptRoot "requirements.txt") $stage
    Copy-Item (Join-Path $repoRoot "serp_monitor") $stage -Recurse
    Copy-Item (Join-Path $repoRoot "publishing") $stage -Recurse
    if (Test-Path $archive) {
        Remove-Item $archive -Force
    }
    Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $archive -Force
    Write-Output "Worker archive created: $archive"
}
finally {
    if (Test-Path $stage) {
        Remove-Item $stage -Recurse -Force
    }
}
