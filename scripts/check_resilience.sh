#!/usr/bin/env bash
# How long does the API serve 503s after postgres restarts?
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1

if ! docker info >/dev/null 2>&1; then
    echo "no docker access in this shell - run: newgrp docker" >&2
    exit 2
fi

echo "current /health:"; curl -sS --max-time 5 localhost:8090/health | head -c 400; echo
echo "restarting postgres; polling for up to 60s"
docker restart docpulse-postgres-1 || exit 2
t=0
while [ "$t" -lt 60 ]; do
    if curl -sS --max-time 5 localhost:8090/health 2>/dev/null | grep -q '"ok"[[:space:]]*:[[:space:]]*true'; then
        echo "API healthy again after ${t}s"; exit 0
    fi
    sleep 2; t=$((t + 2))
done
echo "still not healthy after 60s" >&2
exit 1
