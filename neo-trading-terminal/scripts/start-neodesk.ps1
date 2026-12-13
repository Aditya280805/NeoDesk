# Start the archive database, Ollama and the backend on port 8001, each only if not already running.
$fno = "$env:LOCALAPPDATA\NeoDesk\FnoPhase1"
if (-not (Get-NetTCPConnection -LocalPort 5433 -State Listen -ErrorAction SilentlyContinue)) {
  & "$fno\native\bin\pg_ctl.exe" -D "$fno\pgdata" -l "$fno\postgres.log" -o "-p 5433" -w start
}
if (-not (Get-NetTCPConnection -LocalPort 11434 -State Listen -ErrorAction SilentlyContinue)) {
  Start-Process -WindowStyle Hidden "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" serve
}
if (-not (Get-NetTCPConnection -LocalPort 8001 -State Listen -ErrorAction SilentlyContinue)) {
  $backend = Join-Path $PSScriptRoot '..\backend'
  Start-Process -WindowStyle Minimized -WorkingDirectory $backend "$backend\.venv\Scripts\python.exe" '-m uvicorn app.main:app --host 127.0.0.1 --port 8001'
}
'NeoDesk: archive 5433, Ollama 11434, backend http://127.0.0.1:8001'
