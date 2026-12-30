# Keep the dashboard running in the background (Emil, 30 Dec 2026): no window, and it starts again
# when it stops or no longer answers. "Start Trading OS" and the Windows start-up run this;
# "Stop Trading OS" (scripts\stop_app.ps1) ends it. What it did is in ~\.trading-os\dashboard.log.
param([int]$Port = 8600)

$start = Join-Path $PSScriptRoot "start_web.ps1"
$folder = Join-Path $env:USERPROFILE ".trading-os"
New-Item -ItemType Directory -Force $folder | Out-Null
$log = Join-Path $folder "dashboard-$Port.log"

$first = $false
$one = New-Object System.Threading.Mutex($true, "TradingOS-dashboard-$Port", [ref]$first)
if (-not $first) { exit 0 }  # it is being kept running already

function Write-Line([string]$text) {
    if ((Test-Path $log) -and (Get-Item $log).Length -gt 1MB) { Move-Item -Force $log "$log.old" }
    Add-Content -Path $log -Encoding utf8 -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $text"
}
function Test-Answer {
    try { (Invoke-WebRequest "http://127.0.0.1:$Port/api/health" -UseBasicParsing -TimeoutSec 10).StatusCode -eq 200 }
    catch { $false }
}

$wait = 5
while ($true) {
    if (Test-Answer) {  # someone else runs it (a terminal): look again in a minute
        Start-Sleep -Seconds 60
        continue
    }
    Write-Line "Starting on port $Port"
    $began = Get-Date
    $server = Start-Process powershell -PassThru -WindowStyle Hidden -ArgumentList @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "& '$start' -Port $Port *>> '$log.server'; exit `$LASTEXITCODE"
    )
    $null = $server.Handle  # else the exit code is lost
    $answered = $false
    $missed = 0
    while (-not $server.WaitForExit(15000)) {
        if (Test-Answer) {
            if (-not $answered) { Write-Line "It answers" }
            $answered = $true
            $missed = 0
        } elseif ($answered) {
            $missed++
        }
        # Eight misses are about three minutes; the first start may build the app, so it gets 15
        $late = -not $answered -and ((Get-Date) - $began).TotalMinutes -gt 15
        if ($missed -ge 8 -or $late) {
            Write-Line "It no longer answers: stopping it"
            taskkill /PID $server.Id /T /F 2>&1 | Out-Null
        }
    }
    Write-Line "It stopped (code $($server.ExitCode))"
    if ((Test-Path "$log.server") -and (Get-Item "$log.server").Length -gt 1MB) {
        Move-Item -Force "$log.server" "$log.server.old"
    }
    # Up for ten minutes: start again at once. Failing at once: wait longer each time, up to 5 minutes
    if (((Get-Date) - $began).TotalMinutes -ge 10) { $wait = 5 } else { $wait = [Math]::Min($wait * 2, 300) }
    Start-Sleep -Seconds $wait
}
