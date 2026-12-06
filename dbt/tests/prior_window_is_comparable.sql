-- The trend windows must hold comparable samples: a prior window with under half the
-- recent window's papers usually means it reaches back before the corpus held every
-- new paper (see gold_trending_terms), and its shares would not be comparable.
select n_recent_docs, n_prior_docs
  from {{ ref('gold_trending_terms') }}
 where n_prior_docs < 0.5 * n_recent_docs
 limit 1
