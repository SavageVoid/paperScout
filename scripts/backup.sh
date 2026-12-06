#!/usr/bin/env bash
# backup.sh - dump the corpus database, record what is in the dump, keep the last N.
#
#   bash scripts/backup.sh
#
# Writes <dir>/docpulse_embed_<UTC>.dump (pg_dump -Fc) and a sidecar .meta with the
# row counts, model fingerprints, sha256 and size the dump was taken at. The
# restore drill (scripts/restore_drill.sh) checks a restored copy against that
# sidecar, so "a backup exists" can be upgraded to "a backup restores".
#
# Consistency: counts are read before and after pg_dump while holding the embed
# timer's lock. Rows only grow, and pg_dump reads one snapshot taken between the
# two counts, so equal counts mean the dump holds exactly those rows. If they
# differ (the DAG loaded mid-dump) the run fails rather than record a guess.
#
# Exit: 0 ok, 2 database unreachable or lock not acquired, 3 corpus changed
# during the dump, 4 pg_dump failed or wrote nothing.
#
# Environment:
#   DOCPULSE_BACKUP_DIR    default ~/docpulse-backups (same disk as the database:
#                          this protects against mistakes, not against the disk)
#   DOCPULSE_BACKUP_KEEP   dumps to keep, newest first (default 7)
#   DOCPULSE_BACKUP_DB     database to dump (default docpulse_embed)
#   DOCPULSE_BACKUP_STATUS status file (default logs/backup.status)
set -uo pipefail

cd "$(dirname -- "${BASH_SOURCE[0]}")/.." || exit 2
# shellcheck source=scripts/compose_env.sh
. scripts/compose_env.sh || exit 2
# shellcheck source=scripts/runs_lib.sh
. scripts/runs_lib.sh
STARTED=$(date +%s)

DIR=${DOCPULSE_BACKUP_DIR:-$HOME/docpulse-backups}
KEEP=${DOCPULSE_BACKUP_KEEP:-7}
DB=${DOCPULSE_BACKUP_DB:-docpulse_embed}
STATUS=${DOCPULSE_BACKUP_STATUS:-logs/backup.status}
LOG=${DOCPULSE_BACKUP_LOG:-logs/backup.log}
LOCK=${TMPDIR:-/tmp}/docpulse-embed.lock
mkdir -p "$DIR" "$(dirname -- "$LOG")" "$(dirname -- "$STATUS")" || exit 2

log() { printf '%s %s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$*" | tee -a "$LOG"; }

write_status() {
    local rc=$?
    printf '%s rc=%s\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')" "$rc" > "$STATUS.tmp" && mv -f "$STATUS.tmp" "$STATUS"
    # Ledger row, best effort: the backup's exit code never depends on it.
    record_run backup "$(date -u -d "@$STARTED" '+%Y%m%dT%H%M%SZ')" "$STARTED" \
        "$([ "$rc" -eq 0 ] && echo success || echo failed)" "$rc" "${papers:-}" \
        "{\"file\": \"$(basename -- "${base:-none}").dump\", \"bytes\": ${bytes:-null}}" >/dev/null 2>&1 \
        || log "warning: could not record the run in pipeline_runs"
    return "$rc"
}
trap write_status EXIT

# Same lock as embed_new.sh: the timer must not write vectors mid-dump. Wait, do
# not skip - a skipped backup is a silent one.
exec 9>"$LOCK" || exit 2
if ! flock -w 900 9; then
    log "error: could not take $LOCK within 15 min (embed run hung?)"
    exit 2
fi

psql_in() {  # psql_in <database> <sql>: one unaligned row
    docker compose exec -T postgres sh -c 'psql -X -U "$POSTGRES_USER" -d "$1" -Atc "$2"' _ "$1" "$2" 2>/dev/null
}

counts() {
    psql_in "$DB" "select (select count(*) from paper_meta) || ' ' || (select count(*) from paper_embeddings) || ' ' || coalesce((select string_agg(distinct model_fp, ',' order by model_fp) from paper_embeddings), '-')"
}

before=$(counts)
if [ -z "$before" ]; then
    log "error: could not read counts from $DB"
    exit 2
fi

stamp=$(date -u '+%Y%m%dT%H%M%SZ')
base="$DIR/${DB}_${stamp}"
if ! docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$1"' _ "$DB" > "$base.dump.tmp"; then
    log "error: pg_dump of $DB failed"
    rm -f "$base.dump.tmp"
    exit 4
fi
if [ ! -s "$base.dump.tmp" ]; then
    log "error: pg_dump of $DB wrote nothing"
    rm -f "$base.dump.tmp"
    exit 4
fi

after=$(counts)
if [ "$before" != "$after" ]; then
    log "error: $DB changed during the dump ($before -> $after); discarding it"
    rm -f "$base.dump.tmp"
    exit 3
fi

read -r papers vectors fps <<<"$after"
sha=$(sha256sum "$base.dump.tmp" | cut -d' ' -f1)
bytes=$(stat -c %s "$base.dump.tmp")
{
    echo "created=$stamp"
    echo "database=$DB"
    echo "papers=$papers"
    echo "vectors=$vectors"
    echo "model_fps=$fps"
    echo "sha256=$sha"
    echo "bytes=$bytes"
} > "$base.meta"
mv -f "$base.dump.tmp" "$base.dump"
log "ok: $(basename -- "$base.dump") papers=$papers vectors=$vectors bytes=$bytes"

# Retention: newest $KEEP dumps by name (names sort by time); only our own files.
mapfile -t old < <(ls -1 "$DIR"/"${DB}"_*.dump 2>/dev/null | sort -r | tail -n +"$((KEEP + 1))")
for f in "${old[@]}"; do
    rm -f -- "$f" "${f%.dump}.meta"
    log "pruned $(basename -- "$f")"
done
exit 0
