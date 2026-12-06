# scripts/history — one-shot patch appliers

Each script here made one recorded change to the repository (a source edit, an
EVIDENCE row, a compose hardening) and has already been applied. They are kept
because they document *how* a change was made, not because anything runs them.
Nothing in cron, the Makefiles, the DAG or the tests calls them.

They resolve every path relative to the current directory, so if you rerun one,
run it from the repo root: `python3 scripts/history/<name>.py`. Most are idempotent
and refuse to patch a file that has drifted from what they expect.

`day11_rerank_probe.py` is the one-off measurement behind the reranker row in
`EVIDENCE.md`; the maintained probe harness is `scripts/probe_run.py`.

What stays in `scripts/`: the timer (`embed_new.sh`), the observer (`watchdog.sh`),
the stack check (`verify_docker.sh`, `check_resilience.sh`), the evaluation
(`day8_eval.py`, `day8_golden_from_corpus.py`, `probe_run.py`), and the schema,
load and probe tools that `make/*.mk` and the tests still call.
