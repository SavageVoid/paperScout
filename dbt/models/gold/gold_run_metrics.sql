-- One row per job per day from the pipeline_runs ledger: runs, outcomes, work done.
select
    job,
    coalesce(finished_at, started_at)::date               as day,
    count(*)                                              as n_runs,
    count(*) filter (where status = 'success')            as n_success,
    count(*) filter (where status = 'failed')             as n_failed,
    sum(papers_added)                                     as papers_added,
    sum(rows_embedded)                                    as rows_embedded,
    sum(est_seconds_saved)                                as est_seconds_saved,
    job || '|' || coalesce(finished_at, started_at)::date as job_day
from {{ source('corpus', 'pipeline_runs') }}
-- a queued run has no start yet and belongs to no day
where coalesce(finished_at, started_at) is not null
group by 1, 2
