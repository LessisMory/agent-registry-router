"""
Router adapter (json-stdio-v1, the router's shared request/response contract; see adapters/base.py).

stdin : {"query": "..."}
env   : DEMO_USER_ROLE = the caller's role, set by the router (never taken from the query)
stdout: {"schema_version": "1", "agent_id": "...", "status": "ok|denied|invalid_input|out_of_scope|error",
         "answer" or "reason", "data_source": "synthetic_demo", "request_id": "..."}

Example (repo root):
    echo '{"query": "Do I have a margin call today?"}' | DEMO_USER_ROLE=demo-margin-analyst python samples/margin_agent/router_adapter.py
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from agent import AGENT_ID, run_agent  # noqa: E402

PUBLIC_FIELDS = ("schema_version", "agent_id", "request_id", "status", "answer", "reason", "data_source")


def handle(payload, role: str | None, **kw) -> dict:
    if not isinstance(payload, dict) or set(payload) != {"query"}:
        return {"schema_version": "1", "agent_id": AGENT_ID, "status": "invalid_input",
                "reason": 'payload must be exactly {"query": "<text>"}', "data_source": "synthetic_demo"}
    try:
        out = run_agent(payload["query"], role, **kw)
    except Exception as e:  # details go to stderr (logs), not to the caller
        print(f"[{AGENT_ID}] error: {type(e).__name__}: {e}", file=sys.stderr)
        return {"schema_version": "1", "agent_id": AGENT_ID, "status": "error",
                "reason": "agent invocation failed; see logs", "data_source": "synthetic_demo"}
    return {k: out[k] for k in PUBLIC_FIELDS if k in out}


def main():
    try:
        payload = json.loads(sys.stdin.read() or "null")
    except json.JSONDecodeError:
        payload = None
    print(json.dumps(handle(payload, os.environ.get("DEMO_USER_ROLE"))))


if __name__ == "__main__":
    main()
