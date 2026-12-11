import hashlib
import json
import tempfile
import unittest
from datetime import date, datetime, timezone

from docpulse.config import ArxivSettings
from docpulse.ingest.arxiv_client import ArxivTransientError
from docpulse.ingest.bronze import (
    BronzeIngestError,
    BronzeVerificationError,
    EmptyWindowError,
    IngestWindow,
    MODE_BACKFILL,
    MODE_RECENT,
    WindowTooDeepError,
    collect_backfill,
    collect_pages,
    collect_window,
    publish_partition,
    window_reachable,
    ingest_window,
    partition_prefix,
    verify_partition,
)
from docpulse.storage import LocalStore
from fakes import FakeArxiv, make_dataset

UTC = timezone.utc
NEWEST = datetime(2026, 10, 27, 0, 30, tzinfo=UTC)
WINDOW = IngestWindow(datetime(2026, 10, 26, 22, 0, tzinfo=UTC), datetime(2026, 10, 27, 0, 0, tzinfo=UTC))
D = date(2026, 10, 26)
FETCHED = datetime(2026, 10, 27, 3, 0, tzinfo=UTC)


class WindowTests(unittest.TestCase):
    def test_rejects_naive_and_inverted(self):
        with self.assertRaises(ValueError):
            IngestWindow(datetime(2026, 1, 1), datetime(2026, 1, 2, tzinfo=UTC))
        with self.assertRaises(ValueError):
            IngestWindow(datetime(2026, 1, 2, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC))

    def test_for_interval_applies_lookback_to_start_only(self):
        w = IngestWindow.for_interval(
            datetime(2026, 10, 26, tzinfo=UTC), datetime(2026, 10, 27, tzinfo=UTC), 6
        )
        self.assertEqual(w.start, datetime(2026, 10, 25, 18, tzinfo=UTC))
        self.assertEqual(w.end, datetime(2026, 10, 27, tzinfo=UTC))

    def test_half_open(self):
        self.assertTrue(WINDOW.contains(WINDOW.start))
        self.assertFalse(WINDOW.contains(WINDOW.end))


class BronzeTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = LocalStore(self._tmp.name)
        self.settings = ArxivSettings(page_size=10, max_pages=5, lookback_hours=0)

    def run_ingest(self, dataset, **kw):
        return ingest_window(FakeArxiv(dataset, **kw), self.store, self.settings, D, WINDOW, now=FETCHED)


class IngestTests(BronzeTestCase):
    def test_stops_once_a_page_reaches_the_window_start(self):
        # entries every 10 min from 00:30 back; window 22:00..00:00 -> in-window are 23:50 ... 22:00 = 12 entries
        manifest = self.run_ingest(make_dataset(100, NEWEST))
        self.assertEqual(manifest["n_pages"], 2)
        self.assertEqual(manifest["stop_reason"], "reached_window_start")
        self.assertEqual(manifest["n_entries_in_window"], 12)
        self.assertEqual(manifest["n_unique_papers_in_window"], 12)
        self.assertEqual(manifest["n_entries_total"], 20)

    def test_pages_are_stored_byte_for_byte(self):
        ds = make_dataset(100, NEWEST)
        manifest = self.run_ingest(ds)
        fake = FakeArxiv(ds)
        raw0 = fake.fetch_page(search_query="", start=0, max_results=10, sort_by="", sort_order="").raw
        stored = self.store.get_bytes(partition_prefix(D) + "page-00000.xml")
        self.assertEqual(stored, raw0)
        self.assertEqual(manifest["pages"][0]["sha256"], hashlib.sha256(raw0).hexdigest())

    def test_exhausted_results_when_window_is_older_than_everything(self):
        manifest = self.run_ingest(make_dataset(15, NEWEST))
        self.assertEqual(manifest["stop_reason"], "exhausted_results")
        self.assertEqual([p["n_entries"] for p in manifest["pages"]], [10, 5])

    def test_empty_result_set_is_refused_not_published(self):
        with self.assertRaises(EmptyWindowError):
            self.run_ingest([])
        self.assertEqual(self.store.list_keys(""), [])

    def test_manifest_records_window_and_is_written_last(self):
        manifest = self.run_ingest(make_dataset(100, NEWEST))
        on_disk = json.loads(self.store.get_bytes(partition_prefix(D) + "_manifest.json"))
        self.assertEqual(on_disk, manifest)
        self.assertEqual(on_disk["window"]["start"], "2026-10-26T22:00:00Z")
        self.assertTrue(on_disk["complete"])


