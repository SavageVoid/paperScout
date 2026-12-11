<div align="center">

<h1>DocPulse</h1>

<p><b>Paper search over arXiv that runs itself — and can show what it actually retrieves.</b><br/>
Harvest → silver → Postgres → embeddings → three retrieval modes, each one measured.</p>

<p>
  <a href="https://github.com/SavageVoid/paperScout/actions/workflows/ci.yml"><img src="https://github.com/SavageVoid/paperScout/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status on main"/></a>
</p>

<p>
  <img src="https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.11"/>
  <img src="https://img.shields.io/badge/PostgreSQL-16-4169E1?style=for-the-badge&logo=postgresql&logoColor=white" alt="PostgreSQL 16"/>
  <img src="https://img.shields.io/badge/pgvector-enabled-008BB9?style=for-the-badge&logo=postgresql&logoColor=white" alt="pgvector"/>
  <img src="https://img.shields.io/badge/Airflow-%40daily-017CEE?style=for-the-badge&logo=apacheairflow&logoColor=white" alt="Apache Airflow"/>
  <img src="https://img.shields.io/badge/FastAPI-3_modes-005571?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI"/>
  <img src="https://img.shields.io/badge/Docker-compose-2496ED?style=for-the-badge&logo=docker&logoColor=white" alt="Docker"/>
  <img src="https://img.shields.io/badge/BGE--small--en--v1.5-FFD21E?style=for-the-badge&logo=huggingface&logoColor=black" alt="bge-small-en-v1.5"/>
</p>

<p>
  <img src="https://img.shields.io/badge/23%2C161-PAPERS-0969da?style=for-the-badge" alt="23,161 papers"/>
  <img src="https://img.shields.io/badge/23%2C161-VECTORS-0969da?style=for-the-badge" alt="23,161 vectors"/>
  <img src="https://img.shields.io/badge/60-MONTHS-bf8700?style=for-the-badge" alt="60 months"/>
  <img src="https://img.shields.io/badge/504-TESTS_IN_CI-1a7f37?style=for-the-badge" alt="504 tests in CI"/>
  <img src="https://img.shields.io/badge/MRR_1.000-EXACT_TITLES-8250df?style=for-the-badge" alt="MRR 1.000 on exact titles"/>
  <a href="#known-limits"><img src="https://img.shields.io/badge/0-QUARANTINED-57606a?style=for-the-badge" alt="0 quarantined: the gate has never fired on real data; make chaos fires it"/></a>
</p>

<p>
  <a href="#quickstart">Quickstart</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#retrieval-results">Results</a> ·
  <a href="#how-it-stays-correct">Incrementality</a> ·
  <a href="#known-limits">Limits</a> ·
  <a href="EVAL.md">Full eval</a> ·
  <a href="EVIDENCE.md">Evidence</a>
</p>

</div>

---

> **The claim, in three lines.**
> A paper arXiv announces tonight is searchable tomorrow, with no human in the loop.
> Only papers whose title or abstract actually changed are re-embedded — **92.3 % skipped** on a live pass (8,247 of 8,937); an unchanged rerun drops from 245.3 s to 1.4 s (99.4 % of the time, 175×).
> Exact-match and author retrieval are solved; semantic retrieval is **measured**, and weak on hard queries. [`EVAL.md`](EVAL.md) says exactly where.

**Not in scope, and not claimed:** there is no LLM and no RAG answer layer. Retrieval is the
substrate; generation is the next milestone. Nothing in this repo needs to be taken on trust —
every number below has a command behind it in [`EVIDENCE.md`](EVIDENCE.md).

## Architecture

<img src="docs/architecture.svg" alt="DocPulse architecture: arXiv API into Bronze, Silver and Postgres under the Airflow DAG; a host cron embedder writes vectors; FastAPI serves three retrieval modes" width="100%"/>

