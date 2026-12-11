#!/usr/bin/env python3
"""Append the Day-10 rows to EVIDENCE.md.

    python3 scripts/day10_patch_evidence.py            # dry run
    python3 scripts/day10_patch_evidence.py --apply    # write

Idempotent: a marker string guards re-application, so running it twice is safe.
This is the record of the hardware migration and the four defects it exposed -
the point of the file is that every claim keeps the command that reproduces it.
"""

from __future__ import annotations

import argparse
from pathlib import Path

MARKER = "Corpus grew 73% unnoticed"
ANCHOR = "| Retrieval probes |"

ROWS = """| Corpus migrated to new hardware | `pg_dumpall` (42 MB gz) + object-store tar (51 MB) restored on a second machine; `paper_meta` and `paper_embeddings` both **15,485** afterwards, single fingerprint `7e978d0139627414` | count query, `/health` | **Verified** |
| Corpus grew 73% unnoticed | `paper_meta` went **8,937 → 15,485** over 26 days while `paper_embeddings` stayed at 8,937; the DAG was working, the vectoriser was not | `select count(*)` on both tables | **Verified** |
| The model-change guard blocked every run | `model_fingerprints()` read `embedding_models` - a registry that keeps every model *ever registered*, including spaces dropped by a sanctioned swap - so `ModelChangeError` fired on every build after the bge change. The timer exited 1 every 30 minutes for 26 days | `src/docpulse/embed/build.py:70`, `db.py:171` | **Verified** |
| Guard now asks the rows | `live_model_fingerprints()` = `select distinct model_fp from paper_embeddings`. The 6,548-paper backlog then embedded cleanly: `n_embedded 6,548`, `n_skipped 8,937`, one fingerprint, 15,485 rows | `make -f make/day3.mk embed-status` | **Verified** |
| API survives a database restart | `connect()` tested only `is None`, so after a postgres restart psycopg's closed handle was reused forever: `OperationalError: the connection is closed`, `/health` 503, container unhealthy until a manual restart. The liveness test is now `.closed/.broken`, guarded for psycopg2. `test_search_db_reconnect` fails on the old code and passes on the new | `pytest tests/test_search_db_reconnect.py` | **Verified** |
| Compose hardened and verified | logs capped at 10m x 3 on every service, `searchapi` healthchecks `/health` on 8080, `depends_on: postgres: service_healthy`, base images pinned by digest; `verify_docker.sh` reports **12/12** | `docker inspect`, `scripts/verify_docker.sh` | **Verified** |
| Watchdog alerts on change | starving corpus, stale timer, unhealthy/missing API, `/health` not ok - alerts once when the state changes, once on recovery, silent while it stays bad | `bash scripts/watchdog.sh --self-test` | **Reported** |
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--path", default="EVIDENCE.md")
    args = ap.parse_args()

    p = Path(args.path)
    if not p.exists():
        print(f"not found: {p} (run from the repo root)")
        return 1

    text = p.read_text()
    if MARKER in text:
        print(". already applied")
        return 0
    if ANCHOR not in text:
        print(f"anchor not found: {ANCHOR!r}")
        return 1

    lines = text.splitlines(keepends=True)
    out: list[str] = []
    inserted = False
    for line in lines:
        out.append(line)
        if not inserted and line.startswith(ANCHOR):
            out.append(ROWS)
            inserted = True

    new_text = "".join(out)
    print(f"+ {len(ROWS.strip().splitlines())} rows after {ANCHOR!r}")
    for row in ROWS.strip().splitlines():
        print("   ", row[:100] + ("..." if len(row) > 100 else ""))

    if args.apply:
        p.write_text(new_text)
        print(f"\nwritten: {p}")
    else:
        print("\nnothing written. Re-run with --apply.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
