"""Day 4: the FastAPI application.

Route handlers are synchronous ``def`` on purpose: FastAPI runs them in a
threadpool, which keeps the blocking psycopg call and the CPU-bound encode off
the event loop without an async database driver.

``create_app`` takes optional overrides so tests can inject a fake database and a
hash encoder — no Postgres, no torch, no network.
"""

from __future__ import annotations

import os
import time
from typing import Any

from . import access_log
from .config import MAX_QUERY_CHARS, MIN_QUERY_CHARS, SearchSettings
from .db import _iso, rows_to_results
from .page import INDEX_HTML
from .query import QueryEncoder, normalise_query

try:  # module level: with postponed annotations, FastAPI resolves `request: Request`
    # through this module's globals, so a local import would not be seen.
    from starlette.requests import Request
except ModuleNotFoundError:  # pragma: no cover - host venv without the API deps
    Request = Any  # type: ignore[assignment,misc]

# bge-style models are trained with an instruction on the *query* side only; documents
# must never receive it. Read once at import so it cannot drift mid-process.
QUERY_PREFIX = (os.environ.get("EMBED_QUERY_PREFIX") or "").strip()
if QUERY_PREFIX and not QUERY_PREFIX.endswith(" "):
    QUERY_PREFIX += " "

DEFAULT_ABSTRACT_RESULTS = 3

# The contract version: bump with any change to contracts/openapi.json.
API_VERSION = "0.2.0"


