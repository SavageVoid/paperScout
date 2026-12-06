# DocPulse — evidence ledger

Every number below was **seen on the running system**, with the command that reproduces
it. Anything not on this page is not a claim we make. Dates come from git (`git log -- EVIDENCE.md`).

This is the **ledger**: one row per number. `EVAL.md` holds the retrieval tables and the
README the overview; both quote from here. When a number changes, it changes here first.

Labels: **Verified** = output seen on the box. **Reported** = from a checkpoint, not
re-observed in this pass. **Unverified** = no measurement exists; do not quote it.

---

## 1. Ingest — bronze

| claim | value | how | status |
|---|---|---|---|
| Harvest source | arXiv **Query API**, Atom export (`https://export.arxiv.org/api/query`) | `src/docpulse/config.py:32` | Verified |
| Bronze layout | `bronze/arxiv/ingest_date=YYYY-MM-DD/page-NNNNN.xml` + manifest per logical date | object store listing | Reported |
| Real run | 16 pages, 3,200 entries, 3,141 in window, 7,982,663 bytes, ~1 min | Day 1 run log | Reported |
| Later run | 19 pages, 3,800 entries, 3,603 in window | Day 2 run log | Reported |
| Rerun idempotency | 17 objects, identical **entries** fingerprint | Day 2 | Reported |
| Lookback | 144 h, because visibility lags submission by up to ~78 h | design note | Reported |
| Politeness | 3.1 s spacing (config < 3.0 s rejected), Retry-After honoured, contact in UA | config + tests | Reported |

Raw page bytes are **not** a valid idempotency measure — responses can embed request
time. The fingerprint is over entries only.

## 2. Silver

| claim | value | how | status |
|---|---|---|---|
| Papers | **8,937** (4,271 → 8,274 → 8,937 across three scheduled passes) | `select count(*) from paper_meta` | **Verified** |
| Entries processed | 13,000, overlapping | Day 2 run | Reported |
| Overlap duplicates | 8,729 (67%) → 3.04× per paper | Day 2 run | Reported |
| Monthly Parquet files | 50 | Day 2 run | Reported |
| Quarantined | **0** of 13,000 | Day 2 run | Reported — never fired on real data; fires in `make chaos` (2 quarantined, breaker at 20 %) |
| Reason codes | 8 (`bad_id`, `missing_title`, `missing_abstract`, `missing_authors`, `missing_category`, `bad_date`, `bad_type`, `schema_drift`) | YAML contract | Reported |
| Circuit breaker | fails the build and writes nothing, at 5% | tests | Reported |
| Five-task DAG | ~70 s (ingest 44, silver 13, verify 4) | Day 2 run | Reported |
| Newest-version rule | changed **6 papers gained authors, 1 lost** | Day 6 dry run | **Verified** |

## 3. Embedding — the incremental claim

| claim | value | source | status |
|---|---|---|---|
| Full build | 4,271 papers, **6,512,326 chars**, **245.3 s** | `embedding_runs` run `embed-914d302402f1` | **Verified** |
| Unchanged rerun | **4,271 skipped**, 0 chars embedded, **1.4 s** | `embedding_runs` run `embed-289b43b3c45b` | **Verified** |
| Time saved | **99.4%** (175× faster) | derived from the two rows | **Verified** |
| Plan counters | `n_new`, `n_changed`, `n_unchanged`, `n_model_mismatch`, `chars_to_embed`, `text_hash_computed`, `n_duplicate_ids_collapsed`, `n_rows_seen`, `n_missing_id`, `n_missing_text` | `embedding_runs.notes` (jsonb) | **Verified** |
| Model pinning | `model_fp = 2d51d6d165b7d00e` on both runs | `embedding_runs` | **Verified** |
| Hash definition | `text_hash(title, abstract)` — title + abstract only | `src/docpulse/silver/parse.py:59` | **Verified** |
| Hash enforcement | silver raises `SilverVerificationError` if a row's hash doesn't match its text | `src/docpulse/silver/build.py:371` | **Verified** |
| Per-row change detection | `n_changed == 1` asserted | `tests/test_embed_plan.py:87` | **Verified** |

