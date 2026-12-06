"""Day 5: the policy behind /search?mode=..., kept out of the HTTP layer.

The endpoint has to settle three things before it returns a row: which arm ran,
what order the rows come back in, and whether a score floor was applied. All three
are decisions over a list of dicts, so they live here, where they can be tested
without FastAPI, a database or an encoder.

Both defaults are measured, not chosen:

  min_score is opt-in and defaults to off. On the probe corpus the best
  absent-topic top1 was 0.276 (author queries, no author column exists) and the
  worst present-topic top1 was 0.496 -- a gap of two samples. The one correct CMB
  hit scored 0.515, barely above the query that has no right answer. A floor that
  silently drops results on that evidence would be guesswork.

  mode=keyword reports whether the strict AND arm answered or the OR fallback did,
  because the probe showed 7 of 10 strict answers arriving exactly at the limit:
  AND proves the words are present, not that the paper is about them.
"""

from __future__ import annotations

from typing import Any, Sequence

MODES = ("vector", "keyword", "hybrid")
SORTS = ("relevance", "updated")

# sort=updated cannot mean "newest in the corpus" -- that would ignore the query
# entirely. It means "newest among the most relevant", so the vector arm fetches a
# wider pool by similarity and only then re-orders it.
POOL_FACTOR = 10
POOL_MIN = 100
POOL_MAX = 1000


def candidate_pool(limit: int) -> int:
    """How many similar rows to pull when the caller wants them re-ordered by date."""
    return max(POOL_MIN, min(POOL_MAX, int(limit) * POOL_FACTOR))


def order_by_updated(rows: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Newest first; rows with no date go last; ties keep their similarity order."""
    return sorted(
        rows,
        key=lambda row: (row.get("updated") is not None, row.get("updated")),
        reverse=True,
    )[: int(limit)]


def apply_min_score(
    rows: list[dict[str, Any]], min_score: float | None
) -> list[dict[str, Any]]:
    """Drop rows below the floor. None means no floor, which is the default."""
    if min_score is None:
        return rows
    return [row for row in rows if float(row["score"]) >= float(min_score)]


def merge_keyword_rows(
    hits: list[dict[str, Any]], meta_by_id: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Attach metadata to keyword hits, preserving the rank the engine chose.

    A hit with no metadata row was filtered out by the caller's date range, so it
    is dropped rather than returned without a title.
    """
    rows = []
    for hit in hits:
        meta = meta_by_id.get(hit["arxiv_id"])
        if meta is None:
            continue
        row = dict(meta)
        row["score"] = float(hit["score"])
        rows.append(row)
    return rows



# --- reciprocal rank fusion -------------------------------------------------
#
# The second thing tried against the outranked miss, after the cross-encoder
# failed. The two arms fail differently: the vector arm cannot see an exact term
# ("conformal", "perovskite", an author's own coinage) and the keyword arm cannot
# see a paraphrase. RRF keeps both opinions and merges them by rank position
# rather than by score, which matters because ts_rank_cd and cosine similarity
# are not on the same scale and never will be.
#
# It also cannot churn a ranking the way the reranker did: it adds no new
# judgement, it only reconciles two existing ones, so a row at rank 1 in both
# arms stays at rank 1.
#
# k=60 is the value from the original TREC paper; it damps the top of each list
# so a single arm's confident first place cannot outvote agreement lower down.

RRF_K = 60


def rrf_fuse(
    *rankings: Sequence[dict[str, Any]],
    k: int = RRF_K,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Merge rankings by reciprocal rank: score = sum(1 / (k + position)).

    Every input row survives if it appears in any arm -- fusion must not be a
    filter, or a paper found by exactly one arm (the whole point) disappears.
    """
    if k <= 0:
        raise ValueError("k must be positive")

    pooled: dict[str, dict[str, Any]] = {}
    for arm, rows in enumerate(rankings):
        for position, row in enumerate(rows or [], start=1):
            paper = str(row.get("arxiv_id") or "")
            if not paper:
                continue
            entry = pooled.setdefault(paper, {"row": None, "score": 0.0, "ranks": {}})
            if entry["row"] is None:
                entry["row"] = dict(row)
            entry["score"] += 1.0 / (k + position)
            entry["ranks"][arm] = position

    fused: list[dict[str, Any]] = []
    for entry in pooled.values():
        row = entry["row"]
        row["rrf_score"] = round(entry["score"], 8)
        row["rrf_ranks"] = dict(entry["ranks"])
        row["arms"] = len(entry["ranks"])
        fused.append(row)

    # Ties break toward the better best-rank, then toward arm order: a paper that
    # is rank 1 in the vector arm outranks one that is rank 1 in neither.
    fused.sort(key=lambda row: (-row["rrf_score"], min(row["rrf_ranks"].values())))
    return fused[: int(limit)] if limit is not None else fused


def fusion_report(
    vector_rows: Sequence[dict[str, Any]],
    keyword_rows: Sequence[dict[str, Any]],
    fused: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """What the caller needs to judge a fused answer honestly.

    The identity counts exist because a fusion that silently drops rows looks
    exactly like a fusion that improved them: the survivors move up and nothing
    complains. `n_vector_missing_id` and `n_vector_duplicates` are the two ways
    rows vanish between the arm and the merge, so they are reported rather than
    inferred. `head` carries the top three merged rows with the ranks that
    produced their positions, which is what makes an ordering auditable.
    """
    in_both = sum(1 for row in fused if row.get("arms") == 2)
    ids = [str(row.get("arxiv_id") or "").strip() for row in vector_rows]
    missing = sum(1 for value in ids if not value)
    unique = len({value for value in ids if value})
    # From the arms themselves, not from `fused`: an expression over len(fused)
    # reduces algebraically to zero and could never report a vector-only row.
    keyword_ids = {str(row.get("arxiv_id") or "").strip() for row in keyword_rows}
    vector_only = {value for value in ids if value} - keyword_ids
    return {
        "k": RRF_K,
        "n_vector": len(vector_rows),
        "n_keyword": len(keyword_rows),
        "n_fused": len(fused),
        "n_in_both": in_both,
        "n_vector_only": len(vector_only),
        "n_returned": len(fused),
        "n_vector_missing_id": missing,
        "n_vector_duplicates": len(vector_rows) - missing - unique,
        "head": [
            {
                "id": str(row.get("arxiv_id")),
                "rrf_ranks": row.get("rrf_ranks"),
                "rrf_score": row.get("rrf_score"),
            }
            for row in fused[:3]
        ],
    }

def keyword_report(
    found: dict[str, Any], rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """What the caller needs in order to describe these results honestly."""
    rows_in = found.get("rows") or []
    return {
        "mode": found.get("mode", "empty"),
        "stems": list(found.get("stems") or []),
        "n_exact": len(rows_in) if found.get("mode") == "strict" else 0,
        "n_returned": len(rows),
        "coverage": [
            {"arxiv_id": hit["arxiv_id"], "matched": hit["coverage"], "of": hit["total"]}
            for hit in rows_in
        ],
    }
