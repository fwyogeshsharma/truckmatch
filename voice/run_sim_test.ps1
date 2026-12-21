# TruckMatch SIM call test: the agent answers calls on the phone linked in Phone Link.
# Start:  right-click > Run with PowerShell   (or:  powershell -ExecutionPolicy Bypass -File voice\run_sim_test.ps1)
# Stop:   close this window.   Reports: logs\calls\<date>\<call_id>\trace.md   Log: logs\sim_call_last.log
chcp 65001 > $null
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$host.UI.RawUI.WindowTitle = "TruckMatch SIM test (stays ready)"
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

while ($true) {
    & .venv\Scripts\python.exe -X utf8 -m voice.agent.sim_call
    Write-Host ""
    Write-Host "=== Ready for the next call (close this window to stop) ===" -ForegroundColor Green
    Start-Sleep 3
}
