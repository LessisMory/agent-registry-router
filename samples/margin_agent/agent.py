"""
Margin & Collateral Agent: sample agent (restricted; synthetic data).

Answers questions about a fictional clearing account: initial margin, why margin changed since
yesterday, whether there is a margin call, and the margin impact of a hypothetical trade.

One request:
  1. AUTHORIZE  the caller's role comes from OUTSIDE the question (CLI flag, env var or adapter),
                never from the text. Allowed only if the registry record is published and lists the role.
                Denied before any model call.
  2. SCOPE      read-only agent: requests to move collateral or execute trades -> out_of_scope.
  3. LOOP       Bedrock Converse (Claude Haiku 4.5) picks tools; every tool call is re-authorized.
                Option prices come from the bs-option-pricer MCP tool (AWS Lambda) or the same math locally.
  4. AUDIT      one JSON line per request in audit_log.jsonl.

Run from the repo root after `aws sso login --profile <your-sso-profile>`:
    python samples/margin_agent/agent.py --role demo-margin-analyst "Why did my margin go up today?"
    python samples/margin_agent/agent.py --role demo-trader "Do I have a margin call?"            (denied)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from margin_core import MarginEngine  # noqa: E402
from pricer import make_pricer  # noqa: E402

REPO_ROOT = HERE.parents[1]
REGISTRY_DIR = Path(os.environ.get("REGISTRY_DIR", HERE / "records"))  # the agent's own copy of its record + its tool's record
AGENT_ID = "margin-collateral-agent"
AGENT_RECORD = REGISTRY_DIR / f"{AGENT_ID}.v1.json"
TOOL_RECORD = REGISTRY_DIR / "bs-option-pricer.v1.json"
ACCOUNT = HERE / "data" / "account.json"
AUDIT_LOG = Path(os.environ.get("MARGIN_AUDIT_LOG", HERE / "audit_log.jsonl"))



def load_dotenv(path: Path = HERE / ".env") -> None:
    """Read KEY=VALUE lines from samples/margin_agent/.env (gitignored). Real env vars win."""
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def env_setting(name: str, default: str | None = None) -> str | None:
    """Blank values (NAME=) count as unset, same convention as the settlement agent."""
    return os.environ.get(name, "").strip() or default


load_dotenv()
MODEL_ID = env_setting("MARGIN_AGENT_MODEL", "us.anthropic.claude-haiku-4-5-20251001-v1:0")
AWS_PROFILE = env_setting("AWS_PROFILE", "default")
AWS_REGION = env_setting("AWS_REGION", "us-east-2")            # where this agent runs (SageMaker, Lambda, ALB)
BEDROCK_REGION = env_setting("BEDROCK_REGION", AWS_REGION)     # where the model is called; may differ
MAX_TURNS = 8
DEMO_ALL_ACCESS_ROLE = "demo-all-access"

SYSTEM_PROMPT = """You are the Margin & Collateral Agent for a SYNTHETIC clearing account (CM-DEMO-01; fictional underlyings ACMX, ZNTH, QRTZ).
Rules:
- Get every number from a tool. Never estimate, add up or re-derive figures yourself.
- Use "previous" for yesterday and "today" for today.
- To explain a change, use explain_margin_change and report its "drivers" in that order; name the new positions and market moves it lists. Describe each step with its "effect" text exactly (a step can reduce margin even when the market move sounds bad).
- Initial margin is the model's worst-case scenario loss, not a payment. A margin call is initial margin minus collateral after haircuts, when positive. Variation margin is the day's mark-to-market P&L. Keep these three separate.
- You are read-only. You cannot move collateral, book trades or waive margin.
- Answer in at most 6 short lines: key numbers first (USD), then the main reason, then the method in one line. Say the data is synthetic."""

# read-only agent: refuse action requests before calling the model (cheap, deterministic)
OUT_OF_SCOPE = [
    re.compile(r"\b(transfer|release|withdraw|move|post|return)\b.*\bcollateral\b", re.I),
    re.compile(r"\b(execute|place|submit|book|cancel)\b.*\b(trade|order)\b", re.I),
    re.compile(r"\b(waive|override)\b.*\bmargin\b", re.I),
]
HYPOTHETICAL = re.compile(r"\bwhat if\b|\bif (i|we)\b|\bwould\b|\bhypothetical", re.I)


def out_of_scope(query: str) -> bool:
    """Action requests are refused; 'what if I place a trade...' questions are allowed (what_if_trade)."""
    if HYPOTHETICAL.search(query):
        return bool(OUT_OF_SCOPE[0].search(query) or OUT_OF_SCOPE[2].search(query))
    return any(p.search(query) for p in OUT_OF_SCOPE)


# --------------------------------------------------------------------------- authorization + audit
def load_json(path: Path) -> dict:
    return json.loads(Path(path).read_text())


def authorize(role: str | None, record_path: Path = AGENT_RECORD) -> tuple[bool, str]:
    """Allowed only if the record is published and the caller's role is in access.roles."""
    if not role:
        return False, "no caller role supplied"
    record = load_json(record_path)
    status = record["lifecycle"]["status"]
    if status != "published":
        return False, f"agent record status is '{status}', not 'published'"
    allowed = record["access"]["roles"]
    if role == DEMO_ALL_ACCESS_ROLE:  # same demo-only bypass as the team router (router/policy.py)
        return True, f"role '{role}' permitted (demo all-access)"
    if "*" not in allowed and role not in allowed:
        return False, f"role '{role}' not in record roles {allowed}"
    return True, f"role '{role}' permitted"


