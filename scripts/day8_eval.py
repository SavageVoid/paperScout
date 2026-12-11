#!/usr/bin/env python3
"""Score retrieval against the golden set. Standard library only.

Prints, and can write, one table per mode and kind:

  n     how many queries of that kind were run
  hit@1 fraction where the expected paper was ranked first
  recall@k  mean fraction of expected IDs found in the top k
  MRR   mean reciprocal rank of the first expected ID (0 when missed)
  ms    mean client-side latency

The point is not a single headline number. It is the per-kind split: keyword search should
own exact titles, vector search should own paraphrased phrases, and author search should
return one paper rather than a page. If vector loses on phrases, something is wrong with
the embeddings, and that is information the RAG layer cannot give you later.

It calls the pinned /v1 API (`/v1/search`, `/readyz`), whose response shape is fixed by
contracts/openapi.json, and parses it strictly: a response without a `results` list, or a
result without an `arxiv_id`, is counted as a request error, never scored as a miss. A
renamed field then stops `make eval` with exit 2 instead of reading as a quality drop.

    python3 scripts/day8_eval.py --golden eval/golden.json --write EVAL.md

For a paired comparison, keep the per-query results and compare two runs:

    DOCPULSE_EVAL_PREFIX=on  python3 scripts/day8_eval.py --json a.json
    DOCPULSE_EVAL_PREFIX=off python3 scripts/day8_eval.py --json b.json
    python3 scripts/compare_eval.py a.json b.json

`--write FILE` replaces only the block between the two GENERATED markers when FILE
has them, so hand-written analysis around the table survives a rerun. An existing
file without markers is refused rather than overwritten; a new file is written whole.

`--modes vector,hybrid` replaces the modes run for every non-author kind, so two
modes can be compared on identical queries.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SEARCH_PATH = "/v1/search"
READY_PATH = "/readyz"

MODE_FOR_KIND = {
    "title": ("keyword", "vector"),
    "phrase": ("vector", "keyword"),
    "paraphrase": ("vector", "keyword"),
    "para_easy": ("vector", "keyword"),
    "para_med": ("vector", "keyword"),
    "para_hard": ("vector", "keyword"),
    "author": ("author",),
}


#: None leaves the API's own default alone; True/False forces the bge query
#: instruction on or off for every non-author query this run makes. Read from the
#: environment so the comparison needs no new argparse plumbing -- and so a scorer
#: run in a loop cannot silently forget the flag.
def _prefix_from_env() -> bool | None:
    want = os.environ.get("DOCPULSE_EVAL_PREFIX", "").strip().lower()
    if want in ("on", "true", "1"):
        return True
    if want in ("off", "false", "0"):
        return False
    return None


PREFIX: bool | None = _prefix_from_env()


def build_url(base: str, item: dict, mode: str, k: int) -> str:
    """Author mode gets `author=`, everything else gets `q=`.

    Items built by day8_golden_from_corpus.py carry an explicit `param` dict, so the
    scorer never has to guess which token was the surname.
    """
    params = {"mode": mode, "limit": str(k)}
    param = item.get("param") or {}
    if mode == "author":
        # 422: "mode must be one of vector, keyword" -- author is inferred
        params.pop("mode", None)
        params["author"] = param.get("author") or item["query"].split()[0]
    else:
        params["q"] = param.get("q") or item["query"]
    # Author mode has no encoder, so an instruction there would be a lie.
    if PREFIX is not None and mode != "author":
        params["prefix"] = "true" if PREFIX else "false"
    return f"{base.rstrip('/')}{SEARCH_PATH}?" + urllib.parse.urlencode(params)


def fetch(url: str, timeout: float) -> tuple[dict, float]:
    started = time.perf_counter()
    with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - local URL
        body = resp.read()
    ms = (time.perf_counter() - started) * 1000.0
    return json.loads(body), ms


class ContractError(ValueError):
    """A /v1/search response that does not have the shape contracts/openapi.json pins."""


def result_ids(payload: object) -> list[str]:
    """The ranked arxiv_ids of a /v1/search response, or ContractError.

    Strict on purpose: a missing `results` list or `arxiv_id` is an API defect, and
    scoring it as "nothing found" would look like a retrieval regression.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ContractError("response has no 'results' list")
    ids = []
    for i, row in enumerate(payload["results"], start=1):
        value = row.get("arxiv_id") if isinstance(row, dict) else None
        if not isinstance(value, str) or not value:
            raise ContractError(f"result {i} has no 'arxiv_id'")
        ids.append(value)
    return ids


