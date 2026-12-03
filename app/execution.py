"""Safe execution gate between routing decisions and runtime adapters."""
import time
import uuid


CATALOG_ONLY = "catalog-only"


def invoke_routing_results(results: dict, query: str, caller_role: str, enabled: bool,
                           adapter_factory=None) -> dict:
    """Invoke at most one deployed agent after routing.

    A single-backend result may invoke its selected agent.  A comparison run
    invokes only when every backend selected the same agent, preventing a UI
    comparison from accidentally calling two different runtimes.
    """
    if not enabled:
        return {"status": "disabled", "reason": "Execution mode is routing only."}

    selections = []
    for backend, result in results.items():
        record = result.get("resource")
        if result.get("status") == "selected" and record:
            selections.append((backend, record))

    if not selections:
        return {"status": "not_selected", "reason": "No agent was selected."}
    if len(results) > 1 and len(selections) != len(results):
        return {"status": "no_consensus", "reason": "Not every backend selected an agent."}

    agent_ids = {record["identity"]["id"] for _, record in selections}
    if len(agent_ids) != 1:
        return {"status": "no_consensus", "reason": "Backends selected different agents.",
                "selected_agents": sorted(agent_ids)}

    record = selections[0][1]
    agent_id = record["identity"]["id"]
    binding = record.get("binding") or {}
    adapter_name = binding.get("adapter", CATALOG_ONLY)
    protocol = binding.get("protocol")
    if adapter_name == CATALOG_ONLY:
        return {"status": "catalog_only", "agent_id": agent_id, "adapter": adapter_name,
                "protocol": protocol,
                "reason": "The selected agent is registered for discovery but has no deployed runtime binding."}

    if adapter_factory is None:
        from adapters.factory import get_adapter
        adapter_factory = get_adapter

    started = time.perf_counter()
    invocation_id = str(uuid.uuid4())
    try:
        response = adapter_factory(record).invoke(record=record, query=query, caller_role=caller_role)
    except Exception as exc:
        return {
            "status": "error", "agent_id": agent_id, "adapter": adapter_name, "protocol": protocol,
            "invocation_id": invocation_id,
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "error": f"{type(exc).__name__}: {exc}"[:500],
        }
    return {
        "status": "success", "agent_id": agent_id, "adapter": adapter_name, "protocol": protocol,
        "invocation_id": invocation_id,
        "latency_ms": round((time.perf_counter() - started) * 1000, 1), "response": response,
    }