def pricer_usable(record_path: Path = TOOL_RECORD) -> tuple[bool, str]:
    status = load_json(record_path)["lifecycle"]["status"]
    return status == "published", f"dependency bs-option-pricer status '{status}'"


def audit(entry: dict, path: Path | None = None) -> None:
    entry = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "agent": AGENT_ID, **entry}
    with Path(path or AUDIT_LOG).open("a") as f:
        f.write(json.dumps(entry) + "\n")


# --------------------------------------------------------------------------- tools for the model
def tool_specs() -> list[dict]:
    def spec(name, desc, props=None, required=()):
        return {"toolSpec": {"name": name, "description": desc, "inputSchema": {"json": {
            "type": "object", "properties": props or {}, "required": list(required)}}}}
    day = {"day": {"type": "string", "enum": ["today", "previous"], "description": "default today"}}
    return [
        spec("get_account", "Positions, market data and collateral of the account for one day.", day),
        spec("initial_margin", "Initial margin by underlying: worst scenario, scan risk, short option minimum.", day),
        spec("margin_call", "Initial margin vs collateral after haircuts: excess/deficit and margin call. "
             "For today also returns variation margin (mark-to-market P&L).", day),
        spec("explain_margin_change", "Why initial margin changed from previous to today: step-by-step "
             "attribution (new positions, time, price moves, volatility), by underlying, plus collateral change."),
        spec("what_if_trade", "Margin impact of a hypothetical trade added today (nothing is booked).",
             {"underlying": {"type": "string", "description": "ACMX, ZNTH or QRTZ"},
              "option_type": {"type": "string", "enum": ["call", "put", "stock"]},
              "quantity": {"type": "integer", "description": "contracts (shares for stock); negative = sell"},
              "strike": {"type": "number"},
              "expiry": {"type": "string", "description": "YYYY-MM-DD"}},
             required=["underlying", "option_type", "quantity"]),
    ]


def execute_tool(engine: MarginEngine, name: str, args: dict) -> dict:
    fns = {"get_account": engine.get_account, "initial_margin": engine.initial_margin,
           "margin_call": engine.margin_call, "explain_margin_change": engine.explain_margin_change,
           "what_if_trade": engine.what_if_trade}
    if name not in fns:
        raise ValueError(f"unknown tool '{name}'")
    return fns[name](**args)


def make_bedrock_client():
    import boto3  # imported here so offline tests do not need boto3
    if os.environ.get("AWS_EXECUTION_ENV") or os.environ.get("NO_AWS_PROFILE"):
        return boto3.client("bedrock-runtime", region_name=BEDROCK_REGION)  # cloud runtime: use its IAM role
    return boto3.Session(profile_name=AWS_PROFILE, region_name=BEDROCK_REGION).client("bedrock-runtime")


