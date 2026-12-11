<div align="center">

<h1>DocPulse</h1>

<p><b>Search over arXiv papers that keeps itself up to date, and measures how well it retrieves.</b></p>

<p>
  <a href="https://github.com/SavageVoid/paperScout/actions/workflows/ci.yml"><img src="https://github.com/SavageVoid/paperScout/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status on main"/></a>
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12"/>
  <img src="https://img.shields.io/badge/PostgreSQL_16-pgvector-4169E1?logo=postgresql&logoColor=white" alt="PostgreSQL 16 with pgvector"/>
  <img src="https://img.shields.io/badge/model-bge--small--en--v1.5-FFD21E?logo=huggingface&logoColor=black" alt="bge-small-en-v1.5"/>
</p>

<p>
  <a href="#quickstart-the-demo-corpus">Quickstart</a> ·
  <a href="#the-api">API</a> ·
  <a href="#retrieval-quality">Results</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#known-limits">Limits</a> ·
  <a href="EVAL.md">EVAL.md</a> ·
  <a href="EVIDENCE.md">EVIDENCE.md</a>
</p>

</div>

---

DocPulse harvests new arXiv papers every night, embeds only the ones whose text changed, and
serves them through one search API with three ranking modes. Every quality number below says
which corpus it was measured on, and every claim has a command behind it in
[`EVIDENCE.md`](EVIDENCE.md).

- **Runs without a person.** An Airflow DAG ingests each day's papers and refuses to publish a
  corpus that fails its integrity checks. A timer embeds new papers every 30 minutes.
- **Embeds only what changed.** Each paper is hashed on its title and abstract. On a rerun with
  nothing new, the embedder finishes in 1.4 s instead of 245 s.
- **Measured, including where it is weak.** Exact titles and author names are found every time;
  questions phrased in other words are not. [`EVAL.md`](EVAL.md) lists the misses.

**Not included:** there is no LLM and no generated answer. This is the retrieval layer only.

## Quickstart: the demo corpus

