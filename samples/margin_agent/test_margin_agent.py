"""
Offline tests: no AWS, no network. Bedrock is replaced by a scripted fake; the MCP pricer is tested
against the real Lambda handler code (mcp_handler.py) through an in-memory transport.

    python samples/margin_agent/test_margin_agent.py
"""

import contextlib
import copy
import io
import json
import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ["MARGIN_AUDIT_LOG"] = str(TMP / "audit.jsonl")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import agent  # noqa: E402
import router_adapter  # noqa: E402
from margin_core import SCENARIOS, MarginEngine  # noqa: E402
from pricer import LocalPricer, McpHttpPricer  # noqa: E402

ACCOUNT = json.loads((HERE / "data" / "account.json").read_text())
OK = "demo-margin-analyst"
PASSED = []


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"{name} {detail}")
    PASSED.append(name)
    print(f"  ok  {name}")


def engine():
    return MarginEngine(copy.deepcopy(ACCOUNT), LocalPricer())


class FakeBedrock:
    """Scripted model: asks for the given tools one turn at a time, then answers."""

    def __init__(self, tool_calls, answer="Synthetic answer.", on_call=None):
        self.script, self.answer, self.calls, self.on_call = list(tool_calls), answer, 0, on_call

    def converse(self, **kw):
        self.calls += 1
        if self.on_call:
            self.on_call(self.calls)
        if self.script:
            name, args = self.script.pop(0)
            return {"stopReason": "tool_use", "output": {"message": {"role": "assistant", "content": [
                {"toolUse": {"toolUseId": f"t{self.calls}", "name": name, "input": args}}]}}}
        return {"stopReason": "end_turn", "output": {"message": {"role": "assistant",
                                                                 "content": [{"text": self.answer}]}}}


# --------------------------------------------------------------------------- margin math
def test_math():
    print("margin math")
    check("16 SPAN-style scenarios", len(SCENARIOS) == 16)

    e = engine()
    mkt = ACCOUNT["days"]["previous"]["market"]
    stock = [{"id": "S", "underlying": "ZNTH", "type": "stock", "quantity": 1000}]
    im = e.compute_im(stock, mkt, "2026-10-01")["by_underlying"]["ZNTH"]
    # worst = -15% move (full) vs -30% extreme x 35% = -10.5%  -> 15% of 1000 x 50
    check("stock-only margin = shares x spot x scan range", abs(im["scan_risk"] - 7500.0) < 0.01, im)

    spread = [{"id": "A", "underlying": "ACMX", "type": "put", "strike": 95.0, "expiry": "2027-01-15", "quantity": -20},
              {"id": "B", "underlying": "ACMX", "type": "put", "strike": 85.0, "expiry": "2027-01-15", "quantity": 20}]
    im = e.compute_im(spread, mkt, "2026-10-01")["by_underlying"]["ACMX"]
    check("put spread margin below its max loss (width x contracts x 100)", 0 < im["scan_risk"] < 10 * 20 * 100, im)

    far = [{"id": "F", "underlying": "QRTZ", "type": "call", "strike": 400.0, "expiry": "2026-11-20", "quantity": -5}]
    im = e.compute_im(far, mkt, "2026-10-01")["by_underlying"]["QRTZ"]
    check("far out-of-the-money short option hits the short option minimum",
          im["binding"] == "short option minimum" and im["requirement"] == 5 * 150.0, im)

    prev, today = e.margin_call("previous"), e.margin_call("today")
    check("previous day fully collateralised", prev["margin_call"] == 0 and prev["excess_or_deficit"] > 0)
    check("today has a margin call = IM - collateral after haircuts",
          abs(today["margin_call"] - (today["initial_margin"] - today["collateral"]["value_after_haircut"])) < 0.02,
          today["margin_call"])
    check("collateral haircut applied (QRTZ shares 25%)",
          today["collateral"]["items"][2]["value_after_haircut"] == round(30 * 202.0 * 0.75, 2))
    check("variation margin reported for today", "variation_margin" in today)

    x = e.explain_margin_change()
    steps_sum = sum(s["change"] for s in x["attribution_steps"])
    check("attribution steps add up to the total change", abs(steps_sum - x["initial_margin"]["change"]) < 0.05,
          (steps_sum, x["initial_margin"]["change"]))
    check("new position P7 detected", [p["id"] for p in x["new_or_changed_positions"]] == ["P7"])
    check("largest driver = new positions", x["drivers"]["steps_by_abs_change"][0] == "new or changed positions")

    w = e.what_if_trade("ACMX", "put", 10, 85.0, "2027-01-15")
    check("buying protective puts lowers margin", w["incremental_margin"] < 0, w["incremental_margin"])
    for bad in [dict(underlying="NOPE", option_type="put", quantity=1, strike=1, expiry="2027-01-15"),
                dict(underlying="ACMX", option_type="put", quantity=1),
                dict(underlying="ACMX", option_type="put", quantity=1, strike=90, expiry="2026-01-01")]:
        try:
            e.what_if_trade(**bad)
            raise AssertionError(f"accepted bad input {bad}")
        except ValueError:
            pass
    check("bad what-if inputs rejected", True)