| band | what it does | why it lives there |
|---|---|---|
| **Airflow DAG** | 7 tasks, `@daily` 00:00 UTC, `catchup=False`, ends at an integrity gate | ingest is long and network-bound; it belongs in something with retries and history |
| **Host cron** | every 30 min: compare counts, embed only what is missing | the Airflow image has no torch; the embedder image owns the model |
| **FastAPI** | `/v1/search`, `/v1/papers/{id}`, `/v1/stats`, `/health`, `/livez`, `/readyz`, `/status`, `/docs` | `/v1` responses are validated against typed models and pinned in [`contracts/openapi.json`](contracts/openapi.json) (a test fails on any unreviewed change; regenerate with `scripts/export_openapi.py`); the unversioned `/search`, `/papers/{id}` and `/stats` still answer, unvalidated, for old scripts. `/readyz` (alias `/health`) probes Postgres *and* compares model fingerprints; `/livez` never touches the database, so an outage does not look like a dead process. Every response carries `X-Request-ID` (yours, or a new one), and each request writes one JSON log line with that ID, route, status, `took_ms`, search mode, `n_returned` and model fingerprint, never the query text. Runs from its own image, [`docker/search/Dockerfile`](docker/search/Dockerfile): source baked in, non-root, no bind mounts, so it runs outside this stack too |

### The life of one paper

*Diagrams in this README are Mermaid: on GitHub you can drag, zoom and open them full screen.*

```mermaid
flowchart LR
    A(["arXiv API"]) --> P{"window deeper<br/>than 10,000?"}
    P -- no --> R["page by last-updated<br/>new + revised papers"]
    P -- yes --> B["one query per UTC day<br/>new papers only"]
    R --> BR[("Bronze<br/>raw XML")]
    B --> BR
    BR --> C{"data contract"}
    C -- "bad row" --> Q[["quarantine"]]
    C -- "over 5% bad" --> X{{"run fails"}}
    C -- ok --> S[("Silver<br/>Parquet")]
    S --> M[("Postgres<br/>paper_meta")]
    M -- "every 30 min,<br/>changed text only" --> E["embedder<br/>bge-small"]
    E --> V[("pgvector")]
    V --> API["FastAPI /search<br/>vector, keyword, hybrid"]
    M --> API
    M --> G[("gold tables<br/>dbt, nightly")]
```

arXiv's API stops paging at 10,000 results, so a window deeper than that (a missed week,
say) is fetched one submission day at a time: every new paper arrives, revisions of older
ones that day do not, and the manifest records which mode ran.

**Corpus growth.** Every new paper in the configured categories since late October 2026;
earlier papers are present only because they were later revised.

```mermaid
xychart-beta
    title "New papers per week (week of Nov 30 runs to Dec 3)"
    x-axis ["Oct 19", "Oct 26", "Nov 2", "Nov 9", "Nov 16", "Nov 23", "Nov 30"]
    y-axis "papers" 0 --> 3000
    bar [1376, 2544, 2589, 2079, 2458, 2671, 1968]
```

<!-- Optional: if you capture the Swagger page, save it as docs/img/swagger.png and uncomment:
<p align="center"><img src="docs/img/swagger.png" width="80%" alt="Interactive API docs"/></p>
-->

## Quickstart

```bash
dc up -d
```

```bash
curl -sS localhost:8090/health | jq '{ok, db, n_vectors, model_matches, query_prefix}'
```

Expect `ok: true`, `n_vectors: 8937`, `model_matches: true`. This endpoint probes the database
**and** compares the stored model fingerprint against the encoder's, returning **503 with a
reason** when either disagrees — the one check that notices a container that is `Up` on top of
a dead or stale database.

```bash
curl -sS 'localhost:8090/search?q=graph+neural+networks&mode=vector&limit=5' \
  | jq '.results[] | {arxiv_id, title}'
```

```bash
curl -sS 'localhost:8090/search?author=Yann+LeCun' | jq '{mode, n: .n_returned}'
```

Interactive docs at **`localhost:8090/docs`**, schema at `/openapi.json`.

