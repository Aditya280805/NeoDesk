# Start everything NeoDesk needs, then open the website:
#   archive database (port 5433), Ollama (11434, if installed), backend + website (port 8000).
# Anything already running is left alone, so it is safe to press twice.
[CmdletBinding()]
param([switch]$Rebuild, [int]$Port = 8000)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$profileDir = Join-Path $env:LOCALAPPDATA 'NeoDesk\FnoPhase1'
$logDir = Join-Path $env:LOCALAPPDATA 'NeoDesk\logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$url = "http://127.0.0.1:$Port"
function Start-ArchiveDatabase([string]$profileDir) {
    # Own hidden console, so closing this window does not shut the database down.
    $arguments = "-D `"$profileDir\pgdata`" -l `"$profileDir\postgres.log`" -o `"-h 127.0.0.1 -p 5433`" -w start"
    $process = Start-Process -FilePath "$profileDir\native\bin\pg_ctl.exe" -ArgumentList $arguments -WindowStyle Hidden -PassThru
    # WaitForExit waits for pg_ctl only; Start-Process -Wait would also wait for the database.
    $process.WaitForExit()
    if ($process.ExitCode -ne 0) { throw "Database did not start. See $profileDir\postgres.log" }
}
function Test-Port([int]$number) { [bool](Get-NetTCPConnection -LocalPort $number -State Listen -ErrorAction SilentlyContinue) }
function Test-Health {
    try { (Invoke-RestMethod -Uri "$url/api/health" -TimeoutSec 3).status -eq 'healthy' } catch { $false }
}

try {
    Write-Host 'Starting NeoDesk...' -ForegroundColor Cyan
    if (Test-Port 5433) {
        Write-Host '  Database: already running'
    } elseif (Test-Path "$profileDir\pgdata\PG_VERSION") {
        Start-ArchiveDatabase $profileDir
        Write-Host '  Database: started'
    } else {
        Write-Host '  Database: not set up on this computer (skipped)' -ForegroundColor Yellow
    }

    $ollama = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
    if (Test-Port 11434) { Write-Host '  AI model server: already running' }
    elseif (Test-Path $ollama) { Start-Process -WindowStyle Hidden -FilePath $ollama -ArgumentList 'serve'; Write-Host '  AI model server: started' }
    else { Write-Host '  AI model server: Ollama not installed (skipped)' -ForegroundColor Yellow }

    if (Test-Health) {
        Write-Host "  Website + backend: already running"
    } else {
        if (Test-Port $Port) { throw "Port $Port is used by another program. Close it or run with -Port 8001." }
        $out = Join-Path $root 'frontend\out\index.html'
        $launcher = Join-Path $root 'run-local.ps1'
        $arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$launcher`" -Port $Port"
        if (-not $Rebuild -and (Test-Path $out)) { $arguments += ' -SkipBuild' } else { Write-Host '  Building the website first (takes a minute)...' }
        $stamp = Get-Date -Format 'yyyy-MM-dd'
        Start-Process -FilePath 'powershell.exe' -ArgumentList $arguments -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $logDir "server-$stamp.log") -RedirectStandardError (Join-Path $logDir "server-$stamp.err.log")
        $deadline = (Get-Date).AddSeconds($(if ($arguments -like '*-SkipBuild*') { 90 } else { 300 }))
        while (-not (Test-Health)) {
            if ((Get-Date) -gt $deadline) { throw "Backend did not answer in time. See $logDir\server-$stamp.err.log" }
            Start-Sleep -Seconds 2
        }
        Write-Host '  Website + backend: started'
    }
    Start-Process $url
    Write-Host "NeoDesk is ready at $url" -ForegroundColor Green
    Start-Sleep -Seconds 3
} catch {
    Write-Host "NeoDesk could not start: $($_.Exception.Message)" -ForegroundColor Red
    Read-Host 'Press Enter to close' | Out-Null
    exit 1
}
