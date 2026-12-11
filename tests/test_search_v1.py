"""/v1 routes: validated against schemas.py, and identical in content to the legacy paths.

The legacy routes return the handlers' dicts unvalidated; /v1 runs them through the
response models. If a model dropped, renamed or reshaped a field, the two would differ,
so every mode is compared field by field.
"""

from __future__ import annotations

import unittest
from unittest import mock

try:
    from fastapi.testclient import TestClient
except ModuleNotFoundError:  # pragma: no cover - host venv without the API deps
    raise unittest.SkipTest("fastapi/httpx not installed — pip install -r requirements-search.txt") from None

from _day4_fakes import FakeSearchDb, sample_rows
from docpulse.embed.config import EmbeddingSettings
from docpulse.embed.encoder import HashEncoder
from docpulse.search import schemas
from docpulse.search.api import create_app
from docpulse.search.config import SearchSettings


def make_client(db=None) -> TestClient:
    settings = SearchSettings(
        embedding=EmbeddingSettings(dsn="postgresql://u@h/db", dim=8),
        default_limit=2,
        max_limit=5,
        cache_size=8,
    )
    app = create_app(settings=settings, db=db or FakeSearchDb(), encoder=HashEncoder(dim=8))
    return TestClient(app, raise_server_exceptions=False)


VOLATILE = {"took_ms"}  # timing differs between two calls


def without_timing(body: dict) -> dict:
    out = {k: v for k, v in body.items() if k not in VOLATILE}
    if isinstance(out.get("rerank"), dict):
        out["rerank"] = {k: v for k, v in out["rerank"].items() if k not in VOLATILE}
    return out


SEARCH_CASES = {
    "vector": {"q": "sparse attention"},
    "vector, abstracts": {"q": "sparse attention", "include_abstract": "true"},
    "vector, sort updated": {"q": "sparse attention", "sort": "updated"},
    "vector, filters and floor": {
        "q": "attention",
        "category": "cs.LG",
        "since": "2026-01-01",
        "min_score": "-1",
    },
    "vector, prefix off": {"q": "attention", "prefix": "false"},
    "vector, rerank unavailable": {"q": "attention", "rerank": "true"},
    "keyword": {"q": "sparse attention", "mode": "keyword"},
    "hybrid": {"q": "sparse attention", "mode": "hybrid", "limit": "3"},
    "hybrid, abstracts": {"q": "sparse attention", "mode": "hybrid", "include_abstract": "true"},
    "author": {"author": "Ada Lovelace"},
}


class V1MatchesLegacyTests(unittest.TestCase):
    def setUp(self):
        self.client = make_client()

    def test_search_in_every_mode(self):
        for name, params in SEARCH_CASES.items():
            with self.subTest(name):
                legacy = self.client.get("/search", params=params)
                v1 = self.client.get("/v1/search", params=params)
                self.assertEqual(legacy.status_code, 200, legacy.text)
                self.assertEqual(v1.status_code, 200, v1.text)
                self.assertEqual(without_timing(v1.json()), without_timing(legacy.json()))
                schemas.SearchResponse.model_validate(v1.json())

    def test_rerank_applied(self):
        def scorer(query, docs):
            return [float(i) for i in range(len(docs))]  # reverses the order

        client = make_client(FakeSearchDb(rows=sample_rows(12)))  # the reranker needs >= 8 rows
        with mock.patch("docpulse.search.crossencoder.get_scorer", return_value=scorer):
            params = {"q": "attention", "rerank": "true", "limit": "3"}
            legacy = client.get("/search", params=params)
            v1 = client.get("/v1/search", params=params)
        self.assertEqual(v1.status_code, 200, v1.text)
        self.assertTrue(v1.json()["rerank"]["applied"])
        self.assertEqual(without_timing(v1.json()), without_timing(legacy.json()))

    def test_optional_result_fields_stay_absent(self):
        body = self.client.get("/v1/search", params={"q": "attention"}).json()
        for key in ("abstract", "rrf_score", "rrf_ranks", "arms"):
            self.assertNotIn(key, body["results"][0])

    def test_paper(self):
        legacy = self.client.get("/papers/2601.00001")
        v1 = self.client.get("/v1/papers/2601.00001")
        self.assertEqual(v1.status_code, 200, v1.text)
        self.assertEqual(v1.json(), legacy.json())
        self.assertEqual(v1.json()["published"], "2026-01-02T00:00:00+00:00")

    def test_stats(self):
        legacy = self.client.get("/stats")
        v1 = self.client.get("/v1/stats")
        self.assertEqual(v1.status_code, 200, v1.text)
        self.assertEqual(v1.json(), legacy.json())


class V1ErrorTests(unittest.TestCase):
    def setUp(self):
        self.client = make_client()

    def test_unknown_paper_is_404(self):
        self.assertEqual(self.client.get("/v1/papers/nope").status_code, 404)

    def test_bad_mode_is_422(self):
        self.assertEqual(self.client.get("/v1/search", params={"q": "x y", "mode": "fuzzy"}).status_code, 422)

    def test_database_failure_is_503(self):
        client = make_client(FakeSearchDb(search_error=RuntimeError("gone")))
        self.assertEqual(client.get("/v1/search", params={"q": "attention"}).status_code, 503)

    def test_an_undeclared_field_fails_v1_but_not_legacy(self):
        # The guard against silent drift: a new key must be added to schemas.py
        # (and so to contracts/openapi.json) before /v1 will serve it.
        db = FakeSearchDb()
        original = db.stats

        def stats_with_extra(model_fp):
            out = original(model_fp)
            out["surprise"] = 1
            return out

        db.stats = stats_with_extra
        client = make_client(db)
        self.assertEqual(client.get("/stats").status_code, 200)
        self.assertEqual(client.get("/v1/stats").status_code, 500)


if __name__ == "__main__":
    unittest.main()
