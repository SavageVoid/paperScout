#!/usr/bin/env python3
"""Run every probe in probes.json and append the result to probe_runs.jsonl.

    python3 scripts/probe_run.py                 # all probes, rerank off and on
    python3 scripts/probe_run.py --no-rerank     # skip the 1.8 s arm
    python3 scripts/probe_run.py --show          # print the recorded history

Why this exists, in one sentence: two rounds of this investigation were lost
because a rank was quoted without the query that produced it, and because a
result was overwritten instead of appended. A rank is an observation about a
(query, model, corpus) triple. Change any one and the number means something
else, so the record has to carry all four with it.

Appending rather than overwriting is deliberate: "rank 42 under MiniLM at 8,937
papers" and "rank 16 under bge at 15,485" are both true statements about
different systems, and a file that keeps only the latest silently rewrites
history. Rows are never edited; a new measurement is a new line.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
PROBES = ROOT / "probes.json"
RUNS = ROOT / "probe_runs.jsonl"


def get(base: str, params: dict[str, Any], timeout: float = 120.0) -> tuple[dict, float]:
    url = f"{base.rstrip('/')}/search?" + urllib.parse.urlencode(params)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"HTTP {exc.code} {url}\n{exc.read()[:300]!r}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(f"cannot reach {base}: {exc.reason}") from exc
    return payload, (time.perf_counter() - started) * 1000.0


def normalise(value: str) -> str:
    """arXiv ids compare with or without a version suffix."""
    text = str(value).strip().lower()
    if "v" in text:
        head, _, tail = text.rpartition("v")
        if head and tail.isdigit():
            return head
    return text


def rank_of(payload: dict, target: str) -> int | None:
    wanted = normalise(target)
    for position, row in enumerate(payload.get("results") or [], start=1):
        for key in ("arxiv_id", "id", "paper_id"):
            if normalise(row.get(key, "")) == wanted:
                return position
    return None


def health(base: str) -> dict:
    try:
        with urllib.request.urlopen(f"{base.rstrip('/')}/health", timeout=10) as r:
            return json.load(r)
    except Exception:
        return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8090")
    ap.add_argument("--limit-off", type=int, default=500)
    ap.add_argument("--limit-on", type=int, default=50)
    ap.add_argument("--no-rerank", action="store_true")
    ap.add_argument("--show", action="store_true")
    ap.add_argument("--probes", default=str(PROBES))
    args = ap.parse_args()

    if args.show:
        if not RUNS.exists():
            print(f"no runs recorded yet ({RUNS})")
            return 0
        for line in RUNS.read_text().splitlines():
            row = json.loads(line)
            print(
                f"{row['at']}  {row['probe']:<32} "
                f"before={str(row['rank_before']):>4}  "
                f"after={str(row['rank_after']):>4}  "
                f"vec={row['model_fp']}  n={row['n_vectors']}"
            )
        return 0

    probes = json.loads(pathlib.Path(args.probes).read_text())["probes"]
    state = health(args.base)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    print(f"corpus: n_vectors={state.get('n_vectors')} model_matches={state.get('model_matches')}")
    print(f"{'probe':<34}{'before':>8}{'after':>8}{'ms':>9}  note")
    print("-" * 96)

    rows = []
    for probe in probes:
        before, ms_wide = get(
            args.base,
            {"q": probe["query"], "limit": args.limit_off, "mode": "vector"},
        )
        rank_before = rank_of(before, probe["target"])

        rank_after: int | None = None
        ms_after = 0.0
        rerank_echo: dict | None = None
        if not args.no_rerank:
            after, ms_after = get(
                args.base,
                {
                    "q": probe["query"],
                    "limit": args.limit_on,
                    "mode": "vector",
                    "rerank": "true",
                },
            )
            rank_after = rank_of(after, probe["target"])
            rerank_echo = after.get("rerank")

        moved = ""
        if rank_before and rank_after:
            delta = rank_before - rank_after
            moved = f"{delta:+d} places"
        elif rank_before and rank_after is None:
            moved = f"pushed out of top {args.limit_on}"
        elif rank_before is None:
            moved = f"absent from top {args.limit_off}"

        print(
            f"{probe['id']:<34}{str(rank_before):>8}{str(rank_after):>8}"
            f"{ms_after:>9.0f}  {moved}"
        )
        rows.append(
            {
                "at": stamp,
                "probe": probe["id"],
                "query": probe["query"],
                "target": probe["target"],
                "rank_before": rank_before,
                "rank_after": rank_after,
                "limit_off": args.limit_off,
                "limit_on": args.limit_on,
                "ms_wide": round(ms_wide, 1),
                "ms_rerank": round(ms_after, 1),
                "rerank": rerank_echo,
                "model_fp": state.get("model_fp") or state.get("model_fingerprint"),
                "n_vectors": state.get("n_vectors"),
            }
        )

    RUNS.parent.mkdir(parents=True, exist_ok=True)
    with RUNS.open("a") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    print("-" * 96)
    print(f"appended {len(rows)} rows to {RUNS.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
