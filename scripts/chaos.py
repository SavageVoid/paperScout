#!/usr/bin/env python3
"""Chaos suite: inject the faults arXiv and the network actually produce, run the real
pipeline code end to end, and assert the invariant each fault must not break.

    make chaos            # in the airflow image (the one that runs ingest + silver), --network none

What is real: ArxivClient (retries, backoff, Retry-After, parsing), the depth probe and
backfill choice, ingest_window, verify_partition, build_silver with the real contract and
Parquet codec, verify_silver. What is fake: the HTTP layer (a scripted arXiv), the object
store (a temp directory), and time (sleeps are recorded, not slept). DNS failure is not
faked at all: a real requests.Session resolves a reserved .invalid name.

Every scenario uses a fresh store; nothing touches MinIO, Postgres or the live arXiv.
Exit code 0 only if every scenario passes.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

from docpulse.config import ArxivSettings
from docpulse.ingest.arxiv_client import (
    ArxivAPIError,
    ArxivClient,
    ArxivRetriesExhausted,
    RateLimiter,
)
from docpulse.ingest.bronze import (
    BronzeIngestError,
    IngestWindow,
    ingest_window,
    verify_partition,
)
from docpulse.silver.build import ContractViolation, build_silver, verify_silver
from docpulse.silver.codecs import ParquetCodec
from docpulse.silver.contract import load_contract
from docpulse.storage import LocalStore

UTC = timezone.utc
ROOT = Path(__file__).resolve().parent.parent
CONTRACT = load_contract(ROOT / "contracts" / "silver_papers.yml")
DAY = date(2026, 11, 20)
NEWEST = datetime(2026, 11, 21, 0, 30, tzinfo=UTC)


# --------------------------------------------------------------------------- a scripted arXiv


def _ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Paper:
    n: int
    published: datetime
    version: int = 1
    omit: tuple[str, ...] = ()  # "title", "summary"
    extra: str = ""  # raw XML appended inside <entry>

    @property
    def arxiv_id(self) -> str:
        return f"2611.{self.n:05d}"

    @property
    def updated(self) -> datetime:
        return self.published + timedelta(days=self.version - 1)

    def xml(self) -> str:
        vid = f"{self.arxiv_id}v{self.version}"
        parts = [
            f"<id>http://arxiv.org/abs/{vid}</id>",
            f"<updated>{_ts(self.updated)}</updated>",
            f"<published>{_ts(self.published)}</published>",
        ]
        if "title" not in self.omit:
            parts.append(f"<title>Paper {self.n}</title>")
        if "summary" not in self.omit:
            parts.append(f"<summary>Abstract of paper {self.n}.</summary>")
        parts += [
            "<author><name>Ada Lovelace</name></author>",
            f'<link href="http://arxiv.org/abs/{vid}" rel="alternate" type="text/html"/>',
            '<arxiv:primary_category term="cs.LG" scheme="http://arxiv.org/schemas/atom"/>',
            '<category term="cs.LG" scheme="http://arxiv.org/schemas/atom"/>',
            self.extra,
        ]
        return "<entry>" + "".join(parts) + "</entry>"


def corpus(n: int = 60, step_minutes: int = 20) -> list[Paper]:
    """n papers, one every step_minutes going back from NEWEST."""
    return [Paper(i, NEWEST - timedelta(minutes=step_minutes * i)) for i in range(n)]


@dataclass
class Response:
    status_code: int
    content: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", "replace")


Fault = Callable[[int, dict[str, Any]], "Response | Exception | None"]


class FakeArxiv:
    """Answers like export.arxiv.org from a list of papers; `fault(n, params)` may replace the
    n-th response (1-based) with an error response or an exception."""

    def __init__(self, papers: list[Paper], fault: Fault | None = None) -> None:
        self.papers = papers
        self.fault = fault
        self.n = 0

    def get(self, url, params=None, headers=None, timeout=None):
        self.n += 1
        if self.fault is not None:
            injected = self.fault(self.n, params)
            if isinstance(injected, Exception):
                raise injected
            if injected is not None:
                return injected
        rows = sorted(self.papers, key=lambda p: p.updated, reverse=True)
        start, size = int(params["start"]), int(params["max_results"])
        chunk = rows[start : start + size]
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/" '
            'xmlns:arxiv="http://arxiv.org/schemas/atom"><title>ArXiv Query</title>'
            f"<updated>{_ts(NEWEST)}</updated>"
            f"<opensearch:totalResults>{len(rows)}</opensearch:totalResults>"
            f"<opensearch:startIndex>{start}</opensearch:startIndex>"
            f"<opensearch:itemsPerPage>{size}</opensearch:itemsPerPage>"
            + "".join(p.xml() for p in chunk)
            + "</feed>"
        )
        return Response(200, body.encode())


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s


# --------------------------------------------------------------------------- the real pipeline


SETTINGS = ArxivSettings(page_size=25, max_pages=20, lookback_hours=24, max_attempts=4)


def client(session: Any, t: FakeTime, settings: ArxivSettings = SETTINGS) -> ArxivClient:
    return ArxivClient(
        settings,
        session=session,
        sleep=t.sleep,
        jitter=lambda: 0.0,
        limiter=RateLimiter(settings.min_interval_s, clock=t.clock, sleep=t.sleep),
    )


def ingest(store: LocalStore, session: Any, t: FakeTime, day: date = DAY, settings=SETTINGS) -> dict:
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    window = IngestWindow.for_interval(start, start + timedelta(days=1), settings.lookback_hours)
    m = ingest_window(
        client(session, t, settings), store, settings, day, window, now=start + timedelta(days=1, hours=3)
    )
    verify_partition(store, day)
    return m


def silver(store: LocalStore) -> dict:
    report = build_silver(store, CONTRACT, ParquetCodec, now=NEWEST + timedelta(hours=3))
    verify_silver(store, CONTRACT, ParquetCodec)
    return report


def silver_rows(store: LocalStore) -> list[dict]:
    from docpulse.silver.build import PAPERS_PREFIX, paper_fields

    codec = ParquetCodec(paper_fields(CONTRACT))
    rows: list[dict] = []
    for key in store.list_keys(PAPERS_PREFIX):
        rows += codec.decode(store.get_bytes(key))
    return rows


def snapshot(store: LocalStore, prefix: str = "") -> dict[str, bytes]:
    return {k: store.get_bytes(k) for k in store.list_keys(prefix)}


def expect_raises(exc_type, fn, *args, **kw):
    try:
        fn(*args, **kw)
    except exc_type as exc:
        return exc
    raise AssertionError(f"expected {exc_type.__name__}, nothing was raised")


def retryable_in_airflow(exc: Exception) -> bool:
    """The DAG fails fast (no retry) on these; everything else gets Airflow's retries."""
    return not isinstance(exc, (ValueError, BronzeIngestError, ArxivAPIError))


