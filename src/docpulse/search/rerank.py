"""Day 11: the cross-encoder stage, as policy rather than plumbing.

The measured problem this exists for: a paper that is the right answer sits at
**rank 42** of 8,937 under bge-small, and at rank 83 under MiniLM. The vector arm
cannot see the difference between "discusses this" and "mentions this once" --
it scores a paper's whole abstract against a query in one shot, so a precise
paragraph is averaged with a paragraph of background. A cross-encoder reads the
query and the document *together* and is much better at precisely that
distinction, which is why it is worth its latency: it can only ever re-order a
small pool, never search the corpus.

So the split is deliberate:

  bi-encoder   recall     -- cheap, indexed, gets 100 candidates out of 8,937
  cross-encoder precision -- expensive, unindexed, orders those 100

Nothing here imports torch. Scores arrive as a list of floats from whatever chose
to compute them, so this module stays testable without a model, a GPU or a
download, and the pure ordering logic can be exercised on a laptop.
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

#: Below this, reranking cannot help: you are re-ordering three rows. The API
#: uses this to skip the model entirely on small limits instead of paying 40ms
#: to sort a list it already has.
MIN_POOL_FOR_RERANK = 8

#: The cross-encoder's score is not comparable to cosine similarity -- it is an
#: unbounded logit-ish number. Keeping it in `score` would silently change the
#: meaning of `min_score` and every threshold anyone has ever tuned, so the two
#: live in separate fields and `score` keeps meaning "cosine similarity".
SCORE_FIELD = "score"
RERANK_FIELD = "rerank_score"

#: How wide a pool to pull when the caller asked for a reranked answer. The cross
#: encoder can only promote rows it is given, and the miss we measured sat at
#: rank 42, so the floor has to clear 42 comfortably. The ceiling is the latency
#: budget: a CPU cross-encoder costs roughly 2-4 ms per document, so 200 is
#: already most of a second.
RERANK_POOL_MIN = 100
RERANK_POOL_MAX = 200


def rerank_pool(limit: int) -> int:
    """Candidates to fetch for a reranked query -- wider than the answer asked for."""
    return max(RERANK_POOL_MIN, min(RERANK_POOL_MAX, int(limit) * 2))


Scorer = Callable[[str, Sequence[str]], list[float]]


def rerank_rows(
    rows: Sequence[dict[str, Any]],
    scores: Sequence[float],
    *,
    keep: int | None = None,
) -> list[dict[str, Any]]:
    """Reorder rows by an external scorer's scores.

    Guarantees, because a reranker that quietly loses rows is worse than none:

      * same rows in, same rows out -- only the order and two fields change
      * ties keep their incoming order (the bi-encoder's judgement), so a
        degenerate scorer that returns identical scores is a no-op rather than a
        reshuffle
      * `score` is preserved as the vector similarity; the model's opinion lands
        in `rerank_score`
      * `score_before_rerank` records where the row used to sit, which is what
        makes a before/after claim checkable instead of anecdotal
    """
    if len(rows) != len(scores):
        raise ValueError(f"{len(rows)} rows but {len(scores)} scores")

    ranked = sorted(
        (
            (-float(score), position, row)
            for position, (row, score) in enumerate(zip(rows, scores, strict=True))
        ),
        key=lambda item: (item[0], item[1]),
    )

    out: list[dict[str, Any]] = []
    for new_position, (_, position, row) in enumerate(ranked, start=1):
        moved = dict(row)
        moved.setdefault(SCORE_FIELD, None)
        moved[RERANK_FIELD] = float(scores[position])
        moved["rank_before_rerank"] = position + 1
        moved["rank_after_rerank"] = new_position
        out.append(moved)

    return out[:keep] if keep is not None else out


def should_rerank(n_rows: int, *, enabled: bool) -> bool:
    """Skip the model when it cannot change anything."""
    return bool(enabled) and n_rows >= MIN_POOL_FOR_RERANK


def movement(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Summarise how much the re-order actually moved -- for the response echo.

    Report this rather than a bare `true`: if every row moved by zero places the
    model is contributing nothing and the honest answer is to say so.
    """
    if not rows:
        return {"n": 0, "max_move": 0, "moved": 0}
    moves = [abs(int(r["rank_before_rerank"]) - int(r["rank_after_rerank"])) for r in rows]
    return {
        "n": len(rows),
        "max_move": max(moves),
        "moved": sum(1 for m in moves if m),
    }
