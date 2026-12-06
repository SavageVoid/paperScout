"""Day 4: Postgres/pgvector queries for the search API.

Two tables are involved and they answer different questions:

  paper_embeddings  the vectors, written by Day 3 (never written here).
                    Its key is ``paper_id``, not ``arxiv_id``; the SQL aliases it
                    so the JSON can stay domain-shaped.
  paper_meta        title/abstract/categories/dates, loaded from silver

Keeping metadata in Postgres rather than re-reading parquet per request is what
makes a query a single round trip. ``scripts/day4_load_meta.py`` fills it.

Scoring is cosine similarity on unit-normalised vectors: ``1 - (a <=> b)``.
Sequential scan on purpose at this corpus size; ``make -f day4.mk search-index``
creates the HNSW index when the table grows past the point where it pays.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Iterable, Sequence
from docpulse.search.keyword import search_keyword as run_keyword_search
from docpulse.search.modes import keyword_report, merge_keyword_rows

SEARCH_SQL = """
SELECT e.{idcol} AS arxiv_id,
       1 - (e.embedding <=> %(vec)s::vector) AS score,
       e.version,
       m.title,
       m.abstract,
       m.categories,
       m.published,
       m.updated,
       m.authors
  FROM {table} e
  LEFT JOIN {meta} m ON m.arxiv_id = e.{idcol}
 WHERE e.embedding IS NOT NULL
   AND e.model_fp = %(fp)s
   AND (%(category)s::text IS NULL
        OR %(category)s::text = ANY(string_to_array(coalesce(m.categories, ''), ' ')))
   AND (%(since)s::timestamptz IS NULL OR m.published >= %(since)s::timestamptz)
   AND (%(until)s::timestamptz IS NULL OR m.published <  %(until)s::timestamptz)
 ORDER BY e.embedding <=> %(vec)s::vector
 LIMIT %(limit)s
"""

PAPER_SQL = """
SELECT m.arxiv_id, m.title, m.abstract, m.categories, m.published, m.updated,
       m.authors,
       e.version, e.model_fp, (e.embedding IS NOT NULL) AS has_vector
  FROM {meta} m
  LEFT JOIN {table} e ON e.{idcol} = m.arxiv_id
 WHERE m.arxiv_id = %(id)s
"""

COUNT_SQL = "SELECT count(*) FROM {meta}"

# Runs that count for a job's status: for ingest_dag only scheduled ones.
_COUNTED = "(job <> 'ingest_dag' OR run_type = 'scheduled')"

PIPELINE_JOBS_SQL = f"""
WITH ok AS (
  SELECT job, max(finished_at) FILTER (WHERE status = 'success') AS last_success
    FROM pipeline_runs GROUP BY job
)
SELECT p.job,
       (array_agg(p.status ORDER BY coalesce(p.finished_at, p.started_at) DESC NULLS LAST) FILTER (WHERE {_COUNTED}))[1] AS last_status,
       max(p.finished_at) AS last_finished,
       ok.last_success,
       count(*) FILTER (WHERE p.status = 'failed' AND {_COUNTED}
                          AND coalesce(p.finished_at, p.started_at) > coalesce(ok.last_success, '-infinity'))
         AS failed_since_success,
       (count(*) FILTER (WHERE p.status = 'success' AND {_COUNTED}
                           AND p.started_at > now() - interval '30 days'))::text
         || ' of ' ||
       (count(*) FILTER (WHERE p.status IN ('success', 'failed') AND {_COUNTED}
                           AND p.started_at > now() - interval '30 days'))::text
         AS rate_30d
  FROM pipeline_runs p JOIN ok USING (job)
 GROUP BY p.job, ok.last_success
"""

PIPELINE_RECENT_SQL = """
SELECT job, run_key, status, coalesce(finished_at, started_at) AS finished_at,
       papers_added, rows_embedded
  FROM pipeline_runs
 ORDER BY coalesce(finished_at, started_at) DESC NULLS LAST
 LIMIT %s
"""

KEYWORD_META_SQL = """
SELECT m.arxiv_id, m.title, m.abstract, m.categories, m.published, m.updated,
       m.version, m.authors
  FROM {meta} m
 WHERE m.arxiv_id = ANY(%(ids)s::text[])
   AND (%(category)s::text IS NULL
        OR %(category)s::text = ANY(string_to_array(coalesce(m.categories, ''), ' ')))
   AND (%(since)s::timestamptz IS NULL OR m.published >= %(since)s::timestamptz)
   AND (%(until)s::timestamptz IS NULL OR m.published <  %(until)s::timestamptz)
