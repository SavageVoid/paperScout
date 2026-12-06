#!/usr/bin/env bash
# verify_docker.sh - prove the hardening actually took effect.
#
#   bash scripts/verify_docker.sh                 # checks only
#   bash scripts/verify_docker.sh --restart-test  # additionally restarts postgres
#
# Exit code 0 means every check passed. Anything else prints which check failed,
# so this can be wired into CI or run by hand after a compose edit.
set -uo pipefail

cd "$(dirname -- "${BASH_SOURCE[0]}")/.." || exit 2
# shellcheck source=scripts/compose_env.sh
. scripts/compose_env.sh || exit 2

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
    note "COMPOSE_FILE=$COMPOSE_FILE (from compose.env unless exported)"
fi

# Containers are found by compose service, not by generated name ("docpulse-postgres-1"),
# which changes with the project name or a scale.
cid() { docker compose ps -q "$1" 2>/dev/null | head -1; }
state_of() { docker inspect -f '{{.State.Status}}{{if .State.Health}}/{{.State.Health.Status}}{{end}}' "$1" 2>/dev/null; }

echo "== containers"
# The long-lived services; airflow-init and embedder are one-shot and exit by design.
LONG_LIVED="postgres objectstore airflow-scheduler airflow-webserver searchapi"
n_long=$(wc -w <<<"$LONG_LIVED")
running=$(docker compose ps --status running --services 2>/dev/null | grep -cxF -f <(tr ' ' '\n' <<<"$LONG_LIVED"))
[ "$running" -eq "$n_long" ] && ok "$running/$n_long long-lived services running" \
    || bad "only $running/$n_long long-lived services running ($LONG_LIVED) - 'docker compose up -d'"
for svc in postgres searchapi; do
    st=$(state_of "$(cid "$svc")")
    case "$st" in
        running/healthy) ok "$svc $st" ;;
        "")              bad "$svc not found" ;;
        *)               bad "$svc $st" ;;
    esac
done

echo "== healthcheck + privileges"
api=$(cid searchapi)
hc=$(docker inspect -f '{{if .Config.Healthcheck}}yes{{else}}no{{end}}' "$api" 2>/dev/null)
[ "$hc" = "yes" ] && ok "searchapi declares a healthcheck" || bad "searchapi has no healthcheck"
uid=$(docker exec "$api" id -u 2>/dev/null)
[ "${uid:-0}" != "0" ] && ok "searchapi runs as uid $uid (not root)" || bad "searchapi runs as root"

echo "== log rotation"
for svc in postgres searchapi airflow-scheduler; do
    max=$(docker inspect -f '{{index .HostConfig.LogConfig.Config "max-size"}}' "$(cid "$svc")" 2>/dev/null)
    [ -n "$max" ] && ok "$svc logs capped at $max" || bad "$svc logs uncapped (would grow without limit)"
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
    docker compose restart postgres >/dev/null 2>&1
    sleep 10
    st=$(state_of "$(cid postgres)")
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
