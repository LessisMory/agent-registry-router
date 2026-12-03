import json
import uuid

import boto3

from adapters.base import BaseAdapter


class BedrockAgentCoreRuntimeAdapter(BaseAdapter):
    name = "bedrock-agentcore-runtime"
    """Invoke a Bedrock AgentCore HTTP runtime using the caller's IAM credentials."""

    def invoke(self, record, query, caller_role=None):
        binding = record["binding"]
        client = boto3.client(
            "bedrock-agentcore",
            region_name=binding["region"],
        )
        payload = {"prompt": query}
        if caller_role:
            # The demo runtime accepts this explicit payload field. Production
            # deployments must derive roles from trusted identity claims.
            payload["user_role"] = caller_role

        response = client.invoke_agent_runtime(
            agentRuntimeArn=binding["runtime_arn"],
            runtimeSessionId=str(uuid.uuid4()),
            payload=json.dumps(payload).encode("utf-8"),
        )
        chunks = []
        for chunk in response["response"]:
            if isinstance(chunk, str):
                chunk = chunk.encode("utf-8")
            chunks.append(chunk)
        body = b"".join(chunks).decode("utf-8")

        if response.get("contentType", "").startswith("text/event-stream"):
            text = event_stream_text(body)
            if text:
                return text
        return body


def event_stream_text(body):
    """Join contentBlockDelta.delta.text from 'data: {...}' lines, in order.

    From the second messageStart on, the new message's text is preceded by a
    blank line ("\\n\\n"). The separator is only added before text, so the result
    does not start or end with extra newlines. Other events (toolUse deltas,
    messageStop, metadata, ...) and lines that are not JSON objects are ignored.
    Returns "" if no text was found.
    """
    parts = []
    messages_started = 0
    separator_pending = False
    for line in body.splitlines():
        if not line.startswith("data:"):
            continue
        try:
            event = json.loads(line[len("data:"):].strip())
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        # Strands wraps model stream events as {"event": {...}}.
        event = event.get("event", event)
        if not isinstance(event, dict):
            continue
        if "messageStart" in event:
            messages_started += 1
            if messages_started > 1:
                separator_pending = True
            continue
        delta = (event.get("contentBlockDelta") or {}).get("delta") or {}
        text = delta.get("text") if isinstance(delta, dict) else None
        if isinstance(text, str) and text:
            if separator_pending and parts:
                parts.append("\n\n")
            separator_pending = False
            parts.append(text)
    return "".join(parts).strip("\n")
