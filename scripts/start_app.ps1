# "Start Trading OS" on the desktop: the dashboard in its own window, started first when it is not
# running. -Background (the Windows start-up): only start it. -Restart: after an update.
param([int]$Port = 8600, [switch]$Background, [switch]$Restart)

function Test-Answer {
    try { (Invoke-WebRequest "http://127.0.0.1:$Port/api/health" -UseBasicParsing -TimeoutSec 3).StatusCode -eq 200 }
    catch { $false }
}

if ($Restart) { & (Join-Path $PSScriptRoot "stop_app.ps1") -Port $Port }

# Always: it ends by itself when one runs already
Start-Process powershell -WindowStyle Hidden -WorkingDirectory (Split-Path $PSScriptRoot -Parent) -ArgumentList @(
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$(Join-Path $PSScriptRoot 'run_dashboard.ps1')`"", "-Port", "$Port"
)

# The phone's link (Tailscale) points at it
$tailscale = "C:\Program Files\Tailscale\tailscale.exe"
if ($Port -eq 8600 -and (Test-Path $tailscale)) { & $tailscale serve --bg --http=80 8600 2>&1 | Out-Null }
if ($Background) { exit 0 }

$until = (Get-Date).AddMinutes(4)
while (-not (Test-Answer) -and (Get-Date) -lt $until) { Start-Sleep -Milliseconds 500 }

$url = "http://localhost:$Port"
if (-not (Test-Answer)) {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show("The dashboard did not start within 4 minutes. What went wrong is in $env:USERPROFILE\.trading-os", "Trading OS") | Out-Null
    exit 1
}
# Your own browser without its bars, so that the settings kept there stay the same
$choice = (Get-ItemProperty "HKCU:\Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice" -ErrorAction SilentlyContinue).ProgId
$name = if ($choice -like "MSEdge*") { "msedge.exe" } elseif ($choice -like "Chrome*") { "chrome.exe" } else { $null }
$browser = if ($name) { (Get-ItemProperty "HKLM:\Software\Microsoft\Windows\CurrentVersion\App Paths\$name" -ErrorAction SilentlyContinue).'(default)' }
if ($browser) { Start-Process $browser "--app=$url" } else { Start-Process $url }