# --------------------------------------------------------------------------- scenarios


def duplicate_batch(store: LocalStore) -> list[str]:
    papers = corpus()
    ingest(store, FakeArxiv(papers), FakeTime())
    silver(store)
    first = snapshot(store)
    # the same batch again: a rerun of the same day, identical upstream
    ingest(store, FakeArxiv(papers), FakeTime())
    silver(store)
    assert snapshot(store) == first, "rerun of an identical batch changed bronze or silver bytes"
    # the next day's window overlaps (lookback): the same papers again, one now at v2
    papers[5].version = 2
    ingest(store, FakeArxiv(papers), FakeTime(), day=DAY + timedelta(days=1))
    silver(store)
    rows = silver_rows(store)
    ids = [r["arxiv_id"] for r in rows]
    assert len(ids) == len(set(ids)), "duplicate arxiv_id in silver"
    v = {r["arxiv_id"]: r["version"] for r in rows}
    assert v[papers[5].arxiv_id] == 2, "newer version did not win"
    return [
        f"rerun byte-identical ({len(first)} objects)",
        f"{len(rows)} silver rows = {len(set(ids))} unique ids after an overlapping batch",
        "v2 replaced v1",
    ]


def malformed_xml(store: LocalStore) -> list[str]:
    papers = corpus()
    # transient: the first two answers are cut off mid-document, then arXiv recovers
    t = FakeTime()
    srv = FakeArxiv(
        papers,
        fault=lambda n, p: Response(200, b"<?xml version='1.0'?><feed><entry><id>htt") if n <= 2 else None,
    )
    ingest(store, srv, t)
    silver(store)
    good = snapshot(store)
    backoffs = [s for s in t.sleeps if s >= 5]  # the 3.1 s rate-limiter waits are not backoffs
    assert len(backoffs) == 2, t.sleeps
    notes = ["2 truncated responses absorbed by 2 retries"]
    # persistent: every answer is broken -> the run fails, the good partition stays as it was
    t = FakeTime()
    exc = expect_raises(
        ArxivRetriesExhausted,
        ingest,
        store,
        FakeArxiv(papers, fault=lambda n, p: Response(200, b"not xml at all")),
        t,
    )
    assert snapshot(store) == good, "a failed ingest changed the published partition"
    assert retryable_in_airflow(exc), "persistent bad XML is not retried by Airflow"
    notes.append("persistent garbage: run fails, previous partition byte-identical, Airflow will retry")
    return notes