class IdempotencyTests(BronzeTestCase):
    def snapshot(self):
        prefix = partition_prefix(D)
        return {k: self.store.get_bytes(k) for k in self.store.list_keys(prefix)}

    def test_rerun_gives_identical_objects(self):
        ds = make_dataset(100, NEWEST)
        self.run_ingest(ds)
        first = self.snapshot()
        self.run_ingest(ds)
        self.assertEqual(self.snapshot(), first)  # same keys, same bytes, nothing duplicated

    def test_rerun_with_fewer_pages_leaves_no_stale_pages(self):
        self.run_ingest(make_dataset(100, NEWEST))
        self.assertEqual(len(self.store.list_keys(partition_prefix(D))), 3)  # 2 pages + manifest
        self.run_ingest(make_dataset(5, NEWEST))  # now only one page of data
        self.assertEqual(len(self.store.list_keys(partition_prefix(D))), 2)  # 1 page + manifest
        verify_partition(self.store, D)

    def test_other_partitions_are_untouched(self):
        other = partition_prefix(date(2026, 10, 25)) + "page-00000.xml"
        self.store.put_bytes(other, b"yesterday")
        self.run_ingest(make_dataset(100, NEWEST))
        self.assertEqual(self.store.get_bytes(other), b"yesterday")

    def test_failed_fetch_keeps_previous_good_partition(self):
        self.run_ingest(make_dataset(100, NEWEST))
        before = self.snapshot()
        with self.assertRaises(RuntimeError):
            # call 1 is the depth probe, call 2 the first page: fail after a page is in hand
            self.run_ingest(make_dataset(100, NEWEST), fail_on_call=3)
        self.assertEqual(self.snapshot(), before)
        verify_partition(self.store, D)


class GuardTests(BronzeTestCase):
    def test_stalled_feed_older_than_window_is_refused_and_keeps_previous_partition(self):
        self.run_ingest(make_dataset(100, NEWEST))
        before = {k: self.store.get_bytes(k) for k in self.store.list_keys("")}
        stale = make_dataset(50, datetime(2026, 10, 20, tzinfo=UTC))  # nothing newer than Oct 20
        with self.assertRaises(EmptyWindowError):
            self.run_ingest(stale)
        self.assertEqual({k: self.store.get_bytes(k) for k in self.store.list_keys("")}, before)

    def test_manifest_records_freshness_and_bytes(self):
        m = self.run_ingest(make_dataset(100, NEWEST))
        self.assertEqual(m["freshness"]["newest_updated_seen"], "2026-10-27T00:30:00Z")
        self.assertEqual(m["freshness"]["staleness_hours"], 2.5)  # fetched 03:00, newest 00:30
        self.assertEqual(m["n_bytes_total"], sum(p["bytes"] for p in m["pages"]))

    def test_max_pages_exceeded_raises_and_writes_nothing(self):
        self.settings = ArxivSettings(page_size=10, max_pages=1, lookback_hours=0)
        with self.assertRaises(BronzeIngestError):
            self.run_ingest(make_dataset(100, NEWEST))
        self.assertEqual(self.store.list_keys(""), [])

    def test_window_beyond_api_depth_raises(self):
        old = IngestWindow(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC))
        with self.assertRaises(WindowTooDeepError):
            collect_pages(FakeArxiv(make_dataset(100, NEWEST)), self.settings, old, max_offset=20)

    def test_page_request_is_clamped_to_api_depth(self):
        class Spy(FakeArxiv):
            sizes = []

            def fetch_page(self, **kw):
                Spy.sizes.append((kw["start"], kw["max_results"]))
                return super().fetch_page(**kw)

        old = IngestWindow(datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC))
        with self.assertRaises(WindowTooDeepError):
            collect_pages(Spy(make_dataset(100, NEWEST)), self.settings, old, max_offset=25)
        self.assertEqual(Spy.sizes, [(0, 10), (10, 10), (20, 5)])


