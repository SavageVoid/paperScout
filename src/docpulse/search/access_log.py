"""Request IDs and one JSON access-log line per request.

Every response carries ``X-Request-ID``: the caller's value when it is a sane
token, otherwise a fresh one. The same ID goes on the log line, so a slow or
failed search can be matched to the call that caused it.

One line per request, on the ``docpulse.search.access`` logger, as a JSON object:

    {"ts": "...", "request_id": "...", "method": "GET", "route": "/search",
     "status": 200, "took_ms": 41.2, "mode": "vector", "n_returned": 10,
     "model_fp": "7e978d0139627414"}

``mode`` and ``n_returned`` appear when the handler reports them (``/search``).
The query text is deliberately not logged.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import sys
import time
import uuid
from typing import Any

REQUEST_ID_HEADER = "X-Request-ID"
LOGGER_NAME = "docpulse.search.access"

# A caller's ID is echoed into a header and a log line, so only a plain token is
# accepted: no spaces, quotes or newlines that could forge a second log line.
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:\-]{1,128}$")

log = logging.getLogger(LOGGER_NAME)


def new_request_id() -> str:
    return uuid.uuid4().hex


def request_id_from(value: str | None) -> str:
    """The caller's ID if it is a safe token, otherwise a fresh one."""
    if value and _REQUEST_ID_RE.match(value):
        return value
    return new_request_id()


def note(request: Any, **fields: Any) -> None:
    """Let a handler add fields (mode, n_returned) to this request's log line."""
    extra = getattr(request.state, "access_log", None)
    if extra is None:
        extra = {}
        request.state.access_log = extra
    extra.update(fields)


def _route_of(request: Any) -> str:
    # The route template ("/papers/{arxiv_id}"), not the raw path, so lines group
    # by endpoint and paper IDs do not fan out into thousands of distinct routes.
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return path or request.url.path


def access_record(request: Any, *, status: int, took_ms: float, model_fp: str | None) -> dict[str, Any]:
    record: dict[str, Any] = {
        "ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds"),
        "request_id": request.state.request_id,
        "method": request.method,
        "route": _route_of(request),
        "status": status,
        "took_ms": took_ms,
    }
    record.update(getattr(request.state, "access_log", None) or {})
    record["model_fp"] = model_fp
    return record


def install(app: Any, *, model_fp: str | None) -> None:
    """Add the request-ID and access-log middleware to a FastAPI app."""

    @app.middleware("http")
    async def request_id_and_access_log(request, call_next):
        request.state.request_id = request_id_from(request.headers.get(REQUEST_ID_HEADER))
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers[REQUEST_ID_HEADER] = request.state.request_id
            return response
        finally:
            took_ms = round((time.perf_counter() - started) * 1000, 1)
            record = access_record(request, status=status, took_ms=took_ms, model_fp=model_fp)
            log.info(json.dumps(record, default=str, separators=(",", ":")))


def configure(stream: Any = None) -> None:
    """Send access lines to stdout as bare JSON, once. Called by ``main``, not tests."""
    if any(getattr(h, "_docpulse_access", False) for h in log.handlers):
        return
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    handler._docpulse_access = True  # type: ignore[attr-defined]
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False  # one line per request, not a second copy via the root logger
