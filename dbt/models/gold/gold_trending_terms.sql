-- Title terms whose document count rose most: the newest 30 days of the corpus
-- against the 30 days before. Windows are anchored on the newest paper, not on
-- now(), so a stalled ingest does not empty the table.
{% set meta = source('corpus', 'paper_meta') %}
with anchor as (select max(published) as newest from {{ meta }}),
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
    r.word                                   as term,
    r.ndoc                                   as n_recent,
    coalesce(p.ndoc, 0)                      as n_prior,
    r.ndoc - coalesce(p.ndoc, 0)             as delta,
    round((r.ndoc + 1.0) / (coalesce(p.ndoc, 0) + 1.0), 2) as ratio,
    (select newest from anchor)              as window_end
from recent r left join prior p using (word)
where r.ndoc >= 5 and length(r.word) >= 3
order by delta desc
limit 200
