#!/usr/bin/env python3
"""Make PgSearchDb survive the database restarting underneath it.

    python3 scripts/patch_search_db_reconnect.py            # show the diff
    python3 scripts/patch_search_db_reconnect.py --apply    # write it

The bug: ``connect()`` tested ``self._conn is None``. When postgres restarts,
psycopg keeps the (now closed) connection object, so the test passes, the dead
handle is handed out, and every query raises

    OperationalError: the connection is closed

/health reports ``db: down`` and the container stays unhealthy until someone
restarts it. A dead handle has to be discarded, not reused.
"""

from __future__ import annotations

import argparse
import difflib
from pathlib import Path

OLD = """    def connect(self):
        if self._conn is None:
            import psycopg

            self._conn = psycopg.connect(self.dsn, connect_timeout=10, autocommit=True)
        return self._conn
"""

NEW = '''    def connect(self):
        """A connection that survives postgres restarting underneath us.

        `self._conn is None` is not a liveness test. After a database restart
        psycopg still holds the (now closed) connection object, so the old check
        passed, the dead handle was reused, and every query raised
        "OperationalError: the connection is closed" - reported honestly by
        /health as `db: down`, and never repaired, because nothing ever tried to
        reconnect. A closed or broken handle is discarded here instead.

        Belt and braces: `.closed` and `.broken` are psycopg 3 properties and are
        guarded, because a driver that does not expose them must not break search.
        """
        if not self._usable(self._conn):
            import psycopg

            self._conn = psycopg.connect(self.dsn, connect_timeout=10, autocommit=True)
        return self._conn

    @staticmethod
    def _usable(conn) -> bool:
        if conn is None:
            return False
        try:
            return not (conn.closed or conn.broken)
        except AttributeError:
            return True
'''


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--path", default="src/docpulse/search/db.py")
    args = ap.parse_args()

    p = Path(args.path)
    if not p.exists():
        print(f"not found: {p}  (run from the repo root)")
        return 1

    text = p.read_text()
    if "_usable" in text and "survives postgres restarting" in text:
        print("already patched - nothing to do")
        return 0
    if OLD not in text:
        print("anchor not found. The connect() method has changed; inspect it by hand:")
        print("  grep -n -A8 'def connect' " + str(p))
        return 1

    new_text = text.replace(OLD, NEW, 1)
    diff = difflib.unified_diff(
        text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=f"a/{p}",
        tofile=f"b/{p}",
        n=3,
    )
    print("".join(diff))

    if args.apply:
        p.write_text(new_text)
        print(f"\nwritten: {p}")
        print("next:")
        print("  python3 -c \"import ast;ast.parse(open('src/docpulse/search/db.py').read())\"")
        print("  docker compose build searchapi && docker compose up -d searchapi")
        print("  bash scripts/check_resilience.sh")
    else:
        print("\nnothing written. Re-run with --apply.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
