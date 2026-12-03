from collections import OrderedDict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from typing import Any
import uuid

from strands import Agent, tool
from strands.agent.conversation_manager.null_conversation_manager import NullConversationManager
from bedrock_agentcore.runtime import BedrockAgentCoreApp
from model.load import load_model
from counterparty_credit_guidance import get_counterparty_credit_guidance

app = BedrockAgentCoreApp()
log = app.logger

DEFAULT_SYSTEM_PROMPT = """
You are the Counterparty Credit Risk Triage Assistant for a synthetic educational demo.
Help an authorized risk analyst investigate synthetic credit deterioration,
uncollateralized exposure, margin shortfall, collateral concentration, or
wrong-way risk. Use the risk guidance tool, explain checks and escalation steps,
and do not make credit decisions, predict default, or give investment advice.
"""


# Define a collection of tools used by the model
tools = []

@tool
def lookup_counterparty_credit_risk_guidance(risk_scenario: str) -> dict:
    """Return synthetic checks and escalation guidance for a credit-risk scenario."""
    return get_counterparty_credit_guidance(risk_scenario)


tools.append(lookup_counterparty_credit_risk_guidance)

ALLOWED_ROLES = {"demo-risk-analyst"}
AUDIT_LOG = Path(os.environ.get(
    "AUDIT_LOG_PATH",
    Path(tempfile.gettempdir()) / "counterparty-credit-risk-assistant-audit.jsonl",
))


def _make_conversation_manager():
    return NullConversationManager()

# Reuses one Agent per session_id so each session keeps its own in-process
# conversation history (best-effort; resets on cold start). The cache is bounded
# to 128 sessions with LRU eviction (least-recently-used is dropped and its
# history reset) so a single process serving many sessions cannot leak history
# between them or grow without limit. For durable history, attach a session manager.
def agent_factory():
    cache = OrderedDict()
    def get_or_create_agent(session_id):
        if session_id in cache:
            cache.move_to_end(session_id)
            return cache[session_id]
        if len(cache) >= 128:
            cache.popitem(last=False)
        cache[session_id] = Agent(
            model=load_model(),
            system_prompt=DEFAULT_SYSTEM_PROMPT,
            tools=tools,
            conversation_manager=_make_conversation_manager(),
            hooks=[
            ],
        )
        return cache[session_id]
    return get_or_create_agent
get_or_create_agent = agent_factory()


def strip_trailing_tool_use(messages: Any) -> list[dict]:
    """Strip toolUse blocks from the tail until the last message has none."""
    if not isinstance(messages, list):
        raise ValueError("messages must be a list")

    messages = list(messages)
    while messages:
        last = messages[-1]
        if not isinstance(last, dict):
            raise ValueError("each message must be an object")
        original_content = last.get("content", [])
        if not isinstance(original_content, list) or not all(isinstance(block, dict) for block in original_content):
            raise ValueError("each message content value must be a list of content blocks")

        content = [block for block in original_content if "toolUse" not in block]
        if len(content) == len(original_content):
            break
        if content:
            messages[-1] = {**last, "content": content}
            break
        messages.pop()

    return messages


def _extract_prompt(payload: dict):
    """Accept validated harness messages, tool results, or a plain prompt string."""
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    if "messages" in payload:
        return strip_trailing_tool_use(payload["messages"])
    if "tool_results" in payload:
        tool_results = payload["tool_results"]
        if not isinstance(tool_results, list) or not all(
            isinstance(tool_result, dict) and isinstance(tool_result.get("toolUseId"), str)
            for tool_result in tool_results
        ):
            raise ValueError("tool_results must contain objects with a toolUseId string")
        return [{"role": "user", "content": [{"toolResult": {
            "toolUseId": tr["toolUseId"],
            "status": tr.get("status", "success"),
            "content": tr.get("content", []),
        }} for tr in tool_results]}]
    prompt = payload.get("prompt", "")
    if not isinstance(prompt, str):
        raise ValueError("prompt must be a string")
    return prompt


def _audit_event(session_id: str, role: str, decision: str, reason: str) -> None:
    """Write a minimal non-sensitive audit event to a writable runtime path."""
    AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
    event = {
        "event_id": str(uuid.uuid4()),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "agent_id": "counterparty-credit-risk-assistant",
        "session_id": session_id,
        "role": role,
        "decision": decision,
        "reason": reason,
    }
    with AUDIT_LOG.open("a", encoding="utf-8") as audit_file:
        audit_file.write(json.dumps(event) + "\n")


def _get_demo_role(payload: dict, context: Any) -> str:
    """Return the demo role from the payload or the HTTP request headers.

    AgentCore's Python RequestContext does not expose the CLI ``--user-id``
    value as ``context.user_id``.  The ``X-Demo-Role`` header therefore gives
    the midpoint-demo client an explicit, test-only role input.  Production
    deployments must derive roles from a trusted identity provider instead.
    """
    role = payload.get("user_role")
    if role is None:
        headers = getattr(context, "request_headers", None) or {}
        if not isinstance(headers, dict):
            headers = {}
        normalized_headers = {
            str(name).lower(): value for name, value in headers.items()
        }
        role = normalized_headers.get("x-demo-role", "anonymous")

    if not isinstance(role, str):
        raise ValueError("user_role and X-Demo-Role must be strings")
    return role



@app.entrypoint
async def invoke(payload, context):
    log.info("Invoking Agent.....")

    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    # AgentCore clients normally provide a session ID. Direct curl requests do
    # not, so generate one instead of sharing a default conversation across
    # unrelated callers.
    session_id = getattr(context, "session_id", None) or str(uuid.uuid4())
    role = _get_demo_role(payload, context)
    if role not in ALLOWED_ROLES:
        _audit_event(session_id, role, "deny", "Role is not authorized for this agent.")
        yield {
            "decision": "deny",
            "reason": "This synthetic credit-risk assistant requires the demo-risk-analyst role.",
        }
        return

    _audit_event(session_id, role, "allow", "Role is authorized for this agent.")
    agent = get_or_create_agent(session_id)
    prompt = _extract_prompt(payload)

    async for event in agent.stream_async(
        prompt,
    ):
        if not isinstance(event, dict) or "event" not in event:
            continue
        cbs = event["event"].get("contentBlockStart")
        if cbs is not None and not cbs.get("start"):
            continue
        yield event


if __name__ == "__main__":
    app.run()
