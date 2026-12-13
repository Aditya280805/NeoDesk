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
Push-Location (Join-Path $terminalRoot 'backend')
try {
    $localProfile = Join-Path $env:LOCALAPPDATA 'NeoDesk/FnoPhase1/credentials.json'
    $dotenvFiles = @(@('.env', '../.env') | Where-Object { Test-Path -LiteralPath $_ })
    $hasDatabaseConfig = $dotenvFiles.Count -gt 0 -and (Select-String -Path $dotenvFiles -Pattern '^\s*DATABASE_URL\s*=' -Quiet)
    if (-not $previousDatabaseUrl -and -not $hasDatabaseConfig -and (Test-Path -LiteralPath $localProfile)) {
        $saved = Get-Content -Raw -LiteralPath $localProfile | ConvertFrom-Json
        $credential = [pscredential]::new('neodesk_reader', ($saved.reader | ConvertTo-SecureString))
        $password = [uri]::EscapeDataString($credential.GetNetworkCredential().Password)
        $env:DATABASE_URL = "postgresql://neodesk_reader:${password}@127.0.0.1:5433/neodesk"
    }
    & $terminalPython -m uvicorn app.main:app --host 127.0.0.1 --port $Port --workers 1
    if ($LASTEXITCODE -ne 0) { throw 'NeoDesk server exited with an error.' }
} finally {
    $env:DATABASE_URL = $previousDatabaseUrl
    Pop-Location
}
