# Superseded by daily-update.ps1, which also loads stocks and calls and keeps a rolling five-year window.
& (Join-Path $PSScriptRoot 'daily-update.ps1') -NoPause
exit $LASTEXITCODE
