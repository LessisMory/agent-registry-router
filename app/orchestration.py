from adapters.factory import get_adapter
from registry.base import BaseRegistry
from router.retrieval.base import BaseRetriever
from router.router import route

CATALOG_ONLY = "catalog-only"


def route_and_invoke(
    query: str,
    caller_role: str,
    method: str | None = None,
    include_trace: bool = False,
    retriever: BaseRetriever | None = None,
    registry: BaseRegistry | None = None,
) -> dict:
    """Route, then invoke the selected agent through its adapter.

    method: keyword, semantic, hybrid or rerank; used when no retriever is given.
    retriever / registry: swap in another implementation (Aurora, AWS Agent Registry); see router/router.py.
    """

    routing_result = route(
        query=query,
        caller_role=caller_role,
        method=method,
        include_trace=include_trace,
        retriever=retriever,
        registry=registry,
    )

    if routing_result["status"] != "selected":
        result = {
            "status": "no_match",
            "resource_id": None,
            "resource": None,
            "score": 0,
            "adapter": None,
            "protocol": None,
            "candidates": routing_result["candidates"],
            "response": None,
        }
        if "trace" in routing_result:
            result["trace"] = routing_result["trace"]
        if "error" in routing_result:
            result["error"] = routing_result["error"]
        return result

    record = routing_result["resource"]

    if record["binding"]["adapter"] == CATALOG_ONLY:
        result = {
            "status": "success",
            "resource_id": record["identity"]["id"],
            "resource": record,
            "score": routing_result["score"],
            "adapter": CATALOG_ONLY,
            "protocol": record["binding"]["protocol"],
            "candidates": routing_result["candidates"],
            "response": (
                f"Routed to {record['identity']['id']}. This agent is catalog-only "
                "(registered for discovery, no deployed endpoint), so it was not invoked."
            ),
        }
        if "trace" in routing_result:
            result["trace"] = routing_result["trace"]
        return result

    adapter = get_adapter(record)

    response = adapter.invoke(
        record=record,
        query=query,
        caller_role=caller_role,
    )

    result = {
        "status": "success",
        "resource_id": record["identity"]["id"],
        "resource": record,
        "score": routing_result["score"],
        "adapter": record["binding"]["adapter"],
        "protocol": record["binding"]["protocol"],
        "candidates": routing_result["candidates"],
        "response": response,
    }
    if "trace" in routing_result:
        result["trace"] = routing_result["trace"]
    return result
