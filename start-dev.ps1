$ErrorActionPreference = 'Stop'

$python   = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$backend  = Join-Path $PSScriptRoot 'backend'
$frontend = Join-Path $PSScriptRoot 'frontend'
$settings = Join-Path $env:LOCALAPPDATA 'RepoScope'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Python environment not found: $python"
}
$npm = (Get-Command npm.cmd -ErrorAction Stop).Source

$env:REPOSCOPE_WORKSPACE = Join-Path $settings 'worker-workspace'
New-Item -ItemType Directory -Path $env:REPOSCOPE_WORKSPACE -Force | Out-Null

# Resolve the database host from .env (or environment) automatically so local
# runs work with either localhost PostgreSQL or Neon without manual prompts.
$dbHost = $env:REPOSCOPE_EXPECTED_DB_HOST
if ([string]::IsNullOrWhiteSpace($dbHost)) {
    $dbHost = & $python -c @"
import os
from urllib.parse import urlsplit
from dotenv import load_dotenv
load_dotenv(r'$PSScriptRoot\.env')
url = os.getenv('DATABASE_URL', '')
print(urlsplit(url).hostname or '')
"@
    $dbHost = ($dbHost | Out-String).Trim()
}

if ([string]::IsNullOrWhiteSpace($dbHost)) {
    throw 'Could not determine DATABASE_URL hostname from .env. Configure DATABASE_URL in the root .env file.'
}
if ($dbHost -notmatch '^[A-Za-z0-9][A-Za-z0-9.-]*$') {
    throw "Invalid database hostname derived from DATABASE_URL: $dbHost"
}

$env:REPOSCOPE_EXPECTED_DB_HOST = $dbHost

Write-Host "Using database host: $dbHost"
Write-Host 'Applying database migrations (alembic upgrade head)...'
Push-Location $backend
try {
    & $python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) {
        throw "Alembic migration failed with exit code $LASTEXITCODE."
    }
} finally {
    Pop-Location
}

Write-Host 'Starting local API (http://127.0.0.1:8000) and Vite frontend (http://localhost:5173)...'
$apiProc = Start-Process -FilePath $python -WorkingDirectory $backend -PassThru `
    -ArgumentList '-m uvicorn reposcope.main:app --app-dir . --host 127.0.0.1 --port 8000'

$uiProc = Start-Process -FilePath $npm -WorkingDirectory $frontend -PassThru `
    -ArgumentList 'run dev'

Write-Host 'Open http://localhost:5173 in your browser. Worker logs follow below (Ctrl+C stops all local services).'
Push-Location $backend
try {
    & $python -m reposcope.jobs.worker --poll-seconds 5
    if ($LASTEXITCODE -ne 0) {
        throw "The worker exited with code $LASTEXITCODE. See the error above."
    }
} finally {
    Pop-Location
    if ($uiProc -and -not $uiProc.HasExited) {
        Stop-Process -Id $uiProc.Id -Force -ErrorAction SilentlyContinue
    }
    if ($apiProc -and -not $apiProc.HasExited) {
        Stop-Process -Id $apiProc.Id -Force -ErrorAction SilentlyContinue
    }
}
