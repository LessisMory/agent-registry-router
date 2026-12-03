"""Small, deterministic conversation helpers for the routing demo.

This module deliberately does not call an LLM.  It makes the context supplied
to a retriever visible and reproducible in the demo and evaluation traces.
"""
import re


FOLLOW_UP_PATTERNS = (
    r"\b(it|its|that|this|those|they|them|same)\b",
    r"\b(next|also|then|instead|further|more)\b",
    r"^(what|how|why)\s+about\b",
    r"^(and|but|so)\b",
)


def selected_agents(turn: dict) -> list[str]:
    """Return the distinct selected agents from a prior routing turn."""
    selected = []
    for result in turn.get("results", {}).values():
        agent_id = result.get("resource_id")
        if agent_id and agent_id not in selected:
            selected.append(agent_id)
    return selected


def is_follow_up(query: str) -> bool:
    text = query.strip().lower()
    return any(re.search(pattern, text) for pattern in FOLLOW_UP_PATTERNS)


def contextualize_query(query: str, turns: list[dict]) -> tuple[str, dict | None]:
    """Add only the immediately preceding turn when the new query is referential.

    The returned evidence is stored with the turn so the UI can show exactly
    what changed.  A standalone query is returned untouched.
    """
    query = query.strip()
    if not turns or not is_follow_up(query):
        return query, None
    previous = turns[-1]
    prior_query = previous["query"]
    agents = selected_agents(previous)
    agent_context = ", ".join(agents) if agents else "no agent was selected"
    contextualized = (
        f"Previous request: {prior_query}\n"
        f"Previous routing result: {agent_context}.\n"
        f"Current follow-up request: {query}"
    )
    return contextualized, {
        "previous_query": prior_query,
        "previous_selected_agents": agents,
        "strategy": "deterministic-follow-up-context-v1",
    }
