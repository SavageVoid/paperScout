"""Request IDs and the JSON access log, exercised without a database or a model."""

from __future__ import annotations

import io
import json
import logging
import unittest

try:  # the API tests need fastapi + httpx, which live in the search image
    from fastapi.testclient import TestClient
except ModuleNotFoundError:  # pragma: no cover - host venv without the API deps
    raise unittest.SkipTest("fastapi/httpx not installed — pip install -r requirements-search.txt") from None

from _day4_fakes import FakeSearchDb
from docpulse.embed.config import EmbeddingSettings
from docpulse.embed.encoder import HashEncoder
from docpulse.search import access_log
from docpulse.search.api import create_app
from docpulse.search.config import SearchSettings


def make_client(db=None) -> tuple[TestClient, HashEncoder]:
    encoder = HashEncoder(dim=8)
    settings = SearchSettings(
        embedding=EmbeddingSettings(dsn="postgresql://u@h/db", dim=8),
        default_limit=2,
        max_limit=5,
        cache_size=8,
    )
    app = create_app(settings=settings, db=db or FakeSearchDb(), encoder=encoder)
    return TestClient(app, raise_server_exceptions=False), encoder


class AccessLogTestCase(unittest.TestCase):
    def setUp(self):
        self.client, self.encoder = make_client()

    def get_logged(self, path, **kwargs):
        """Make one request; return (response, the one JSON line it logged)."""
        with self.assertLogs(access_log.LOGGER_NAME, level="INFO") as captured:
            res = self.client.get(path, **kwargs)
        self.assertEqual(len(captured.records), 1, captured.output)
        return res, json.loads(captured.records[0].getMessage())


class RequestIdTests(AccessLogTestCase):
    def test_caller_id_is_echoed_and_logged(self):
        res, line = self.get_logged("/livez", headers={"X-Request-ID": "test-123"})
        self.assertEqual(res.headers["X-Request-ID"], "test-123")
        self.assertEqual(line["request_id"], "test-123")

    def test_missing_id_is_generated(self):
        res, line = self.get_logged("/livez")
        rid = res.headers["X-Request-ID"]
        self.assertRegex(rid, r"^[0-9a-f]{32}$")
        self.assertEqual(line["request_id"], rid)

    def test_unsafe_id_is_replaced_not_echoed(self):
        # A newline or quote in a header could forge a second log line.
        for bad in ('x" "status":200', "a" * 129, "has space"):
            with self.subTest(bad=bad):
                res, line = self.get_logged("/livez", headers={"X-Request-ID": bad})
                self.assertNotEqual(res.headers["X-Request-ID"], bad)
                self.assertEqual(line["request_id"], res.headers["X-Request-ID"])

    def test_id_is_set_on_error_responses_too(self):
        res = self.client.get("/papers/nope", headers={"X-Request-ID": "err-1"})
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.headers["X-Request-ID"], "err-1")


class AccessLineTests(AccessLogTestCase):
    def test_search_line_has_every_field(self):
        res, line = self.get_logged("/search", params={"q": "sparse attention"})
        self.assertEqual(res.status_code, 200)
        for key in ("ts", "request_id", "method", "route", "status", "took_ms", "model_fp"):
            self.assertIn(key, line)
        self.assertEqual(line["route"], "/search")
        self.assertEqual(line["status"], 200)
        self.assertEqual(line["mode"], "vector")
        self.assertEqual(line["n_returned"], res.json()["n_returned"])
        self.assertEqual(line["model_fp"], self.encoder.fingerprint)
        self.assertIsInstance(line["took_ms"], float)

    def test_query_text_is_not_logged(self):
        _, line = self.get_logged("/search", params={"q": "a very private question"})
        self.assertNotIn("private", json.dumps(line))

    def test_route_is_the_template_not_the_raw_path(self):
        _, line = self.get_logged("/papers/2601.00001")
        self.assertEqual(line["route"], "/papers/{arxiv_id}")

    def test_failed_search_logs_status_and_mode(self):
        client, _ = make_client(FakeSearchDb(search_error=RuntimeError("db gone")))
        self.client = client
        res, line = self.get_logged("/search", params={"q": "anything", "mode": "vector"})
        self.assertEqual(res.status_code, 503)
        self.assertEqual(line["status"], 503)
        self.assertEqual(line["mode"], "vector")
        self.assertNotIn("n_returned", line)

    def test_non_search_routes_carry_no_search_fields(self):
        _, line = self.get_logged("/readyz")
        self.assertNotIn("mode", line)
        self.assertNotIn("n_returned", line)


class ConfigureTests(unittest.TestCase):
    def setUp(self):
        self.logger = logging.getLogger(access_log.LOGGER_NAME)
        self.saved = (list(self.logger.handlers), self.logger.level, self.logger.propagate)

    def tearDown(self):
        self.logger.handlers[:], self.logger.level, self.logger.propagate = self.saved

    def test_writes_bare_json_once_even_if_called_twice(self):
        stream = io.StringIO()
        access_log.configure(stream)
        access_log.configure(stream)
        client, _ = make_client()
        client.get("/livez", headers={"X-Request-ID": "cfg-1"})
        lines = stream.getvalue().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual(json.loads(lines[0])["request_id"], "cfg-1")


if __name__ == "__main__":
    unittest.main()
