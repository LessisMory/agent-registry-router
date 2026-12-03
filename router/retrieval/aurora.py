"""Adapter exposing the Aurora SQL implementation as a BaseRetriever."""
from router.retrieval.aurora_backend import AuroraRetrievalBackend
from router.retrieval.base import BaseRetriever, RetrievalResult


class AuroraRetriever(BaseRetriever):
    name = "aurora"

    def __init__(self, backend: AuroraRetrievalBackend | None = None):
        self._backend = backend

    @property
    def backend(self):
        if self._backend is None:
            self._backend = AuroraRetrievalBackend.from_env()
        return self._backend

    def retrieve(self, query: str, records=None, authorize=None, *, caller_role: str | None = None,
                 method: str | None = None, include_trace: bool = False) -> RetrievalResult:
        if caller_role is None:
            raise ValueError("AuroraRetriever needs caller_role")
        method = method or "rerank"
        if include_trace:
            result = self.backend.retrieve_with_trace(query, caller_role, method)
            return RetrievalResult(result.candidates, result.min_score, result.passes,
                                   result.error, trace=result.trace)
        result = self.backend.retrieve(query, caller_role, method)
        candidates, min_score, passes = result[:3]
        error = result[3] if len(result) == 4 else None
        return RetrievalResult(candidates, min_score, passes, error)

    def describe(self) -> dict:
        return {"retriever": self.name, "source": "Aurora PostgreSQL + pgvector"}
