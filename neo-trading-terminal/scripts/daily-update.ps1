# NeoDesk end-of-day update. Run after market close (NSE files appear around 6-7 pm IST).
#
#  1. Starts the local archive database if it is not running.
#  2. Downloads any missing NSE F&O daily files (rolling five-year window, UDiFF files from 2024).
#  3. Loads new stock-put closes from those files.
#  4. Loads new stock and stock-call closes and records each session.
#  5. Deletes everything older than five years before the latest loaded day (all archive tables)
#     and removes downloaded files outside the window.
#
# Safe to run more than once a day: days already loaded are skipped. A log is kept in
# %LOCALAPPDATA%\NeoDesk\logs. Credentials stay in this process only.
[CmdletBinding()]
param([switch]$NoPause)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$python = Join-Path $backend '.venv\Scripts\python.exe'
$profileDir = Join-Path $env:LOCALAPPDATA 'NeoDesk\FnoPhase1'
$folder = Join-Path $env:USERPROFILE 'NeoDeskData\bhavcopy'
$logDir = Join-Path $env:LOCALAPPDATA 'NeoDesk\logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir ('daily-update-' + (Get-Date -Format 'yyyy-MM-dd') + '.log')
Start-Transcript -Path $log -Append | Out-Null
$failed = $false

function Start-ArchiveDatabase([string]$profileDir) {
    # Own hidden console, so closing this window does not shut the database down.
    $arguments = "-D `"$profileDir\pgdata`" -l `"$profileDir\postgres.log`" -o `"-h 127.0.0.1 -p 5433`" -w start"
    $process = Start-Process -FilePath "$profileDir\native\bin\pg_ctl.exe" -ArgumentList $arguments -WindowStyle Hidden -PassThru
    # WaitForExit waits for pg_ctl only; Start-Process -Wait would also wait for the database.
    $process.WaitForExit()
    if ($process.ExitCode -ne 0) { throw "Database did not start. See $profileDir\postgres.log" }
}
function Invoke-Step([string]$name, [scriptblock]$action) {
    Write-Host ''
    Write-Host "== $name ==" -ForegroundColor Cyan
    & $action
    if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) { throw "$name failed (exit code $LASTEXITCODE)." }
}

Push-Location $backend
try {
    if (-not (Test-Path $python)) { throw "Backend Python not found at $python" }

    Invoke-Step 'Archive database' {
        if (Get-NetTCPConnection -LocalPort 5433 -State Listen -ErrorAction SilentlyContinue) {
            'Already running on port 5433.'
        } else {
            Start-ArchiveDatabase $profileDir; 'Started.'
        }
    }

    $saved = Get-Content -Raw (Join-Path $profileDir 'credentials.json') | ConvertFrom-Json
    $password = [System.Net.NetworkCredential]::new('', ($saved.admin | ConvertTo-SecureString)).Password
    $env:PGPASSWORD = $password
    $env:NSE_ARCHIVE_WRITE_DSN = 'postgresql://neodesk_admin:' + [uri]::EscapeDataString($password) + '@127.0.0.1:5433/neodesk'
    Remove-Variable password

    $today = Get-Date
    $windowStart = $today.AddYears(-5).AddDays(1).Date
    $udiffStart = [datetime]'2024-01-01'
    $downloadStart = if ($windowStart -gt $udiffStart) { $windowStart } else { $udiffStart }

    Invoke-Step 'Download NSE F&O daily files' {
        & $python -m app.terminal.nse_fo_download $folder --start $downloadStart.ToString('yyyy-MM-dd')
    }

    Invoke-Step 'Load stock-put closes' {
        $last = (& $python -c "import os, psycopg; c = psycopg.connect(os.environ['NSE_ARCHIVE_WRITE_DSN']); r = c.execute('select max(day) from nse_daily_history.puts').fetchone()[0] if c.execute('select to_regclass(%s)', ('nse_daily_history.puts',)).fetchone()[0] else None; print(r.strftime('%Y%m%d') if r else '20231231')").Trim()
        $files = @(Get-ChildItem (Join-Path $folder '*.csv.zip') | Where-Object { $_.Name -match '_(\d{8})_F_' -and $Matches[1] -gt $last } | Sort-Object Name | ForEach-Object FullName)
        if (-not $files.Count) { "Puts already up to date (latest $last)." }
        for ($i = 0; $i -lt $files.Count; $i += 60) {
            & $python -m app.terminal.nse_archive_puts @($files[$i..([Math]::Min($i + 59, $files.Count - 1))])
            if ($LASTEXITCODE -ne 0) { return }
        }
    }

    Invoke-Step 'Load stock and call closes, then keep only the last five years' {
        & $python -m app.terminal.nse_daily_history
    }

    Invoke-Step 'Remove downloaded files older than five years' {
        $old = @(Get-ChildItem (Join-Path $folder '*.csv.zip') | Where-Object {
            $_.Name -match '_(\d{8})_F_' -and [datetime]::ParseExact($Matches[1], 'yyyyMMdd', $null) -lt $windowStart })
        $old | Remove-Item
        "$($old.Count) old files removed. Window starts $($windowStart.ToString('yyyy-MM-dd'))."
    }
    Write-Host ''
    Write-Host 'Daily update finished.' -ForegroundColor Green
} catch {
    $failed = $true
    Write-Host ''
    Write-Host "Daily update stopped: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Run it again later; finished days are skipped. If NSE has not published today yet, try after 7 pm.'
} finally {
    Remove-Item Env:PGPASSWORD, Env:NSE_ARCHIVE_WRITE_DSN -ErrorAction SilentlyContinue
    Pop-Location
    Write-Host "Log: $log"
    Stop-Transcript | Out-Null
}
if (-not $NoPause) { Read-Host 'Press Enter to close' | Out-Null }
if ($failed) { exit 1 }
