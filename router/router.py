import os
import time
import uuid

from registry.base import BaseRegistry
from registry.local import LocalRegistry
from router.authz import authorize_candidates
from router.retrieval.base import BaseRetriever
from router.retrieval.custom import METHODS, CustomRetriever


DEFAULT_METHOD = os.getenv("ROUTER_METHOD", "rerank")
MIN_ROUTING_SCORE = 2  # default relevance threshold for score-based selection (rerank scale 0-3)


def route(
    query: str,
    caller_role: str,
    method: str | None = None,
    records: list[dict] | None = None,
    backend=None,
    retriever: BaseRetriever | None = None,
    registry: BaseRegistry | None = None,
    include_trace: bool = False,
) -> dict:
    """Run an interchangeable registry/retriever through authorization and selection.

    Local fixture callers keep the inexpensive keyword default. Production/demo
    callers explicitly inject AuroraRetriever or AwsAgentRegistryRetriever.
    """
    explicit_catalog = records is not None or registry is not None
    if retriever is None:
        method = method or ("keyword" if explicit_catalog else DEFAULT_METHOD)
        if method not in METHODS:
            raise ValueError(f"Unknown routing method: {method}")
        retriever = CustomRetriever(method, backend)
    else:
        method = method or getattr(retriever, "method", DEFAULT_METHOD)

    registry = registry or LocalRegistry()
    started = time.perf_counter()
    trace = None
    try:
        active_records = records if records is not None else (
            None if retriever.name == "aurora" else registry.list_records()
        )
        found = retriever.retrieve(
            query,
            active_records,
            authorize=lambda candidates: authorize_candidates(candidates, caller_role),
            caller_role=caller_role,
            method=method,
            include_trace=include_trace,
        )
        result = select_candidates(found.candidates, caller_role, found.min_score, passes=found.passes)
        trace = found.trace
        if found.error:
            result["error"] = found.error
        if found.extra:
            result["retrieval_extra"] = found.extra
    except Exception as exc:
        result = select_candidates([], caller_role, 0)
        label = "Aurora retrieval" if retriever.name == "aurora" else retriever.name
        result["error"] = f"{label} failed: {type(exc).__name__}: {exc}"[:300]

    result["method"] = getattr(retriever, "method", retriever.name)
    result["retriever"] = retriever.describe()
    result["registry"] = registry.describe()
    result["latency_ms"] = round((time.perf_counter() - started) * 1000, 1)
    if include_trace and trace is not None:
        trace["request_id"] = str(uuid.uuid4())
        trace["latency_ms"] = result["latency_ms"]
        trace["decision"] = {
            "status": "error" if result.get("error") else result["status"],
            "resource_id": (result["resource"] or {}).get("identity", {}).get("id"),
            "score": result["score"],
        }
        result["trace"] = trace
    return result


def select_candidates(candidates: list[dict], caller_role: str, min_score: float, passes=None) -> dict:
    """Authorize ranked candidates, then select the first relevant allowed record."""
    candidate_trace = []
    selected = None
    for candidate in authorize_candidates(candidates, caller_role):
        record = candidate["record"]
        score = candidate["score"]
        allowed = candidate["decision"] == "allow"
        meets_threshold = passes(candidate) if passes else score >= min_score
        candidate_trace.append({
            "resource_id": record["identity"]["id"],
            "score": score,
            "allowed": allowed,
            "decision": candidate["decision"],
            "reason": candidate["reason"],
            "policy_source": candidate["policy_source"],
            "meets_threshold": meets_threshold,
            "adapter": record["binding"]["adapter"],
            "protocol": record["binding"].get("protocol"),
            **{key: candidate[key] for key in (
                "keyword_score", "semantic_score", "keyword_rank", "semantic_rank",
                "hybrid_score", "aws_rank", "rerank_reason",
            ) if key in candidate},
        })
        if selected is None and meets_threshold and allowed:
            selected = {"status": "selected", "resource": record, "score": score}

    if selected:
        selected["candidates"] = candidate_trace
        return selected
    return {"status": "no_match", "resource": None, "score": 0, "candidates": candidate_trace}