# --------------------------------------------------------------------------- MCP pricer vs the Lambda handler
def test_mcp_pricer():
    print("MCP pricer against the Lambda handler code")
    handler_src = HERE.parent / "options_risk_agent" / "mcp_lambda" / "mcp_handler.py"
    if not handler_src.exists():
        print("  skip (mcp_handler.py, the Lambda MCP server, is not included in this repository)")
        return
    pkg = TMP / "lambda_pkg"
    pkg.mkdir()
    shutil.copy(HERE.parent / "options_risk_agent" / "mcp_lambda" / "mcp_handler.py", pkg)
    shutil.copy(HERE / "bs_math.py", pkg)
    (pkg / "tool_spec.json").write_text(json.dumps([{"name": "price_option", "description": "test",
                                                     "inputSchema": {"type": "object"}}]))
    os.environ["MCP_API_KEY"] = "test-key"
    sys.path.insert(0, str(pkg))
    import mcp_handler  # noqa: E402

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        hdrs = {k.lower(): v for k, v in req.header_items()}
        ev = {"headers": hdrs, "rawPath": "/mcp", "body": req.data.decode(),
              "requestContext": {"http": {"method": req.get_method()}}}
        out = mcp_handler.handler(ev)
        if out["statusCode"] >= 400:
            raise urllib.error.HTTPError(req.full_url, out["statusCode"], out["body"], {}, None)
        return Resp(out["body"].encode())

    real = urllib.request.urlopen
    urllib.request.urlopen = fake_urlopen
    try:
        mp = McpHttpPricer("https://example.lambda-url.us-east-2.on.aws/mcp", "test-key", workers=4)
        e_mcp, e_loc = MarginEngine(copy.deepcopy(ACCOUNT), mp), engine()
        with contextlib.redirect_stdout(io.StringIO()):  # the handler prints one audit line per request
            a, b = e_mcp.margin_call("today"), e_loc.margin_call("today")
        check("MCP pricer gives the same margin as local math", a["initial_margin"] == b["initial_margin"],
              (a["initial_margin"], b["initial_margin"]))
        check("MCP pricer caches repeated prices", mp.cache_hits > 0 and mp.calls > 0)
        bad = McpHttpPricer("https://example.lambda-url.us-east-2.on.aws/mcp", "wrong-key")
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                bad.price({"option_type": "call", "spot": 100, "strike": 100, "years_to_expiry": 1,
                           "rate": 0.0, "volatility": 0.2, "dividend_yield": 0.0})
            raise AssertionError("wrong key accepted")
        except urllib.error.HTTPError as err:
            check("wrong API key rejected with 401", err.code == 401)
    finally:
        urllib.request.urlopen = real