def create_app(
    *,
    settings: SearchSettings | None = None,
    db: Any = None,
    encoder: Any = None,
    query_encoder: QueryEncoder | None = None,
):
    from contextlib import asynccontextmanager

    from fastapi import FastAPI, HTTPException, Query
    from fastapi.responses import HTMLResponse, JSONResponse

    from . import schemas  # pydantic: imported with fastapi, not at module load

    settings = settings or SearchSettings.from_env()

    if encoder is None:  # pragma: no cover - needs torch
        from ..embed.cli import build_encoder

        encoder = build_encoder(settings.embedding)
    query_encoder = query_encoder or QueryEncoder(encoder, cache_size=settings.cache_size)

    if db is None:  # pragma: no cover - needs postgres
        from .db import PgSearchDb

        db = PgSearchDb(settings.dsn, table=settings.table, meta_table=settings.meta_table)

    @asynccontextmanager
    async def lifespan(_app):  # pragma: no cover - exercised by running the service
        try:
            db.connect()
        except Exception:
            pass  # do not refuse to boot: /health is how you find out what is wrong
        try:
            yield
        finally:
            try:
                db.close()
            except Exception:
                pass

    app = FastAPI(
        title="DocPulse search",
        version=API_VERSION,
        description="Semantic search over the Day 3 embedding table.",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.db = db
    app.state.query_encoder = query_encoder
    app.state.started_at = time.time()
    access_log.install(app, model_fp=encoder.fingerprint)

    # -- routes ---------------------------------------------------------
    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index() -> str:
        return INDEX_HTML

    # Liveness and readiness are different questions. /livez: is this process able
    # to answer at all? It never touches the database, so a Postgres outage does not
    # make a supervisor restart a healthy process. /readyz (and /health, kept for
    # scripts and bookmarks): should traffic come here? 503 while the database is
    # down, empty, on another model, or missing metadata.
    #
    # /livez is a plain ``def`` on purpose: it then runs in the same threadpool as
    # the search handlers, so if that pool is wedged, /livez hangs and the process
    # is correctly reported dead.
    @app.get("/livez")
    def livez():
        return {"status": "alive", "uptime_s": round(time.time() - app.state.started_at, 1)}

    @app.get("/readyz")
    def readyz():
        return _readiness_response()

    @app.get("/health")
    def health():
        return _readiness_response()

    def _readiness_response() -> JSONResponse:
        report = db.health(encoder.fingerprint)
        report["model"] = encoder.info() if hasattr(encoder, "info") else {}
        report["query_cache"] = query_encoder.stats()
        report["query_prefix"] = QUERY_PREFIX or None
        report["uptime_s"] = round(time.time() - app.state.started_at, 1)
        ok = (
            report.get("db") == "up"
            and int(report.get("n_vectors") or 0) > 0
            and bool(report.get("model_matches"))
            and bool(report.get("metadata_loaded"))
        )
        report["ok"] = ok
        if not ok:
            report["hint"] = _health_hint(report)
        return JSONResponse(report, status_code=200 if ok else 503)

    def _status_report() -> dict:
        import datetime as dt

        from . import status as status_mod

        now = dt.datetime.now(dt.timezone.utc)
        health = db.health(encoder.fingerprint)
        health["model"] = encoder.info() if hasattr(encoder, "info") else {}
        if health.get("db") == "up" and hasattr(db, "pipeline_status"):
            pipeline = db.pipeline_status()
        else:
            pipeline = {"ledger": "unavailable", "jobs": {}, "recent": []}
        return {
            "generated_at": now,
            "health": health,
            "pipeline": pipeline,
            "verdict": status_mod.verdict(health, pipeline, now),
        }

    @app.get("/status", response_class=HTMLResponse, include_in_schema=False)
    def status_page():
        from .status import render

        report = _status_report()
        return HTMLResponse(render(report), status_code=200 if report["verdict"]["ok"] else 503)

    @app.get("/status.json")
    def status_json():
        from fastapi.encoders import jsonable_encoder

        report = _status_report()
        return JSONResponse(jsonable_encoder(report), status_code=200 if report["verdict"]["ok"] else 503)

    def search(
        request: Request,
        q: str | None = Query(None, min_length=MIN_QUERY_CHARS, max_length=MAX_QUERY_CHARS),
        author: str | None = Query(None, max_length=200, description="author name"),
        rerank: bool = Query(False, description="re-score the top candidates with a cross-encoder"),
        prefix: bool = Query(True, description="apply the bge query instruction before encoding"),
        limit: int | None = Query(None, ge=1),
        category: str | None = Query(None, max_length=64),
        since: str | None = Query(None, max_length=32, description="YYYY-MM-DD"),
        until: str | None = Query(None, max_length=32, description="YYYY-MM-DD"),
        include_abstract: bool = Query(False),
        mode: str = Query("vector", description="vector | keyword"),
        sort: str = Query("relevance", description="relevance | updated"),
        min_score: float | None = Query(None, ge=-1.0, le=1.0, description="cosine floor, vector mode only"),
    ) -> dict[str, Any]:
        # Imported here so this patch touches one region of the file instead of
        # also editing an import block it has never seen.
        from docpulse.search.modes import (
            MODES,
            SORTS,
            apply_min_score,
            candidate_pool,
            order_by_updated,
        )

        text = normalise_query(q or "")
        wanted_author = " ".join((author or "").split())
        if not text and not wanted_author:
            # Neither was given, so there is nothing to search. A blank q with a
            # real author is fine: the author arm never looks at q.
            raise HTTPException(status_code=422, detail="q or author is required (q cannot be blank)")

        if mode not in MODES:
            raise HTTPException(status_code=422, detail=f"mode must be one of {', '.join(MODES)}")
        if sort not in SORTS:
            raise HTTPException(status_code=422, detail=f"sort must be one of {', '.join(SORTS)}")
        # Noted now, so a search that fails below (503) still logs its mode.
        access_log.note(request, mode="author" if wanted_author else mode)

        started = time.perf_counter()
        clamped = settings.clamp_limit(limit)
        keyword_info: dict[str, Any] | None = None
        fusion_info: dict[str, Any] | None = None
        rerank_info: dict[str, Any] | None = None

        author_info: dict[str, Any] | None = None

        if wanted_author:
            # A separate arm: "this person is in the author list" is a stronger
            # claim than "these words appear", and the two must not be blended.
            try:
                found = db.search_author(
                    author=wanted_author,
                    limit=clamped,
                    category=category,
                    since=since,
                    until=until,
                )
            except Exception as exc:
                raise HTTPException(status_code=503, detail=f"database unavailable: {exc}") from exc
            rows = found["rows"]
            mode = "author"
            author_info = {
                "mode": found["mode"],
                "key": found["key"],
                "total_matches": found["total_matches"],
            }
        elif mode == "hybrid":
            # Two arms, two kinds of miss: the vector arm cannot see an exact
            # term, the keyword arm cannot see a paraphrase. RRF merges the two
            # orderings rather than choosing between them, and adds no new
            # judgement -- so it cannot churn a ranking that was already right.
            from .modes import fusion_report, rrf_fuse

            try:
                vector = query_encoder.encode(f"{QUERY_PREFIX}{text}" if prefix else text)
            except Exception as exc:  # pragma: no cover - model failure
                raise HTTPException(status_code=503, detail=f"encoder failed: {exc}") from exc
            # Both arms get the same width, or one arm simply sees more corpus
            # and wins by arithmetic rather than by being right.
            pool_width = candidate_pool(clamped)
            try:
                vector_rows = db.search(
                    vector=vector,
                    model_fp=encoder.fingerprint,
                    limit=pool_width,
                    category=category,
                    since=since,
                    until=until,
                )
                keyword_rows, keyword_info = db.search_keyword(
                    query=text,
                    limit=pool_width,
                    category=category,
                    since=since,
                    until=until,
                    sort="relevance",
                )
            except Exception as exc:
                raise HTTPException(status_code=503, detail=f"database unavailable: {exc}") from exc
            rows = rrf_fuse(vector_rows, keyword_rows, limit=clamped)
            fusion_info = fusion_report(vector_rows, keyword_rows, rows)
            # No min_score here on purpose: a cosine floor cannot judge a rank
            # fusion score, and applying one would drop keyword-only hits.
            if sort == "updated":
                rows = order_by_updated(rows, clamped)
        elif mode == "keyword":
            # No encoder call: this arm is full text, and asking the model for a
            # vector only to ignore it would add latency and a failure mode.
            try:
                rows, keyword_info = db.search_keyword(
                    query=text,
                    limit=clamped,
                    category=category,
                    since=since,
                    until=until,
                    sort=sort,
                )
            except Exception as exc:
                raise HTTPException(status_code=503, detail=f"database unavailable: {exc}") from exc
        else:
            try:
                vector = query_encoder.encode(f"{QUERY_PREFIX}{text}" if prefix else text)
            except Exception as exc:  # pragma: no cover - model failure
                raise HTTPException(status_code=503, detail=f"encoder failed: {exc}") from exc
            # sort=updated re-orders the most similar rows; it does not scan the
            # corpus by date, which would ignore the query entirely.
            # rerank widens the pool: the cross-encoder can only promote rows it
            # is given, and the miss we measured sat at rank 42 of 8,937.
            pool = clamped if sort == "relevance" else candidate_pool(clamped)
            if rerank:
                # Imported inside the branch so an ordinary vector query never
                # pays to import the reranker, and a missing module breaks only
                # the flag that asks for it -- not every search.
                from .crossencoder import MODEL_NAME, get_scorer, unavailable_reason
                from .rerank import movement, rerank_pool, rerank_rows, should_rerank

                pool = max(pool, rerank_pool(clamped))
            try:
                rows = db.search(
                    vector=vector,
                    model_fp=encoder.fingerprint,
                    limit=pool,
                    category=category,
                    since=since,
                    until=until,
                )
            except Exception as exc:
                raise HTTPException(status_code=503, detail=f"database unavailable: {exc}") from exc
            if rerank:
                scorer = get_scorer()
                if scorer is None:
                    # Degrade to plain vector search, and say why. A reranker that
                    # raises takes the whole endpoint with it; this one cannot.
                    rerank_info = {"applied": False, "reason": unavailable_reason()}
                elif not should_rerank(len(rows), enabled=True):
                    rerank_info = {
                        "applied": False,
                        "reason": f"pool of {len(rows)} is too small to re-order",
                    }
                else:
                    # The abstract, because a cross-encoder's advantage is reading
                    # the document; titles alone throw most of it away.
                    docs = [(row.get("abstract") or row.get("title") or "") for row in rows]
                    rerank_started = time.perf_counter()
                    scores: list[float] = []
                    try:
                        scores = scorer(text, docs)
                    except Exception as exc:  # pragma: no cover - model failure
                        rerank_info = {"applied": False, "reason": f"scorer failed: {exc}"}
                    if scores:
                        n_in = len(rows)
                        rows = rerank_rows(rows, scores)
                        rerank_info = {
                            "applied": True,
                            "model": MODEL_NAME,
                            "n_in": n_in,
                            "took_ms": round((time.perf_counter() - rerank_started) * 1000, 1),
                            "movement": movement(rows),
                        }
            if sort == "updated":
                rows = order_by_updated(rows, clamped)
            # A cosine floor means nothing to a ts_rank_cd score, so it is applied
            # to the vector arm only.
            rows = apply_min_score(rows, min_score)[:clamped]

        results = rows_to_results(rows, include_abstract=include_abstract)
        access_log.note(request, mode=mode, n_returned=len(results))
        return {
            "query": text,
            "mode": mode,
            "sort": sort,
            "model": {
                "id": settings.model_id,
                "revision": settings.model_revision,
                "fingerprint": encoder.fingerprint,
                "dim": settings.dim,
            },
            "limit": clamped,
            "limit_requested": limit,
            "filters": {"category": category, "since": since, "until": until},
            "min_score": min_score,
            "rerank": rerank_info,
            "fusion": fusion_info,
            "query_prefix": {
                "applied": bool(prefix),
                "text": QUERY_PREFIX if prefix else "",
            },
            "keyword": keyword_info,
            "author": author_info,
            "n_returned": len(results),
            "took_ms": round((time.perf_counter() - started) * 1000, 1),
            "results": results,
        }

    def paper(arxiv_id: str) -> dict[str, Any]:
        row = db.paper(arxiv_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"no paper {arxiv_id!r}")
        # The same ISO strings jsonable_encoder would produce, made explicit so
        # the typed /v1 route and the legacy one serialise dates identically.
        for key in ("published", "updated"):
            if key in row:
                row[key] = _iso(row[key])
        return row

    def stats() -> dict[str, Any]:
        try:
            out = db.stats(encoder.fingerprint)
        except Exception as exc:
            raise HTTPException(status_code=503, detail=f"database unavailable: {exc}") from exc
        out["query_cache"] = query_encoder.stats()
        out["settings"] = settings.public()
        return out

    # /v1 is the pinned contract: responses are validated against the models in
    # schemas.py and published in OpenAPI. The unversioned paths are the same
    # handlers, unvalidated and hidden from the schema, kept so day8_eval.py, the
    # status page and bookmarks keep working.
    # exclude_unset: optional keys a handler did not send (rrf_*, abstract, n_meta)
    # stay absent rather than turning into nulls, so both paths emit the same JSON.
    versioned = (
        ("/search", search, schemas.SearchResponse, "Search papers"),
        ("/papers/{arxiv_id}", paper, schemas.PaperResponse, "One paper by arXiv ID"),
        ("/stats", stats, schemas.StatsResponse, "Corpus and cache statistics"),
    )
    for path, handler, model, summary in versioned:
        app.add_api_route(
            f"/v1{path}",
            handler,
            methods=["GET"],
            response_model=model,
            response_model_exclude_unset=True,
            summary=summary,
            tags=["v1"],
        )
        app.add_api_route(path, handler, methods=["GET"], include_in_schema=False)

    return app


def _health_hint(report: dict[str, Any]) -> str:
    if report.get("db") != "up":
        return "database unreachable — is the stack up? check SEARCH dsn / POSTGRES_PASSWORD"
    if int(report.get("n_vectors") or 0) == 0:
        return "no vectors yet — run `make -f day3.mk embed`"
    if not report.get("metadata_loaded"):
        return "paper_meta is empty — run `make -f day4.mk search-meta`"
    if not report.get("model_matches"):
        return (
            "the table holds a different model fingerprint than this service encodes with "
            f"({report.get('model_fps')}) — rebuild vectors or fix EMBED_MODEL_ID"
        )
    return ""