"""


def vector_literal(values: Sequence[float]) -> str:
    """pgvector accepts a string like '[0.1,0.2,...]' cast to ::vector.

    Six decimals is well inside float32 precision and keeps the literal small
    (384 dims -> ~3.5 kB instead of ~8 kB).
    """
    return "[" + ",".join(f"{float(v):.6f}" for v in values) + "]"


class PgSearchDb:
    """One connection, guarded by a lock.

    A pool would be the right answer for a multi-worker deployment; for a
    single-process service this is simpler and has no extra dependency. The lock
    matters because FastAPI runs sync endpoints in a threadpool.
    """

    def __init__(
        self,
        dsn: str,
        *,
        table: str = "paper_embeddings",
        meta_table: str = "paper_meta",
        id_column: str = "paper_id",  # Day 3's primary key; aliased to arxiv_id in JSON
    ):
        self.dsn = dsn
        self.table = table
        self.meta_table = meta_table
        self.id_column = id_column
        self._lock = threading.Lock()
        self._conn = None

    # -- lifecycle -------------------------------------------------------
    def connect(self):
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

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                finally:
                    self._conn = None

    def _cursor(self):
        return self.connect().cursor()

    # -- queries ---------------------------------------------------------
    def search(
        self,
        *,
        vector: Sequence[float],
        model_fp: str,
        limit: int,
        category: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = SEARCH_SQL.format(table=self.table, meta=self.meta_table, idcol=self.id_column)
        params = {
            "vec": vector_literal(vector),
            "fp": model_fp,
            "limit": int(limit),
            # empty string from a query parameter must mean "no filter"
            "category": (category or None) or None,
            "since": (since or None) or None,
            "until": (until or None) or None,
        }
        with self._lock, self._cursor() as cur:
            cur.execute(sql, params)
            cols = [d[0] for d in cur.description]
            rows = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
        for row in rows:
            row["score"] = float(row["score"])
        return rows

    def search_keyword(
        self,
        *,
        query: str,
        limit: int,
        category: str | None = None,
        since: str | None = None,
        until: str | None = None,
        sort: str = "relevance",
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Full-text search over paper_meta.fts; returns rows plus diagnostics.

        Rows come back shaped like search()'s, so the API formats both modes with
        one function. The diagnostics say whether the AND arm answered or the OR
        fallback did: an exact match must not look like a near match.

        The keyword engine filters on category; the metadata lookup repeats that
        and adds the date range, which is where a filtered hit is dropped.
        """
        with self._lock, self._cursor() as cur:
            found = run_keyword_search(
                cur,
                query,
                limit=int(limit),
                category=(category or None) or None,
                sort=sort,
            )
            if not found["rows"]:
                return [], keyword_report(found, [])
            sql = KEYWORD_META_SQL.format(meta=self.meta_table)
            params = {
                "ids": [hit["arxiv_id"] for hit in found["rows"]],
                "category": (category or None) or None,
                "since": (since or None) or None,
                "until": (until or None) or None,
            }
            cur.execute(sql, params)
            cols = [d[0] for d in cur.description]
            meta = {r[0]: dict(zip(cols, r, strict=True)) for r in cur.fetchall()}
        rows = merge_keyword_rows(found["rows"], meta)
        return rows, keyword_report(found, rows)

    def search_author(
        self,
        *,
        author: str,
        limit: int,
        category: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> dict[str, Any]:
        """Author search, exact name first and partial only as a fallback.

        Returns the engine's dict unchanged. Unlike search_keyword there is no
        second metadata pass: the author SQL already selects title and authors
        from paper_meta, so there is nothing to merge and no filtered hit to drop.

        The engine import is local so this patch touches one region of this file.
        """
        from docpulse.search.authors import search_author as run_author_search

        with self._lock, self._cursor() as cur:
            return run_author_search(
                cur,
                author,
                limit=int(limit),
                category=(category or None) or None,
                since=(since or None) or None,
                until=(until or None) or None,
            )

    def paper(self, arxiv_id: str) -> dict[str, Any] | None:
        sql = PAPER_SQL.format(table=self.table, meta=self.meta_table, idcol=self.id_column)
        with self._lock, self._cursor() as cur:
            cur.execute(sql, {"id": arxiv_id})
            row = cur.fetchone()
            if row is None:
                return None
            cols = [d[0] for d in cur.description]
        return dict(zip(cols, row, strict=True))

    def health(self, model_fp: str) -> dict[str, Any]:
        """Never raises: /health must answer even when the database is gone."""
        started = time.time()
        out: dict[str, Any] = {
            "db": "down",
            "n_vectors": 0,
            "n_meta": 0,
            "metadata_loaded": False,
            "model_matches": False,
            "took_ms": 0,
        }
        try:
            with self._lock, self._cursor() as cur:
                cur.execute(f"SELECT count(*) FROM {self.table}")
                out["n_vectors"] = int(cur.fetchone()[0])
                cur.execute("SELECT to_regclass(%s) IS NOT NULL", (f"public.{self.meta_table}",))
                meta_exists = bool(cur.fetchone()[0])
                out["metadata_loaded"] = meta_exists
                if meta_exists:
                    cur.execute(COUNT_SQL.format(meta=self.meta_table))
                    out["n_meta"] = int(cur.fetchone()[0])
                cur.execute(f"SELECT DISTINCT model_fp FROM {self.table} LIMIT 2")
                fps = [r[0] for r in cur.fetchall()]
                out["model_matches"] = fps == [model_fp]
                out["model_fps"] = fps
            out["db"] = "up"
        except Exception as exc:  # noqa: BLE001 - health reports, it does not raise
            out["error"] = f"{type(exc).__name__}: {exc}"
        out["took_ms"] = round((time.time() - started) * 1000, 1)
        return out

    def pipeline_status(self, recent: int = 8) -> dict[str, Any]:
        """Per-job summary and the latest runs from pipeline_runs. Never raises.

        For ingest_dag only scheduled runs decide "last status" and the failure
        streak, matching scripts/success_rate.sh: a manual run is a person
        already watching.
        """
        out: dict[str, Any] = {"ledger": "error", "jobs": {}, "recent": []}
        try:
            with self._lock, self._cursor() as cur:
                cur.execute("SELECT to_regclass('public.pipeline_runs') IS NOT NULL")
                if not cur.fetchone()[0]:
                    out["ledger"] = "missing"
                    return out
                cur.execute(PIPELINE_JOBS_SQL)
                cols = [d[0] for d in cur.description]
                out["jobs"] = {row[0]: dict(zip(cols, row, strict=True)) for row in cur.fetchall()}
                cur.execute(PIPELINE_RECENT_SQL, (recent,))
                cols = [d[0] for d in cur.description]
                out["recent"] = [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]
            out["ledger"] = "ok"
        except Exception as exc:  # noqa: BLE001 - a status page reports, it does not raise
            out["error"] = f"{type(exc).__name__}: {exc}"
        return out

    def stats(self, model_fp: str) -> dict[str, Any]:
        with self._lock, self._cursor() as cur:
            cur.execute(
                f"""
                SELECT count(*) AS n_rows,
                       count(DISTINCT e.{self.id_column}) AS n_papers,
                       avg(vector_dims(e.embedding)) AS avg_dims
                  FROM {self.table} e
                 WHERE e.embedding IS NOT NULL
                """
            )
            cols = [d[0] for d in cur.description]
            row = dict(zip(cols, cur.fetchone(), strict=True))
            cur.execute("SELECT to_regclass(%s) IS NOT NULL", (f"public.{self.meta_table}",))
            if cur.fetchone()[0]:
                cur.execute(COUNT_SQL.format(meta=self.meta_table))
                row["n_meta"] = int(cur.fetchone()[0])
        row["model_fp"] = model_fp
        row["avg_dims"] = float(row["avg_dims"]) if row.get("avg_dims") is not None else None
        return row


def rows_to_results(rows: Iterable[dict[str, Any]], *, include_abstract: bool = False) -> list[dict]:
    """Shape DB rows into the JSON the API promises (and keep it small)."""
    out = []
    for row in rows:
        item = {
            "arxiv_id": row["arxiv_id"],
            "title": row.get("title"),
            "categories": row.get("categories"),
            "published": _iso(row.get("published")),
            "updated": _iso(row.get("updated")),
            "version": row.get("version"),
            "authors": row.get("authors") or [],
            "score": round(float(row["score"]), 6),
        }
        # Fusion annotations must reach the caller: an ordering that cannot be
        # checked is an assertion, not a measurement.
        for key in ("rrf_score", "rrf_ranks", "arms"):
            if key in row:
                item[key] = row[key]
        if include_abstract:
            item["abstract"] = row.get("abstract")
        out.append(item)
    return out


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    iso = getattr(value, "isoformat", None)
    return iso() if callable(iso) else str(value)
