# Stop the NeoDesk backend/website and the archive database. Ollama is left running.
[CmdletBinding()]
param([int]$Port = 8000)

$profileDir = Join-Path $env:LOCALAPPDATA 'NeoDesk\FnoPhase1'
$server = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($server) {
    $process = Get-Process -Id $server.OwningProcess -ErrorAction SilentlyContinue
    if ($process -and $process.ProcessName -like 'python*') {
        Stop-Process -Id $process.Id -Confirm:$false
        Write-Host "Website + backend stopped (port $Port)."
    } else {
        Write-Host "Port $Port belongs to $($process.ProcessName), not NeoDesk; left running." -ForegroundColor Yellow
    }
} else { Write-Host 'Website + backend: not running.' }

if (Get-NetTCPConnection -LocalPort 5433 -State Listen -ErrorAction SilentlyContinue) {
    & "$profileDir\native\bin\pg_ctl.exe" -D "$profileDir\pgdata" -m fast -w stop | Out-Null
    Write-Host 'Database stopped.'
} else { Write-Host 'Database: not running.' }
Start-Sleep -Seconds 3
