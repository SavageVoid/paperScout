#!/usr/bin/env python3
"""Measure what the reranker actually did to the paper that was missing.

    python3 scripts/day11_rerank_probe.py \
        --query "sparse attention for long documents" --target 2611.04805

The measured problem: a paper that *is* the answer sits at rank 42 of 8,937 under
bge-small (rank 83 under MiniLM). A bi-encoder cannot see the difference between
"this paper is about that" and "this paper mentions it once", because it scores
the whole abstract as one vector. A cross-encoder reads query and document
together, which is the distinction at stake.

So the claim to test is narrow and falsifiable:

    does the target move up, and what did that cost in milliseconds?

This asks the running API, not the database, because the number that matters is
what a caller receives. It runs the same query twice -- once without the
reranker at a wide limit to establish the true rank, once with it at the limit a
human would actually read -- and reports both. If the target is absent from the
wide run, the failure is representation, not ranking, and no reranker can fix it;
the script says so rather than reporting a cheerful zero.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


def call(base: str, params: dict[str, Any], timeout: float = 120.0) -> tuple[dict, float]:
    url = f"{base.rstrip('/')}/search?" + urllib.parse.urlencode(params)
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        raise SystemExit(f"HTTP {exc.code} from {url}\n{body}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(f"could not reach {base}: {exc.reason}") from exc
    return payload, (time.perf_counter() - started) * 1000.0


def rank_of(payload: dict, target: str) -> int | None:
    """1-based rank of `target` in results, or None if it is not there."""
    for position, row in enumerate(payload.get("results") or [], start=1):
        for key in ("arxiv_id", "id", "paper_id"):
            if str(row.get(key, "")) == target:
                return position
    return None


def row_at(payload: dict, rank: int | None) -> dict:
    if not rank:
        return {}
    rows = payload.get("results") or []
    return rows[rank - 1] if rank <= len(rows) else {}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--query", required=True)
    ap.add_argument("--target", required=True, help="arxiv_id that should surface")
    ap.add_argument("--base", default="http://localhost:8090")
    ap.add_argument("--limit-off", type=int, default=500, help="wide run, no reranker")
    ap.add_argument("--limit-on", type=int, default=50, help="what a caller would read")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args()

    before, ms_before = call(args.base, {"q": args.query, "limit": args.limit_off, "mode": "vector"})
    rank_before = rank_of(before, args.target)

    after, ms_after = call(
        args.base,
        {"q": args.query, "limit": args.limit_on, "mode": "vector", "rerank": "true"},
    )
    rank_after = rank_of(after, args.target)

    rerank_echo = after.get("rerank")
    if rerank_echo is None:
        print(
            "! the API ignored `rerank=true` - the wiring patch is not applied yet.\n"
            "  (the two runs below are both vanilla vector search)",
            file=sys.stderr,
        )

    summary = {
        "query": args.query,
        "target": args.target,
        "rank_before": rank_before,
        "rank_at_limit": f"of {args.limit_off}",
        "rank_after": rank_after,
        "rank_after_of": args.limit_on,
        "ms_before": round(ms_before, 1),
        "ms_after": round(ms_after, 1),
        "rerank": rerank_echo,
        "top_after": row_at(after, 1).get("title"),
    }

    if args.json:
        print(json.dumps(summary, indent=2))
        return 0

    print(f"query   : {args.query}")
    print(f"target  : {args.target}")
    if rank_before is None:
        print(
            f"\nABSENT from the top {args.limit_off} without the reranker.\n"
            "That is a representation failure, not a ranking one: the paper was never\n"
            "a candidate, so nothing downstream can promote it. Fix chunking or the\n"
            "embedding text, not the reranker."
        )
        return 0

    print(f"\nwithout reranker : rank {rank_before} of {args.limit_off}   ({ms_before:.0f} ms round trip)")
    if rank_after is None:
        print(f"with reranker    : not in the top {args.limit_on}  ({ms_after:.0f} ms)")
        print(
            "\nThe target was a candidate but the reranker pushed it out. Report it - that is\n"
            "a regression the model caused, not noise."
        )
        return 1

    moved = rank_before - rank_after
    print(f"with reranker    : rank {rank_after} of {args.limit_on}    ({ms_after:.0f} ms)")
    print(
        f"movement         : {moved:+d} places  ({'up' if moved > 0 else 'down' if moved < 0 else 'unchanged'})"
    )
    if rerank_echo:
        print(f"model            : {rerank_echo.get('model')}")
        print(
            f"pool reranked    : {rerank_echo.get('n_in')} rows, {rerank_echo.get('took_ms')} ms of model time"
        )
        move = rerank_echo.get("movement") or {}
        if move:
            print(
                f"pool churn       : {move.get('moved')}/{move.get('n')} rows moved, max {move.get('max_move')} places"
            )
    print(f"latency cost     : {ms_after - ms_before:+.0f} ms per query")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
