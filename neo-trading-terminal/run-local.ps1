param(
    [switch]$SkipBuild,
    [string]$PythonPath = 'backend/.venv/Scripts/python.exe',
    [ValidateRange(1, 65535)][int]$Port = 8000
)
$ErrorActionPreference = 'Stop'
$terminalRoot = $PSScriptRoot
$terminalPython = if ([System.IO.Path]::IsPathRooted($PythonPath)) { $PythonPath } else { Join-Path $terminalRoot $PythonPath }
if (-not (Test-Path -LiteralPath $terminalPython)) {
    throw 'Backend virtual environment missing. Follow the fresh-install steps in README.md.'
}
if (-not $SkipBuild) {
    Push-Location (Join-Path $terminalRoot 'frontend')
    try {
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
    } finally { Pop-Location }
}
if (-not (Test-Path -LiteralPath (Join-Path $terminalRoot 'frontend\out\index.html'))) {
    throw 'Frontend export missing. Run without -SkipBuild first.'
}
$terminalUrl = "http://127.0.0.1:$Port"
$localProfile = Join-Path $env:LOCALAPPDATA 'NeoDesk/FnoPhase1/credentials.json'
$dotenvFiles = @(@("$terminalRoot/backend/.env", "$terminalRoot/.env") | Where-Object { Test-Path -LiteralPath $_ })
$useLocalProfile = -not $env:DATABASE_URL -and (Test-Path -LiteralPath $localProfile) -and
    -not ($dotenvFiles.Count -and (Select-String -Path $dotenvFiles -Pattern '^\s*DATABASE_URL\s*=' -Quiet))
# A healthy HTTP server can still have lost its local quote database.
if ($useLocalProfile -and -not (Get-NetTCPConnection -LocalPort 5433 -State Listen -ErrorAction SilentlyContinue)) {
    $fno = Split-Path -Parent $localProfile
    if ((Test-Path "$fno/native/bin/pg_ctl.exe") -and (Test-Path "$fno/pgdata/PG_VERSION")) {
        & "$fno/native/bin/pg_ctl.exe" -D "$fno/pgdata" -l "$fno/postgres.log" -o "-h 127.0.0.1 -p 5433" -w start
        if ($LASTEXITCODE -ne 0) { Write-Warning 'Local F&O database startup failed. Check postgres.log in the NeoDesk profile.' }
    }
}
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
    try {
        $terminalHealth = Invoke-RestMethod -Uri "$terminalUrl/api/health" -TimeoutSec 3
    } catch {
        throw "Port $Port is already in use. Start NeoDesk with -Port and an available port."
    }
    if ($terminalHealth.status -ne 'healthy' -or -not $terminalHealth.version) {
        throw "Port $Port is already in use. Start NeoDesk with -Port and an available port."
    }
    Write-Host "NeoDesk is already running at $terminalUrl"
    return
}
Write-Host "Open $terminalUrl -- frontend and backend share this address."
$previousDatabaseUrl = $env:DATABASE_URL
$previousFallback = $env:OPTIONS_NSE_EOD_FALLBACK_ENABLED
Push-Location (Join-Path $terminalRoot 'backend')
try {
    if ($useLocalProfile) {
        $saved = Get-Content -Raw -LiteralPath $localProfile | ConvertFrom-Json
        $credential = [pscredential]::new('neodesk_reader', ($saved.reader | ConvertTo-SecureString))
        $password = [uri]::EscapeDataString($credential.GetNetworkCredential().Password)
        $env:DATABASE_URL = "postgresql://neodesk_reader:${password}@127.0.0.1:5433/neodesk"
        if (-not $previousFallback -and -not ($dotenvFiles.Count -and (Select-String -Path $dotenvFiles -Pattern '^\s*OPTIONS_NSE_EOD_FALLBACK_ENABLED\s*=' -Quiet))) {
            $env:OPTIONS_NSE_EOD_FALLBACK_ENABLED = 'true'
        }
    }
    & $terminalPython -m uvicorn app.main:app --host 127.0.0.1 --port $Port --workers 1
    if ($LASTEXITCODE -ne 0) { throw 'NeoDesk server exited with an error.' }
} finally {
    $env:DATABASE_URL = $previousDatabaseUrl
    $env:OPTIONS_NSE_EOD_FALLBACK_ENABLED = $previousFallback
    Pop-Location
}
