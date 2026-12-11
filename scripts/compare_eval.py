#!/usr/bin/env python3
"""Paired comparison of two day8_eval.py --json runs. Standard library only.

Two headline rates (0.400 vs 0.333) cannot say whether a setting helped: at n=60
the unpaired 95 % interval is about +/-0.17. Both runs ask the *same* queries, so
the informative quantity is how many queries changed outcome, and in which
direction. For each kind and mode this prints the 2x2 flip table

                    found in B   missed in B
    found in A        both         A only
    missed in A      B only        neither

and an exact McNemar p-value on the two off-diagonal cells. Ten flips nine-to-one
is a signal; six-to-four is noise, and the p-value says so.

    python3 scripts/compare_eval.py a.json b.json
    python3 scripts/compare_eval.py a.json b.json --metric hit1 --show 10
    python3 scripts/compare_eval.py run.json run.json --mode-a vector --mode-b hybrid

`--mode-a/--mode-b` compare two modes on the same queries (one file may serve as
both sides).

As a regression gate (`make eval`), A is the committed baseline and B the new run:

    python3 scripts/compare_eval.py eval/baselines/golden.json run.json --fail-on-regression

That exits 1 when any group has more "A only" than "B only" flips (found before,
missed now) with McNemar p below --alpha (default 0.05), and lists those queries.
In gate mode the corpus and model must also match, and every request must have
succeeded: flips between different corpora, or against a half-answering API,
measure nothing.

Exit status: 0 compared (and no regression), 1 regression, 2 not comparable.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path

#: header fields that must match for a comparison to mean anything
MUST_MATCH = ("golden_sha256", "k")
#: header fields that should match; a difference is reported, not fatal
SHOULD_MATCH = ("n_meta", "n_vectors", "model_fingerprint", "base")
#: in gate mode these must match too: flips between two corpora mean nothing
GATE_MUST_MATCH = ("n_meta", "n_vectors", "model_fingerprint")


def mcnemar_exact(a_only: int, b_only: int) -> float:
    """Two-sided exact McNemar p: a binomial test of the discordant pairs at 1/2."""
    n = a_only + b_only
    if n == 0:
        return 1.0
    low = min(a_only, b_only)
    tail = sum(math.comb(n, i) for i in range(low + 1)) / 2**n
    return min(1.0, 2.0 * tail)


def outcome(row: dict, metric: str, k: int) -> bool:
    rank = int(row.get("rank") or 0)
    if metric == "hit1":
        return rank == 1
    return 0 < rank <= k


def keyed(rows: list[dict], mode: str | None) -> dict[tuple, dict]:
    """Index rows by (kind, mode-or-*, query, expect, occurrence).

    With an explicit mode the mode is dropped from the key, so rows from two
    different modes pair on the query. Repeated identical queries are told apart
    by their occurrence number rather than silently collapsed.
    """
    out: dict[tuple, dict] = {}
    seen: Counter = Counter()
    for row in rows:
        if mode is not None and row.get("mode") != mode:
            continue
        base = (
            row.get("kind"),
            "*" if mode is not None else row.get("mode"),
            row.get("query"),
            tuple(row.get("expect") or ()),
        )
        out[base + (seen[base],)] = row
        seen[base] += 1
    return out


def compare(
    a_rows: list[dict],
    b_rows: list[dict],
    *,
    metric: str = "found",
    k: int = 10,
    mode_a: str | None = None,
    mode_b: str | None = None,
) -> dict:
    """Pair the runs and count flips per (kind, mode) group."""
    if (mode_a is None) != (mode_b is None):
        raise ValueError("give both --mode-a and --mode-b, or neither")
    a = keyed(a_rows, mode_a)
    b = keyed(b_rows, mode_b)
    groups: dict[tuple[str, str], dict] = {}
    for key in sorted(a.keys() & b.keys(), key=repr):
        ra, rb = a[key], b[key]
        label = key[1] if mode_a is None else f"{mode_a} vs {mode_b}"
        g = groups.setdefault(
            (key[0], label),
            {
                "both": 0,
                "a_only": 0,
                "b_only": 0,
                "neither": 0,
                "flips": [],
                "identical_lists": 0,
                "n": 0,
                "rr_a": 0.0,
                "rr_b": 0.0,
            },
        )
        fa, fb = outcome(ra, metric, k), outcome(rb, metric, k)
        cell = "both" if fa and fb else "a_only" if fa else "b_only" if fb else "neither"
        g[cell] += 1
        g["n"] += 1
        g["rr_a"] += float(ra.get("rr") or 0.0)
        g["rr_b"] += float(rb.get("rr") or 0.0)
        if ra.get("ids") == rb.get("ids"):
            g["identical_lists"] += 1
        if cell in ("a_only", "b_only"):
            g["flips"].append(
                {
                    "cell": cell,
                    "query": ra.get("query"),
                    "expect": (ra.get("expect") or [""])[0],
                    "rank_a": ra.get("rank") or 0,
                    "rank_b": rb.get("rank") or 0,
                }
            )
    for g in groups.values():
        g["p"] = mcnemar_exact(g["a_only"], g["b_only"])
    return {
        "groups": groups,
        "unpaired_a": len(a.keys() - b.keys()),
        "unpaired_b": len(b.keys() - a.keys()),
    }


def comparability(ha: dict, hb: dict, *, gate: bool = False) -> tuple[list[str], list[str]]:
    """(fatal problems, warnings) from the two run headers."""
    must = MUST_MATCH + (GATE_MUST_MATCH if gate else ())
    fatal = [f"{f}: {ha.get(f)!r} vs {hb.get(f)!r}" for f in must if ha.get(f) != hb.get(f)]
    warn = [
        f"{f}: {ha.get(f)!r} vs {hb.get(f)!r}"
        for f in SHOULD_MATCH
        if f not in must and ha.get(f) != hb.get(f)
    ]
    return fatal, warn


def regressions(result: dict, alpha: float) -> list[tuple[tuple[str, str], dict]]:
    """Groups where B lost significantly more queries than it gained."""
    return [
        (key, g)
        for key, g in sorted(result["groups"].items())
        if g["a_only"] > g["b_only"] and g["p"] < alpha
    ]


def render_regressions(found: list[tuple[tuple[str, str], dict]], alpha: float) -> str:
    out = ["", f"## REGRESSION (more A only than B only, p < {alpha:g})", ""]
    for (kind, mode), g in found:
        out.append(f"- **{kind} / {mode}**: {g['a_only']} lost, {g['b_only']} gained, p = {g['p']:.3g}")
        for f in g["flips"]:
            if f["cell"] == "a_only":
                query = str(f["query"])[:70]
                out.append(
                    f"    - lost: {query} -> expected {f['expect']} (rank {fmt_rank(f['rank_a'])} -> —)"
                )
    return "\n".join(out) + "\n"


def delivery(rows: list[dict]) -> str:
    """How many requests the API says applied the query instruction."""
    c = Counter(r.get("prefix_applied") for r in rows if r.get("mode") != "author")
    return f"applied true {c.get(True, 0)}, false {c.get(False, 0)}, unreported {c.get(None, 0)}"


def fmt_rank(rank: int) -> str:
    return str(rank) if rank else "—"


def render(
    result: dict,
    ha: dict,
    hb: dict,
    *,
    metric: str,
    k: int,
    show: int,
    names: tuple[str, str],
    warnings: list[str],
    a_rows: list[dict],
    b_rows: list[dict],
) -> str:
    na, nb = names
    what = "hit@1" if metric == "hit1" else f"found in top {k}"
    out = [
        f"# Paired comparison: {na} (A) vs {nb} (B)",
        "",
        f"Outcome per query: **{what}**. p is the exact two-sided McNemar test on the",
        "discordant pairs; it says whether the flips lean one way more than chance would.",
        "",
        f"- A: prefix={ha.get('prefix')}, modes={ha.get('modes_override') or 'default'}, "
        f"{ha.get('n_meta')} papers, {ha.get('started_at')}; {delivery(a_rows)}",
        f"- B: prefix={hb.get('prefix')}, modes={hb.get('modes_override') or 'default'}, "
        f"{hb.get('n_meta')} papers, {hb.get('started_at')}; {delivery(b_rows)}",
    ]
    if warnings:
        out.append(f"- **Differs between runs:** {'; '.join(warnings)}")
    if result["unpaired_a"] or result["unpaired_b"]:
        out.append(
            f"- **Unpaired rows:** {result['unpaired_a']} only in A, "
            f"{result['unpaired_b']} only in B (request errors, or different modes)"
        )
    out += [
        "",
        "| kind | mode | n | both | A only | B only | neither | p | MRR A | MRR B |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    no_treatment = True
    for (kind, mode), g in sorted(result["groups"].items()):
        n = g["n"]
        out.append(
            f"| {kind} | {mode} | {n} | {g['both']} | **{g['a_only']}** | **{g['b_only']}** | "
            f"{g['neither']} | {g['p']:.3g} | {g['rr_a'] / n:.3f} | {g['rr_b'] / n:.3f} |"
        )
        if g["identical_lists"] != n:
            no_treatment = False
    if result["groups"] and no_treatment:
        out += [
            "",
            "**Every ranked list is identical in A and B.** That is the signature of a",
            "treatment that never reached the system, not of a treatment with no effect.",
            "Check the delivery line above before reading anything into this table.",
        ]
    if show:
        flips = [(kind, mode, f) for (kind, mode), g in sorted(result["groups"].items()) for f in g["flips"]]
        if flips:
            out += [
                "",
                f"## Flipped queries (first {show})",
                "",
                "| kind | mode | flip | query | expected | rank A | rank B |",
                "|---|---|---|---|---|---|---|",
            ]
            for kind, mode, f in flips[:show]:
                query = str(f["query"])[:60].replace("|", "\\|")
                out.append(
                    f"| {kind} | {mode} | {'A only' if f['cell'] == 'a_only' else 'B only'} | "
                    f"{query} | {f['expect']} | {fmt_rank(f['rank_a'])} | {fmt_rank(f['rank_b'])} |"
                )
    return "\n".join(out) + "\n"


def load(path: str) -> dict:
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(doc.get("rows"), list):
        raise SystemExit(f"{path}: no 'rows' list - was it written by day8_eval.py --json?")
    return doc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="paired comparison of two eval runs")
    ap.add_argument("a")
    ap.add_argument("b")
    ap.add_argument("--metric", choices=("found", "hit1"), default="found")
    ap.add_argument("--mode-a", default=None)
    ap.add_argument("--mode-b", default=None)
    ap.add_argument("--show", type=int, default=20, help="flipped queries to list (0: none)")
    ap.add_argument("--write", default="", help="also write the report to this markdown file")
    ap.add_argument(
        "--fail-on-regression",
        action="store_true",
        help="exit 1 if B significantly loses queries A found (A = baseline)",
    )
    ap.add_argument("--alpha", type=float, default=0.05, help="significance level for --fail-on-regression")
    args = ap.parse_args(argv)

    da, db = load(args.a), load(args.b)
    gate = args.fail_on_regression
    fatal, warnings = comparability(da, db, gate=gate)
    if gate:
        for name, doc in (("A", da), ("B", db)):
            if doc.get("errors"):
                fatal.append(f"{name} had {len(doc['errors'])} request errors")
    if fatal:
        print("not comparable: " + "; ".join(fatal), file=sys.stderr)
        return 2
    k = int(da.get("k") or 10)
    try:
        result = compare(
            da["rows"], db["rows"], metric=args.metric, k=k, mode_a=args.mode_a, mode_b=args.mode_b
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not result["groups"]:
        print("no paired rows: the runs share no (kind, mode, query)", file=sys.stderr)
        return 2
    report = render(
        result,
        da,
        db,
        metric=args.metric,
        k=k,
        show=args.show,
        names=(Path(args.a).name, Path(args.b).name),
        warnings=warnings,
        a_rows=da["rows"],
        b_rows=db["rows"],
    )
    if gate and (result["unpaired_a"] or result["unpaired_b"]):
        print(
            f"not comparable: {result['unpaired_a']} rows only in A, {result['unpaired_b']} only in B",
            file=sys.stderr,
        )
        return 2
    found = regressions(result, args.alpha) if gate else []
    if found:
        report += render_regressions(found, args.alpha)
    print(report, end="")
    if args.write:
        Path(args.write).write_text(report, encoding="utf-8")
        print(f"wrote {args.write}")
    if gate:
        print("regression gate: " + ("FAIL" if found else "pass"))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
