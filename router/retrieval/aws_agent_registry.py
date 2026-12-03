"""AWS Agent Registry native search with optional policy-safe LLM reranking."""
import os
import time
from typing import Callable

from router.authz import authorize_candidates
from router.retrieval.base import BaseRetriever, RetrievalResult
from router.retrieval.custom import bedrock_backend, new_trace, rerank_authorized, trace_candidates
from router.retrieval.reranker import LLMReranker, RERANK_SHORTLIST, RERANK_THRESHOLD

MAX_RESULTS = 10


def default_key(record: dict) -> str:
    return record["identity"]["id"]


class AwsAgentRegistryRetriever(BaseRetriever):
    name = "aws-agent-registry"

    def __init__(self, registry_id: str | None = None, client=None, max_results: int = MAX_RESULTS,
                 filters: dict | None = None, rerank: bool = False,
                 reranker: LLMReranker | None = None, record_key: Callable = default_key):
        self.registry_id = registry_id or os.getenv("AWS_AGENT_REGISTRY_ID")
        if not self.registry_id:
            raise ValueError("Set registry_id or AWS_AGENT_REGISTRY_ID")
        if not 1 <= max_results <= 20:
            raise ValueError("max_results must be between 1 and 20")
        self._client = client
        self.max_results = max_results
        self.filters = filters
        self.rerank = rerank
        self._reranker = reranker
        self.record_key = record_key

    @property
    def client(self):
        if self._client is None:
            import boto3

            session = boto3.Session(profile_name=os.getenv("AWS_PROFILE") or None)
            self._client = session.client(
                "agent-registry", region_name=os.getenv("AWS_AGENT_REGISTRY_REGION", "us-east-2"))
        return self._client

    @property
    def reranker(self) -> LLMReranker:
        if self._reranker is None:
            self._reranker = bedrock_backend().reranker
        return self._reranker

    def describe(self) -> dict:
        return {
            "retriever": self.name,
            "registry_id": self.registry_id,
            "region": os.getenv("AWS_AGENT_REGISTRY_REGION", "us-east-2"),
            "rerank": self.rerank,
        }

    def search(self, query: str) -> list[dict]:
        request = {
            "registryIds": [self.registry_id],
            "searchQuery": query[:256],
            "maxResults": self.max_results,
        }
        if self.filters:
            request["filters"] = self.filters
        return self.client.search_discoverable_registry_records(**request).get("registryRecords", [])

    def retrieve(self, query: str, records: list[dict] | None = None,
                 authorize: Callable | None = None, *, caller_role: str | None = None,
                 method: str | None = None, include_trace: bool = False) -> RetrievalResult:
        if records is None:
            raise ValueError("AWS search needs canonical registry records")
        trace = new_trace(query, caller_role or "unknown", "aws-registry-rerank" if self.rerank
                          else "aws-registry-search") if include_trace else None

        policy_candidates = None
        if caller_role is not None:
            policy_started = time.perf_counter()
            policy_candidates = authorize_candidates(
                [{"record": record, "score": 0} for record in records], caller_role)
            allowed_records = [c["record"] for c in policy_candidates if c["decision"] == "allow"]
            if trace is not None:
                evidence = trace_candidates(policy_candidates)
                trace["stages"]["catalog"] = {"status": "completed", "candidates": evidence}
                trace["stages"]["policy_eligibility"] = {
                    "status": "completed",
                    "latency_ms": round((time.perf_counter() - policy_started) * 1000, 1),
                    "ranking_scope": "not_ranked",
                    "candidates": evidence,
                }
        else:
            allowed_records = records

        search_started = time.perf_counter()
        try:
            hits = self.search(query)
        except Exception as exc:
            error = f"aws search failed: {type(exc).__name__}: {exc}"[:300]
            if trace is not None:
                trace["stages"]["aws_search"] = {
                    "status": "error", "candidates": [], "error": error,
                }
            return RetrievalResult([], 1, error=error, trace=trace)

        by_key = {self.record_key(record): record for record in allowed_records}
        candidates, unmatched = [], []
        for rank, hit in enumerate(hits, 1):
            record = by_key.get(hit.get("name"))
            if record is None:
                unmatched.append(hit.get("name"))
                continue
            candidates.append({
                "record": record,
                "score": 1 / rank,
                "aws_rank": rank,
                "aws_record_type": hit.get("recordType"),
            })
        extra = {"unmatched_aws_records": unmatched} if unmatched else {}
        if trace is not None:
            trace["stages"]["aws_search"] = {
                "status": "completed",
                "latency_ms": round((time.perf_counter() - search_started) * 1000, 1),
                "ranking_scope": "authorized_candidates_only" if caller_role else "catalog",
                "candidates": trace_candidates(candidates),
                **extra,
            }

        if not self.rerank:
            return RetrievalResult(candidates, 0, extra=extra, trace=trace)

        shortlist = candidates[:RERANK_SHORTLIST]
        if trace is not None:
            trace["stages"]["shortlist"] = {
                "status": "completed", "limit": RERANK_SHORTLIST,
                "candidates": trace_candidates(shortlist),
            }
        rerank_started = time.perf_counter()
        effective_authorize = authorize or (
            (lambda rows: authorize_candidates(rows, caller_role)) if caller_role else None
        )
        result = rerank_authorized(query, shortlist, self.reranker, effective_authorize)
        result.extra.update(extra)
        result.trace = trace
        if trace is not None:
            trace["stages"]["rerank"] = {
                "status": "error" if result.error else "completed",
                "latency_ms": round((time.perf_counter() - rerank_started) * 1000, 1),
                "candidates": trace_candidates(result.candidates),
            }
            if result.error:
                trace["stages"]["rerank"]["error"] = result.error
        result.min_score = RERANK_THRESHOLD
        return result
