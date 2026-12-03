"""Custom BM25, semantic, hybrid and LLM-rerank retrieval."""
import hashlib
import os
from dataclasses import dataclass
from typing import Callable

from registry.loader import searchable_text
from router.retrieval.base import BaseRetriever, RetrievalResult
from router.retrieval.hybrid import rrf_fuse
from router.retrieval.lexical import BM25, BM25_MIN_SCORE
from router.retrieval.reranker import RERANK_SHORTLIST, RERANK_THRESHOLD, LLMReranker
from router.retrieval.semantic import SEMANTIC_THRESHOLD, SemanticIndex, TitanEmbedder

METHODS = ("keyword", "semantic", "hybrid", "rerank")


@dataclass
class Backend:
    embedder: TitanEmbedder
    reranker: LLMReranker


def trace_candidates(candidates: list[dict]) -> list[dict]:
    """Return stable, JSON-safe evidence for the explainable demo."""
    evidence = []
    for rank, candidate in enumerate(candidates, 1):
        row = {"resource_id": candidate["record"]["identity"]["id"], "rank": rank}
        for key in (
            "score", "keyword_score", "semantic_score", "keyword_rank", "semantic_rank",
            "hybrid_score", "aws_rank", "rerank_reason", "decision", "reason",
            "policy_source", "adapter", "catalog_status", "routing_status",
        ):
            if key in candidate:
                row[key] = candidate[key]
        evidence.append(row)
    return evidence


def new_trace(query: str, caller_role: str, method: str) -> dict:
    return {
        "schema_version": 1,
        "query": query,
        "caller_role": caller_role,
        "method": method,
        "stages": {},
    }


def bedrock_backend(client=None) -> Backend:
    if client is None:
        import boto3
        from botocore.config import Config

        session = boto3.Session(profile_name=os.getenv("AWS_PROFILE") or None)
        client = session.client(
            "bedrock-runtime",
            region_name=os.getenv("ROUTER_AWS_REGION", "us-east-2"),
            config=Config(connect_timeout=5, read_timeout=60, retries={"total_max_attempts": 2}),
        )
    return Backend(TitanEmbedder(client), LLMReranker(client))


_INDEX_CACHE: dict = {}
_BM25_CACHE: dict = {}


def catalog_fingerprint(records: list[dict]) -> str:
    text = "\n".join(f'{r["identity"]["id"]}|{searchable_text(r)}' for r in records)
    return hashlib.sha256(text.encode()).hexdigest()


def semantic_index(records: list[dict], backend: Backend) -> SemanticIndex:
    key = (catalog_fingerprint(records), backend.embedder.model_id, id(backend.embedder.client))
    if key not in _INDEX_CACHE:
        _INDEX_CACHE[key] = SemanticIndex(records, backend.embedder)
    return _INDEX_CACHE[key]


def bm25_index(records: list[dict]) -> BM25:
    key = catalog_fingerprint(records)
    if key not in _BM25_CACHE:
        _BM25_CACHE[key] = BM25(records)
    return _BM25_CACHE[key]


def rerank_authorized(query: str, candidates: list, reranker: LLMReranker,
                      authorize: Callable | None) -> RetrievalResult:
    if authorize is None:
        raise ValueError("rerank needs an authorize callback so only authorized agents reach the model")
    shortlist = [c for c in authorize(candidates) if c["decision"] == "allow"][:RERANK_SHORTLIST]
    shortlist = [{k: v for k, v in c.items() if k not in ("decision", "reason", "policy_source")}
                 for c in shortlist]
    try:
        return RetrievalResult(reranker.rerank(query, shortlist), RERANK_THRESHOLD)
    except Exception as exc:
        return RetrievalResult([], RERANK_THRESHOLD,
                               error=f"rerank failed: {type(exc).__name__}: {exc}"[:300])


class CustomRetriever(BaseRetriever):
    name = "custom"

    def __init__(self, method: str = "keyword", backend: Backend | None = None):
        if method not in METHODS:
            raise ValueError(f"Unknown retrieval method: {method}")
        self.method = method
        self._backend = backend

    @property
    def backend(self) -> Backend:
        if self._backend is None:
            self._backend = bedrock_backend()
        return self._backend

    def describe(self) -> dict:
        return {"retriever": self.name, "method": self.method}

    def retrieve(self, query: str, records: list[dict] | None = None,
                 authorize: Callable | None = None, **_) -> RetrievalResult:
        if records is None:
            raise ValueError("CustomRetriever needs registry records")
        lexical = bm25_index(records).rank(query)
        if self.method == "keyword":
            return RetrievalResult(lexical, BM25_MIN_SCORE)

        index = semantic_index(records, self.backend)
        if self.method == "semantic":
            return RetrievalResult(index.rank(query), SEMANTIC_THRESHOLD)

        fused = rrf_fuse(index.rank(query), lexical)
        if self.method == "hybrid":
            return RetrievalResult(fused, 0, passes=lambda c: c["semantic_score"] >= SEMANTIC_THRESHOLD)
        return rerank_authorized(query, fused, self.backend.reranker, authorize)


def retrieve(query: str, method: str, records: list[dict], backend: Backend | None = None,
             authorize: Callable | None = None) -> RetrievalResult:
    return CustomRetriever(method, backend).retrieve(query, records, authorize=authorize)