def score(ids: list[str], expect: list[str], k: int) -> tuple[float, float, int]:
    """recall@k, reciprocal rank of the first expected id, and its 1-based rank."""
    top = ids[:k]
    found = sum(1 for e in expect if e in top)
    recall = found / len(expect) if expect else 0.0
    rank = 0
    for i, got in enumerate(top, start=1):
        if got in expect:
            rank = i
            break
    rr = 1.0 / rank if rank else 0.0
    return recall, rr, rank


def modes_for(kind: str, override: tuple[str, ...] | None) -> tuple[str, ...]:
    """The modes a kind is scored in. Author kinds are never overridden: they have
    no `q=` to send to another mode."""
    default = MODE_FOR_KIND.get(kind, ("keyword",))
    if override and default != ("author",):
        return override
    return default


def prefix_applied(payload: dict) -> bool | None:
    """What the API says it did with the query instruction on this request.

    The echo, not the request flag, is the evidence: a run whose flag never reached
    the encoder once produced bit-identical tables and looked like "no effect".
    """
    echo = payload.get("query_prefix")
    if isinstance(echo, dict) and isinstance(echo.get("applied"), bool):
        return echo["applied"]
    return None


def run(
    goldens: list[dict],
    base: str,
    k: int,
    timeout: float,
    modes: tuple[str, ...] | None = None,
) -> dict:
    results: dict[tuple[str, str], dict] = {}
    rows: list[dict] = []
    try:  # one discarded request, so the first timed query is not the cold start
        fetch(f"{base.rstrip('/')}{SEARCH_PATH}?mode=vector&q=warmup&limit=1", timeout)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        pass
    misses: list[dict] = []
    errors: list[str] = []

    for item in goldens:
        kind = item.get("kind", "title")
        expect = item.get("expect") or []
        for mode in modes_for(kind, modes):
            url = build_url(base, item, mode, k)
            key = (kind, mode)
            bucket = results.setdefault(
                key, {"n": 0, "hit1": 0, "recall": [], "rr": [], "ms": [], "empty": 0}
            )
            try:
                payload, ms = fetch(url, timeout)
                ids = result_ids(payload)
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ContractError) as exc:
                errors.append(f"{mode}: {item['query'][:50]} → {exc}")
                continue
            recall, rr, rank = score(ids, expect, k)
            rows.append(
                {
                    "kind": kind,
                    "mode": mode,
                    "query": item["query"],
                    "expect": expect,
                    "ids": ids[:k],
                    "rank": rank,
                    "rr": rr,
                    "recall": recall,
                    "ms": round(ms, 2),
                    "prefix_applied": prefix_applied(payload),
                }
            )
            bucket["n"] += 1
            bucket["hit1"] += 1 if rank == 1 else 0
            bucket["recall"].append(recall)
            bucket["rr"].append(rr)
            bucket["ms"].append(ms)
            if not ids:
                bucket["empty"] += 1
            if recall == 0.0:
                misses.append(
                    {"kind": kind, "mode": mode, "query": item["query"], "expect": expect, "got": ids[:5]}
                )
    return {"results": results, "misses": misses, "errors": errors, "rows": rows}


