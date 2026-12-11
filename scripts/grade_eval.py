#!/usr/bin/env python3
"""Confirm (or correct) proposed relevance grades, one query per screen.

    python3 scripts/grade_eval.py                 # eval/graded_pool.json, unconfirmed queries only
    python3 scripts/grade_eval.py --all           # revisit confirmed ones too

Each screen lists the query's pool with the current grade per candidate:
    Enter        accept the screen as shown (every grade on it becomes "confirmed")
    3=1 7=0      set candidate 3 to grade 1 and candidate 7 to 0, then show the screen again
    s            skip this query for now
    q            save and quit
Grades: 2 = the source paper or as good, 1 = relevant (want it in the top 10), 0 = not.
The file is saved after every confirmed query, so quitting loses nothing.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

EDIT = re.compile(r"^(\d+)=([012])$")


def apply_edits(item: dict, text: str) -> list[str]:
    """Apply 'i=g' tokens to item's candidates; return the tokens that were not understood."""
    bad = []
    for tok in text.split():
        m = EDIT.match(tok)
        if not m or int(m.group(1)) >= len(item["candidates"]):
            bad.append(tok)
            continue
        c = item["candidates"][int(m.group(1))]
        c["grade"], c["by"] = int(m.group(2)), "confirmed"
    return bad


def confirm(item: dict) -> None:
    for c in item["candidates"]:
        if c.get("by") != "golden":
            c["by"] = "confirmed"


def is_confirmed(item: dict) -> bool:
    return all(c.get("by") in ("golden", "confirmed") for c in item["candidates"])


def show(item: dict, n: int, total: int) -> None:
    print(f"\n[{n}/{total}] {item['kind']}: {item['query']}")
    for i, c in enumerate(item["candidates"]):
        mark = {"golden": "G", "confirmed": "c", "proposed": "?"}.get(c.get("by"), " ")
        title = c["title"] or f"(source paper {c['arxiv_id']}, not in any top-10)"
        print(f"  {i:>2} [{c['grade']}{mark}] {title[:100]}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--pool", default="eval/graded_pool.json")
    ap.add_argument("--all", action="store_true", help="include queries already confirmed")
    args = ap.parse_args(argv)

    path = Path(args.pool)
    doc = json.loads(path.read_text())
    todo = [it for it in doc["items"] if args.all or not is_confirmed(it)]
    print(
        f"{len(todo)} of {len(doc['items'])} queries to review. Enter = accept, 3=1 = change, s = skip, q = quit"
    )
    for n, item in enumerate(todo, start=1):
        while True:
            show(item, n, len(todo))
            try:
                ans = input("> ").strip()
            except EOFError:
                ans = "q"
            if ans == "q":
                path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
                print(f"saved; {sum(map(is_confirmed, doc['items']))} of {len(doc['items'])} confirmed")
                return 0
            if ans == "s":
                break
            if ans == "":
                confirm(item)
                path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
                break
            bad = apply_edits(item, ans)
            if bad:
                print(f"  not understood: {' '.join(bad)} (use index=grade, e.g. 3=1)")
    path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    print(f"done; {sum(map(is_confirmed, doc['items']))} of {len(doc['items'])} confirmed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