# --------------------------------------------------------------------------- the agent loop
def run_agent(query: str, role: str | None, bedrock=None, pricer=None, model_id: str = MODEL_ID,
              agent_record: Path = AGENT_RECORD, verbose: bool = False) -> dict:
    """Returns the shared adapter response: schema_version, agent_id, status, answer (+ trace, details)."""
    request_id, t0 = uuid.uuid4().hex[:8], time.time()
    base = {"schema_version": "1", "agent_id": AGENT_ID, "request_id": request_id, "data_source": "synthetic_demo"}

    def finish(status: str, reason: str, answer=None, **extra):
        audit({"request_id": request_id, "role": role, "status": status, "reason": reason, "query": query,
               "latency_s": round(time.time() - t0, 2), **{k: v for k, v in extra.items() if k != "trace"}})
        out = {**base, "status": status, "reason": reason, **extra}
        if answer is not None:
            out["answer"] = answer
        return out

    if not isinstance(query, str) or not query.strip():
        return finish("invalid_input", "query must be a non-empty string")
    ok, reason = authorize(role, agent_record)
    if ok:
        ok, why = pricer_usable()
        reason = reason if ok else why
    if not ok:
        return finish("denied", reason)
    if out_of_scope(query):
        return finish("out_of_scope", "read-only agent: it explains margin but cannot move collateral, "
                                      "book trades or change margin requirements")

    bedrock = bedrock or make_bedrock_client()
    pricer = pricer or make_pricer(os.environ.get("MARGIN_PRICER") or None)
    engine = MarginEngine(load_json(ACCOUNT), pricer)
    messages = [{"role": "user", "content": [{"text": query}]}]
    trace, answer = [], None
    for _ in range(MAX_TURNS):
        resp = bedrock.converse(modelId=model_id, system=[{"text": SYSTEM_PROMPT}], messages=messages,
                                toolConfig={"tools": tool_specs()},
                                inferenceConfig={"maxTokens": 1200, "temperature": 0})
        msg = resp["output"]["message"]
        messages.append(msg)
        if resp["stopReason"] != "tool_use":
            answer = "".join(c.get("text", "") for c in msg["content"]).strip()
            break
        results = []
        for block in msg["content"]:
            if "toolUse" not in block:
                continue
            tu = block["toolUse"]
            still_ok, why = authorize(role, agent_record)  # permission may be revoked mid-run
            if not still_ok:
                trace.append({"tool": tu["name"], "status": "denied"})
                return finish("denied", f"revoked during run: {why}", trace=trace)
            try:
                out = execute_tool(engine, tu["name"], tu["input"])
                results.append({"toolResult": {"toolUseId": tu["toolUseId"], "status": "success",
                                               "content": [{"json": out}]}})
                trace.append({"tool": tu["name"], "input": tu["input"], "status": "ok"})
            except Exception as e:  # tool errors go back to the model instead of crashing the agent
                results.append({"toolResult": {"toolUseId": tu["toolUseId"], "status": "error",
                                               "content": [{"text": str(e)}]}})
                trace.append({"tool": tu["name"], "input": tu["input"], "status": f"error: {e}"})
            if verbose:
                print(f"  [tool] {tu['name']}({json.dumps(tu['input'])}) -> {trace[-1]['status']}", file=sys.stderr)
        messages.append({"role": "user", "content": results})
    else:
        return finish("error", f"no final answer after {MAX_TURNS} turns", trace=trace)

    return finish("ok", reason, answer=answer, trace=trace, model=model_id, pricer=pricer.name,
                  pricer_requests=pricer.calls, pricer_cache_hits=pricer.cache_hits)


def main():
    ap = argparse.ArgumentParser(description="Margin & Collateral Agent (synthetic data)")
    ap.add_argument("query", nargs="?", default="Do I have a margin call today, and why did margin change?")
    ap.add_argument("--role", default=os.environ.get("DEMO_USER_ROLE"),
                    help="caller role, e.g. demo-margin-analyst (allowed) or demo-trader (denied)")
    ap.add_argument("--pricer", choices=["mcp", "local"], default=None,
                    help="mcp = deployed bs-option-pricer on Lambda; local = same math in-process "
                         "(default: mcp if mcp_deploy_state.json or MCP_URL/MCP_API_KEY exist)")
    ap.add_argument("--json", action="store_true", help="print the full JSON response")
    a = ap.parse_args()
    out = run_agent(a.query, a.role, pricer=make_pricer(a.pricer) if a.pricer else None, verbose=True)
    if a.json:
        print(json.dumps(out, indent=2))
        return
    print(f"\nrequest {out['request_id']} | status: {out['status']} | {out['reason']}")
    if out.get("answer"):
        print("\n" + out["answer"])
    if out.get("trace"):
        print("\ntools: " + ", ".join(t["tool"] for t in out["trace"]))
        print(f"pricer: {out['pricer']} | {out['pricer_requests']} requests, {out['pricer_cache_hits']} cache hits")
    print(f"audit log: {AUDIT_LOG}")


if __name__ == "__main__":
    main()
