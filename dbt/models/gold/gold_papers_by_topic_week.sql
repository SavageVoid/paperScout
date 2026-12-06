-- Papers per primary category per ISO week of first publication.
select
    primary_category                                    as topic,
    date_trunc('week', published)::date                 as week_start,
    count(*)                                            as n_papers,
    primary_category || '|' || date_trunc('week', published)::date as topic_week
from {{ source('corpus', 'paper_meta') }}
where published is not null and primary_category is not null
group by 1, 2
