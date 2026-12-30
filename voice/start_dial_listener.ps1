# Start the call listener hidden, so there is no window to close by accident. "call <number>" in the app chat then
# opens the visible agent window by itself.
# Start (also after a git pull or a restart of the laptop):
#   powershell -ExecutionPolicy Bypass -File voice\start_dial_listener.ps1
# Stop:
#   powershell -ExecutionPolicy Bypass -File voice\start_dial_listener.ps1 -Stop
# Needs the ears and mouth services (bash voice/start_services.sh).   Log: logs\dial_watch_last.log
param([string]$Backend = "http://192.168.1.7:8010", [string]$Ollama = "http://192.168.1.7:11434", [switch]$NoModel, [switch]$Stop)
$root = Split-Path $PSScriptRoot -Parent
$log = Join-Path $root "logs\dial_watch_last.log"

# Only the listener: an agent window that is on a call has --number and is left alone.
Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match 'voice\.agent\.dial_watch' -and $_.CommandLine -notmatch '--number' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
if ($Stop) { "Listener stopped."; exit 0 }

$env:PYTHONIOENCODING = "utf-8"
if ($NoModel) { $env:TRUCKMATCH_LLM = "off" } else { $env:TRUCKMATCH_LLM = "ollama"; $env:OLLAMA_URL = $Ollama }
$t0 = Get-Date
$p = Start-Process (Join-Path $root ".venv\Scripts\python.exe") -PassThru -WindowStyle Hidden -WorkingDirectory $root `
    -ArgumentList "-X", "utf8", "-m", "voice.agent.dial_watch", "--backend", $Backend `
    -RedirectStandardError (Join-Path $root "logs\dial_watch_err.log") `   # a crash leaves its reason here
    -RedirectStandardOutput (Join-Path $root "logs\dial_watch_out.log")    # (both, or it stays tied to this window)
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Milliseconds 500
    if ($p.HasExited) { break }
    if ((Test-Path $log) -and (Get-Item $log).LastWriteTime -gt $t0 -and
        (Get-Content $log -Tail 5 -Encoding utf8 | Select-String "READY: type" -Quiet)) {
        "READY (hidden). Type  call <number>  in the app chat; the agent window opens by itself."; exit 0
    }
}
"Listener did not start. Check that the ears/mouth services run and that $Backend answers. Log: $log"
exit 1