class VerifyTests(BronzeTestCase):
    def setUp(self):
        super().setUp()
        self.run_ingest(make_dataset(100, NEWEST))
        self.prefix = partition_prefix(D)

    def test_healthy_partition_passes(self):
        self.assertEqual(verify_partition(self.store, D)["n_pages"], 2)

    def test_detects_corrupted_page(self):
        self.store.put_bytes(self.prefix + "page-00001.xml", b"<feed/>")
        with self.assertRaises(BronzeVerificationError):
            verify_partition(self.store, D)

    def test_detects_missing_page(self):
        self.store._path(self.prefix + "page-00000.xml").unlink()
        with self.assertRaises(BronzeVerificationError):
            verify_partition(self.store, D)

    def test_detects_missing_manifest(self):
        self.store._path(self.prefix + "_manifest.json").unlink()
        with self.assertRaises(BronzeVerificationError):
            verify_partition(self.store, D)

    def test_detects_stray_object(self):
        self.store.put_bytes(self.prefix + "page-00007.xml", b"stale")
        with self.assertRaises(BronzeVerificationError):
            verify_partition(self.store, D)


if __name__ == "__main__":
    unittest.main()


class BackfillTests(BronzeTestCase):
    """Windows deeper than newest-first paging can reach: per-day submittedDate queries."""

    # one entry an hour, newest 2026-10-27 00:30 back ~8 days
    DATA = make_dataset(200, NEWEST, step_minutes=60)
    OLD = IngestWindow(datetime(2026, 10, 20, 12, 0, tzinfo=UTC), datetime(2026, 10, 22, 0, 0, tzinfo=UTC))

    def expected_ids(self, window):
        return {i for i, ts in self.DATA if window.contains(ts)}

    def ids(self, collection):
        return {e.arxiv_id for cp in collection.pages for e in cp.page.entries}

    def test_probe_sends_a_deep_window_straight_to_backfill(self):
        fake = FakeArxiv(self.DATA)
        c = collect_window(fake, self.settings, self.OLD, max_offset=30)
        self.assertEqual(c.mode, MODE_BACKFILL)
        self.assertEqual(self.ids(c), self.expected_ids(self.OLD))
        # probe + 2 days of queries (day 1: 12 entries = 2 pages, day 2: 24 entries = 3 pages)
        self.assertEqual(fake.calls, 1 + 2 + 3)

    def test_backfill_splits_the_window_into_days(self):
        c = collect_backfill(FakeArxiv(self.DATA), self.settings, self.OLD, max_offset=30)
        self.assertEqual(len(c.queries), 2)
        self.assertIn("submittedDate:[202610201200 TO 202610202359]", c.queries[0]["search_query"])
        self.assertIn("submittedDate:[202610210000 TO 202610212359]", c.queries[1]["search_query"])
        self.assertEqual([q["total_results_reported"] for q in c.queries], [12, 24])

    def test_reachable_window_still_pages_newest_first(self):
        c = collect_window(FakeArxiv(self.DATA), self.settings, WINDOW, max_offset=30)
        self.assertEqual(c.mode, MODE_RECENT)
        self.assertEqual(c.stop_reason, "reached_window_start")

    def test_failed_probe_pages_then_falls_back_at_the_depth_limit(self):
        class ProbeDown(FakeArxiv):
            def fetch_page(self, **kw):
                if kw["max_results"] == 1:
                    raise ArxivTransientError("HTTP 429")
                return super().fetch_page(**kw)

        self.assertIsNone(window_reachable(ProbeDown(self.DATA), self.settings, self.OLD, max_offset=30))
        c = collect_window(ProbeDown(self.DATA), self.settings, self.OLD, max_offset=30)
        self.assertEqual(c.mode, MODE_BACKFILL)
        self.assertEqual(self.ids(c), self.expected_ids(self.OLD))

    def test_a_day_too_big_for_one_query_raises(self):
        with self.assertRaises(WindowTooDeepError):
            collect_backfill(FakeArxiv(self.DATA), self.settings, self.OLD, max_offset=20)

    def test_manifest_says_backfill_and_verifies(self):
        c = collect_backfill(FakeArxiv(self.DATA), self.settings, self.OLD, max_offset=30)
        m = publish_partition(self.store, D, self.OLD, self.settings, c, FETCHED)
        self.assertEqual(m["query"]["mode"], MODE_BACKFILL)
        self.assertIn("revisions", m["query"]["limitation"])
        self.assertEqual(len(m["query"]["searches"]), 2)
        self.assertEqual([p["query_index"] for p in m["pages"]], [0, 0, 1, 1, 1])
        self.assertEqual(m["n_entries_in_window"], 36)
        self.assertEqual(verify_partition(self.store, D)["query_mode"], MODE_BACKFILL)

    def test_normal_manifest_records_its_mode(self):
        self.run_ingest(make_dataset(100, NEWEST))
        self.assertEqual(verify_partition(self.store, D)["query_mode"], MODE_RECENT)
