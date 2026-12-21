#!/usr/bin/env bash
# Run this Mac as the TruckMatch server for other machines on the same network (trusted networks only:
# neither Ollama nor most backend endpoints ask for a password).
# Usage: bash start_mac_server.sh          Stop: bash start_mac_server.sh stop
cd "$(dirname "$0")" || exit 1
mkdir -p logs

stop() {
  for f in logs/backend.pid logs/frontend.pid; do
    [ -f "$f" ] && kill "$(cat "$f")" 2>/dev/null
    rm -f "$f"
  done
}
restart_ollama() {
  pkill -f "Ollama.app/Contents" ; sleep 3     # app and its server; "quit app" leaves them running
  open -a Ollama
  for i in $(seq 1 60); do curl -s localhost:11434/api/version >/dev/null && return; sleep 2; done
}

if [ "$1" = "stop" ]; then
  stop; launchctl unsetenv OLLAMA_HOST; restart_ollama
  echo "stopped; Ollama is private to this Mac again"; exit 0
fi

IP=$(ipconfig getifaddr en0) || { echo "not connected to Wi-Fi"; exit 1; }
stop
launchctl setenv OLLAMA_HOST 0.0.0.0
restart_ollama

# caffeinate keeps the Mac from idle-sleeping while the backend runs
env -u WA_TOKEN -u WA_PHONE_ID TRUCKMATCH_LLM=ollama CORS_ORIGINS="http://$IP:5173" \
  nohup caffeinate -i .venv/bin/python -m uvicorn truckmatch.api:app --host 0.0.0.0 --port 8010 > logs/backend.log 2>&1 &
echo $! > logs/backend.pid
cd frontend || exit 1
VITE_API_URL="http://$IP:8010" nohup node_modules/.bin/vite --host 0.0.0.0 --port 5173 --strictPort > ../logs/frontend.log 2>&1 &
echo $! > ../logs/frontend.pid

echo "App:     http://$IP:5173"
echo "Backend: http://$IP:8010/docs"
lsof -nP -iTCP:11434 -sTCP:LISTEN | grep -qF '*:11434' && echo "Qwen:    http://$IP:11434" \
  || echo "WARNING: Ollama is not open to the network; turn on 'Expose Ollama to the network' in its settings"
