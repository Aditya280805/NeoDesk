# Put three NeoDesk shortcuts on the desktop: Start, Stop and Daily Update.
$desktop = [Environment]::GetFolderPath('Desktop')
$shell = New-Object -ComObject WScript.Shell
$powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$items = @(
    @{ Name = 'NeoDesk - Start'; Script = 'start-neodesk.ps1'; Icon = 'imageres.dll,101'; Tip = 'Start database, AI server, backend and open the website' },
    @{ Name = 'NeoDesk - Stop'; Script = 'stop-neodesk.ps1'; Icon = 'imageres.dll,100'; Tip = 'Stop the backend and database' },
    @{ Name = 'NeoDesk - Daily Update'; Script = 'daily-update.ps1'; Icon = 'imageres.dll,1027'; Tip = 'After market close: add today, drop data older than five years' }
)
foreach ($item in $items) {
    $link = $shell.CreateShortcut((Join-Path $desktop ($item.Name + '.lnk')))
    $link.TargetPath = $powershell
    $link.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $PSScriptRoot $item.Script) + '"'
    $link.WorkingDirectory = $PSScriptRoot
    $link.IconLocation = $item.Icon
    $link.Description = $item.Tip
    $link.Save()
    Write-Host "Created: $($item.Name)"
}