def missing_fields(store: LocalStore) -> list[str]:
    papers = corpus()
    papers[3].omit = ("title",)
    papers[7].omit = ("summary",)
    ingest(store, FakeArxiv(papers), FakeTime())
    report = silver(store)
    reasons = report["quarantine_by_reason"]
    assert report["n_quarantined"] == 2, f"expected 2 quarantined, got {report['n_quarantined']}"
    assert reasons == {"missing_abstract": 1, "missing_title": 1}, reasons
    assert len(silver_rows(store)) == len(papers) - 2, "good rows did not all land"
    q = store.list_keys("silver/quarantine/")
    assert q, "no quarantine file written"
    before = snapshot(store, "silver/")
    # circuit breaker: 12 of 60 (20 %) broken is structural -> fail loudly, write nothing
    for p in papers[10:20]:
        p.omit = ("title",)
    ingest(store, FakeArxiv(papers), FakeTime())
    exc = expect_raises(ContractViolation, silver, store)
    assert snapshot(store, "silver/") == before, "circuit breaker tripped but silver changed"
    return [
        f"quarantined {report['n_quarantined']} with reasons {reasons}; {len(papers) - 2} good rows landed",
        f"quarantine written: {q[0]}",
        f"12/60 bad trips the 5 % breaker, silver untouched ({str(exc)[:60]}...)",
    ]


def schema_drift(store: LocalStore) -> list[str]:
    papers = corpus()
    papers[4].extra = "<arxiv:reproducibility_badge>gold</arxiv:reproducibility_badge>"
    ingest(store, FakeArxiv(papers), FakeTime())
    report = silver(store)
    assert report["quarantine_by_reason"] == {"schema_drift": 1}, report["quarantine_by_reason"]
    assert papers[4].arxiv_id not in {r["arxiv_id"] for r in silver_rows(store)}
    return [
        "an entry with an unknown element is quarantined as schema_drift, not loaded",
        f"the other {len(papers) - 1} load",
    ]


