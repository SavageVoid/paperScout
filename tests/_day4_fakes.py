"""Day 4: fakes so the API can be tested without Postgres, torch or the network."""

from __future__ import annotations

from datetime import datetime, timezone


def sample_rows(n: int = 3) -> list[dict]:
    out = []
    for i in range(n):
        out.append(
            {
                "arxiv_id": f"2601.0000{i}",
                "score": 0.9 - i * 0.1,
                "version": 1,
                "title": f"Paper {i}",
                "abstract": f"Abstract body for paper {i}.",
                "categories": "cs.LG cs.AI",
                "published": datetime(2026, 1, 1 + i, tzinfo=timezone.utc),
                "updated": datetime(2026, 1, 2 + i, tzinfo=timezone.utc),
            }
        )
    return out


class FakeSearchDb:
    """Records what the API asked for; returns canned rows."""

    def __init__(
        self,
        *,
        rows: list[dict] | None = None,
        n_vectors: int = 3,
        model_fps: list[str] | None = None,
        metadata_loaded: bool = True,
        search_error: Exception | None = None,
        db_up: bool = True,
    ):
        self.rows = sample_rows() if rows is None else rows
        self.n_vectors = n_vectors
        self.model_fps = model_fps
        self.metadata_loaded = metadata_loaded
        self.search_error = search_error
        self.db_up = db_up
        self.health_calls = 0
        self.calls: list[dict] = []
        self.connected = False
        self.closed = False

    # lifecycle
    def connect(self):
        self.connected = True
        return self

    def close(self):
        self.closed = True

    # queries
    def search(self, **kwargs):
        self.calls.append(kwargs)
        if self.search_error is not None:
            raise self.search_error
        return self.rows[: kwargs["limit"]]

    def search_keyword(self, *, query, limit, category=None, since=None, until=None, sort="relevance"):
        from docpulse.search.modes import keyword_report

        self.calls.append({"arm": "keyword", "query": query, "limit": limit, "sort": sort})
        if self.search_error is not None:
            raise self.search_error
        # Reverse order, so the keyword arm disagrees with the vector arm and the
        # hybrid fusion has something to merge.
        rows = [dict(r) for r in reversed(self.rows)][:limit]
        found = {
            "mode": "strict",
            "stems": query.lower().split(),
            "rows": [{"arxiv_id": r["arxiv_id"], "coverage": 1, "total": 1} for r in rows],
        }
        return rows, keyword_report(found, rows)

    def search_author(self, *, author, limit, category=None, since=None, until=None):
        self.calls.append({"arm": "author", "author": author, "limit": limit})
        rows = [
            {"arxiv_id": r["arxiv_id"], "title": r["title"], "authors": [author], "score": 1.0}
            for r in self.rows[:limit]
        ]
        return {
            "mode": "exact" if rows else "empty",
            "author": author,
            "key": author.lower(),
            "rows": rows,
            "total_matches": None,
        }

    def paper(self, arxiv_id):
        for row in self.rows:
            if row["arxiv_id"] == arxiv_id:
                out = dict(row)
                out.pop("score", None)
                out.setdefault("authors", [])  # PAPER_SQL always selects m.authors
                out["has_vector"] = True
                out["model_fp"] = "fake"
                return out
        return None

    def health(self, model_fp: str) -> dict:
        self.health_calls += 1
        if not self.db_up:  # the shape PgSearchDb.health returns when it cannot connect
            return {
                "db": "down",
                "n_vectors": 0,
                "n_meta": 0,
                "metadata_loaded": False,
                "model_matches": False,
                "took_ms": 0.0,
                "error": "OperationalError: connection refused",
            }
        return {
            "db": "up",
            "n_vectors": self.n_vectors,
            "n_meta": len(self.rows) if self.metadata_loaded else 0,
            "metadata_loaded": self.metadata_loaded,
            "model_matches": (self.model_fps or [model_fp]) == [model_fp],
            "model_fps": self.model_fps or [model_fp],
            "took_ms": 0.0,
        }

    def stats(self, model_fp: str) -> dict:
        return {
            "n_rows": self.n_vectors,
            "n_papers": self.n_vectors,
            "avg_dims": 8.0,
            "n_meta": len(self.rows) if self.metadata_loaded else 0,
            "model_fp": model_fp,
        }
