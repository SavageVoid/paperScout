#!/usr/bin/env bash
#
# Rebuild and test the dbt gold layer (`make gold`), for cron.
#
#   ./scripts/gold_build.sh             # dbt build: seeds, 4 models, their tests
#
# Gold tables are derived from paper_meta / paper_embeddings / pipeline_runs and are
# only as fresh as their last build; run this after the day's ingest and embedding,
# e.g. 30 4 * * * (the DAG runs at 02:00 UTC, embedding every 30 min, backup 02:40).
# It reads, never writes, the corpus, so it takes its own lock, not the embed lock:
# Postgres MVCC gives it a consistent snapshot while vectors are being written.
#
# Exit codes: 0 built and every dbt test passed, 1 dbt failed (a model or a test),
# 2 setup failed (compose env, lock). Each run past the lock writes one line to
# DOCPULSE_GOLD_STATUS (default logs/gold_build.status): "<utc> rc=<code>", and one
# row to pipeline_runs as job "gold" (best effort).
#
# Designed for cron: no aliases, no interactive prompts, one run at a time.

set -uo pipefail

REPO_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$REPO_ROOT" || exit 2

# shellcheck source=scripts/compose_env.sh
. scripts/compose_env.sh || exit 2
# shellcheck source=scripts/runs_lib.sh
. scripts/runs_lib.sh
STARTED=$(date +%s)

LOG=${DOCPULSE_GOLD_LOG:-$REPO_ROOT/logs/gold_build.log}
STATUS=${DOCPULSE_GOLD_STATUS:-$REPO_ROOT/logs/gold_build.status}
LOCK=${TMPDIR:-/tmp}/docpulse-gold.lock
mkdir -p "$(dirname -- "$LOG")" "$(dirname -- "$STATUS")" || exit 2

log() { printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*" | tee -a "$LOG"; }

exec 9>"$LOCK" || exit 2
if ! flock -n 9; then
    log "skip: another gold build holds $LOCK"
    exit 0
fi

write_status() {
    local rc=$?
    printf '%s rc=%s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$rc" > "$STATUS.tmp" && mv -f "$STATUS.tmp" "$STATUS"
    record_run gold "$(date -u -d "@$STARTED" '+%Y%m%dT%H%M%SZ')" "$STARTED" \
        "$([ "$rc" -eq 0 ] && echo success || echo failed)" "$rc" "" \
        "{\"pass\": ${pass:-null}, \"error\": ${errors:-null}}" >/dev/null 2>&1 \
        || log "warning: could not record the run in pipeline_runs"
    return "$rc"
}
trap write_status EXIT

log "start: dbt build"
out=$(docker compose --profile gold run --rm -T dbt build 2>&1)
rc=$?
printf '%s\n' "$out" >> "$LOG"
# dbt's last line: "Done. PASS=21 WARN=0 ERROR=0 SKIP=0 ..."
summary=$(printf '%s\n' "$out" | sed 's/\x1b\[[0-9;]*m//g' | grep -o 'PASS=[0-9]* WARN=[0-9]* ERROR=[0-9]*' | tail -1)
pass=$(printf '%s' "$summary" | sed -n 's/.*PASS=\([0-9]*\).*/\1/p')
errors=$(printf '%s' "$summary" | sed -n 's/.*ERROR=\([0-9]*\).*/\1/p')
if [ "$rc" -ne 0 ] || [ -z "$summary" ] || [ "${errors:-1}" != 0 ]; then
    log "error: dbt build failed (rc=$rc, ${summary:-no summary line})"
    exit 1
fi
log "ok: $summary"
exit 0
