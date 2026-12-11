"""The health page: green only when everything passed, red (503) otherwise."""

from __future__ import annotations

import datetime as dt
import unittest

try:
    from fastapi.testclient import TestClient
except ImportError:  # pragma: no cover
    TestClient = None

from _day4_fakes import FakeSearchDb
from docpulse.embed.encoder import HashEncoder
from docpulse.search import status
from docpulse.search.api import create_app
from test_search_api import settings

NOW = dt.datetime(2026, 12, 6, 12, 0, tzinfo=dt.timezone.utc)


def hours_ago(h: float) -> dt.datetime:
    return NOW - dt.timedelta(hours=h)


HEALTHY = {"db": "up", "n_meta": 10, "n_vectors": 10, "model_matches": True}


def pipeline(**jobs):
    base = {
        "ingest_dag": {"last_status": "success", "last_success": hours_ago(10)},
        "backup": {"last_status": "success", "last_success": hours_ago(5)},
        "restore_drill": {"last_status": "success", "last_success": hours_ago(48)},
    }
    base.update(jobs)
    return {"ledger": "ok", "jobs": base, "recent": []}


class VerdictTests(unittest.TestCase):
    def test_all_fresh_is_ok(self):
        v = status.verdict(HEALTHY, pipeline(), NOW)
        self.assertEqual(v, {"ok": True, "problems": []})

    def test_database_down_short_circuits_to_red(self):
        v = status.verdict({"db": "down"}, pipeline(), NOW)
        self.assertFalse(v["ok"])
        self.assertEqual(len(v["problems"]), 1)

    def test_stale_ingest_is_a_problem(self):
        v = status.verdict(
            HEALTHY, pipeline(ingest_dag={"last_status": "success", "last_success": hours_ago(339)}), NOW
        )
        self.assertFalse(v["ok"])
        self.assertIn("339 h ago", v["problems"][0])

    def test_failed_last_run_is_reported_with_the_streak(self):
        v = status.verdict(
            HEALTHY,
            pipeline(
                ingest_dag={"last_status": "failed", "last_success": hours_ago(10), "failed_since_success": 1}
            ),
            NOW,
        )
        self.assertFalse(v["ok"])
        self.assertIn("1 failed since the last success", " ".join(v["problems"]))

    def test_never_succeeded_is_a_problem(self):
        v = status.verdict(HEALTHY, pipeline(backup={}), NOW)
        self.assertIn("nightly backup: no successful run recorded", v["problems"])

    def test_missing_ledger_is_a_problem_not_a_pass(self):
        v = status.verdict(HEALTHY, {"ledger": "missing"}, NOW)
        self.assertFalse(v["ok"])

    def test_unvectorised_papers_are_a_problem(self):
        v = status.verdict({**HEALTHY, "n_meta": 12}, pipeline(), NOW)
        self.assertIn("2 papers have no vector yet", v["problems"])


