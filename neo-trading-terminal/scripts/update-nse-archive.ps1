# Download new NSE F&O daily files and load their stock-put prices into the local archive.
# Run after market close (e.g. a daily Windows scheduled task). Uses the admin credential from
# credentials.json only for this run; nothing is written to .env.
$ErrorActionPreference = 'Stop'
$backend = Join-Path $PSScriptRoot '..\backend'
$folder = 'C:\Users\Aditya Bose\NeoDeskData\bhavcopy'
$py = Join-Path $backend '.venv\Scripts\python.exe'
Push-Location $backend
try {
  & $py -m app.terminal.nse_fo_download $folder --start 2024-01-01
  $last = (& $py -c "from app.core.config import settings; import psycopg; c=psycopg.connect(settings.nse_archive_dsn); d=c.execute('select max(day) from nse_daily_history.puts').fetchone()[0]; print(d.strftime('%Y%m%d') if d else '20231231')").Trim()
  $files = @(Get-ChildItem "$folder\*.csv.zip" | Where-Object { $_.Name -match '_(\d{8})_F_' -and $Matches[1] -gt $last } | Sort-Object Name | ForEach-Object FullName)
  if (-not $files.Count) { 'Archive puts already up to date.'; return }
  $c = Get-Content -Raw "$env:LOCALAPPDATA\NeoDesk\FnoPhase1\credentials.json" | ConvertFrom-Json
  $pw = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR((ConvertTo-SecureString $c.admin)))
  $env:NSE_ARCHIVE_WRITE_DSN = "postgresql://neodesk_admin:$([uri]::EscapeDataString($pw))@127.0.0.1:5433/neodesk"
  Remove-Variable pw
  for ($i = 0; $i -lt $files.Count; $i += 60) { & $py -m app.terminal.nse_archive_puts @($files[$i..([Math]::Min($i + 59, $files.Count - 1))]) }
} finally { Remove-Item Env:NSE_ARCHIVE_WRITE_DSN -ErrorAction SilentlyContinue; Pop-Location }
