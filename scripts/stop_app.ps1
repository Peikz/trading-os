# "Stop Trading OS": first what keeps the dashboard running, then the dashboard itself. Tailscale
# listens on the same port for the phone and is left alone.
param([int]$Port = 8600)

Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" |
    Where-Object { $_.CommandLine -match "run_dashboard\.ps1`"?\s+-Port\s+$Port\b" } |
    ForEach-Object { taskkill /PID $_.ProcessId /T /F 2>&1 | Out-Null }
Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='uv.exe'" |
    Where-Object { $_.CommandLine -match "api\.serve\s+--port\s+$Port\b" } |
    ForEach-Object { taskkill /PID $_.ProcessId /T /F 2>&1 | Out-Null }

$left = Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match "api\.serve\s+--port\s+$Port\b" }
if ($left) { Write-Host "Trading OS is still running."; exit 1 }
Write-Host "Trading OS is stopped."
