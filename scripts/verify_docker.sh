#!/usr/bin/env bash
# verify_docker.sh - prove the hardening actually took effect.
#
#   bash scripts/verify_docker.sh                 # checks only
#   bash scripts/verify_docker.sh --restart-test  # additionally restarts postgres
#
# Exit code 0 means every check passed. Anything else prints which check failed,
# so this can be wired into CI or run by hand after a compose edit.
set -uo pipefail

export COMPOSE_FILE=${COMPOSE_FILE:-docker-compose.yml:docker/compose/docker-compose.day3.yml:docker/compose/docker-compose.day4.yml}

RESTART_TEST=0
[ "${1:-}" = "--restart-test" ] && RESTART_TEST=1

pass=0
fail=0
ok()   { printf '  \033[32mPASS\033[0m  %s\n' "$*"; pass=$((pass + 1)); }
bad()  { printf '  \033[31mFAIL\033[0m  %s\n' "$*"; fail=$((fail + 1)); }
note() { printf '        %s\n' "$*"; }

echo "== compose"
if docker compose config -q 2>/dev/null; then
    ok "compose config parses (3 files)"
else
    bad "compose config is invalid"
fi
n_services=$(docker compose config --services 2>/dev/null | wc -l)
if [ "$n_services" -ge 7 ]; then
    ok "$n_services services visible (expect >=7: base+day3+day4)"
else
    bad "only $n_services services - COMPOSE_FILE is probably not picking up day3/day4"
    note "export COMPOSE_FILE=docker-compose.yml:docker/compose/docker-compose.day3.yml:docker/compose/docker-compose.day4.yml"
fi

echo "== containers"
running=$(docker ps --format '{{.Names}}' 2>/dev/null | wc -l)
[ "$running" -ge 6 ] && ok "$running containers running" || bad "only $running containers running - 'docker compose up -d'"
for c in docpulse-postgres-1 docpulse-searchapi-1; do
    st=$(docker inspect -f '{{.State.Status}}{{if .State.Health}}/{{.State.Health.Status}}{{end}}' "$c" 2>/dev/null)
    case "$st" in
        running/healthy) ok "$c $st" ;;
        "")              bad "$c not found" ;;
        *)               bad "$c $st" ;;
    esac
done

echo "== healthcheck + privileges"
hc=$(docker inspect -f '{{if .Config.Healthcheck}}yes{{else}}no{{end}}' docpulse-searchapi-1 2>/dev/null)
[ "$hc" = "yes" ] && ok "searchapi declares a healthcheck" || bad "searchapi has no healthcheck"
uid=$(docker exec docpulse-searchapi-1 id -u 2>/dev/null)
[ "${uid:-0}" != "0" ] && ok "searchapi runs as uid $uid (not root)" || bad "searchapi runs as root"

echo "== log rotation"
for c in docpulse-postgres-1 docpulse-searchapi-1 docpulse-airflow-scheduler-1; do
    max=$(docker inspect -f '{{index .HostConfig.LogConfig.Config "max-size"}}' "$c" 2>/dev/null)
    [ -n "$max" ] && ok "$c logs capped at $max" || bad "$c logs uncapped (would grow without limit)"
done

echo "== api"
body=$(curl -sS --max-time 10 localhost:8090/health 2>/dev/null)
if printf '%s' "$body" | grep -q '"ok"[[:space:]]*:[[:space:]]*true'; then
    vecs=$(printf '%s' "$body" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("n_vectors"))' 2>/dev/null)
    ok "/health ok, n_vectors=$vecs"
else
    bad "/health did not report ok"
fi
hits=$(curl -sS --max-time 20 'localhost:8090/search?q=graph+neural+networks&mode=vector&limit=3' 2>/dev/null \
        | python3 -c 'import json,sys; print(len(json.load(sys.stdin).get("results", [])))' 2>/dev/null)
[ "${hits:-0}" -gt 0 ] && ok "vector search returns $hits results" || bad "vector search returned nothing"

if [ "$RESTART_TEST" -eq 1 ]; then
    echo "== dependency ordering (the point of depends_on)"
    note "restarting postgres; the API should come back on its own"
    docker restart docpulse-postgres-1 >/dev/null 2>&1
    sleep 10
    st=$(docker inspect -f '{{.State.Status}}{{if .State.Health}}/{{.State.Health.Status}}{{end}}' docpulse-postgres-1 2>/dev/null)
    [ "$st" = "running/healthy" ] && ok "postgres came back $st" || bad "postgres $st"
    if curl -sS --max-time 10 localhost:8090/health 2>/dev/null | grep -q '"ok"[[:space:]]*:[[:space:]]*true'; then
        ok "API recovered without intervention"
    else
        bad "API did not recover - check its depends_on / start_period"
    fi
fi

echo
printf '  %d passed, %d failed\n' "$pass" "$fail"
[ "$fail" -eq 0 ]