class RenderTests(unittest.TestCase):
    def test_database_values_are_escaped(self):
        page = status.render(
            {
                "verdict": {"ok": False, "problems": ["<script>x</script>"]},
                "health": HEALTHY,
                "pipeline": {"jobs": {}, "recent": [{"job": "<b>", "run_key": "k"}]},
                "generated_at": NOW,
            }
        )
        self.assertNotIn("<script>x", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("<td><b></td>", page)

    def test_banner_matches_the_verdict(self):
        ok = status.render({"verdict": {"ok": True, "problems": []}, "generated_at": NOW})
        bad = status.render({"verdict": {"ok": False, "problems": ["x"]}, "generated_at": NOW})
        self.assertIn("ALL CHECKS PASS", ok)
        self.assertIn("NEEDS ATTENTION", bad)


class LedgerFakeDb(FakeSearchDb):
    def __init__(self, pipe, **kw):
        super().__init__(**kw)
        self._pipe = pipe

    def pipeline_status(self):
        return self._pipe


class DownDb(FakeSearchDb):
    def health(self, model_fp):
        return {"db": "down", "n_meta": 0, "n_vectors": 0, "model_matches": False}

    def pipeline_status(self):  # must not be consulted when the database is down
        raise AssertionError("pipeline_status called with the database down")


@unittest.skipIf(TestClient is None, "fastapi not installed")
class RouteTests(unittest.TestCase):
    def client(self, db):
        return TestClient(create_app(settings=settings(), db=db, encoder=HashEncoder(dim=8)))

    def test_database_down_is_a_red_503_page(self):
        res = self.client(DownDb()).get("/status")
        self.assertEqual(res.status_code, 503)
        self.assertIn("NEEDS ATTENTION", res.text)
        self.assertIn("database unreachable", res.text)

    def test_everything_fresh_is_a_green_200_page(self):
        now = dt.datetime.now(dt.timezone.utc)
        fresh = {
            j: {"last_status": "success", "last_success": now - dt.timedelta(hours=1)}
            for j in ("ingest_dag", "backup", "restore_drill")
        }
        db = LedgerFakeDb({"ledger": "ok", "jobs": fresh, "recent": []})
        if db.health("x").get("n_meta", 0) > db.health("x").get("n_vectors", 0):
            self.skipTest("fake reports unvectorised papers")
        res = self.client(db).get("/status")
        self.assertEqual(res.status_code, 200, res.text[-400:])
        self.assertIn("ALL CHECKS PASS", res.text)

    def test_missing_ledger_is_503(self):
        res = self.client(LedgerFakeDb({"ledger": "missing", "jobs": {}, "recent": []})).get("/status")
        self.assertEqual(res.status_code, 503)

    def test_json_carries_the_verdict(self):
        res = self.client(LedgerFakeDb({"ledger": "missing", "jobs": {}, "recent": []})).get("/status.json")
        self.assertEqual(res.status_code, 503)
        self.assertFalse(res.json()["verdict"]["ok"])
        self.assertIn("pipeline", res.json())


if __name__ == "__main__":
    unittest.main()


try:
    from test_embed_db import DSN as _PG_DSN
    from test_embed_db import _ensure_test_database
except ImportError:  # pragma: no cover
    _PG_DSN = ""


@unittest.skipUnless(_PG_DSN, "set DOCPULSE_TEST_PG_DSN to run the database tests")
class PipelineJobsSqlTests(unittest.TestCase):
    """PIPELINE_JOBS_SQL against Postgres, on a TEMP pipeline_runs that shadows any real one
    for this session only: nothing persistent is created or dropped."""

    def jobs(self, rows):
        import psycopg

        from docpulse.search.db import PIPELINE_JOBS_SQL

        _ensure_test_database(_PG_DSN)
        with psycopg.connect(_PG_DSN, connect_timeout=10, autocommit=True) as conn, conn.cursor() as cur:
            cur.execute(
                "create temp table pipeline_runs (job text, run_key text, run_type text,"
                " started_at timestamptz, finished_at timestamptz, status text)"
            )
            cur.executemany("insert into pipeline_runs values (%s, %s, %s, %s, %s, %s)", rows)
            cur.execute(PIPELINE_JOBS_SQL)
            cols = [d[0] for d in cur.description]
            return {r[0]: dict(zip(cols, r, strict=True)) for r in cur.fetchall()}

    def test_a_run_failed_before_it_started_does_not_mask_a_later_success(self):
        # 2026-12-06: two stuck backfills were marked failed without ever starting
        # (started_at NULL). NULLs sort first under DESC, so the page showed the
        # ingest as failed although the next run had just succeeded.
        rows = [
            ("ingest_dag", "old", "scheduled", hours_ago(30), hours_ago(29), "failed"),
            ("ingest_dag", "never-started", "scheduled", None, hours_ago(2), "failed"),
            ("ingest_dag", "new", "scheduled", hours_ago(1.5), hours_ago(1), "success"),
        ]
        job = self.jobs(rows)["ingest_dag"]
        self.assertEqual(job["last_status"], "success")
        self.assertEqual(job["failed_since_success"], 0)

    def test_a_failure_after_the_last_success_still_counts(self):
        rows = [
            ("ingest_dag", "ok", "scheduled", hours_ago(5), hours_ago(4), "success"),
            ("ingest_dag", "never-started", "scheduled", None, hours_ago(1), "failed"),
        ]
        job = self.jobs(rows)["ingest_dag"]
        self.assertEqual(job["last_status"], "failed")
        self.assertEqual(job["failed_since_success"], 1)