# --------------------------------------------------------------------------- agent: access, scope, loop
def test_agent():
    print("agent: access control, scope, loop, audit")
    fb = FakeBedrock([("explain_margin_change", {})])
    out = agent.run_agent("Do I have a margin call?", "demo-trader", bedrock=fb, pricer=LocalPricer())
    check("wrong role denied before any model call", out["status"] == "denied" and fb.calls == 0, out)
    out = agent.run_agent("Do I have a margin call?", None, bedrock=fb, pricer=LocalPricer())
    check("missing role denied", out["status"] == "denied" and fb.calls == 0)

    out = agent.run_agent("Please release 20k of collateral", OK, bedrock=fb, pricer=LocalPricer())
    check("action request -> out_of_scope, no model call", out["status"] == "out_of_scope" and fb.calls == 0)
    out = agent.run_agent("   ", OK, bedrock=fb, pricer=LocalPricer())
    check("empty query -> invalid_input", out["status"] == "invalid_input")

    fb = FakeBedrock([("margin_call", {"day": "today"}), ("explain_margin_change", {})], answer="ok answer")
    out = agent.run_agent("Do I have a margin call and why?", OK, bedrock=fb, pricer=LocalPricer())
    check("allowed role runs the tool loop",
          out["status"] == "ok" and out["answer"] == "ok answer"
          and [t["tool"] for t in out["trace"]] == ["margin_call", "explain_margin_change"], out.get("trace"))
    check("risk-oversight role also allowed",
          agent.run_agent("margin?", "demo-risk-oversight", bedrock=FakeBedrock([]), pricer=LocalPricer())["status"] == "ok")

    fb = FakeBedrock([("what_if_trade", {"underlying": "NOPE", "option_type": "put", "quantity": 1})])
    out = agent.run_agent("What if I buy 1 NOPE put?", OK, bedrock=fb, pricer=LocalPricer())
    check("tool error goes back to the model, run still completes",
          out["status"] == "ok" and out["trace"][0]["status"].startswith("error"))

    # record is retired while the run is in progress -> next tool call is denied
    rec_dir = TMP / "records"
    shutil.copytree(agent.REGISTRY_DIR, rec_dir)
    rec = rec_dir / "margin-collateral-agent.v1.json"

    def retire(n):
        if n == 2:
            r = json.loads(rec.read_text())
            r["lifecycle"]["status"] = "retired"
            rec.write_text(json.dumps(r))
    fb = FakeBedrock([("margin_call", {}), ("explain_margin_change", {})], on_call=retire)
    out = agent.run_agent("margin?", OK, bedrock=fb, pricer=LocalPricer(), agent_record=rec)
    check("permission re-checked before each tool call (retired mid-run -> denied)",
          out["status"] == "denied" and "revoked" in out["reason"], out)
    out = agent.run_agent("margin?", OK, bedrock=FakeBedrock([]), pricer=LocalPricer(), agent_record=rec)
    check("retired record -> denied", out["status"] == "denied")

    lines = [json.loads(l) for l in Path(os.environ["MARGIN_AUDIT_LOG"]).read_text().splitlines()]
    check("every request audited", len(lines) >= 9 and {"denied", "ok", "out_of_scope"} <= {l["status"] for l in lines})


def test_adapter():
    print("router adapter (json-stdio-v1)")
    out = router_adapter.handle({"query": "hi", "role": "demo-margin-analyst"}, None)
    check("extra fields in payload rejected (role cannot ride in the payload)", out["status"] == "invalid_input")
    out = router_adapter.handle({"query": "Do I have a margin call?"}, OK,
                                bedrock=FakeBedrock([("margin_call", {})]), pricer=LocalPricer())
    check("adapter returns the shared response shape",
          out["status"] == "ok" and out["schema_version"] == "1" and out["agent_id"] == "margin-collateral-agent"
          and "trace" not in out, out)
    out = router_adapter.handle({"query": "Do I have a margin call?"}, "demo-trader", bedrock=FakeBedrock([]))
    check("adapter denies wrong role", out["status"] == "denied")


if __name__ == "__main__":
    test_math()
    test_mcp_pricer()
    test_agent()
    test_adapter()
    print(f"\nALL {len(PASSED)} CHECKS PASSED")