def run_header(path: Path, base: str, k: int, timeout: float, modes) -> dict:
    """The conditions a run was made under, so two files can be checked for
    comparability before anything is compared."""
    header = {
        "golden": str(path),
        "golden_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "k": k,
        "base": base,
        "prefix": {True: "on", False: "off", None: "api-default"}[PREFIX],
        "modes_override": list(modes) if modes else None,
        "started_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    try:
        health, _ = fetch(f"{base.rstrip('/')}{READY_PATH}", timeout)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        header["health_error"] = str(exc)
        return header
    model = health.get("model") or {}
    header.update(
        n_meta=health.get("n_meta"),
        n_vectors=health.get("n_vectors"),
        model_id=model.get("model_id"),
        model_fingerprint=model.get("fingerprint"),
        api_prefix_default=bool(health.get("query_prefix")),
    )
    if PREFIX is None:
        header["prefix"] = "api-default ({})".format("on" if header["api_prefix_default"] else "off")
    return header


def table(results: dict) -> str:
    lines = [
        "| kind | mode | n | hit@1 | recall@k | MRR | mean ms | empty |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for (kind, mode), b in sorted(results.items()):
        n = b["n"]
        if not n:
            continue
        lines.append(
            f"| {kind} | {mode} | {n} | {b['hit1'] / n:.2f} | "
            f"{statistics.fmean(b['recall']):.3f} | {statistics.fmean(b['rr']):.3f} | "
            f"{statistics.fmean(b['ms']):.1f} | {b['empty']} |"
        )
    return "\n".join(lines) + "\n"


BEGIN_MARK = "<!-- BEGIN GENERATED by scripts/day8_eval.py: do not edit by hand -->"
END_MARK = "<!-- END GENERATED -->"


def report_block(header: dict, n_items: int, report: str, misses: list[dict], k: int) -> str:
    """The generated part of a report: conditions, the table, the misses."""
    corpus = header.get("n_meta")
    body = [
        f"Golden set `{header['golden']}` ({n_items} queries, sha256 "
        f"`{header['golden_sha256'][:12]}`), k={k}, **{corpus if corpus is not None else '?'} "
        f"papers**, model `{header.get('model_id')}` (`{header.get('model_fingerprint')}`), "
        f"query instruction: {header['prefix']}, run {header['started_at']}.",
        "",
        "Quality columns are deterministic on a fixed corpus; `mean ms` moves by up to "
        "±50 % between identical runs.",
        "",
        report,
    ]
    if misses:
        body += [
            f"Misses (recall 0 at k={k}): {len(misses)}.",
            "",
            "<details><summary>The misses</summary>",
            "",
            "| kind | mode | query | expected | got |",
            "|---|---|---|---|---|",
        ]
        for miss in misses[:60]:
            query = miss["query"][:60].replace("|", "\\|")
            body.append(
                f"| {miss['kind']} | {miss['mode']} | {query} | "
                f"{miss['expect'][0]} | {', '.join(miss['got'][:3]) or '—'} |"
            )
        body += ["", "</details>"]
    return "\n".join(body).rstrip() + "\n"


def write_report(out: Path, block: str) -> None:
    """Splice the block between the markers, or write a new file; never clobber."""
    wrapped = f"{BEGIN_MARK}\n{block}{END_MARK}"
    if not out.exists():
        out.write_text(f"# Retrieval evaluation\n\n{wrapped}\n", encoding="utf-8")
        return
    text = out.read_text(encoding="utf-8")
    if text.count(BEGIN_MARK) != 1 or text.count(END_MARK) != 1:
        raise SystemExit(
            f"{out} exists and has no single GENERATED block; refusing to overwrite it. "
            "Add the two markers where the table belongs, or write to a new file."
        )
    head, rest = text.split(BEGIN_MARK, 1)
    _, tail = rest.split(END_MARK, 1)
    out.write_text(head + wrapped + tail, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="score retrieval against the golden set")
    parser.add_argument("--golden", default="eval/golden.json")
    parser.add_argument("--base", default="http://localhost:8090")
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--write", default="", help="markdown file to write, e.g. EVAL.md")
    parser.add_argument("--json", default="", help="per-query results for compare_eval.py")
    parser.add_argument(
        "--modes",
        default="",
        help="comma list replacing the modes of every non-author kind, e.g. vector,hybrid",
    )
    args = parser.parse_args(argv)
    modes = tuple(m.strip() for m in args.modes.split(",") if m.strip()) or None

    path = Path(args.golden)
    if not path.is_file():
        raise SystemExit(f"{path} not found — build it first with day8_golden_from_corpus.py")

    goldens = json.loads(path.read_text(encoding="utf-8")).get("items", [])
    if not goldens:
        raise SystemExit(f"{path} contains no items")

    header = run_header(path, args.base, args.k, args.timeout, modes)
    run_out = run(goldens, args.base, args.k, args.timeout, modes)
    report = table(run_out["results"])
    print(report)

    if run_out["errors"]:
        print(f"{len(run_out['errors'])} request errors, first 3:")
        for line in run_out["errors"][:3]:
            print("  " + line)

    print(f"{len(run_out['misses'])} queries with recall 0 at k={args.k}")
    for miss in run_out["misses"][:5]:
        print(f"  [{miss['mode']}] {miss['query'][:60]} → expected {miss['expect'][0]}")

    if args.json:
        out = Path(args.json)
        doc = {**header, "n_rows": len(run_out["rows"]), "errors": run_out["errors"], "rows": run_out["rows"]}
        out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {out} ({len(run_out['rows'])} rows)")

    if args.write:
        out = Path(args.write)
        if run_out["errors"]:
            raise SystemExit(f"{len(run_out['errors'])} request errors; not writing {out}")
        write_report(out, report_block(header, len(goldens), report, run_out["misses"], args.k))
        print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
