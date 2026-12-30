# Once per PC: "Start Trading OS" and "Stop Trading OS" on the desktop and the start with Windows,
# all pointing at this checkout. Run it again after moving the folder.
#   powershell -ExecutionPolicy Bypass -File scripts\install_app.ps1

$icon = Join-Path (Split-Path $PSScriptRoot -Parent) "web\public\icons\trading-os.ico"
$shell = New-Object -ComObject WScript.Shell
function Set-Shortcut([string]$path, [string]$script, [string]$more, [string]$about) {
    $link = $shell.CreateShortcut($path)
    $link.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    $link.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$(Join-Path $PSScriptRoot $script)`" $more".Trim()
    $link.WorkingDirectory = Split-Path $PSScriptRoot -Parent
    $link.WindowStyle = 7  # minimized: no window in the way while it starts
    $link.IconLocation = "$icon,0"
    $link.Description = $about
    $link.Save()
    Write-Host "Set: $path"
}
$desktop = [Environment]::GetFolderPath("Desktop")
$startup = [Environment]::GetFolderPath("Startup")
Set-Shortcut (Join-Path $desktop "Start Trading OS.lnk") "start_app.ps1" "" "Open the Trading OS dashboard"
Set-Shortcut (Join-Path $desktop "Stop Trading OS.lnk") "stop_app.ps1" "" "Stop the Trading OS dashboard"
Set-Shortcut (Join-Path $startup "Trading OS (autostart).lnk") "start_app.ps1" "-Background" "Trading OS in the background"
