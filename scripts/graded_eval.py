#!/usr/bin/env python3
"""Graded retrieval scores (P2-4): nDCG@k and precision@k per mode, over a judged pool.

    python3 scripts/graded_eval.py                       # eval/graded_pool.json, all modes
    python3 scripts/graded_eval.py --json /tmp/g.json    # per-query rows as well

Grades: 2 = the source paper (or as good), 1 = relevant, 0 = not, null = not judged.
Unjudged results count as 0 (the usual pooling assumption), so judged@k is printed next to
every score: a low judged@k means the pool is stale (re-run eval_pool.py), not that the
results are bad. If any grade that a score depends on is only "proposed", the table is
headed PROVISIONAL: proposed grades have not been checked by a person.

Modes are compared pairwise on the same queries: wins / losses / ties on nDCG@k and an
exact two-sided sign test, so "hybrid beats vector" is a count, not two means.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import urllib.parse
import urllib.request
from itertools import combinations
from pathlib import Path

MODES = ("vector", "keyword", "hybrid")


def dcg(gains: list[int]) -> float:
    return sum((2**g - 1) / math.log2(i + 2) for i, g in enumerate(gains))


def score_query(ids: list[str], grades: dict[str, int | None], k: int) -> dict:
    """nDCG@k, P@k (grade >= 1) and judged@k for one ranked list."""
    top = ids[:k]
    gains = [grades.get(a) or 0 for a in top]
    ideal = sorted((g for g in grades.values() if g), reverse=True)[:k]
    idcg = dcg(ideal)
    return {
        "ndcg": dcg(gains) / idcg if idcg else 0.0,
        "p": sum(1 for g in gains if g >= 1) / k,
        "judged": sum(1 for a in top if grades.get(a) is not None) / k,
        "n_returned": len(top),
    }


def sign_test(wins: int, losses: int) -> float:
    """Exact two-sided sign test, ties dropped."""
    n = wins + losses
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(wins, losses) + 1)) / 2**n
    return min(1.0, 2 * tail)


def search(base: str, q: str, mode: str, k: int, timeout: float) -> list[str]:
    url = f"{base.rstrip('/')}/search?" + urllib.parse.urlencode({"q": q, "mode": mode, "limit": k})
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - our own API
        payload = json.load(resp)
    return [r["arxiv_id"] for r in payload.get("results", []) if isinstance(r, dict) and r.get("arxiv_id")]


def evaluate(items: list[dict], fetch, modes, k: int) -> tuple[list[dict], bool]:
    rows, provisional = [], False
    for it in items:
        grades = {c["arxiv_id"]: c.get("grade") for c in it["candidates"]}
        by = {c["arxiv_id"]: c.get("by") for c in it["candidates"]}
        if any(by[a] == "proposed" and g for a, g in grades.items()):
            provisional = True  # a proposed positive shapes the ideal ranking
        for mode in modes:
            ids = fetch(it["param"]["q"], mode)
            s = score_query(ids, grades, k)
            provisional |= any(by.get(a) == "proposed" for a in ids[:k])
            rows.append({"kind": it["kind"], "query": it["query"], "mode": mode, "ids": ids[:k], **s})
    return rows, provisional


def report(rows: list[dict], modes, k: int, provisional: bool) -> str:
    out = []
    head = (
        "PROVISIONAL: scored with proposed grades nobody has checked"
        if provisional
        else "all grades confirmed"
    )
    out.append(f"graded eval, k={k} ({head})\n")
    kinds = sorted({r["kind"] for r in rows}) + ["ALL"]
    w = max(map(len, kinds)) + 2
    out.append(f"{'kind':<{w}}{'mode':<9}{'n':>4}{'nDCG@' + str(k):>10}{'P@' + str(k):>8}{'judged':>8}")
    for kind in kinds:
        for mode in modes:
            rs = [r for r in rows if r["mode"] == mode and (kind == "ALL" or r["kind"] == kind)]
            if not rs:
                continue
            nd, p, j = (sum(r[key] for r in rs) / len(rs) for key in ("ndcg", "p", "judged"))
            out.append(f"{kind:<{w}}{mode:<9}{len(rs):>4}{nd:>10.3f}{p:>8.3f}{j:>8.2f}")
    out.append("\npaired on nDCG, same queries (wins-losses-ties, exact sign test):")
    by = {(r["query"], r["mode"]): r["ndcg"] for r in rows}
    queries = sorted({r["query"] for r in rows})
    for a, b in combinations(modes, 2):
        w = sum(1 for q in queries if by[(q, a)] > by[(q, b)] + 1e-12)
        lo = sum(1 for q in queries if by[(q, b)] > by[(q, a)] + 1e-12)
        t = len(queries) - w - lo
        out.append(f"  {a} vs {b}: {w}-{lo}-{t}, p = {sign_test(w, lo):.3g}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pool", default="eval/graded_pool.json")
    ap.add_argument("--base", default="http://localhost:8090")
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--modes", default=",".join(MODES))
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--json", default="", help="write per-query rows here")
    args = ap.parse_args(argv)

    items = json.loads(Path(args.pool).read_text())["items"]
    modes = tuple(args.modes.split(","))
    ungraded = sum(1 for it in items for c in it["candidates"] if c.get("grade") is None)
    if ungraded:
        print(f"warning: {ungraded} pool candidates are ungraded and count as 0", file=sys.stderr)
    rows, provisional = evaluate(
        items, lambda q, mode: search(args.base, q, mode, args.k, args.timeout), modes, args.k
    )
    print(report(rows, modes, args.k, provisional))
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
