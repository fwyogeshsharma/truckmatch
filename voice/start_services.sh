#!/usr/bin/env bash
# Start the ears (IndicConformer) and mouth (indic-tiny on the laptop) services in Docker, on localhost only.
# Usage: bash voice/start_services.sh        Stop: bash voice/start_services.sh stop
D="${DOCKER:-/c/Program Files/Docker/Docker/resources/bin/docker.exe}"
"$D" rm -f tm-ears tm-mouth >/dev/null 2>&1
[ "$1" = "stop" ] && { echo "stopped"; exit 0; }
export MSYS_NO_PATHCONV=1
"$D" run -d --name tm-ears -p 127.0.0.1:8701:8701 -e EARS_DECODER="${EARS_DECODER:-rnnt}" \
  -v 'D:\truckmatch\voice\services:/svc:ro' -v 'D:\stt-models:/models:ro' tm-nemo python /svc/ears_server.py
"$D" run -d --name tm-mouth -p 127.0.0.1:8702:8702 -e MOUTH_ENGINE=tiny \
  -v 'D:\truckmatch\voice\services:/svc:ro' -v 'D:\tts-models:/tts:ro' tm-maya python /svc/mouth_server.py
echo "waiting for ears and mouth to load..."
for i in $(seq 1 90); do
  e=$(curl -s localhost:8701/health); m=$(curl -s localhost:8702/health)
  [ -n "$e" ] && [ -n "$m" ] && { echo "ready: ears $e | mouth $m"; exit 0; }
  sleep 2
done
echo "not ready after 3 min; see: docker logs tm-ears / docker logs tm-mouth"; exit 1
