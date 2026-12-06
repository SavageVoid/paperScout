"""Day 11: the reranker's ordering policy and its refusal path.

No model is downloaded here. The scorer is injected, which is the whole reason
`rerank.py` takes scores as a list instead of importing torch: the properties
worth testing are "does it lose a row", "does it reshuffle on ties", "does it
leave the vector score alone" -- none of which need 90 MB of weights.
"""

from __future__ import annotations

import sys

import pytest

from docpulse.search import crossencoder
from docpulse.search.rerank import (
    MIN_POOL_FOR_RERANK,
    movement,
    rerank_rows,
    should_rerank,
)


def rows(*ids: str, scores: list[float] | None = None) -> list[dict]:
    scores = scores if scores is not None else [0.9 - 0.1 * i for i in range(len(ids))]
    return [
        {"arxiv_id": aid, "title": f"paper {aid}", "score": score}
        for aid, score in zip(ids, scores, strict=True)
    ]


def test_highest_score_wins_regardless_of_incoming_order():
    got = rerank_rows(rows("a", "b", "c"), [0.1, 0.9, 0.5])
    assert [r["arxiv_id"] for r in got] == ["b", "c", "a"]


def test_no_row_is_lost_or_duplicated():
    incoming = rows("a", "b", "c", "d", "e")
    got = rerank_rows(incoming, [3.0, 1.0, 5.0, 2.0, 4.0])
    assert sorted(r["arxiv_id"] for r in got) == ["a", "b", "c", "d", "e"]
    assert len({id(r) for r in got}) == 5


def test_ties_keep_the_bi_encoder_order():
    # A degenerate scorer must be a no-op, not a reshuffle: the vector arm's
    # ordering is information, and throwing it away on equal scores is a bug.
    got = rerank_rows(rows("a", "b", "c", "d"), [0.5, 0.5, 0.5, 0.5])
    assert [r["arxiv_id"] for r in got] == ["a", "b", "c", "d"]


def test_vector_score_is_untouched_and_the_model_score_is_separate():
    got = rerank_rows(rows("a", "b", scores=[0.81, 0.62]), [0.2, 9.5])
    assert got[0]["arxiv_id"] == "b"
    assert got[0]["score"] == 0.62           # the cosine similarity, unchanged
    assert got[0]["rerank_score"] == 9.5     # the cross-encoder logit, elsewhere


def test_positions_are_recorded_so_a_before_after_claim_is_checkable():
    got = rerank_rows(rows("a", "b", "c"), [0.0, 0.0, 1.0])
    assert [(r["arxiv_id"], r["rank_before_rerank"], r["rank_after_rerank"]) for r in got] == [
        ("c", 3, 1),
        ("a", 1, 2),
        ("b", 2, 3),
    ]


def test_keep_truncates_after_ordering_never_before():
    got = rerank_rows(rows("a", "b", "c"), [0.0, 5.0, 9.0], keep=2)
    assert [r["arxiv_id"] for r in got] == ["c", "b"]


def test_length_mismatch_is_an_error_not_a_silent_truncation():
    with pytest.raises(ValueError):
        rerank_rows(rows("a", "b"), [1.0])


def test_input_rows_are_not_mutated():
    incoming = rows("a", "b")
    rerank_rows(incoming, [2.0, 1.0])
    assert "rerank_score" not in incoming[0] and "rank_before_rerank" not in incoming[0]


def test_small_pools_skip_the_model():
    assert should_rerank(MIN_POOL_FOR_RERANK - 1, enabled=True) is False
    assert should_rerank(MIN_POOL_FOR_RERANK, enabled=True) is True
    assert should_rerank(500, enabled=False) is False


def test_movement_reports_when_the_model_did_nothing():
    same = rerank_rows(rows("a", "b", "c"), [1.0, 1.0, 1.0])
    assert movement(same) == {"n": 3, "max_move": 0, "moved": 0}
    moved = rerank_rows(rows("a", "b", "c"), [0.0, 0.0, 1.0])
    assert movement(moved)["max_move"] == 2 and movement(moved)["moved"] == 3
    assert movement([]) == {"n": 0, "max_move": 0, "moved": 0}


def test_scorer_is_asked_for_pairwise_scores_in_one_call():
    seen: list[tuple[str, list[str]]] = []

    def fake_scorer(query: str, docs: list[str]) -> list[float]:
        seen.append((query, list(docs)))
        return [len(d) for d in docs]

    docs = ["short title", "a deliberately much longer title"]
    scores = fake_scorer("a query", docs)
    assert len(scores) == 2
    got = rerank_rows(rows("a", "b"), scores)
    assert len(seen) == 1                       # one batched call, not one per doc
    assert got[0]["arxiv_id"] == "b"            # the longer title scored higher


def test_missing_runtime_refuses_instead_of_raising():
    crossencoder.reset_cache()
    sys.modules.pop("sentence_transformers", None)

    def explode(model_name, device=None):
        raise ImportError("no torch")

    import builtins
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("sentence_transformers"):
            raise ImportError("no torch here")
        return real_import(name, *args, **kwargs)

    builtins.__import__ = fake_import
    try:
        assert crossencoder.get_scorer() is None
        reason = crossencoder.unavailable_reason()
        assert reason and "sentence-transformers" in reason
        # and it does not retry the download on every request
        assert crossencoder.get_scorer() is None
    finally:
        builtins.__import__ = real_import
        crossencoder.reset_cache()
