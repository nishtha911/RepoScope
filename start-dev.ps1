$ErrorActionPreference = 'Stop'

$python   = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$backend  = Join-Path $PSScriptRoot 'backend'
$frontend = Join-Path $PSScriptRoot 'frontend'
$settings = Join-Path $env:LOCALAPPDATA 'RepoScope'
$hostsFile = Join-Path $settings 'expected-db-host.txt'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Python environment not found: $python"
}
$npm = (Get-Command npm.cmd -ErrorAction Stop).Source

$env:REPOSCOPE_WORKSPACE = Join-Path $settings 'worker-workspace'
New-Item -ItemType Directory -Path $env:REPOSCOPE_WORKSPACE -Force | Out-Null

if (Test-Path -LiteralPath $hostsFile) {
    $dbHost = (Get-Content -LiteralPath $hostsFile -Raw).Trim()
} else {
    $dbHost = (Read-Host 'Enter the verified Neon hostname used by your local API').Trim()
}

if ($dbHost -notmatch '^[A-Za-z0-9][A-Za-z0-9.-]*$') {
    throw 'Enter a hostname only, not a connection string or URL.'
}

Set-Content -LiteralPath $hostsFile -Value $dbHost -Encoding ascii
$env:REPOSCOPE_EXPECTED_DB_HOST = $dbHost

$null = Start-Process -FilePath $python -WorkingDirectory $backend `
    -ArgumentList '-m uvicorn reposcope.main:app --app-dir . --host 127.0.0.1 --port 8000'

$null = Start-Process -FilePath $npm -WorkingDirectory $frontend `
    -ArgumentList 'run dev'

Write-Host 'Worker logs below. Leave this terminal open while indexing.'
& $python --version
Push-Location $backend
try {
    & $python -m reposcope.jobs.worker
    if ($LASTEXITCODE -ne 0) {
        throw "The worker exited with code $LASTEXITCODE. See the error above."
    }
} finally {
    Pop-Location
}