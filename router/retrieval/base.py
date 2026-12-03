"""Base class for retrievers. Every retriever returns ranked candidates plus the rule the router
uses to decide whether a candidate is relevant enough to select."""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, TypedDict

AgentRecord = dict[str, Any]
"""One schema v3 registry record (validated by registry/schema/agent_registry.schema.json)."""


class _CandidateRequired(TypedDict):
    record: AgentRecord
    score: float


class Candidate(_CandidateRequired, total=False):
    """One ranked agent. `record` and `score` are always set; the rest depend on the method."""
    keyword_score: float
    semantic_score: float
    keyword_rank: int
    semantic_rank: int
    hybrid_score: float
    rerank_reason: str
    aws_rank: int
    aws_record_type: str
    decision: str          # "allow" / "deny", added by router/authz.py
    reason: str            # added by router/authz.py
    policy_source: str     # added by router/authz.py


AuthorizeFn = Callable[[list[Candidate]], list[Candidate]]
PassesFn = Callable[[Candidate], bool]


@dataclass
class RetrievalResult:
    """Ranked candidates and the selection rule.

    candidates: ranked best first
    min_score:  a candidate is relevant if score >= min_score ...
    passes:     ... unless `passes(candidate)` is given, which then decides instead
    error:      set when retrieval failed closed (no candidate should be selected)
    """
    candidates: list[Candidate]
    min_score: float
    passes: PassesFn | None = None
    error: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    trace: dict[str, Any] | None = None


class BaseRetriever(ABC):
    """Interface for every retriever, built-in or vendor-provided.

    authorize: optional callable(candidates) -> candidates with "decision" ("allow" / "deny").
    Retrievers that send candidates to an external model must only send allowed ones.
    """

    name: str = "base"

    @abstractmethod
    def retrieve(
        self,
        query: str,
        records: list[AgentRecord] | None = None,
        authorize: AuthorizeFn | None = None,
        *,
        caller_role: str | None = None,
        method: str | None = None,
        include_trace: bool = False,
    ) -> RetrievalResult:
        """Return candidates using the shared router result contract.

        Simple retrievers use ``query``, ``records`` and ``authorize``. Database
        retrievers may additionally require caller_role/method/include_trace.
        """

    def describe(self) -> dict[str, Any]:
        """Short description for traces and the demo."""
        return {"retriever": self.name}