Consequence worth stating plainly: a **title** edit re-embeds that paper (its text
changed); a category, date or version change **skips** it (the embedded text is
identical). That is the intended trade-off, not an oversight.

## 4. Search

| claim | value | source | status |
|---|---|---|---|
| Keyword probe | strict answered **10 of 12**, sizes `[1,1,2,10,10,10,10,10,10,10]`, ≤8 rows in 3/10 | `make -f day5.mk keyword-probe` | **Verified** |
| Keyword latency | **1.02 ms mean, 2.28 ms max** (warm container) | same probe | **Verified** |
| Index use | Bitmap Index Scan on `paper_meta_fts_idx`, seqscan forced on and off | `EXPLAIN` | **Verified** |
| Author corpus | 23,445 name entries, 19,854 distinct, mean 5.49/paper, median 4, max **559** | `day6_authors_probe.py` | **Verified** |
| Name shapes | 542 non-ASCII, **8 brace-mangled folded**, 245 particles, 28 single-token, 5 case-only pairs | same probe | **Verified** |
| Author indexes | 3 GIN (`authors`, `authors_ci`, `authors_tsv`), all chosen by the planner | `EXPLAIN` | **Verified** |
| `Yann LeCun` | 1 paper (`2610.39302`), exact | `curl /search?author=…` | **Verified** |
| `Wei Wang` | 10 papers, `total_matches: 10` (saturation) | `curl` | **Verified** |
| `Yang Liu` | 20 papers | probe | **Verified** |

## 5. API

| claim | value | status |
|---|---|---|
| No parameters | **422** | **Verified** |
| `authors` on every row | populated in vector, keyword and author modes | **Verified** (three curls) |
| `/openapi.json`, `/docs` | **200** | **Verified** |
| `mode` echo | `vector` / `keyword` / `author` reported per response | **Verified** |
| `total_matches` | `null` = fewer rows than limit; integer = limit hit | **Verified** |

## 6. Tests and hygiene

| claim | value | status |
|---|---|---|
| Test suite | **471 passed, 0 skipped** with `DOCPULSE_TEST_PG_DSN` set (throwaway pgvector, the CI setup); 465 passed, 6 skipped without it. ~1.4 s, no torch needed | **Verified** |
| Lint | `ruff check src scripts dags tests` clean | **Verified** |
| DB tests | 6 embedding + 10 keyword tests run against `docpulse_test` | **Verified** |

## 7. Operations

