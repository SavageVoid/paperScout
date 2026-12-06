#!/usr/bin/env bash
# runs_sync.sh - copy run history into the pipeline_runs ledger. Idempotent.
#
#   bash scripts/runs_sync.sh
#
# Two sources already record every run; this script puts them in one table:
#   - Airflow's dag_run for arxiv_bronze_ingest, with the corpus size that the
#     check_meta gate published (XCom) and papers added since the previous
#     successful run;
#   - embedding_runs, the embedder's own ledger, with the cost-ledger column
#     est_seconds_saved = rows_skipped x seconds per embedded row.
# Rows are upserted on (job, run_key), so a run seen while "running" is updated
# when it finishes. The embed timer's no-op ticks are not runs and are not here.
set -uo pipefail

cd "$(dirname -- "${BASH_SOURCE[0]}")/.." || exit 2
# shellcheck source=scripts/compose_env.sh
. scripts/compose_env.sh || exit 2
# shellcheck source=scripts/runs_lib.sh
. scripts/runs_lib.sh

DAG_ID=${DOCPULSE_DAG_ID:-arxiv_bronze_ingest}

ensure_runs_table || { echo "runs_sync: could not create pipeline_runs" >&2; exit 2; }

# -- Airflow -> stage -> pipeline_runs --------------------------------------
dag_csv=$(docker compose exec -T postgres sh -c 'psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d airflow -c "
copy (
  select d.run_id, d.run_type, d.state, d.start_date, d.end_date,
         (select convert_from(x.value, '\''UTF8'\'')
            from xcom x
           where x.dag_id = d.dag_id and x.run_id = d.run_id
             and x.task_id = '\''check_meta'\'' and x.key = '\''papers'\'')
    from dag_run d
   where d.dag_id = '\''$1'\''
) to stdout with csv"' _ "$DAG_ID") || { echo "runs_sync: could not read airflow dag_run" >&2; exit 2; }

printf '%s\n' "$dag_csv" | runs_psql \
  -c "create temp table stage_dag (run_id text, run_type text, state text, started timestamptz, ended timestamptz, papers text)" \
  -c "\\copy stage_dag from pstdin with csv" \
  -c "
insert into pipeline_runs (job, run_key, run_type, started_at, finished_at, status,
                           papers_total, papers_added, seconds, detail)
select 'ingest_dag', run_id, run_type, started, ended,
       case state when 'success' then 'success' when 'failed' then 'failed' else state end,
       nullif(papers, '')::integer,
       nullif(papers, '')::integer
         - lag(nullif(papers, '')::integer) over (partition by (nullif(papers, '') is not null)
                                                  order by ended),
       extract(epoch from ended - started),
       jsonb_build_object('source', 'airflow.dag_run', 'dag_id', '$DAG_ID')
  from stage_dag
on conflict (job, run_key) do update
   set run_type = excluded.run_type, started_at = excluded.started_at,
       finished_at = excluded.finished_at, status = excluded.status,
       papers_total = excluded.papers_total, papers_added = excluded.papers_added,
       seconds = excluded.seconds, detail = excluded.detail, recorded_at = now()" \
  || { echo "runs_sync: could not upsert dag runs" >&2; exit 2; }

# -- embedding_runs -> pipeline_runs (same database) -------------------------
runs_psql -c "
with rate as (   -- seconds per embedded row, pooled per model over real builds
  select model_fp, sum(seconds) / nullif(sum(n_embedded), 0) as s_per_row
    from embedding_runs
   where not dry_run and n_embedded >= 100 and seconds is not null
   group by model_fp
)
insert into pipeline_runs (job, run_key, run_type, started_at, finished_at, status,
                           rows_embedded, rows_skipped, rows_failed, seconds,
                           est_seconds_saved, detail)
select 'embed', e.run_id, 'build', e.started_at, e.finished_at, e.status,
       e.n_embedded, e.n_skipped, e.n_failed, e.seconds,
       round((e.n_skipped * coalesce(
                 case when e.n_embedded >= 100 then e.seconds / e.n_embedded end,
                 r.s_per_row))::numeric, 1)::double precision,
       jsonb_build_object('source', 'embedding_runs', 'model_fp', e.model_fp,
                          'n_planned', e.n_planned, 'chars_total', e.chars_total)
  from embedding_runs e left join rate r using (model_fp)
 where not e.dry_run
on conflict (job, run_key) do update
   set finished_at = excluded.finished_at, status = excluded.status,
       rows_embedded = excluded.rows_embedded, rows_skipped = excluded.rows_skipped,
       rows_failed = excluded.rows_failed, seconds = excluded.seconds,
       est_seconds_saved = excluded.est_seconds_saved, detail = excluded.detail,
       recorded_at = now()" \
  || { echo "runs_sync: could not upsert embedding runs" >&2; exit 2; }

runs_psql -At -c "select job || '=' || count(*) from pipeline_runs group by job order by job" | tr '\n' ' '
echo
