"""Day 11: the cross-encoder itself -- lazily, once, and with a refusal.

`cross-encoder/ms-marco-MiniLM-L-6-v2` is 22M parameters and about 90 MB. It is
small as rerankers go and it is still the most expensive thing in the query path,
so it is loaded on first use rather than at import: a `GET /health` must not pay
for it, and a container that never serves a `rerank=true` query must never
download it.

The refusal matters more than the load. The habit this file follows comes from
`build_encoder()`, which raises rather than write meaningless vectors when the
runtime is missing: an unavailable reranker must degrade to *no reranker* and say
so in the response, never to silently re-ordered garbage or a 500. `get_scorer()`
therefore returns `None` when the model cannot be had, and the caller reports
`rerank: {"applied": false, "reason": ...}`.
"""

from __future__ import annotations

import os
import threading
from typing import Callable

#: Pinned in the same spirit as the embedding model: a reranker that changes
#: under you changes rankings, and rankings are what the eval measures.
MODEL_NAME = os.environ.get("RERANK_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2")

_lock = threading.Lock()
_cached: tuple[str, Callable[[str, list[str]], list[float]]] | None = None
_failure: str | None = None


class RerankUnavailable(RuntimeError):
    """The model is not usable here. Message is safe to show a caller."""


def build_scorer(model_name: str = MODEL_NAME) -> Callable[[str, list[str]], list[float]]:
    """Load the cross-encoder and return `scorer(query, docs) -> scores`.

    Raises RerankUnavailable with a truthful reason if the runtime is missing --
    the searchapi image does not necessarily carry torch, and pretending
    otherwise is how you get a mystery 500 instead of an explained fallback.
    """
    try:
        from sentence_transformers import CrossEncoder  # type: ignore
    except Exception as exc:  # ImportError, or a broken torch install
        raise RerankUnavailable(
            f"sentence-transformers unavailable ({type(exc).__name__}); "
            "run the reranker where the model lives"
        ) from exc

    try:
        model = CrossEncoder(model_name, device=os.environ.get("RERANK_DEVICE") or None)
    except Exception as exc:
        raise RerankUnavailable(
            f"could not load {model_name}: {type(exc).__name__}: {exc}"
        ) from exc

    def scorer(query: str, docs: list[str]) -> list[float]:
        if not docs:
            return []
        pairs = [(query, doc or "") for doc in docs]
        return [float(score) for score in model.predict(pairs, batch_size=32, show_progress_bar=False)]

    return scorer


def get_scorer(model_name: str = MODEL_NAME) -> Callable[[str, list[str]], list[float]] | None:
    """The process-wide scorer, or None if it cannot be built. Cached forever.

    Cached even on failure: retrying a 90 MB download on every request would turn
    one broken image into a latency incident.
    """
    global _cached, _failure
    with _lock:
        if _cached and _cached[0] == model_name:
            return _cached[1]
        if _failure is not None:
            return None
        try:
            scorer = build_scorer(model_name)
        except RerankUnavailable as exc:
            _failure = str(exc)
            return None
        _cached = (model_name, scorer)
        return scorer


def unavailable_reason() -> str | None:
    """Why the reranker is off, or None if it is usable."""
    return _failure


def reset_cache() -> None:
    """Tests only: forget the loaded model and any recorded failure."""
    global _cached, _failure
    with _lock:
        _cached = None
        _failure = None