| claim | value | status |
|---|---|---|
| Database | **`docpulse_embed`** (not `docpulse`) | **Verified** |
| Corpus intact after restart | 4,271 papers, 4,271 embeddings | **Verified** |
| Corpus after the 6 Nov scheduled ingest | **8,274 papers, 8,274 embeddings** | **Verified** |
| Backup | `docpulse_embed_2026-11-04.dump`, 11 MB, `pg_dump -Fc` (old machine, 8,937 papers) | **Verified** |
| Backup restores | `backup.sh`: 55.6 MB dump of 15,485 papers in ~6 s, counts read before and after under the embed lock. `restore_drill.sh`: restored in 5 s into a scratch database, `papers=15485 vectors=15485`, fingerprint `7e978d0139627414`, nearest-neighbour probe passes, scratch dropped. Refusals exercised: corrupted byte (rc 3, checksum), sidecar off by one paper (rc 1), truncated dump with a matching checksum (rc 4, pg_restore), missing sidecar (rc 2) | **Verified** |
| Run ledger | `pipeline_runs` in `docpulse_embed`: one row per run of `ingest_dag` (from Airflow `dag_run`, with corpus size from the `check_meta` XCom and papers added), `embed` (from `embedding_runs`, with `est_seconds_saved` = skipped rows x seconds per embedded row), `backup`, `restore_drill`, and failed `embed_timer` ticks. First sync: 23 DAG runs, 6 embed builds | `scripts/runs_sync.sh`, `select * from pipeline_runs order by started_at desc limit 5` | **Verified** |
| Cost ledger, embed | the four incremental passes skipped 4,271 / 4,206 / 8,247 / 8,740 rows, est. **283 / 310 / 629 / 449 s** saved. The 283 s for the unchanged rerun uses the pooled MiniLM rate and overstates the measured 243.9 s: a run that embeds nothing has no rate of its own | `pipeline_runs.est_seconds_saved` | **Verified** |
| Ingest DAG success rate | scheduled runs only: **7 of 17 (41.2 %)** all time, runs 2026-11-01 to 2026-12-06; **5 of 15 (33.3 %)** in the last 30 days; **now 8 failed in a row since 2026-11-23**. Window and denominator always printed with the rate | `scripts/success_rate.sh` | **Verified** |
| Ingest outage | every scheduled run since 2026-11-23 failed in `ingest_to_bronze`: `CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate chain` for `export.arxiv.org`, retries exhausted. A handshake on 2026-12-06 13:36 UTC verified cleanly (Certainly / Starfield chain) from host and container, so the interception is intermittent and network-side. The corpus stayed at 15,485 for 14 days with every watchdog check green; `check_dag` now alerts on it. Two runs also hung ~3.5 days before failing | Airflow task log, `openssl s_client`, `watchdog.sh` | **Verified** |
| Health page | `GET /status` (HTML) and `/status.json`: green only if the database is up, the model matches, every paper has a vector, and ingest / backup / drill last succeeded within 50 / 26 / 192 h; otherwise **503** with the reasons. First live reading on 2026-12-06: 503, "daily ingest: last success 340 h ago", backup and drill green | `curl localhost:8090/status.json` | **Verified** |
| Disk | 92% used, 4.8 GB free after `docker builder prune` | **Verified** |
| Deployment | dev-grade only: unauthenticated object store, default Airflow creds | **Verified** |

---

## 8. Automation — from announcement to searchable row (Day 7)

The question this section answers: does a paper arXiv announces tonight end up in
`paper_meta` tomorrow, without a human typing a command? Yes, and each link in that
chain was observed.

