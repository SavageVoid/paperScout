-- Title terms whose document count rose most: the newest 30 days of the corpus
-- against the 30 days before. Windows are anchored on the newest paper, not on
-- now(), so a stalled ingest does not empty the table. Terms are compared by their
-- SHARE of papers in each window, not raw counts: the windows hold very different
-- numbers of papers, and raw counts would rank every common word as "trending".
{% set meta = source('corpus', 'paper_meta') %}
with anchor as (select max(published) as newest from {{ meta }}),
sizes as (
    select count(*) filter (where published >  newest - interval '30 days') as n_recent_docs,
           count(*) filter (where published >  newest - interval '60 days'
                              and published <= newest - interval '30 days') as n_prior_docs
      from {{ meta }}, anchor
),
recent as (
    select word, ndoc from ts_stat($q$
        select to_tsvector('english', title) from {{ meta }}
         where published > (select max(published) - interval '30 days' from {{ meta }})
    $q$)
),
prior as (
    select word, ndoc from ts_stat($q$
        select to_tsvector('english', title) from {{ meta }}
         where published >  (select max(published) - interval '60 days' from {{ meta }})
           and published <= (select max(published) - interval '30 days' from {{ meta }})
    $q$)
)
select
    r.word                                                         as term,
    r.ndoc                                                         as n_recent,
    coalesce(p.ndoc, 0)                                            as n_prior,
    round(1000.0 * r.ndoc / s.n_recent_docs, 1)                    as per_1000_recent,
    round(1000.0 * coalesce(p.ndoc, 0) / s.n_prior_docs, 1)        as per_1000_prior,
    round(1000.0 * r.ndoc / s.n_recent_docs
        - 1000.0 * coalesce(p.ndoc, 0) / s.n_prior_docs, 1)        as delta_per_1000,
    s.n_recent_docs,
    s.n_prior_docs,
    (select newest from anchor)                                    as window_end
from recent r
cross join sizes s
left join prior p using (word)
where r.ndoc >= 5 and length(r.word) >= 3 and s.n_prior_docs > 0
order by delta_per_1000 desc
limit 200
