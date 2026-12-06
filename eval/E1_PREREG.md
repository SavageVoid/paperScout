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

---

## Result (2026-12-06, one run, appended after the run; nothing above was edited)

23,161 papers; `day8_eval.py --modes vector,keyword,hybrid`, paired with `compare_eval.py`.

| class | n | vector | keyword | hybrid | paired (found@10) |
|---|---|---|---|---|---|
| phrase | 60 | 0.383 | **0.983** | 0.950 | keyword-only 2, hybrid-only 0 (p = 0.5); vector-only 0, hybrid-only **34** (p = 1e-10) |
| title | 60 | 1.000 | 1.000 | 1.000 | no flips |
| paraphrase | 30 | **0.433** | 0.300 | 0.400 | vector-only 4, hybrid-only 3 (easy 3-0, med 1-2, hard 0-1) |

MRR: phrase keyword 0.967 / hybrid 0.754 / vector 0.266; paraphrase vector 0.337 / hybrid 0.250.
Mean latency on paraphrase queries: vector ~20 ms, hybrid 150-190 ms (the relaxed OR keyword arm on
long natural-language queries costs 130-175 ms).

**Rule:** (1) phrase recall 0.950 >= 0.90 holds, but the net loss to keyword is 2 > 1: **fails**.
(2) title 1.000: holds. (3) paraphrase net loss to vector 1 <= 1: holds.

**Decision: the default stays `vector`.** Per class: literal phrases → `keyword`; titles → any
(`keyword` is fastest); topical / paraphrased → `vector`.

**Observation, not a decision** (the rule did not ask it): against the *current* default, hybrid
wins 34-0 on phrase and loses 4-3 on paraphrase, so for an unknown mix of query types hybrid is
the safer default than vector. Testing that needs its own pre-registration (hybrid vs vector, with
a rule on the mix and on the 7x latency), not a reinterpretation of this one.