def storm_503(store: LocalStore) -> list[str]:
    papers = corpus()
    # a short storm with Retry-After: absorbed, and the server's wait is honoured
    t = FakeTime()
    srv = FakeArxiv(
        papers, fault=lambda n, p: Response(503, b"busy", {"Retry-After": "30"}) if n <= 3 else None
    )
    ingest(store, srv, t)
    backoffs = [s for s in t.sleeps if s >= 5]  # the 3.1 s rate-limiter waits are not backoffs
    assert len(backoffs) == 3 and all(s >= 30 for s in backoffs), t.sleeps
    good = snapshot(store)
    # a storm that does not end: bounded retries, then a retryable failure, nothing written
    t = FakeTime()
    srv = FakeArxiv(papers, fault=lambda n, p: Response(503, b"busy"))
    exc = expect_raises(ArxivRetriesExhausted, ingest, store, srv, t)
    assert snapshot(store) == good, "a failed ingest changed the published partition"
    assert retryable_in_airflow(exc)
    cap = SETTINGS.max_attempts * 2  # depth probe + first page
    assert srv.n == cap, f"made {srv.n} requests, expected {cap}"
    return [
        "3 x 503 absorbed; every backoff >= Retry-After (30 s)",
        f"endless 503: gave up after {srv.n} requests "
        f"({sum(t.sleeps):.0f} s simulated), previous partition intact, Airflow retries",
    ]


def dns_failure(store: LocalStore) -> list[str]:
    papers = corpus()
    ingest(store, FakeArxiv(papers), FakeTime())
    good = snapshot(store)
    # a real session and a name that can never resolve (RFC 2606 .invalid)
    settings = ArxivSettings(
        page_size=25,
        max_pages=20,
        lookback_hours=24,
        max_attempts=2,
        base_url="https://export.arxiv.invalid/api/query",
        request_timeout_s=5,
    )
    t = FakeTime()
    started = time.monotonic()
    exc = expect_raises(ArxivRetriesExhausted, ingest, store, requests.Session(), t, settings=settings)
    took = time.monotonic() - started
    cause = exc.__cause__ or exc.__context__
    assert isinstance(cause, requests.ConnectionError), f"cause was {type(cause).__name__}"
    assert snapshot(store) == good, "a failed ingest changed the published partition"
    assert retryable_in_airflow(exc)
    assert took < 30, f"DNS failure took {took:.1f} s of wall time"
    return [
        f"real resolver failure ({type(cause).__name__}) -> retryable ArxivRetriesExhausted in {took:.1f} s",
        "previous partition intact",
    ]


SCENARIOS: dict[str, tuple[Callable[[LocalStore], list[str]], str]] = {
    "duplicate_batch": (duplicate_batch, "reruns and overlapping batches never duplicate a paper"),
    "malformed_xml": (malformed_xml, "broken responses are retried, and never published"),
    "missing_fields": (missing_fields, "bad rows are quarantined with a reason; too many trip the breaker"),
    "schema_drift": (schema_drift, "an unknown element is caught, not silently loaded"),
    "storm_503": (storm_503, "503s are absorbed with backoff that honours Retry-After, and bounded"),
    "dns_failure": (dns_failure, "a dead network fails fast and retryably, publishing nothing"),
}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("only", nargs="*", help="scenario names (default: all)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print tracebacks of failures")
    args = ap.parse_args(argv)
    names = args.only or list(SCENARIOS)
    unknown = sorted(set(names) - set(SCENARIOS))
    if unknown:
        ap.error(f"unknown scenario(s): {', '.join(unknown)}; known: {', '.join(SCENARIOS)}")

    import logging

    # The pipeline logs every retry; the verdicts are the output. Restored on the way
    # out, so a caller running main() in-process (tests/test_chaos.py) keeps its logs.
    previous = logging.root.manager.disable
    logging.disable(logging.WARNING)
    try:
        failed = 0
        for name in names:
            fn, proves = SCENARIOS[name]
            with tempfile.TemporaryDirectory() as tmp:
                try:
                    notes = fn(LocalStore(tmp))
                except Exception as exc:  # noqa: BLE001 - a failed invariant is a FAIL line, not a crash
                    failed += 1
                    print(f"FAIL  {name:<16} {proves}\n      {type(exc).__name__}: {exc}")
                    if args.verbose:
                        traceback.print_exc()
                    continue
            print(f"PASS  {name:<16} {proves}")
            for note in notes:
                print(f"      - {note}")
    finally:
        logging.disable(previous)
    print(f"\n{len(names) - failed} of {len(names)} scenarios passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
