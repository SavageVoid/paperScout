"""The 26-day failure, in miniature: a database handle must not outlive its server.

On 2026-12-05 a postgres restart left the API holding a closed connection. Every
later query raised `OperationalError: the connection is closed`, /health honestly
reported `db: down`, and nothing ever reconnected - search stayed down until a
human restarted the container. These tests pin the behaviour that fixes it.
"""
from __future__ import annotations

import sys
import types

import pytest

from docpulse.search.db import PgSearchDb


class FakeConn:
    """Just enough of a psycopg 3 connection for the liveness check."""

    def __init__(self, *, closed: bool = False, broken: bool = False) -> None:
        self.closed = closed
        self.broken = broken


@pytest.fixture
def fake_psycopg(monkeypatch):
    """Replace the driver so no database is needed, and record what it created."""
    created: list[FakeConn] = []

    def connect(dsn, **kwargs):  # noqa: ANN001, ARG001 - signature mirrors psycopg
        conn = FakeConn()
        created.append(conn)
        return conn

    module = types.SimpleNamespace(connect=connect)
    monkeypatch.setitem(sys.modules, "psycopg", module)
    return created


def test_no_connection_yet_opens_one(fake_psycopg):
    db = PgSearchDb("postgresql://u:p@h:5432/db")
    conn = db.connect()
    assert conn is not None
    assert len(fake_psycopg) == 1


def test_closed_handle_is_replaced_not_reused(fake_psycopg):
    db = PgSearchDb("postgresql://u:p@h:5432/db")
    db._conn = FakeConn(closed=True)          # what a postgres restart leaves behind

    conn = db.connect()

    assert len(fake_psycopg) == 1, "a closed handle must be discarded and re-opened"
    assert conn is fake_psycopg[0]
    assert conn is not db._conn or conn.closed is False


def test_broken_handle_is_replaced(fake_psycopg):
    db = PgSearchDb("postgresql://u:p@h:5432/db")
    db._conn = FakeConn(broken=True)

    db.connect()

    assert len(fake_psycopg) == 1


def test_healthy_handle_is_reused(fake_psycopg):
    db = PgSearchDb("postgresql://u:p@h:5432/db")
    live = FakeConn()
    db._conn = live

    assert db.connect() is live
    assert fake_psycopg == [], "an open handle must not be replaced on every call"


def test_connects_once_under_repeated_calls(fake_psycopg):
    db = PgSearchDb("postgresql://u:p@h:5432/db")
    for _ in range(5):
        db.connect()
    assert len(fake_psycopg) == 1


def test_driver_without_closed_attribute_is_treated_as_usable():
    """Guards the other driver: psycopg 2 has no usable .closed/.broken pair."""
    db = PgSearchDb("postgresql://u:p@h:5432/db")
    assert db._usable(object()) is True
    assert db._usable(None) is False