> [!IMPORTANT]
> `mode` accepts only `vector` or `keyword`. Author mode is inferred from the presence of
> `author=`; sending `mode=author` returns **422**. Author search needs the **full** first-author
> name — partial names are the single biggest cause of empty results.

## Retrieval results

Two golden sets, both grounded in the corpus rather than written from memory, and they answer
different questions: `eval/golden.json` measures **literal** retrieval (the query's words are in
the paper); `eval/paraphrase30.json` measures **concept** retrieval (shared meaning, not words).
Full tables, the misses, and the instrument faults found on the way: [`EVAL.md`](EVAL.md).

### Latest: 100 new topical queries, 23,161 papers

One question-shaped query per paper for 100 papers drawn by a fixed hash, tiers fixed and the
file committed before anything was searched ([P2-5](EVAL.md#paraphrase-tier-n--100-p2-5-2026-12-06)).

```mermaid
xychart-beta
    title "Recall@10, 100 paraphrase queries (higher is better)"
    x-axis [vector, hybrid, keyword]
    y-axis "recall@10" 0 --> 1
    bar [0.750, 0.720, 0.640]
```

| tier | n | vector | hybrid | keyword |
|---|:---:|:---:|:---:|:---:|
| easy | 34 | **1.000** | 0.971 | 0.882 |
| med | 33 | 0.636 | **0.697** | 0.606 |
| hard | 33 | **0.606** | 0.485 | 0.424 |

Head to head on graded relevance (nDCG@10 over 130 queries; grades **provisional**, proposed
by an LLM and not yet checked by a person, see [EVAL.md](EVAL.md#graded-relevance-ndcg10-and-p10-provisional)):

```mermaid
pie showData
    title "vector vs keyword, per query"
    "vector better" : 79
    "keyword better" : 38
    "tie" : 13
```

```mermaid
pie showData
    title "vector vs hybrid, per query"
    "vector better" : 53
    "hybrid better" : 52
    "tie" : 25
```

**Read plainly:** vector beats keyword on topical queries (79-38, p = 0.0002), and hybrid
ties vector (53-52) at about 7x the latency, which is why `vector` stays the default
([E1, pre-registered](eval/E1_PREREG.md)). The queries were written by an LLM, which may
flatter an embedding model; a human-written set is the open test.

### Earlier baselines

**Literal set, `eval/golden.json`** — 180 queries, current corpus of **15,485** papers
(the generated baseline in [`EVAL.md`](EVAL.md)):

| query kind | mode | recall@10 | MRR | mean latency |
|---|---|:---:|:---:|:---:|
| exact title | keyword | 1.000 | **1.000** | 5.9 ms |
| 8 consecutive words | keyword | 0.983 | 0.958 | 4.5 ms |
| exact title | vector | 1.000 | **1.000** | 17.1 ms |
| 8 consecutive words | vector | 0.400 | 0.290 | 17.5 ms |
| full author name | author | 0.983 | 0.813 | 0.8 ms |

On the earlier 8,937-paper corpus the same set gave 0.617 / 0.455 for 8 words via vector: a
larger corpus means more near neighbours to outrank the target. Latency is quoted from single
runs and moves by ±50 % between identical runs; the quality columns are deterministic.

<img src="docs/results_recall.svg" alt="Recall@10 by query difficulty: vector wins easy queries 0.90 against 0.60, keyword wins med 0.50 against 0.40 and hard 0.30 against 0.20" width="100%"/>

<details>
<summary><b>Concept set and the anatomy of misses</b> (8,937-paper corpus) — click to expand</summary>

<br/>

**Concept set, `eval/paraphrase30.json`** — 30 queries, same 10 papers in each tier, measured on the 8,937-paper corpus:

| difficulty | example | keyword | vector |
|---|---|:---:|:---:|
| easy — title restated plainly | "detecting fake reviews with language models" | 0.600 / 0.420 | **0.900 / 0.783** |
| med — the core claim, no jargon | "a model that learns without labelled data" | **0.500 / 0.450** | 0.400 / 0.400 |
| hard — oblique, no shared words | "what makes a paper memorable" | **0.300 / 0.124** | 0.200 / 0.111 |

*(recall@10 / MRR)*

**Read plainly:** keyword owns literal queries, vector wins when a person describes what they
want, and **both fail on riddles**. Vector latency is ~52 ms warm and flat; keyword ranges from
4.5 ms on a title to 120–168 ms on a nine-word question, because Postgres widens the scan.

**Where the misses actually live**, searched 100 deep (`limit` is capped at 100) of 8,937:

| missed paper | under MiniLM | under bge | diagnosis |
|---|:---:|:---:|---|
| 2611.04805 | rank 83 | **rank 42** | retrievable but outranked — a **ranking** problem |
| 2611.05277 | absent | **absent** | never in the top 100 — a **representation** problem |

The obvious fix for the first class was a reranker, and it was built and measured: a
cross-encoder moved the target from rank 16 to **41** at +1.75 s, so it ships **off**. RRF fusion
with the keyword arm was also built and measured (rank 16 → 18), and ships as `mode=hybrid`,
not the default. Chunking, the candidate fix for the second class, is not built (40 minutes of
re-embedding per attempt). Details and the numbers: [`EVIDENCE.md`](EVIDENCE.md).

</details>

## How it stays correct

The pipeline is not "scheduled"; it is **scheduled and gated**.

```
ensure_bucket → ingest_to_bronze → verify_bronze → build_silver → verify_silver
              → load_meta → check_meta
```

`check_meta` asserts four counts — null authors, empty author arrays, missing case-insensitive
author index, missing text-search column — and **fails the run** rather than publish a corpus
that cannot answer author queries.

**Incrementality, with independent evidence.** `text_hash` covers title and abstract only, so a
category or version bump costs nothing while an edited abstract costs one vector. A no-op rerun
proves a skip path exists; it does not prove it discriminates. This does:

| measurement | code path | value |
|---|---|:---:|
| `n_changed` | embedding planner | **65** |
| `n_text_changed_papers` | silver build | **65** |

Two counters, different code, same announcement, same answer — 4,206 of 8,274 papers correctly
skipped, exactly 65 re-embedded because the text had genuinely changed.

**Two guards, both learned from a real incident:**

- The cron embedder asks `/health` first and **exits 4** on a model mismatch. Row counts cannot
  see a model swap: during the MiniLM → bge change it reported "nothing new" with 8,937 stale
  vectors behind it.
- A 40-minute re-embed is a **decision**, not a cron job's business, so the build refuses unless
  `EMBED_ALLOW_MODEL_CHANGE=1` is passed deliberately.

### Chaos suite

`make chaos` injects six faults and runs the **real** code end to end: `ArxivClient` (retries,
backoff, `Retry-After`), the depth probe, `ingest_window`, `verify_partition`, `build_silver` with
the real contract and Parquet, `verify_silver`. Only the network and the object store are fake, and
DNS is not even that: a real resolver fails on a reserved `.invalid` name. It runs offline
(`--network none`) in the Airflow image, and in CI as `tests/test_chaos.py`.

| scenario | fault | invariant asserted |
|---|---|---|
| `duplicate_batch` | same day re-ingested; next day's window overlaps, one paper now v2 | rerun is byte-identical; no duplicate `arxiv_id`; v2 replaces v1 |
| `malformed_xml` | 2 truncated responses, then garbage forever | transient: absorbed by retries. Persistent: run fails retryably, last good partition byte-identical |
| `missing_fields` | 2 of 60 entries lack title / abstract; then 12 of 60 | **quarantine > 0**, with reasons, 58 rows land; at 20 % the 5 % breaker fails the build and silver is untouched |
| `schema_drift` | an entry carries an element the contract does not know | quarantined as `schema_drift`, never loaded |
| `storm_503` | 3 × 503 with `Retry-After: 30`; then 503 forever | every backoff ≥ 30 s; endless storm gives up after 8 requests, nothing written, Airflow retries |
| `dns_failure` | `export.arxiv.invalid` | `ConnectionError` → retryable failure in < 1 s, previous partition intact |

Each invariant was checked by breaking the code it guards (dedupe order, breaker limit, drift
check, `Retry-After`, parse-error and network-error retry): each break fails its scenario and only
its scenario.

<details>
<summary><b>What one unattended night looks like</b> — click to expand</summary>

<br/>

```
00:00 UTC  scheduled__2026-11-09   success  (7 tasks, 98 s)
00:30 UTC  papers=8937 vectors=8274 -> 663 embedded, 0 failed, 53 s
01:00 UTC  papers=8937 vectors=8937 -> nothing new (1.4 s)
```

Nobody touched anything between the first line and the last. The gap in the middle
(`8274` -> `8937`) is the timer closing the loop the DAG deliberately left open.

</details>

## Known limits

1. **No RAG, no generation.** Retrieval only; nothing writes an answer.
2. **Semantic retrieval is weak on abstract-level and oblique queries** — 0.400 and 0.200 recall@10. Measured, published, and attributed to two known causes.
3. **Precision is measured only provisionally.** nDCG@10 / P@10 exist for 130 topical queries ([EVAL.md](EVAL.md#graded-relevance-ndcg10-and-p10-provisional)), but 2,731 of 2,861 grades are proposed and unconfirmed by a person, and 100 of the queries were written by an LLM.
4. **Quarantine has never fired on real data.** 0 of 13,000 entries were bad. It fires in `make chaos` (see [Chaos suite](#chaos-suite)), through the real build — not yet on anything arXiv sent.
5. **Backfilled days lack revisions.** arXiv stops paging at 10,000 results (~2 weeks), so an older day is re-fetched by submission date, one query per day: every new paper, but not revisions made that day to older papers. The partition's manifest says `"mode": "submitted_by_day"` when this happened (Nov 16–18 2026 so far).
6. **No ANN index, by design.** `paper_embeddings` has only its primary key and a `model_fp` btree, so every vector query is an exact scan (~50 ms at 15,485 rows). Right at this size; not at a million.
7. **Accents are not folded:** `Herve Panetto` will not find `Hervé Panetto`. **Homonyms are unresolvable** — arXiv ships no author identifiers.
8. **No authentication.** Dev-grade: unauthenticated object store, default Airflow credentials, single node.

## Design decisions

<details>
<summary><b>Why each of these choices, and what it cost</b> — click to expand</summary>

<br/>

| decision | reason |
|---|---|
| Fingerprint entries, not page bytes | raw responses embed request time; only entries are a valid idempotency measure |
| 144-hour lookback, 3.1 s spacing | arXiv visibility lags submission by up to ~78 h; config rejects anything under 3.0 s |
| Newest version wins in silver | otherwise a revision leaves a stale author list — measured at 6 gained / 1 lost |
| Circuit breaker at 5 % bad records | fail the build and write nothing, rather than publish a partial corpus |
| `text_hash(title, abstract)` | the embedded text is the searchable text; metadata churn must not cost a vector |
| Model pinned by fingerprint | an unpinned upgrade is a silent change in every result |
| Gate inside the DAG | a corpus that cannot answer author queries must fail at load, not at query time |
| bge-small over MiniLM | MiniLM's 256-token window silently discarded ~33 % of every abstract; bge covers it at 512 tokens, same 384 dims |
| Query instruction on the query side only | bge is trained that way; documents must never receive it, so it is applied at one call site |
| Query prefix kept out of the fingerprint | it changes nothing in the table; including it would force a pointless full re-embed |
| RRF fusion built, not the default | `mode=hybrid` measured neutral-to-negative (rank 16 → 18): the strict-AND keyword arm returns ~2 rows on long queries, too few to fuse |
| Reranker built, off by default; chunking not built | the cross-encoder demoted the target (16 → 41, +1.75 s); chunking addresses a different failure and is unmeasured |

</details>

## Operations

<details>
<summary><b>The things that broke, and the rule each one produced</b> — click to expand</summary>

<br/>

| symptom | rule |
|---|---|
| `paper_meta does not exist` while the API answered fine | the live database is **`docpulse_embed`**, not `docpulse` |
| Postgres down 11 h with the API container `Up`; two containers dead 37 h unnoticed | container status says nothing about the database — `restart: unless-stopped` on the four long-lived services, `/health` for the truth |
| A run frozen for two days | a **paused DAG does not schedule task instances either** — unpausing resumed at the exact task it stopped on |
| `docker cp` into `./src` failed | the mount is **read-only**; new files need `chcon -t container_file_t` |
| `SignatureDoesNotMatch` from a host shell | run S3-facing code through `dc run`; host credentials or clock, not the pipeline |
| a model quietly kept 256 tokens while config said 4,000 chars | **truncation is silent** — check `max_seq_length` on any model change |
| the repo could not rebuild its own vectors | the embedding operating point lived only in the untracked `.env`; it is now in `.env.example`, and `tests/test_env_example.py` fails if it goes missing |

**Never `dc down -v`, never `docker volume prune`.** The volumes are the corpus.

**Backups are tested, not assumed.** `scripts/backup.sh` (nightly) dumps `docpulse_embed` to
`~/docpulse-backups/` with a `.meta` sidecar of row counts, fingerprints and sha256, keeping 7.
`scripts/restore_drill.sh` (weekly) restores the newest dump into a scratch database and fails
unless counts, fingerprints and a nearest-neighbour query match the sidecar. The watchdog
alerts when either is stale or failing. Both live on the same disk as the database: they
protect against mistakes, not against losing the disk. The object store (bronze XML, silver
Parquet) is not covered; it can be re-harvested, at arXiv's politeness rate.

**Every run is in one ledger.** `pipeline_runs` holds the DAG's runs (synced hourly from
Airflow, with papers added), embedder builds (with estimated seconds saved by skipping),
backups, drills and failed timer ticks. `scripts/success_rate.sh` prints the success rate per
job, and refuses to print it without its window and denominator. The watchdog also reads the
DAG's run history directly, because papers == vectors stays true when both stop growing.

**Gold tables are rebuilt, not live.** `scripts/gold_build.sh` (or `make gold`) runs `dbt
build` over the `gold` schema: papers per topic per week, title terms trending between the
last two fortnights (log-odds z with a Bonferroni flag; on current data no term clears it),
per-paper novelty and per-day run metrics, then 21 tests. It is cron-ready (`30 4 * * *`,
after the ingest and embedding) and records job `gold` in the ledger; until it is scheduled
the tables are as old as their last manual build.

</details>

## Repository map

<details>
<summary><b>Where everything lives</b> — click to expand</summary>

<br/>

```
dags/                 the Airflow DAG
src/docpulse/         bronze, silver, embed, search packages
tests/                unit and DB-backed tests
contracts/            the YAML contract for silver
dbt/                  the gold layer: dbt models, stop-list seed, tests
docker/               airflow and embed images
eval/                 golden question sets (JSON, corpus-derived)
docs/                 architecture diagram, results chart
scripts/              the embed timer, watchdog, stack check, evaluation, schema tools
scripts/history/      one-shot patch appliers, kept as a record
EVIDENCE.md           every claim, with the command behind it
EVAL.md               retrieval quality per query type, including the failures
docs/journal/         day-by-day narratives and checkpoints
```

</details>

## Tests

```bash
PYTHONPATH=src python3 -m pytest -q      # 496 pass, 8 DB tests skip without DOCPULSE_TEST_PG_DSN (CI runs all 504: see the badge)
ruff check . && ruff format --check .  # clean; same as make lint and CI
```

DB-backed suites run against a scratch `docpulse_test` database, so they never touch the corpus.

---

<div align="center">
<sub>Built as a pipeline with a paper trail: <a href="EVIDENCE.md">EVIDENCE.md</a> · <a href="EVAL.md">EVAL.md</a> · numbers measured on up to 23,161 real arXiv papers</sub>
</div>
