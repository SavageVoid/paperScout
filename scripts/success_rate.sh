#!/usr/bin/env bash
# success_rate.sh - success rate per job from pipeline_runs, always with its window.
#
#   bash scripts/success_rate.sh                    # all time and last 30 days
#   bash scripts/success_rate.sh --since 2026-12-06 # plus a window of your choosing
#   bash scripts/success_rate.sh --sync             # run runs_sync.sh first
#
# A rate without its window and denominator is not a claim: "88 %" over a window
# that starts after a bug was fixed and "88 %" over all time are different
# statements. Every line says which runs it counts. Only finished runs count
# (success or failed); a running DAG is neither. For ingest_dag only *scheduled*
# runs count, because manual and backfill runs were started by a person who was
# already watching.
#
# The query is printed with --sql so the number can be reproduced by hand.
set -uo pipefail

cd "$(dirname -- "${BASH_SOURCE[0]}")/.." || exit 2
# shellcheck source=scripts/compose_env.sh
. scripts/compose_env.sh || exit 2
# shellcheck source=scripts/runs_lib.sh
. scripts/runs_lib.sh

SINCE=""
SHOW_SQL=0
while [ $# -gt 0 ]; do
    case "$1" in
        --since) SINCE="$2"; shift 2 ;;
        --sync)  bash scripts/runs_sync.sh >/dev/null || exit 2; shift ;;
        --sql)   SHOW_SQL=1; shift ;;
        *) echo "usage: $0 [--since YYYY-MM-DD] [--sync] [--sql]" >&2; exit 2 ;;
    esac
done
if [ -n "$SINCE" ] && ! date -d "$SINCE" >/dev/null 2>&1; then
    echo "--since: not a date: $SINCE" >&2; exit 2
fi

read -r -d '' SQL <<'SQL'
with counted as (
  select job, status, started_at, coalesce(finished_at, started_at) as ended_at
    from pipeline_runs
   where status in ('success', 'failed')
     and (job <> 'ingest_dag' or run_type = 'scheduled')
),
windows as (
  select 'all time' as label, '-infinity'::timestamptz as since
  union all select 'last 30 days', now() - interval '30 days'
  union all select 'since ' || :'since', nullif(:'since', '')::timestamptz where :'since' <> ''
),
rates as (
  select c.job, w.label, w.since,
         count(*) filter (where c.status = 'success') as ok,
         count(*) as n,
         min(c.started_at) as first_run, max(c.started_at) as last_run
    from counted c join windows w on c.started_at >= w.since
   group by c.job, w.label, w.since
),
streak as (   -- the current run of identical outcomes, newest first
  select job, status, count(*) as len, min(started_at) as since
    from (select job, status, started_at,
                 row_number() over (partition by job order by ended_at desc nulls last)
               - row_number() over (partition by job, status order by ended_at desc nulls last) as grp
            from counted) t
   where grp = 0
   group by job, status
)
select r.job,
       r.label,
       r.ok || ' of ' || r.n || ' succeeded'
         || ' (' || round(100.0 * r.ok / r.n, 1) || ' %)'
         || ', runs started ' || to_char(r.first_run, 'YYYY-MM-DD') || ' to ' || to_char(r.last_run, 'YYYY-MM-DD')
         || case when r.label = 'all time'
                 then '; now ' || s.len || ' ' || s.status || ' in a row since ' || to_char(s.since, 'YYYY-MM-DD')
                 else '' end
  from rates r left join streak s using (job)
 order by r.job, r.since
SQL

if [ "$SHOW_SQL" -eq 1 ]; then printf '%s\n' "$SQL"; exit 0; fi

ensure_runs_table >/dev/null 2>&1 || { echo "pipeline_runs not reachable" >&2; exit 2; }
printf '%s\n' "$SQL" | runs_psql -At -F ' | ' -v since="$SINCE" \
    | awk -F ' \\| ' '{ if ($1 != last) { print $1 ":"; last = $1 } printf "  %-18s %s\n", $2, $3 }'
