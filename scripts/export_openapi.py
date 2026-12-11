#!/usr/bin/env python3
"""Write (or check) the search API's OpenAPI schema at contracts/openapi.json.

    python3 scripts/export_openapi.py          # rewrite the snapshot
    python3 scripts/export_openapi.py --check  # exit 1 if the API no longer matches it

The snapshot is the reviewed contract: tests/test_openapi_snapshot.py fails when
the API and the file differ, so a schema change has to be committed on purpose
and shows up in the diff. Needs fastapi (requirements-search.txt), no database
and no model: the app is built with a stub database and the hash encoder.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "contracts" / "openapi.json"


def current_schema() -> dict:
    sys.path.insert(0, str(ROOT / "src"))
    from docpulse.embed.config import EmbeddingSettings
    from docpulse.embed.encoder import HashEncoder
    from docpulse.search.api import create_app
    from docpulse.search.config import SearchSettings

    settings = SearchSettings(embedding=EmbeddingSettings(dsn="postgresql://u@h/db", dim=8))
    app = create_app(settings=settings, db=object(), encoder=HashEncoder(dim=8))
    return app.openapi()


def render(schema: dict) -> str:
    return json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="compare only; exit 1 on a difference")
    args = ap.parse_args(argv)

    text = render(current_schema())
    if args.check:
        if not SNAPSHOT.exists() or SNAPSHOT.read_text(encoding="utf-8") != text:
            print(
                f"{SNAPSHOT.relative_to(ROOT)} is out of date: run scripts/export_openapi.py", file=sys.stderr
            )
            return 1
        print(f"{SNAPSHOT.relative_to(ROOT)} matches the API")
        return 0
    SNAPSHOT.write_text(text, encoding="utf-8")
    print(f"wrote {SNAPSHOT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
