-- How far each paper of the newest 30 days sits from everything published
-- before it: cosine distance to its nearest earlier neighbour (0 = a near
-- duplicate of prior work, larger = further from anything seen). Exact scan,
-- as everywhere else in this project (no ANN index at this size).
{% set meta = source('corpus', 'paper_meta') %}
{% set emb = source('corpus', 'paper_embeddings') %}
with recent as (
    select m.arxiv_id, m.published, m.primary_category, e.embedding
      from {{ meta }} m join {{ emb }} e on e.paper_id = m.arxiv_id
     where m.published > (select max(published) - interval '30 days' from {{ meta }})
)
select
    r.arxiv_id,
    r.published,
    r.primary_category                 as topic,
    nn.paper_id                        as nearest_earlier,
    round(nn.dist::numeric, 4)         as novelty
from recent r
cross join lateral (
    select e2.paper_id, r.embedding <=> e2.embedding as dist
      from {{ emb }} e2 join {{ meta }} m2 on m2.arxiv_id = e2.paper_id
     where m2.published < r.published
     order by r.embedding <=> e2.embedding
     limit 1
) nn
