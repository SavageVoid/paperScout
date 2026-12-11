#!/usr/bin/env python3
"""Export the demo corpus: a small, fixed slice of the real one that `make demo` loads.

    python3 scripts/demo_export.py                 # writes data/demo/<asset> and demo/manifest.json
    python3 scripts/demo_export.py --distractors 4000 --version v1

Run by the maintainer against the full stack; a reviewer never needs it. The
result is published as a GitHub release asset (never committed) and pinned by
sha256 in demo/manifest.json, which scripts/demo_load.sh verifies.

What goes in:
  * every paper any committed eval set expects (eval/*.json "expect" lists, read
    from git HEAD), so every golden query can still find its answer;
  * N distractors, chosen by md5(arxiv_id) order among the rest: no judgement,
    reproducible from the corpus alone, and spread across the whole date range.

Only papers with both metadata and a vector under the current model fingerprint
are eligible. Scores on this corpus are NOT comparable to full-corpus scores:
with fewer near neighbours, retrieval is easier. EVAL.md labels them separately.

Standard library only; talks to Postgres through `docker compose exec postgres`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "demo" / "manifest.json"
OUT_DIR = ROOT / "data" / "demo"
REPO = "SavageVoid/paperScout"
DB = "docpulse_embed"
TABLES = ("embedding_models", "paper_embeddings", "paper_meta")
# paper_meta.fts is GENERATED: it is rebuilt on load and must not be copied.
META_COLUMNS = (
    "arxiv_id, title, abstract, categories, primary_category, published, updated, "
    "version, text_hash, loaded_at, authors, authors_tsv, authors_ci"
)
EMB_COLUMNS = "paper_id, version, text_hash, model_fp, embedding, chars, embedded_at"
MODEL_COLUMNS = "fingerprint, model_id, revision, dim, normalize, template, kind, first_seen"


def compose_env() -> dict[str, str]:
    """compose.env values, without overriding anything the caller exported."""
    env = dict(os.environ)
    for line in (ROOT / "compose.env").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env.setdefault(key, value)
    return env


def pg_user() -> str:
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("POSTGRES_USER="):
            return line.split("=", 1)[1].strip()
    return "postgres"


def exec_pg(args: list[str], *, stdin: str | None = None) -> str:
    cmd = ["docker", "compose", "exec", "-T", "postgres", *args]
    out = subprocess.run(cmd, cwd=ROOT, env=compose_env(), input=stdin, capture_output=True, text=True)
    if out.returncode != 0:
        raise SystemExit(f"{' '.join(args[:2])} failed:\n{out.stderr.strip()}")
    return out.stdout


def psql(sql: str, user: str) -> str:
    return exec_pg(
        ["psql", "-U", user, "-d", DB, "-X", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-c", sql], stdin=None
    )


def copy_out(sql: str, user: str) -> str:
    return exec_pg(
        ["psql", "-U", user, "-d", DB, "-X", "-v", "ON_ERROR_STOP=1", "-c", f"COPY ({sql}) TO STDOUT"]
    )


def committed_eval_sets() -> dict[str, bytes]:
    """eval/*.json as committed at HEAD: uncommitted edits must not shape the demo."""
    listed = subprocess.run(
        ["git", "ls-files", "eval/*.json"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split()
    return {
        path: subprocess.run(
            ["git", "show", f"HEAD:{path}"], cwd=ROOT, capture_output=True, check=True
        ).stdout
        for path in sorted(listed)
    }


def expected_ids() -> tuple[list[str], dict[str, str]]:
    """Every paper a committed eval set expects, and the sha256 of each set read."""
    ids: set[str] = set()
    sets: dict[str, str] = {}
    for path, raw in committed_eval_sets().items():
        data = json.loads(raw)
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            continue
        found = {str(i) for item in items for i in (item.get("expect") or [])}
        if found:
            ids |= found
            sets[path] = hashlib.sha256(raw).hexdigest()
    return sorted(ids), sets


def ids_digest(ids: list[str]) -> str:
    """sha256 of the sorted expected IDs: changes only when an eval set expects new papers."""
    return hashlib.sha256("\n".join(sorted(ids)).encode("utf-8")).hexdigest()


def sql_list(values: list[str]) -> str:
    for value in values:
        if "'" in value:
            raise SystemExit(f"unexpected quote in id {value!r}")
    return ", ".join(f"'{v}'" for v in values)


def schema_sql(user: str) -> str:
    raw = exec_pg(
        ["pg_dump", "-U", user, "-d", DB, "--schema-only", "--no-owner", "--no-privileges"]
        + [arg for table in TABLES for arg in ("-t", f"public.{table}")]
    )
    # \restrict carries a random token (new in pg_dump 16.10): dropping it keeps the
    # dump byte-identical across exports of the same data. psql loads it either way.
    keep = [line for line in raw.splitlines() if not line.startswith(("\\restrict", "\\unrestrict"))]
    return "\n".join(keep) + "\n"


def copy_block(table: str, columns: str, rows: str) -> str:
    return f"COPY public.{table} ({columns}) FROM stdin;\n{rows}\\.\n\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--distractors", type=int, default=4000, help="papers added beyond the expected ones")
    ap.add_argument("--version", default="v1", help="demo corpus version (release tag demo-data-<version>)")
    args = ap.parse_args(argv)

    user = pg_user()
    fp = psql("SELECT DISTINCT model_fp FROM paper_embeddings", user).split()
    if len(fp) != 1:
        raise SystemExit(f"expected exactly one model fingerprint in paper_embeddings, found {fp}")
    fp = fp[0]

    eligible = (
        "SELECT e.paper_id FROM paper_embeddings e JOIN paper_meta m ON m.arxiv_id = e.paper_id "
        f"WHERE e.model_fp = '{fp}'"
    )
    expect, sets = expected_ids()
    present = set(psql(f"{eligible} AND e.paper_id IN ({sql_list(expect)})", user).split())
    missing = sorted(set(expect) - present)
    if missing:
        raise SystemExit(f"{len(missing)} expected papers are not in the corpus, e.g. {missing[:5]}")

    distractors = psql(
        f"{eligible} AND e.paper_id NOT IN ({sql_list(expect)}) "
        f"ORDER BY md5(e.paper_id), e.paper_id LIMIT {int(args.distractors)}",
        user,
    ).split()
    chosen = sorted(set(expect) | set(distractors))
    corpus_n = int(psql("SELECT count(*) FROM paper_embeddings", user).strip())
    in_list = sql_list(chosen)

    body = io.StringIO()
    body.write("-- DocPulse demo corpus. Load with scripts/demo_load.sh (make demo).\n")
    body.write(
        f"-- {len(chosen)} papers: {len(expect)} expected by eval sets + {len(distractors)} distractors.\n"
    )
    body.write("BEGIN;\nCREATE EXTENSION IF NOT EXISTS vector;\n")
    body.write(schema_sql(user))
    body.write(
        copy_block(
            "embedding_models",
            MODEL_COLUMNS,
            copy_out(f"SELECT {MODEL_COLUMNS} FROM embedding_models WHERE fingerprint = '{fp}'", user),
        )
    )
    body.write(
        copy_block(
            "paper_meta",
            META_COLUMNS,
            copy_out(
                f"SELECT {META_COLUMNS} FROM paper_meta WHERE arxiv_id IN ({in_list}) ORDER BY arxiv_id", user
            ),
        )
    )
    body.write(
        copy_block(
            "paper_embeddings",
            EMB_COLUMNS,
            copy_out(
                f"SELECT {EMB_COLUMNS} FROM paper_embeddings WHERE paper_id IN ({in_list}) ORDER BY paper_id",
                user,
            ),
        )
    )
    body.write("ANALYZE public.paper_meta;\nANALYZE public.paper_embeddings;\nCOMMIT;\n")

    asset = f"docpulse-demo-{args.version}.sql.gz"
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / asset
    # mtime=0 and no file name in the header: the same data gives the same bytes.
    raw = body.getvalue().encode("utf-8")
    with open(out_path, "wb") as fh, gzip.GzipFile(filename="", mode="wb", fileobj=fh, mtime=0) as gz:
        gz.write(raw)
    data = out_path.read_bytes()

    model = psql(
        f"SELECT model_id || ' ' || revision FROM embedding_models WHERE fingerprint = '{fp}'", user
    ).split()
    manifest = {
        "version": args.version,
        "asset": asset,
        "url": f"https://github.com/{REPO}/releases/download/demo-data-{args.version}/{asset}",
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "n_papers": len(chosen),
        "n_expected": len(expect),
        "expected_ids_sha256": ids_digest(expect),
        "n_distractors": len(distractors),
        "corpus_n_papers_at_export": corpus_n,
        "model_fp": fp,
        "model_id": model[0] if model else None,
        "model_revision": model[1] if len(model) > 1 else None,
        "selection": "every eval-set expected paper + distractors by md5(arxiv_id) order",
        "eval_sets": sets,
        "exported_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(),
    }
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out_path.relative_to(ROOT)} ({len(data) / 1e6:.1f} MB, {len(chosen)} papers)")
    print(f"wrote {MANIFEST.relative_to(ROOT)}  sha256 {manifest['sha256'][:16]}")
    print(f"publish: attach it to a GitHub release tagged demo-data-{args.version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