| claim | value | source | status |
|---|---|---|---|
| Schedule | `@daily` (**00:00 UTC**), `start_date` 2026-10-01, `catchup=False`, `max_active_runs=1`, two retries with exponential backoff, `is_paused False` | `dags next-execution` + DAG source | **Verified** |
| DAG shape | **7 tasks** (`airflow tasks list`), ends at `check_meta`; embeddings run as `make embed` in the image that owns the model | `airflow tasks list` | **Verified** |
| Scheduled ingest | **21 pages, 4,200 entries, 4,075 in window, 10,418,609 bytes**, `stop_reason reached_window_start`, `behind_schedule False` | DAG run log | **Verified** |
| Silver build | 17,200 entries → **4,003 new** papers, 196 revised, **65 text-changed**, **0 quarantined**, 60 months | `build_silver` | **Verified** |
| Load into Postgres | **8,274 rows written**, 60 months, 8,274 read | `load_meta` → `n_written 8274` | **Verified** |
| Gate | `papers 8274, null_authors 0, empty_authors 0, missing_ci 0, missing_tsv 0`, `authors_fp c2337d98dce34d6cbf4ae82dc4e7629d` | `run_check_meta`, then `tasks test … check_meta` | **Verified** |
| Gate in isolation | ran with no upstream XCom and still passed the four integrity counts | `tasks test` | **Verified** |
| DB driver | one `_connect` tries psycopg 3, falls back to psycopg2, because the Airflow image ships only the latter | `src/docpulse/silver/load.py` | **Verified** |
| Scheduled run after the fix | `scheduled__2026-11-08T00:00:00` **success**, created and executed by the scheduler at 19:44:27 → 19:46:05 UTC with no human action beyond unpausing | `dags list-runs` | **Verified** |
| What was already automated | `scheduled__2026-10-29`, `10-30`, `10-31` all **success** — but the chain ended at `verify_silver`, one layer short of the database. This is the gap Day 7 closed, not a claim that scheduling was new | `dags list-runs` | **Verified** |
| Incremental embedding on new data | `n_new 4,003, n_changed 65, n_unchanged 4,206, n_to_embed 4,068, n_embedded 4,068, n_failed 0`, 6,212,694 chars, **300.22 s**, `embed-83d9b303f78c` | `embedding_runs` | **Verified** |
| Two counters agree | `n_changed 65` equals silver's `n_text_changed_papers 65` — hash-based skipping, measured against a real announcement rather than a no-op rerun | `embedding_runs` vs `build_silver` | **Verified** |
| One vector per paper | `(8274, 8274)` from `paper_meta` and `paper_embeddings` | `select (…), (…)` | **Verified** |
| Fingerprint moved, correctly | `b1333bbebda572f7…` at 4,271 rows → `c2337d98dce34d6c…` at 8,274; it tracks corpus content, so growth **should** change it | `authors_fp` across loads | **Verified** |
| Vectors without a human | cron runs `scripts/embed_new.sh` every 30 minutes; it compares `paper_meta` to `paper_embeddings` and exits in milliseconds when they are equal | `logs/embed_new.log` | **Verified** |
| Unattended embed on new papers | `n_new 663, n_changed 27, n_to_embed 690, n_embedded 690, n_skipped 8,247`, 1,030,288 chars, **52.653 s**, run `embed-442c2aaf6a5a`, `n_failed 0` | `embedding_runs` | **Verified** |
| Timer is idempotent | second invocation printed `papers=8937 vectors=8937` then `nothing new: every paper already has a vector` | `scripts/embed_new.sh` | **Verified** |
| Loop closed | `papers=8937 vectors=8937` — the scheduled run added 663 papers, the timer vectorised them two minutes later, with no human action | count query | **Verified** |
| Model swap | 8,937 rows re-embedded with `BAAI/bge-small-en-v1.5` @ `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`; `n_dropped_for_model_change 8937`, new `model_fp 7e978d0139627414`, 13,610,365 chars, **2,433.652 s**, `n_failed 0`, run `embed-06b3da897fc7` | `embedding_runs` | **Verified** |
| Model-change guard worked | build logged `model change accepted; old spaces dropped: ['2d51d6d165b7d00e']`, and `/health` returned **503** until the re-embed finished, so no query ever mixed two vector spaces | `warnings[]`, `/health` | **Verified** |
| Silent truncation, found | model window **256 tokens** while `EMBED_MAX_CHARS=4000** permits 4,000 chars; mean embedded text 1,493 chars, so **~33% of every abstract never entered its vector** and nothing warned | `max_seq_length` probe | **Verified** |
| Author contract | `mode=author` is rejected: **422** `mode must be one of vector, keyword`; author mode is inferred from `author=`. A **full** first-author name gives recall@10 **1.000** / MRR 0.913 at 3.3 ms; a bare surname returns other people | curl probes + `EVAL.md` | **Verified** |
| Query instruction | bge instruction applied to queries only, visible as `query_prefix` in `/health`; paraphrase results unchanged within noise, keyword rows byte-identical (the control) | `EVAL_PARAPHRASE_INSTR.md` | **Verified** |
| Semantic retrieval, measured | easy tier vector **0.900** recall@10 vs keyword 0.600 (MRR 0.800 vs 0.420); med 0.400 vs 0.500; hard 0.200 vs 0.300 — n=10 per tier, ±0.18 | `EVAL.md` | **Verified** |
| Retrieval probes | a missed paper sits at **rank 42** of 8,937 (rank 83 under MiniLM, so the model swap halved it); a second miss is **absent from the top 100 under both models** (originally written "top 500"; `limit` is capped at 100, see "Search depth was overstated") — rankable and unretrievable failures need different fixes | curl at limit=500 | **Verified** |
| Corpus migrated to new hardware | `pg_dumpall` (42 MB gz) + object-store tar (51 MB) restored on a second machine; `paper_meta` and `paper_embeddings` both **15,485** afterwards, single fingerprint `7e978d0139627414` | count query, `/health` | **Verified** |
| Corpus grew 73% unnoticed | `paper_meta` went **8,937 → 15,485** over 26 days while `paper_embeddings` stayed at 8,937; the DAG was working, the vectoriser was not | `select count(*)` on both tables | **Verified** |
| The model-change guard blocked every run | `model_fingerprints()` read `embedding_models` - a registry that keeps every model *ever registered*, including spaces dropped by a sanctioned swap - so `ModelChangeError` fired on every build after the bge change. The timer exited 1 every 30 minutes for 26 days | `src/docpulse/embed/build.py:70`, `db.py:171` | **Verified** |
| Guard now asks the rows | `live_model_fingerprints()` = `select distinct model_fp from paper_embeddings`. The 6,548-paper backlog then embedded cleanly: `n_embedded 6,548`, `n_skipped 8,937`, one fingerprint, 15,485 rows | `make -f make/day3.mk embed-status` | **Verified** |
| API survives a database restart | `connect()` tested only `is None`, so after a postgres restart psycopg's closed handle was reused forever: `OperationalError: the connection is closed`, `/health` 503, container unhealthy until a manual restart. The liveness test is now `.closed/.broken`, guarded for psycopg2. `test_search_db_reconnect` fails on the old code and passes on the new | `pytest tests/test_search_db_reconnect.py` | **Verified** |
| Compose hardened and verified | logs capped at 10m x 3 on every service, `searchapi` healthchecks `/health` on 8080, `depends_on: postgres: service_healthy`, base images pinned by digest; `verify_docker.sh` reports **12/12** | `docker inspect`, `scripts/verify_docker.sh` | **Verified** |
| Watchdog alerts on change | starving corpus, stale timer, unhealthy/missing API, `/health` not ok - alerts once when the state changes, once on recovery, silent while it stays bad | `bash scripts/watchdog.sh --self-test` | **Reported** |
| Cross-encoder reranker built | `ms-marco-MiniLM-L-6-v2` in-process in `searchapi` (torch 2.15.0+cpu already present), query-time only, 100 candidates re-ordered, index untouched; echo reports `applied/model/n_in/took_ms/movement` | `curl '.../search?q=attention&rerank=true'` | **Verified** |
| **Hypothesis falsified** | a cross-encoder should promote a paper the bi-encoder outranks. Measured on `"trust among disagreeing models"` / 2611.04805: **rank 16 -> 41 (-25 places)** at **+1750 ms**, with 98 of 100 rows re-ordered. The reranker made it worse | `scripts/probe_run.py`, `probe_runs.jsonl` | **Verified** |
| Churn is not quality | on `"conformal performativity"` / 2611.05277 the target was already **rank 1** and stayed rank 1, while 96 of 100 rows moved (max 81 places). Movement of that size with no gain is noise, not improvement | same probe | **Verified** |
| Reranker defaults to off | `rerank=false` unless asked; unavailable scorer or a small pool returns `applied:false` with a reason instead of a 500. Ordinary vector search is unaffected by the reranker's presence | 13 unit + 5 wiring tests | **Verified** |
| Truncation finding, corrected | the day-9 claim was measured under MiniLM (**256 tokens** ~ 1,000 chars). bge-small uses **512 tokens**; re-measured on 15,485 abstracts: 14,302 (92.4%) still exceeded the old window, but only 2,163 exceed 1,800 chars and **3** exceed 2,000. The model swap fixed almost all of it | `m.max_seq_length`, `length(abstract)` | **Verified** |
| Probe queries recorded | `probes.json` holds every query string; `scripts/probe_run.py` appends `{at, query, target, rank_before, rank_after, model_fp, n_vectors}` to `probe_runs.jsonl` instead of overwriting. Two rounds of this investigation were lost to an unrecorded query, and 2611.05277 is documented "absent from 500" yet ranks 1st for its own title | `probes.json`, `probe_runs.jsonl` | **Verified** |
| Query instruction costs 14 places | on `"trust among disagreeing models"` / 2611.04805: **rank 16 with `bge`'s instruction, rank 2 without it**, same SQL, same corpus, same pool. The response echoes `query_prefix.applied`, so the two runs are distinguishable by a caller. **One query, and it did not generalise: over 60 phrase queries the instruction is 4 recalls better, not 14 places worse - see the aggregate row below** | `curl '...&prefix=false'` | **Verified** |
| RRF fusion is neutral-to-negative as built | hybrid returns the target at **18** (prefix on) and **3** (off) where vector alone returns 16 and 2: two strict-AND keyword rows at `1/61, 1/62` outrank a genuine rank-16 vector hit. `n_vector 1000, n_keyword 2, n_in_both 0` — fusion of a nearly-empty arm is a downgrade, and the report says so | `fusion.head`, `probe_runs` | **Verified** |
| No ANN index | `paper_embeddings` carries only `paper_embeddings_pkey` and a `model_fp` btree; every query is an exact scan of 15,485 x 384 floats (`hnsw.ef_search` unrecognised). That is why ordering is deterministic and why a search costs ~50 ms — honest at 15k papers, not at a million | `\d paper_embeddings`, `/search` timing | **Verified** |
| Search depth was overstated | `settings.clamp_limit` caps `limit` at **100**, so probes that asked for `limit=500` searched 100 deep. Every "absent from the top 500" in the day-9 rows means "absent from the top 100"; the claims are probably still true but were measured at a shallower depth than stated | `settings.clamp_limit`, probe labels | **Verified** |
| Three levers, one left standing | cross-encoder: **falsified** (rank 16 -> 41, +1.75 s). Pooling the two arms: **neutral-to-negative** (16 -> 18). Query instruction: **14 places** on one measured miss, but **+4 recalls** on the golden set, so the default shipped in day 9 was already right | the four rows above | **Verified** |
| Instruction survives the aggregate | 300 golden queries, `DOCPULSE_EVAL_PREFIX` on vs off. phrase/vector **recall@10 0.400 vs 0.333**, hit@1 0.23 vs 0.25, MRR 0.290 vs 0.282, zero-recall **38 vs 43**; title/vector **1.000 vs 0.983**. The instruction finds more papers and the title tier keeps it. **Verdict: no flip - `prefix=true` stays**, because one query at rank 16->2 does not outvote sixty | `day8_eval.py`, `EVAL_PREFIX_ON.md` / `EVAL_PREFIX_OFF.md` | **Verified** |
| Instruction, paired | same 300 golden evaluations on 15,485 papers, compared query by query (`compare_eval.py`): phrase/vector **4 queries found only with the instruction, 0 only without** (McNemar exact p = 0.125); title/vector 1 vs 0 (p = 1). No query is lost by turning it on. Directional but not significant at n=60, so the conclusion stands: keep it on, claim no effect size. Delivery confirmed by the echo: 240/240 applied in the on run, 0/240 in the off run. Report: `docs/eval/PAIRED_PREFIX.md` | `day8_eval.py --json` x2, `compare_eval.py` | **Verified** |
| EVAL baseline reproducible | `EVAL.md`'s literal-set table is a generated block on **15,485** papers; rerunning its own command rewrote only that block, with every quality column identical and only timestamp and `mean ms` changed. The 8,937-paper table is kept below it as history | `day8_eval.py --write EVAL.md` twice, `diff` | **Verified** |
| The golden eval is deterministic | the same 300 queries, run repeatedly, gave **every quality metric identical to the digit** (0.67/0.983/0.813, 0.93/0.983/0.958, 0.23/0.400/0.290, 1.00/1.000/1.000). Only `mean ms` moves: phrase/vector **17.5, 25.9, 26.4 ms** for identical work. Any future delta on this set is a real effect; no latency claim may come from a single run | three runs, two of them byte-identical | **Verified** |
| The phrase class is quote-matching | its queries are verbatim abstract fragments, so on the same 60 the keyword arm scores **0.93 hit@1 / 0.983 recall** and the vector arm **0.23 / 0.400**. The class rewards matching text, not matching meaning, so the vector number there is not a verdict on the encoder - and it is the number the prefix decision was made on | per-kind table, `EVAL.md` | **Verified** |
| A null from an undelivered treatment | the first on/off run produced **bit-identical tables** because a bracketed-paste artifact ate the patch (`cd: command not found`, no `applied:` lines): same queries, same ranks, different timings. Identical quality columns with drifting latency is the signature of *no treatment*, not of *no effect*. The control that prevents it costs one curl: compare `query_prefix.applied` before spending 600 queries | the two runs, then the `{"applied":true}` / `{"applied":false}` echoes | **Verified** |

Where embeddings run, and why not in the DAG: `build_encoder()` refuses to run
without `sentence-transformers` rather than write meaningless vectors, and the Airflow
image has no torch, so the step stays out of the DAG. It is automated anyway. A host
cron entry runs `scripts/embed_new.sh` every 30 minutes, which compares `paper_meta`
to `paper_embeddings`, exits in milliseconds when they match, and otherwise embeds in the
image that owns the model. The DAG guarantees every `paper_meta` row is present and
gated; the timer guarantees each one receives a vector.

---

## Claims we may **not** make yet

| tempting claim | why not |
|---|---|
| "Quarantined N bad records" | N is **zero**. The mechanism exists; it has never fired on real data |
| "HNSW index" | Checked: there is **no** ANN index (see "No ANN index"). Every vector query is an exact scan |
| "Vector search latency" | Only as eval means that move between identical runs (17.5 / 25.9 / 26.4 ms) and ~50 ms in probes; no load test. 1.02 ms is the **keyword** path |
| "Hybrid / RRF search" | Built (`mode=hybrid`), measured, and **not** a selling point: RRF returns the target 1-2 places worse than vector alone because the keyword arm is nearly empty on this corpus. Saying "hybrid search" without that number would be the same mistake the reranker made |
| "dbt gold layer" | Built: 4 models + 1 seed in schema `gold` (topic/week; trending terms; novelty for 23,161 papers, exact scan; run metrics), 21/21 dbt tests pass via `make gold` or `scripts/gold_build.sh` (~140 s, ledger job `gold`; not in crontab yet). Trending terms: log-odds z of title-term share, newest 14 days vs the 14 before (both inside full ingest coverage), generic title words dropped. On 2026-12-03 data, 902 terms tested and **none clears the Bonferroni cut** (z 3.87; top: "world", 223 vs 123 papers, z 3.83), so the table lists candidates, not established trends |
| "Chaos suite" | Built (`make chaos`, 6/6 PASS, also in CI). Claim it as *simulated* faults through the real code; it has not been run against a live outage |
| "CI pipeline" | Defined (`.github/workflows/ci.yml`: lint, tests with a no-skip gate, ops checks) and rehearsed locally with the same images: **471 passed, 0 skipped**. Not yet run on GitHub: `main` is unpushed. Claim it once the badge is green |
| "RAG / generation" | Not built. Retrieval is the substrate; nothing generates text |
| "Pipeline success rate" (bare) | Measured now, but only with its window: 41.2 % all time and 33.3 % over 30 days are both true, and both are dominated by an ongoing network outage. Quote the window, or quote nothing |
| "The DAG produces embeddings" | It deliberately stops at `check_meta`; vectors come from `make embed` in the embedder image |
| "Streamlit dashboard" | Serving layer is FastAPI + `/docs` |

## How to re-verify everything in five minutes

```bash
PYTHONPATH=src python3 -m pytest -q 2>&1 | tail -2
make -f day5.mk keyword-probe
curl -sS 'localhost:8090/search?author=Yann+LeCun' | jq '{mode, n: .n_returned, author}'
curl -sS -o /dev/null -w 'openapi=%{http_code} docs=%{http_code}\n' localhost:8090/openapi.json localhost:8090/docs
dc exec -T postgres psql -U docpulse -d docpulse_embed -c "select n_embedded, n_skipped, seconds from embedding_runs order by started_at desc limit 2"
dc run --rm --entrypoint python airflow-scheduler -c "from docpulse.silver.load import _connect; c = _connect(); cur = c.cursor(); cur.execute('select (select count(*) from paper_meta) as papers, (select count(*) from paper_embeddings) as embeddings'); print(cur.fetchone())"
```
