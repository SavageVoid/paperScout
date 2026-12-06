-- Cosine distance lies in [0, 2]; anything else means the vectors or the operator are wrong.
select * from {{ ref('gold_novelty') }} where novelty < 0 or novelty > 2