The fastest way to see it working. You need Docker (with Compose), `make` and about 4 GB of
disk. Nothing is harvested: the demo downloads a 10.5 MB database dump of **4,160 papers**
from the [`demo-data-v1`](https://github.com/SavageVoid/paperScout/releases/tag/demo-data-v1)
release and checks its SHA-256 before loading it.

```bash
git clone https://github.com/SavageVoid/paperScout.git docpulse
```

```bash
cd docpulse && make init && make demo
```

`make init` writes `.env` with fresh secrets. `make demo` loads the dump, builds the search
image (the first build downloads PyTorch, so allow a few minutes) and waits until the API is
ready on `http://localhost:8090`.

Search it:

```bash
curl -s 'localhost:8090/v1/search?q=sparse+attention&limit=3' | jq '.results[] | {arxiv_id, title, score}'
```

Check the quality yourself. This scores 280 queries against the running API and compares them
with the committed baseline; it exits 1 only if a mode got significantly worse:

```bash
make eval
```

Interactive API docs are at `http://localhost:8090/docs`. Scores on the demo corpus run higher
than on the full corpus, because a smaller corpus has fewer near neighbours to outrank the
right paper.

<details>
<summary><b>Run the full pipeline instead</b> (harvests from arXiv)</summary>

<br/>

1. `make init`, then set `ARXIV_CONTACT_EMAIL` in `.env`. arXiv asks API clients for a contact.
2. `make up` builds and starts everything: Postgres, the object store, Airflow (UI on
   `http://localhost:8080`) and the search API.
3. `make -f make/day3.mk embed-db-init` creates the `docpulse_embed` database and its tables.
4. `make trigger` runs the ingest DAG once, for the most recent complete day.
5. `make -f make/day3.mk embed` embeds the new papers. In normal operation
   [`scripts/embed_new.sh`](scripts/embed_new.sh) does this from cron every 30 minutes.

The DAG then runs daily at 00:00 UTC on its own. The live corpus has grown this way since
October 2026.

</details>

### The search image

The API is also published as a Docker image, so it can run without cloning or building:

```bash
docker pull ghcr.io/savagevoid/docpulse-search:v0.2.0
```

| | |
|---|---|
| **contains** | Python 3.12, CPU-only PyTorch, sentence-transformers, FastAPI and uvicorn, psycopg with pgvector, and the `docpulse` source. About 460 MB to download and 2.1 GB unpacked, most of it PyTorch |
| **does not contain** | the corpus or the model. It downloads the model from Hugging Face on first start (about 130 MB) into `/models/hf`; mount a volume there to keep it |
| **runs as** | user 50100, not root, serving on port 8080, with a built-in health check on `/livez` |
| **tags** | `v0.2.0` for this release, `main` for the latest commit, and the full commit SHA for any build |

It needs a Postgres database that already holds DocPulse papers and vectors, such as the one
`make demo` loads. Point it there with `DOCPULSE_PG_DSN`, and give it the same `EMBED_*`
settings the vectors were built with; otherwise `/readyz` returns 503 with the reason.
With this repo's `.env`, next to its running stack:

```bash
docker run --rm -p 8091:8080 --network docpulse_default --env-file .env -v docpulse_embed-model-cache:/models/hf ghcr.io/savagevoid/docpulse-search:v0.2.0
```

## The API

| endpoint | what it returns |
|---|---|
| `GET /v1/search` | ranked papers for a query or an author |
| `GET /v1/papers/{arxiv_id}` | one paper's metadata |
| `GET /v1/stats` | corpus size, model, cache counters |
| `GET /livez` | 200 while the process is up; never touches the database |
| `GET /readyz` | 200 only if Postgres answers **and** the stored vectors match the running model; otherwise 503 with the reason. `/health` is an alias |
| `GET /docs` | interactive docs; the `/v1` schema is pinned in [`contracts/openapi.json`](contracts/openapi.json) |

`/v1/search` parameters:

| parameter | values | default |
|---|---|---|
| `q` | 1 to 512 characters | (required unless `author` is set) |
| `mode` | `vector` (meaning), `keyword` (Postgres full text), `hybrid` (both, fused with RRF) | `vector` |
| `author` | a first-author name; a full name matches exactly, otherwise it falls back to a partial match and says so in `author.mode` | |
| `limit` | 1 to 100 | 10 |
| `include_abstract` | `true` or `false` | `false` |

Setting `author` switches to author search: there is no `mode=author`, and sending one returns
422. Every response carries an `X-Request-ID` header (yours if you sent one) and writes one JSON
log line with that ID, the route, status and timing. The query text is never logged.

The unversioned paths `/search`, `/papers/{id}` and `/stats` still answer for old scripts, but
are not validated against the schema. Use `/v1`.

## Retrieval quality

Two query sets, two questions:

- [`eval/golden.json`](eval/golden.json) (180 queries): can it find a paper from its **exact
  words**? An exact title, eight consecutive words of the abstract, or the first author's name.
- [`eval/paraphrase100.json`](eval/paraphrase100.json) (100 queries): can it find a paper from a
  **question that describes it in other words**? Easy, medium and hard tiers, fixed and committed
  before anything was scored.

Recall@10 is the share of queries whose target paper appears in the top 10 results.

**On the demo corpus (4,160 papers).** Anyone can reproduce these with `make demo` and
`make eval`; they are the committed baselines in [`eval/baselines/`](eval/baselines/).

| query set | query type | vector | keyword |
|---|---|:---:|:---:|
| golden | exact title | **1.000** | **1.000** |
| golden | 8 consecutive words | 0.550 | **1.000** |
| golden | author name | 1.000 (author search) | |
| paraphrase100 | easy | **1.000** | **1.000** |
| paraphrase100 | medium | **0.818** | 0.667 |
| paraphrase100 | hard | **0.727** | 0.485 |
| paraphrase100 | all 100 | **0.850** | 0.720 |

**On the full corpus** (the live system; numbers and dates from [`EVAL.md`](EVAL.md)):

| query set | corpus | query type | vector | hybrid | keyword |
|---|---|---|:---:|:---:|:---:|
| golden | 15,485 papers | exact title | **1.000** | | **1.000** |
| golden | 15,485 papers | 8 consecutive words | 0.400 | | **0.983** |
| golden | 15,485 papers | author name (author search) | 0.983 | | |
| paraphrase100 | 23,161 papers | easy | **1.000** | 0.971 | 0.882 |
| paraphrase100 | 23,161 papers | medium | 0.636 | **0.697** | 0.606 |
| paraphrase100 | 23,161 papers | hard | **0.606** | 0.485 | 0.424 |
| paraphrase100 | 23,161 papers | all 100 | **0.750** | 0.720 | 0.640 |

**What this means:**
- **Exact words: use `keyword`.** It finds exact titles and quoted passages almost every time.
  Vector search finds titles but loses passages as the corpus grows (0.550 on 4,160 papers,
  0.400 on 15,485), because more papers sit close to the target.
- **Describing a topic: use `vector`, the default.** On the full corpus, vector found the paper
  for 17 queries keyword missed, against 6 the other way (paired test, p ≈ 0.035).
- **Hybrid** ties vector (8 against 5 queries, p ≈ 0.58) at about 7× the latency. A
  [pre-registered test](eval/E1_PREREG.md) decided it stays opt-in.
- **Caveat:** the paraphrase queries were written by an LLM, which may phrase things the way an
  embedding model understands them. A human-written set is the open test.

Every change can be checked against these baselines: `make eval` scores both sets in vector and
keyword mode and fails on a statistically significant loss (exact McNemar test, two-sided,
p < 0.05). With the query instruction switched off, vector search on 8-word passages lost 7
queries and gained 1 (p = 0.070): worse, but not significantly at that bar, so the gate passes
it. The decision is recorded in [`EVAL.md`](EVAL.md).

## Architecture

<img src="docs/architecture.svg" alt="DocPulse architecture: arXiv API into Bronze, Silver and Postgres under the Airflow DAG; a cron embedder writes vectors; FastAPI serves vector, keyword, hybrid and author search" width="100%"/>

| part | what it does | why it is separate |
|---|---|---|
| **Airflow DAG** | 7 tasks, daily at 00:00 UTC: fetch from arXiv, store raw XML (bronze), validate into Parquet (silver), load Postgres, run an integrity gate | ingest is long and depends on the network; it needs retries and history |
| **Embedding timer** | every 30 minutes, embeds papers that have no vector for the current model | the Airflow image has no PyTorch; the embedder image owns the model |
| **Search API** | FastAPI over Postgres and pgvector, from its own image ([`docker/search/Dockerfile`](docker/search/Dockerfile)): source baked in, non-root, no bind mounts | it runs anywhere a database is reachable, including outside this stack |

### The life of one paper

```mermaid
flowchart LR
    A(["arXiv API"]) --> P{"more than<br/>10,000 results?"}
    P -- no --> R["page by last-updated<br/>new + revised papers"]
    P -- yes --> B["one query per day<br/>new papers only"]
    R --> BR[("Bronze<br/>raw XML")]
    B --> BR
    BR --> C{"data contract"}
    C -- "bad row" --> Q[["quarantine"]]
    C -- "over 5% bad" --> X{{"run fails"}}
    C -- ok --> S[("Silver<br/>Parquet")]
    S --> M[("Postgres<br/>paper_meta")]
    M -- "every 30 min,<br/>changed text only" --> E["embedder<br/>bge-small"]
    E --> V[("pgvector")]
    V --> API["/v1/search<br/>vector · keyword · hybrid"]
    M --> API
    M --> G[("gold tables<br/>dbt")]
```

arXiv's API stops paging at 10,000 results. A window deeper than that (a missed week, say) is
fetched one submission day at a time: every new paper arrives, but revisions of older papers
made that day do not, and the partition's manifest records which way it was fetched.

## How it stays correct

**An integrity gate inside the DAG.** The last task, `check_meta`, fails the run if any paper
has no authors, an empty author list, or is missing from the author or full-text indexes. A
corpus that cannot answer author queries fails at load time, not at query time.

**Only changed text is re-embedded.** `text_hash` covers the title and abstract only, so a new
category or version costs nothing while an edited abstract costs one vector. Two independent
counters agreed on a live pass: the embedding planner and the silver build both counted exactly
65 papers whose text had changed. Measured runs:

| run | result |
|---|---|
| full build, 4,271 papers | 245.3 s |
| same papers, nothing changed | 1.4 s, all 4,271 skipped (99.4 % less time) |
| live pass, 8,937 papers | 8,247 skipped (92.3 %), 690 embedded |

**Two guards, each from a real incident:**
- The embedding timer asks the API's readiness check (`/health`) first and **exits 4** if the database holds vectors from a
  different model. Row counts cannot see a model swap: during the MiniLM to bge change it reported
  "nothing new" with 8,937 stale vectors behind it.
- Re-embedding everything takes about 40 minutes, so it is a deliberate decision: the build
  refuses unless `EMBED_ALLOW_MODEL_CHANGE=1` is set.

### Chaos suite

`make chaos` injects six faults and runs the real ingest and silver code end to end. Only the
network and the object store are fake. It runs offline in the Airflow image, and in CI as
`tests/test_chaos.py`.

| scenario | fault | what must hold |
|---|---|---|
| `duplicate_batch` | the same day ingested twice; the next day overlaps, with one paper now at v2 | the rerun is byte-identical; no duplicate `arxiv_id`; v2 replaces v1 |
| `malformed_xml` | 2 truncated responses, then garbage forever | brief faults are absorbed by retries; persistent ones fail the run and leave the last good partition untouched |
| `missing_fields` | 2 of 60 entries lack a title or abstract; then 12 of 60 | 58 rows land and 2 are quarantined with reasons; at 20 % the 5 % breaker fails the build and silver is untouched |
| `schema_drift` | an entry carries an element the contract does not know | quarantined as `schema_drift`, never loaded |
| `storm_503` | 3 × 503 with `Retry-After: 30`, then 503 forever | every backoff is at least 30 s; an endless storm gives up after 8 requests and writes nothing |
| `dns_failure` | a host name that cannot resolve | a retryable failure in under 1 s; the previous partition is intact |

Each check was itself tested by breaking the code it guards: each break fails its own scenario
and no other.

## Known limits

1. **No answers, only results.** There is no LLM or RAG layer.
2. **Questions phrased in other words are the weak spot.** On the full corpus, vector search finds
   the paper for 0.606 of hard paraphrase questions and 0.400 of 8-word passages (see
   [Retrieval quality](#retrieval-quality)).
3. **Precision is measured only provisionally.** nDCG@10 exists for 130 queries, but 2,731 of its
   2,861 relevance grades were proposed by an LLM and not yet checked by a person
   ([EVAL.md](EVAL.md#graded-relevance-ndcg10-and-p10-provisional)).
4. **Quarantine has never fired on real data.** 0 of about 13,000 entries arXiv sent were bad. It
   fires in `make chaos`, through the real build.
5. **Back-filled days lack revisions** (see [the life of one paper](#the-life-of-one-paper)). This
   happened for 16 to 18 November 2026.
6. **No approximate-nearest-neighbour index, by design.** Every vector query is an exact scan,
   about 20 ms at 26,000 papers. Fine at this size; not at a million.
7. **Accents are not folded and namesakes are not told apart.** `Herve Panetto` does not find
   `Hervé Panetto`, and arXiv provides no author identifiers.
8. **No authentication.** Single node, development-grade: the object store is open and Airflow
   uses default credentials.

## Design decisions

<details>
<summary><b>Each choice and what it cost</b></summary>

<br/>

| decision | reason |
|---|---|
| Fingerprint entries, not page bytes | raw responses embed the request time; only entries say whether the data changed |
| 144-hour lookback, 3.1 s between requests | arXiv visibility lags submission by up to ~78 h; config rejects anything under 3.0 s |
| Newest version wins in silver | otherwise a revision leaves a stale author list (measured: 6 gained, 1 lost) |
| Circuit breaker at 5 % bad records | fail the build and write nothing, rather than publish a partial corpus |
| `text_hash(title, abstract)` | the embedded text is the searchable text; metadata changes must not cost a vector |
| Model pinned by fingerprint | an unpinned upgrade silently changes every result |
| bge-small over MiniLM | MiniLM's 256-token window dropped about a third of every abstract; bge reads 512 tokens at the same 384 dimensions |
| Query instruction on queries only | bge is trained that way; documents never receive it, so it is applied in one place |
| Query instruction kept out of the fingerprint | it changes nothing stored; including it would force a pointless re-embed |
| Hybrid built, not the default | measured as a tie with vector at about 7× the latency |
| Reranker built, off by default | a cross-encoder moved a target from rank 16 to 41 and added 1.75 s |
| Chunking not built | it addresses papers that never reach the top 100, and costs about 40 minutes of re-embedding per attempt |

</details>

## Operations

<details>
<summary><b>Backups, the run ledger, gold tables, and lessons from incidents</b></summary>

<br/>

**Never run `docker compose down -v` or `docker volume prune` on the real stack.** The volumes hold
the corpus. (`make reset` does exactly that, which is why it says so.)

**Backups are tested, not assumed.** `make backup` dumps `docpulse_embed` to `~/docpulse-backups/`
with a sidecar of row counts, fingerprints and SHA-256, keeping 7. `make restore-drill` restores
the newest dump into a scratch database and fails unless counts, fingerprints and a
nearest-neighbour query match the sidecar. Both run from cron, and a watchdog alerts when either
is stale or failing. They live on the same disk as the database, so they protect against
mistakes, not disk loss.

**Every run is in one ledger.** The `pipeline_runs` table holds DAG runs, embedder builds,
backups, drills and failed timer runs. `make success-rate SINCE=2026-12-06` prints the success
rate per job, always with its time window and run count.

**Gold tables are rebuilt, not live.** `make gold` runs `dbt build` over the `gold` schema: papers
per topic per week, trending title terms, per-paper novelty and daily run metrics, then 21 tests.

| what went wrong | the rule it produced |
|---|---|
| `paper_meta does not exist` while the API answered fine | the live database is `docpulse_embed`, not `docpulse` |
| Postgres down 11 h while its API container showed `Up` | container status says nothing about the database; ask `/readyz` |
| a run frozen for two days | a paused DAG does not run its tasks either; unpausing resumed where it stopped |
| a model quietly kept 256 tokens while config said 4,000 characters | truncation is silent; check `max_seq_length` on any model change |
| the repo could not rebuild its own vectors | the embedding settings lived only in the untracked `.env`; they are now in `.env.example`, and a test fails if they go missing |

</details>

## Repository map

<details>
<summary><b>Where everything lives</b></summary>

<br/>

```
src/docpulse/         ingest, silver, embed and search packages
dags/                 the Airflow DAG
tests/                unit tests and database-backed tests
contracts/            the silver data contract and the /v1 OpenAPI snapshot
docker/               the Airflow, embedder and search images, and compose files
make/                 Makefiles for the embed, search and operations targets
dbt/                  the gold layer: models, seed and tests
eval/                 query sets, baselines for make eval, the E1 pre-registration
demo/                 the demo corpus manifest (URL and SHA-256 of the release asset)
scripts/              timers, watchdog, backups, eval, demo export and load
docs/                 architecture diagram, eval write-ups, day-by-day journal
EVAL.md               retrieval quality per query type, including the failures
EVIDENCE.md           every claim, with the command behind it
```

</details>

## Development

```bash
make test
```

```bash
make lint
```

Without a database, the database-backed tests skip. Set `DOCPULSE_TEST_PG_DSN` to a scratch
Postgres to run them; they create their own tables and never touch the corpus. CI runs every
test with none skipped, plus `ruff check` and `ruff format --check`. On each push to `main`,
and on each `v*` tag, it builds the search image, smoke-tests it, and publishes it to
[GHCR](https://github.com/SavageVoid/paperScout/pkgs/container/docpulse-search).
