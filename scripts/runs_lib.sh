# shellcheck shell=bash
# Sourced, not run: the pipeline_runs ledger in docpulse_embed.
#
# One row per run of every job that changes or protects the corpus:
#   ingest_dag     Airflow runs of arxiv_bronze_ingest   (synced by runs_sync.sh)
#   embed          embedder builds, from embedding_runs  (synced by runs_sync.sh)
#   backup         scripts/backup.sh                     (recorded directly)
#   restore_drill  scripts/restore_drill.sh              (recorded directly)
#   gold           scripts/gold_build.sh                 (recorded directly)
#
# Callers must have sourced scripts/compose_env.sh. Recording is best effort: a
# job's own exit code never depends on whether its ledger row was written.

RUNS_DB=${DOCPULSE_RUNS_DB:-docpulse_embed}

runs_psql() {  # runs_psql <psql args...>, against the ledger database
    docker compose exec -T postgres sh -c 'db=$1; shift; exec psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$db" "$@"' _ "$RUNS_DB" "$@"
}

ensure_runs_table() {
    runs_psql -c "
set client_min_messages = warning;
create table if not exists pipeline_runs (
    job               text        not null,
    run_key           text        not null,
    run_type          text,
    started_at        timestamptz,
    finished_at       timestamptz,
    status            text        not null,
    papers_total      integer,
    papers_added      integer,
    rows_embedded     integer,
    rows_skipped      integer,
    rows_failed       integer,
    seconds           double precision,
    est_seconds_saved double precision,
    detail            jsonb,
    recorded_at       timestamptz not null default now(),
    primary key (job, run_key)
);
comment on table pipeline_runs is
  'One row per run of ingest_dag, embed, backup and restore_drill. Written by scripts/runs_sync.sh and scripts/runs_lib.sh; see scripts/success_rate.sh.';
comment on column pipeline_runs.est_seconds_saved is
  'embed only: rows_skipped x seconds per embedded row (this run''s rate when it embedded >= 100 rows, else the model''s pooled rate)';"
}

record_run() {  # record_run <job> <run_key> <started_epoch> <status> <rc> <papers_total|''> <detail-json>
    local job="$1" key="$2" started="$3" status="$4" rc="$5" papers="${6:-}" detail="${7:-}"
    [ -n "$detail" ] || detail='{}'
    ensure_runs_table >/dev/null 2>&1 || return 1
    runs_psql -v job="$job" -v key="$key" -v started="$started" -v status="$status" \
              -v rc="$rc" -v papers="${papers:-}" -v detail="$detail" <<'SQL'
insert into pipeline_runs (job, run_key, run_type, started_at, finished_at, status,
                           papers_total, seconds, detail)
values (:'job', :'key', 'cron', to_timestamp(:'started'::bigint), now(), :'status',
        nullif(:'papers', '')::integer,
        extract(epoch from now() - to_timestamp(:'started'::bigint)),
        :'detail'::jsonb || jsonb_build_object('rc', :'rc'::integer))
on conflict (job, run_key) do update
   set finished_at = excluded.finished_at, status = excluded.status,
       papers_total = excluded.papers_total, seconds = excluded.seconds,
       detail = excluded.detail, recorded_at = now();
SQL
}
