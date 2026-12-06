-- Title terms whose share of papers rose most: the newest N days of the corpus
-- (var trend_window_days, default 14) against the N days before.
--
-- Windows are anchored on the newest paper, not now(), so a stalled ingest does not
-- empty the table. They are short on purpose: the corpus holds every new paper only
-- from late October 2026 on; older papers are there because they were revised, which
-- is a biased sample, so a prior window reaching back before full coverage would
-- compare unlike with unlike. The schema test prior_window_is_comparable fails the
-- build when the prior window holds under half the papers of the recent one.
--
-- Score: log-odds ratio of a term's document share, recent vs prior, with an
-- informative Beta prior from the whole corpus (k = 100 pseudo-papers; Monroe,
-- Colaresi & Quinn 2008), divided by its standard error. Unlike a raw share
-- difference this neither ranks common words first (their shares barely move) nor
-- rare words first (the prior shrinks them). About 2,000 terms are tested, so z ~ 2
-- happens by chance: clears_bonferroni marks z above the one-sided Bonferroni
-- critical value for alpha = 0.05 over all terms tested. Generic title words
-- (seed title_stopwords) are dropped before scoring.
{% set days = var('trend_window_days', 14) %}
{% set meta = source('corpus', 'paper_meta') %}
with anchor as (select max(published) as newest from {{ meta }}),
sizes as (
    select count(*) filter (where published >  newest - interval '{{ days }} days') as n_r,
           count(*) filter (where published >  newest - interval '{{ 2 * days }} days'
                              and published <= newest - interval '{{ days }} days') as n_p
      from {{ meta }}, anchor
),
recent as (
    select word, ndoc from ts_stat($q$
        select to_tsvector('english', title) from {{ meta }}
         where published > (select max(published) - interval '{{ days }} days' from {{ meta }})
    $q$)
),
prior as (
    select word, ndoc from ts_stat($q$
        select to_tsvector('english', title) from {{ meta }}
         where published >  (select max(published) - interval '{{ 2 * days }} days' from {{ meta }})
           and published <= (select max(published) - interval '{{ days }} days' from {{ meta }})
    $q$)
),
background as (
    select word, ndoc::float8 / (select count(*) from {{ meta }}) as q
      from ts_stat($q$ select to_tsvector('english', title) from {{ meta }} $q$)
),
stop as (
    select distinct (ts_lexize('english_stem', lower(word)))[1] as word
      from {{ ref('title_stopwords') }}
),
candidates as (
    select r.word, r.ndoc::float8 as y_r, coalesce(p.ndoc, 0)::float8 as y_p,
           s.n_r::float8 as n_r, s.n_p::float8 as n_p,
           100 * b.q as a, 100 * (1 - b.q) as b
      from recent r
      cross join sizes s
      join background b using (word)
      left join prior p using (word)
     where r.ndoc >= 10 and length(r.word) >= 3 and r.word !~ '^[0-9]+$'
       and s.n_p > 0
       and r.word not in (select word from stop where word is not null)
),
scored as (
    select *,
           ln((y_r + a) / (n_r - y_r + b)) - ln((y_p + a) / (n_p - y_p + b)) as lor,
           sqrt(1 / (y_r + a) + 1 / (n_r - y_r + b) + 1 / (y_p + a) + 1 / (n_p - y_p + b)) as se,
           count(*) over () as m
      from candidates
),
crit as (
    -- one-sided normal quantile for p = 0.05 / m (Abramowitz & Stegun 26.2.23, error < 5e-4)
    select t - (2.515517 + 0.802853 * t + 0.010328 * t * t)
             / (1 + 1.432788 * t + 0.189269 * t * t + 0.001308 * t * t * t) as z_crit
      from (select sqrt(-2 * ln(0.05 / max(m))) as t from scored) x
),
top as (
    select s.*, s.lor / s.se as z, c.z_crit
      from scored s cross join crit c
     order by s.lor / s.se desc
     limit 200
)
select
    t.word                                               as term,
    t.y_r::int                                           as n_recent,
    t.y_p::int                                           as n_prior,
    round((1000 * t.y_r / t.n_r)::numeric, 1)            as per_1000_recent,
    round((1000 * t.y_p / t.n_p)::numeric, 1)            as per_1000_prior,
    round(t.lor::numeric, 3)                             as log_odds,
    round(t.z::numeric, 2)                               as z,
    round(t.z_crit::numeric, 2)                          as z_crit,
    t.z > t.z_crit                                       as clears_bonferroni,
    t.m::int                                             as n_terms_tested,
    ex.title                                             as example_title,
    t.n_r::int                                           as n_recent_docs,
    t.n_p::int                                           as n_prior_docs,
    {{ days }}                                           as window_days,
    (select newest from anchor)                          as window_end
from top t
left join lateral (
    select m.title from {{ meta }} m, anchor
     where m.published > anchor.newest - interval '{{ days }} days'
       and t.word = any(tsvector_to_array(to_tsvector('english', m.title)))  -- exact lexeme; tsquery would split hyphens
     order by m.published desc
     limit 1
) ex on true
order by t.z desc
