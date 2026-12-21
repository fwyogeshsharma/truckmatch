# TruckMatch ALWAYS-ON SIM test: the agent picks up every call on the phone linked in Phone Link, by itself.
# Start:  powershell -ExecutionPolicy Bypass -File voice\run_sim_watch.ps1
# Stop:   close this window (or Ctrl+C).   Reports: logs\calls\<date>\<call_id>\trace.md   Log: logs\sim_watch_last.log
# WARNING: while this window is open, EVERY call on that phone is answered by the agent.
chcp 65001 > $null
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$host.UI.RawUI.WindowTitle = "TruckMatch ALWAYS-ON agent (answers every call)"
Set-Location (Split-Path $PSScriptRoot -Parent)
$env:PYTHONIOENCODING = "utf-8"

$ok = $true
foreach ($u in "http://127.0.0.1:8701/health", "http://127.0.0.1:8702/health") {
    try { Invoke-WebRequest $u -UseBasicParsing -TimeoutSec 3 | Out-Null } catch { $ok = $false }
}
if (-not $ok) {
    Write-Host "Ears/mouth are not running. Start them first (Git Bash):  bash voice/start_services.sh" -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

# The watcher itself loops over calls; this outer loop only restarts it if it ever crashes.
while ($true) {
    & .venv\Scripts\python.exe -X utf8 -X faulthandler -m voice.agent.sim_watch @args
    if ($LASTEXITCODE -eq 0) { break }
    Write-Host "Watcher stopped unexpectedly (see logs\sim_watch_last.log). Restarting in 5 s..." -ForegroundColor Yellow
    Start-Sleep 5
}
