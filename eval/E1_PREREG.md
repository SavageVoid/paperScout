# E1 (revised) — should `mode=hybrid` become the API default? Pre-registration

Written and committed **before** any run of this experiment (2026-12-06). The commit that adds
this file precedes the commit that adds its result; nothing below may change after the run.

## Why the plan's E1 is revised

The plan's E1 asked whether the keyword arm's AND-ed tsquery starves fusion. That has since been
answered in code: `keyword.py` runs the strict AND query and falls back to OR (relaxed), and
keyword alone now finds 59/60 phrase targets (recall@10 0.983). The live question is the API
default, which is `mode=vector`: the best mode on topical queries but 0.400 on phrase queries.

## Hypothesis

Hybrid (RRF of vector and relaxed keyword, as shipped, no tuning) is at least as good as the best
single mode in every query class, so one default can serve all of them.

## Data and metric

Corpus as live on 2026-12-06 (23,161 papers). `scripts/day8_eval.py --json`, k = 10, API
defaults otherwise. Paired per query with `scripts/compare_eval.py` (exact McNemar on flips).

| class | n | file | compared |
|---|---|---|---|
| phrase | 60 | eval/golden.json | hybrid vs keyword, hybrid vs vector |
| title | 60 | eval/golden.json | hybrid vs keyword |
| paraphrase (para_easy/med/hard) | 30 | eval/paraphrase30.json | hybrid vs vector |

Primary metric: found@10 (the source paper in the top 10). Secondary, reported but **not** part of
the rule: MRR, and nDCG@10 from `scripts/graded_eval.py` (its grades are still provisional).

## Decision rule

Make `hybrid` the API default **only if all three hold**:

1. **phrase**: hybrid recall@10 >= 0.90, and hybrid loses at most 1 query net to keyword
   (keyword-only flips minus hybrid-only flips <= 1);
2. **title**: hybrid recall@10 = 1.000;
3. **paraphrase**: hybrid loses at most 1 query net to vector on found@10.

Otherwise keep `vector` as the default, and record per class which mode to ask for.

## Stop condition

One run. No change to RRF k, weights, window or the keyword fallback after seeing results: any such
change is a new, separately pre-registered experiment.
