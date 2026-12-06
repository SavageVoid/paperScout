# Paired comparison: on.json (A) vs off.json (B)

Reproduce (read-only against the running API, about 10 s per run):

```bash
DOCPULSE_EVAL_PREFIX=on  python3 scripts/day8_eval.py --golden eval/golden.json --json on.json
DOCPULSE_EVAL_PREFIX=off python3 scripts/day8_eval.py --golden eval/golden.json --json off.json
python3 scripts/compare_eval.py on.json off.json --show 20
```

Outcome per query: **found in top 10**. p is the exact two-sided McNemar test on the
discordant pairs; it says whether the flips lean one way more than chance would.

- A: prefix=on, modes=default, 15485 papers, 2026-12-06T13:26:42Z; applied true 240, false 0, unreported 0
- B: prefix=off, modes=default, 15485 papers, 2026-12-06T13:26:46Z; applied true 0, false 240, unreported 0

| kind | mode | n | both | A only | B only | neither | p | MRR A | MRR B |
|---|---|---|---|---|---|---|---|---|---|
| author | author | 60 | 59 | **0** | **0** | 1 | 1 | 0.813 | 0.813 |
| phrase | keyword | 60 | 59 | **0** | **0** | 1 | 1 | 0.958 | 0.958 |
| phrase | vector | 60 | 20 | **4** | **0** | 36 | 0.125 | 0.290 | 0.282 |
| title | keyword | 60 | 60 | **0** | **0** | 0 | 1 | 1.000 | 1.000 |
| title | vector | 60 | 59 | **1** | **0** | 0 | 1 | 1.000 | 0.975 |

## Flipped queries (first 20)

| kind | mode | flip | query | expected | rank A | rank B |
|---|---|---|---|---|---|---|
| phrase | vector | A only | conventional image-generation problem. Its multiscale dynami | 2610.35123 | 1 | — |
| phrase | vector | A only | for a performatively stable predictor $f^\star$. Under total | 2611.05277 | 2 | — |
| phrase | vector | A only | is still lacking} for robust RL, particularly for | 2610.35656 | 5 | — |
| phrase | vector | A only | rated by 180 speakers. There are 6,962 ratings | 2611.03718 | 5 | — |
| title | vector | A only | trajectory-judge: What Outcome-Only LLM Judges Miss on Agent | 2609.00038 | 1 | — |
