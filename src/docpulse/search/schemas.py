"""The /v1 response contract.

These models are what the OpenAPI schema publishes and what /v1 routes are
validated against before they leave the process. Every model forbids extra
fields: a handler that starts returning a new key fails loudly (a 500 in tests,
then a changed ``contracts/openapi.json``) instead of drifting silently. That
drift is why ``day8_eval.py`` once parsed responses tolerantly; it now reads
/v1 strictly.

The unversioned routes (/search, /papers/{id}, /stats) return the same dicts
unvalidated, for old scripts and bookmarks.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# -- /v1/search --------------------------------------------------------------


class ModelInfo(_Strict):
    id: str = Field(description="Hugging Face model ID")
    revision: str = Field(description="pinned model commit")
    fingerprint: str = Field(
        description="hash of model, revision, dim and text template; matches stored vectors"
    )
    dim: int


class Filters(_Strict):
    category: str | None
    since: str | None
    until: str | None


class QueryPrefix(_Strict):
    applied: bool
    text: str = Field(
        description="instruction prepended to the query before encoding; empty when not applied"
    )


class SearchResult(_Strict):
    arxiv_id: str
    title: str | None
    categories: str | None = Field(description="space-separated arXiv categories")
    published: str | None = Field(description="ISO 8601")
    updated: str | None = Field(description="ISO 8601")
    version: int | None
    authors: list[str]
    score: float = Field(description="cosine similarity (vector), ts_rank_cd (keyword) or RRF score (hybrid)")
    rrf_score: float | None = Field(None, description="hybrid only")
    rrf_ranks: dict[int, int] | None = Field(
        None, description="hybrid only: arm index (0 vector, 1 keyword) -> rank"
    )
    arms: int | None = Field(None, description="hybrid only: how many arms found this paper")
    abstract: str | None = Field(None, description="present when include_abstract=true")


class RerankMovement(_Strict):
    n: int
    max_move: int
    moved: int


class RerankInfo(_Strict):
    applied: bool
    reason: str | None = None
    model: str | None = None
    n_in: int | None = None
    took_ms: float | None = None
    movement: RerankMovement | None = None


class FusionHead(_Strict):
    id: str
    rrf_ranks: dict[int, int] | None
    rrf_score: float | None


class FusionInfo(_Strict):
    k: int
    n_vector: int
    n_keyword: int
    n_fused: int
    n_in_both: int
    n_vector_only: int
    n_returned: int
    n_vector_missing_id: int
    n_vector_duplicates: int
    head: list[FusionHead]


class KeywordCoverage(_Strict):
    arxiv_id: str
    matched: int
    of: int


class KeywordInfo(_Strict):
    mode: Literal["strict", "relaxed", "empty"]
    stems: list[str]
    n_exact: int
    n_returned: int
    coverage: list[KeywordCoverage]


class AuthorInfo(_Strict):
    mode: Literal["exact", "partial", "empty"]
    key: str
    total_matches: int | None = Field(description="filled only when the answer hit the limit")


class SearchResponse(_Strict):
    query: str
    mode: Literal["vector", "keyword", "hybrid", "author"]
    sort: Literal["relevance", "updated"]
    model: ModelInfo
    limit: int
    limit_requested: int | None
    filters: Filters
    min_score: float | None
    rerank: RerankInfo | None
    fusion: FusionInfo | None
    query_prefix: QueryPrefix
    keyword: KeywordInfo | None
    author: AuthorInfo | None
    n_returned: int
    took_ms: float
    results: list[SearchResult]


# -- /v1/papers/{arxiv_id} ---------------------------------------------------


class PaperResponse(_Strict):
    arxiv_id: str
    title: str | None
    abstract: str | None
    categories: str | None
    published: str | None = Field(description="ISO 8601")
    updated: str | None = Field(description="ISO 8601")
    authors: list[str] | None
    version: int | None
    model_fp: str | None = Field(description="fingerprint of the stored vector; null when not embedded")
    has_vector: bool | None


# -- /v1/stats ---------------------------------------------------------------


class QueryCacheStats(_Strict):
    size: int
    capacity: int
    hits: int
    misses: int
    hit_rate: float | None
    fingerprint: str


class PublicSettings(_Strict):
    port: int
    table: str
    meta_table: str
    default_limit: int
    max_limit: int
    cache_size: int
    dim: int
    model_id: str
    model_revision: str
    dsn: str = Field(description="password redacted")


class StatsResponse(_Strict):
    n_rows: int
    n_papers: int
    avg_dims: float | None
    n_meta: int | None = Field(None, description="absent until paper_meta exists")
    model_fp: str
    query_cache: QueryCacheStats
    settings: PublicSettings
