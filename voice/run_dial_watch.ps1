# TruckMatch call listener: "call <number>" in the app chat opens the agent window for that number only.
# Start:  powershell -ExecutionPolicy Bypass -File voice\run_dial_watch.ps1 --backend http://<server ip>:8010
# Stop:   close this window (or Ctrl+C).   Log: logs\dial_watch_last.log
chcp 65001 > $null
[Console]::OutputEncoding = [Text.Encoding]::UTF8
Set-Location (Split-Path $PSScriptRoot -Parent)
$env:PYTHONIOENCODING = "utf-8"

& .venv\Scripts\python.exe -X utf8 -m voice.agent.dial_watch @args
if ($LASTEXITCODE -ne 0) { Read-Host "Listener stopped (see logs\dial_watch_last.log). Press Enter to close" }
