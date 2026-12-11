#!/usr/bin/env python3
"""Build judgment pools for graded relevance (P2-4): the union of every mode's top-k for
each query, so nDCG@k is computed over results someone actually looked at.

    python3 scripts/eval_pool.py      # paraphrase30 + paraphrase + paraphrase100

Each candidate records which modes returned it and at what rank. The golden set's expected
paper is always included and pre-graded 2; everything else starts ungraded (null). Grades
are added by hand (or proposed, then confirmed) in eval/graded.json; see scripts/grade_eval.py.
Re-running keeps existing grades for candidates that are still in the pool.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

MODES = ("vector", "keyword", "hybrid")


def search(base: str, q: str, mode: str, k: int, timeout: float) -> list[dict]:
    url = f"{base.rstrip('/')}/search?" + urllib.parse.urlencode({"q": q, "mode": mode, "limit": k})
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - our own API
        payload = json.load(resp)
    return [r for r in payload.get("results", []) if isinstance(r, dict) and r.get("arxiv_id")]


def build(
    golden: list[dict], kinds: set[str], base: str, k: int, timeout: float, old: dict[str, dict]
) -> list[dict]:
    items: list[dict] = []
    by_query: dict[str, dict] = {}
    for item in golden:
        if (kinds and item.get("kind") not in kinds) or "q" not in item.get("param", {}):
            continue
        q = item["param"]["q"]
        if item["query"] in by_query:  # the same text in two files is one query, not two
            by_query[item["query"]].setdefault("also_in", []).append(item["kind"])
            continue
        cands: dict[str, dict] = {}
        for mode in MODES:
            for rank, row in enumerate(search(base, q, mode, k, timeout), start=1):
                c = cands.setdefault(
                    row["arxiv_id"], {"arxiv_id": row["arxiv_id"], "title": row.get("title", ""), "ranks": {}}
                )
                c["ranks"][mode] = rank
        for e in item.get("expect", []):
            cands.setdefault(e, {"arxiv_id": e, "title": "", "ranks": {}})
        prev = {c["arxiv_id"]: c for c in old.get(item["query"], {}).get("candidates", [])}
        for c in cands.values():
            if c["arxiv_id"] in item.get("expect", []):
                c["grade"], c["by"] = 2, "golden"
            else:
                p = prev.get(c["arxiv_id"], {})
                c["grade"], c["by"] = p.get("grade"), p.get("by")
        ordered = sorted(cands.values(), key=lambda c: (min(c["ranks"].values(), default=99), c["arxiv_id"]))
        items.append(
            {
                "kind": item["kind"],
                "query": item["query"],
                "param": item["param"],
                "expect": item.get("expect", []),
                "candidates": ordered,
            }
        )
        by_query[item["query"]] = items[-1]
    return items


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument(
        "--golden",
        nargs="+",
        default=["eval/paraphrase30.json", "eval/paraphrase.json", "eval/paraphrase100.json"],
        help="query files (golden format); topical queries, not verbatim fragments",
    )
    ap.add_argument("--kinds", default="", help="comma-separated kinds to keep (default: all with q=)")
    ap.add_argument("--base", default="http://localhost:8090")
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--out", default="eval/graded_pool.json")
    args = ap.parse_args(argv)

    golden = [i for g in args.golden for i in json.loads(Path(g).read_text())["items"]]
    out = Path(args.out)
    old = {i["query"]: i for i in json.loads(out.read_text())["items"]} if out.exists() else {}
    items = build(golden, set(filter(None, args.kinds.split(","))), args.base, args.k, args.timeout, old)
    sizes = [len(i["candidates"]) for i in items]
    doc = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": args.golden,
        "kinds": args.kinds or "all",
        "k": args.k,
        "modes": list(MODES),
        "grades": {
            "2": "the paper the query was written from (or as good)",
            "1": "relevant: a reader of this query would want it in the top 10",
            "0": "not relevant",
            "null": "not graded yet",
        },
        "by": {
            "golden": "the query's source paper",
            "proposed": "suggested, not yet checked by a person",
            "confirmed": "checked by a person (scripts/grade_eval.py)",
        },
        "items": items,
    }
    out.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    print(
        f"{len(items)} queries, pool sizes min {min(sizes)} / mean {sum(sizes) / len(sizes):.1f} / "
        f"max {max(sizes)}, {sum(sizes)} candidates, "
        f"{sum(1 for i in items for c in i['candidates'] if c['grade'] is None)} ungraded -> {out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
