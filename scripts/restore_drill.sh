#!/usr/bin/env bash
# restore_drill.sh - prove the newest backup restores, not just that it exists.
#
#   bash scripts/restore_drill.sh            # newest dump in the backup dir
#   bash scripts/restore_drill.sh FILE.dump  # a specific one
#
# Verifies the dump's sha256 against its .meta sidecar, restores it into a scratch
# database, and checks the restored copy against the sidecar: paper and vector
# counts, the set of model fingerprints, and that a nearest-neighbour query over
# the restored vectors finds a paper as its own nearest neighbour. Prints
# `papers=N vectors=N` from the restored copy and drops the scratch database.
#
# Exit: 0 drill passed, 1 restored copy disagrees with the sidecar, 2 setup
# problem (no dump, no sidecar, database unreachable), 3 checksum mismatch,
# 4 pg_restore failed.
#
# Environment:
#   DOCPULSE_BACKUP_DIR    default ~/docpulse-backups
#   DOCPULSE_DRILL_DB      scratch database (default docpulse_restore_drill)
#   DOCPULSE_DRILL_STATUS  status file (default logs/restore_drill.status)
set -uo pipefail

cd "$(dirname -- "${BASH_SOURCE[0]}")/.." || exit 2
# shellcheck source=scripts/compose_env.sh
. scripts/compose_env.sh || exit 2
# shellcheck source=scripts/runs_lib.sh
. scripts/runs_lib.sh
STARTED=$(date +%s)

DIR=${DOCPULSE_BACKUP_DIR:-$HOME/docpulse-backups}
SCRATCH=${DOCPULSE_DRILL_DB:-docpulse_restore_drill}
STATUS=${DOCPULSE_DRILL_STATUS:-logs/restore_drill.status}
LOG=${DOCPULSE_DRILL_LOG:-logs/restore_drill.log}
mkdir -p "$(dirname -- "$LOG")" "$(dirname -- "$STATUS")" || exit 2

# The scratch database is dropped and recreated: refuse any name that could be real.
case "$SCRATCH" in
    *drill*) ;;
    *) echo "refusing scratch database '$SCRATCH': its name must contain 'drill'" >&2; exit 2 ;;
esac

log() { printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*" | tee -a "$LOG"; }

admin() {  # admin <sql>, run against the maintenance database
    docker compose exec -T postgres sh -c 'psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -qAtc "$1"' _ "$1"
}
in_scratch() {  # in_scratch <sql>: one unaligned row
    docker compose exec -T postgres sh -c 'psql -X -U "$POSTGRES_USER" -d "$1" -Atc "$2"' _ "$SCRATCH" "$1" 2>/dev/null
}
drop_scratch() { admin "drop database if exists $SCRATCH with (force)" >/dev/null 2>&1; }

finish() {
    local rc=$?
    drop_scratch
    printf '%s rc=%s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$rc" > "$STATUS.tmp" && mv -f "$STATUS.tmp" "$STATUS"
    # Ledger row, best effort: the drill's exit code never depends on it.
    record_run restore_drill "$(date -u -d "@$STARTED" '+%Y%m%dT%H%M%SZ')" "$STARTED" \
        "$([ "$rc" -eq 0 ] && echo success || echo failed)" "$rc" "${papers:-}" \
        "{\"dump\": \"$(basename -- "${dump:-none}")\", \"restore_seconds\": ${took:-null}}" >/dev/null 2>&1 \
        || log "warning: could not record the run in pipeline_runs"
    return "$rc"
}
trap finish EXIT

dump=${1:-$(ls -1 "$DIR"/*.dump 2>/dev/null | sort | tail -1)}
if [ -z "$dump" ] || [ ! -f "$dump" ]; then
    log "error: no dump found in $DIR"
    exit 2
fi
meta="${dump%.dump}.meta"
if [ ! -f "$meta" ]; then
    log "error: $(basename -- "$dump") has no sidecar $(basename -- "$meta")"
    exit 2
fi
want() { grep -E "^$1=" "$meta" | tail -1 | cut -d= -f2-; }

sha=$(sha256sum "$dump" | cut -d' ' -f1)
if [ "$sha" != "$(want sha256)" ]; then
    log "error: $(basename -- "$dump") sha256 $sha does not match its sidecar"
    exit 3
fi

drop_scratch
if ! admin "create database $SCRATCH" >/dev/null; then
    log "error: could not create $SCRATCH"
    exit 2
fi
started=$(date +%s)
if ! docker compose exec -T postgres sh -c \
        'pg_restore -U "$POSTGRES_USER" --no-owner --exit-on-error -d "$1"' _ "$SCRATCH" < "$dump"; then
    log "error: pg_restore of $(basename -- "$dump") failed"
    exit 4
fi
took=$(( $(date +%s) - started ))

papers=$(in_scratch "select count(*) from paper_meta")
vectors=$(in_scratch "select count(*) from paper_embeddings")
fps=$(in_scratch "select coalesce(string_agg(distinct model_fp, ',' order by model_fp), '-') from paper_embeddings")
# pgvector works on the restored rows: a paper is its own nearest neighbour.
probe=$(in_scratch "select (select paper_id from paper_embeddings order by paper_id limit 1) = (select paper_id from paper_embeddings order by embedding <=> (select embedding from paper_embeddings order by paper_id limit 1) limit 1)")

echo "papers=$papers vectors=$vectors"
fail=0
check() {  # check <name> <restored> <expected>
    if [ "$2" = "$3" ]; then log "  pass $1: $2"; else log "  FAIL $1: restored $2, sidecar $3"; fail=1; fi
}
log "drill $(basename -- "$dump") restored in ${took}s into $SCRATCH"
check papers "$papers" "$(want papers)"
check vectors "$vectors" "$(want vectors)"
check model_fps "$fps" "$(want model_fps)"
check nearest_neighbour "$probe" "t"

if [ "$fail" -ne 0 ]; then
    log "drill FAILED"
    exit 1
fi
log "drill passed: papers=$papers vectors=$vectors"
exit 0
