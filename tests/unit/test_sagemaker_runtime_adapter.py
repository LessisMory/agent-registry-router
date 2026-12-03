"""
Offline tests for the margin agent on SageMaker (no AWS calls):
  1. the SageMaker inference handlers run the real agent loop (Bedrock faked, option pricer local)
  2. the sagemaker-runtime adapter sends the shared request payload and returns the answer text
  3. the router picks the margin agent for margin questions, and policy denies other roles

    python -m tests.unit.test_sagemaker_runtime_adapter      (from the repo root)
"""

import io
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
os.environ["MARGIN_AUDIT_LOG"] = str(Path(tempfile.mkdtemp()) / "audit.jsonl")
os.environ["MARGIN_PRICER"] = "local"
sys.path.insert(0, str(REPO / "samples" / "margin_agent" / "sagemaker"))
sys.path.insert(0, str(REPO / "samples" / "margin_agent"))

import inference  # noqa: E402
import agent  # noqa: E402
from pricer import LocalPricer  # noqa: E402

PASSED = []


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"{name}: {detail}")
    PASSED.append(name)
    print(f"  ok  {name}")


class FakeBedrock:
    def __init__(self, tools=("margin_call",)):
        self.tools, self.calls = list(tools), 0

    def converse(self, **kw):
        self.calls += 1
        if self.tools:
            name = self.tools.pop(0)
            return {"stopReason": "tool_use", "output": {"message": {"role": "assistant", "content": [
                {"toolUse": {"toolUseId": f"t{self.calls}", "name": name, "input": {}}}]}}}
        return {"stopReason": "end_turn", "output": {"message": {"role": "assistant",
                                                                 "content": [{"text": "Synthetic margin answer."}]}}}


def test_inference_handlers():
    print("SageMaker inference handlers")
    model = inference.model_fn("/opt/ml/model")
    fake = FakeBedrock(["margin_call", "explain_margin_change"])
    with mock.patch.object(agent, "make_bedrock_client", return_value=fake), \
         mock.patch("agent.make_pricer", return_value=LocalPricer()):
        body = json.dumps({"query": "Do I have a margin call today?", "user_role": "demo-margin-analyst"}).encode()
        out = json.loads(inference.output_fn(inference.predict_fn(inference.input_fn(body, "application/json"), model)))
        check("allowed role -> ok with tool trace", out["status"] == "ok" and out["tools"] == ["margin_call", "explain_margin_change"], out)
        out = inference.predict_fn(inference.input_fn(json.dumps({"query": "margin?", "user_role": "demo-trader"}), "application/json"), model)
        check("other role -> denied", out["status"] == "denied", out)
        out = inference.predict_fn(inference.input_fn(json.dumps({"query": "margin?", "user_role": "demo-all-access"}), "application/json"), model)
        check("demo-all-access -> allowed, matching router/policy.py", out["status"] == "ok", out)
        out = inference.predict_fn(inference.input_fn(b"not json", "application/json"), model)
        check("bad body -> invalid_input", out["status"] == "invalid_input", out)
        out = inference.predict_fn({"query": "Release 20k of collateral", "user_role": "demo-margin-analyst"}, model)
        check("action request -> out_of_scope", out["status"] == "out_of_scope", out)


def test_adapter():
    print("sagemaker-runtime adapter")
    from adapters.factory import get_adapter
    record = json.loads((REPO / "registry/records/margin-collateral-agent.v1.json").read_text())
    adapter = get_adapter(record)
    sent = {}

    class FakeRuntime:
        def invoke_endpoint(self, **kw):
            sent.update(kw)
            return {"Body": io.BytesIO(json.dumps({"status": "ok", "answer": "Margin call: 6,636.41 USD"}).encode())}

    with mock.patch("boto3.client", return_value=FakeRuntime()) as client:
        text = adapter.invoke(record, "Do I have a margin call?", caller_role="demo-margin-analyst")
    check("factory returns the SageMaker adapter", type(adapter).__name__ == "SageMakerRuntimeAdapter")
    check("calls sagemaker-runtime in the record's region", client.call_args[0][0] == "sagemaker-runtime"
          and client.call_args[1]["region_name"] == record["binding"]["region"])
    check("payload = query + user_role", json.loads(sent["Body"]) == {"query": "Do I have a margin call?", "user_role": "demo-margin-analyst"}
          and sent["EndpointName"] == "margin-collateral-agent")
    check("returns the answer text", text == "Margin call: 6,636.41 USD", text)

    class DeniedRuntime:
        def invoke_endpoint(self, **kw):
            return {"Body": io.BytesIO(json.dumps({"status": "denied", "reason": "role not allowed"}).encode())}
    with mock.patch("boto3.client", return_value=DeniedRuntime()):
        text = adapter.invoke(record, "q", caller_role="x")
    check("non-ok status is shown, not hidden", text.startswith("**denied**"), text)


def test_routing():
    print("router + policy with the margin record")
    from registry.loader import load_records
    from router.router import route as _route

    fixture = load_records(REPO / "tests" / "fixtures" / "records")

    def route(query, role):
        return _route(query, role, records=fixture)
    for q in ["Do I have a margin call today?", "Why did my initial margin go up since yesterday?",
              "How much is my collateral worth after haircuts?"]:
        r = route(q, "demo-margin-analyst")
        check(f"routes to margin agent: {q}", r["status"] == "selected"
              and r["resource"]["identity"]["id"] == "margin-collateral-agent", [(c["resource_id"], c["score"]) for c in r["candidates"]])
    r = route("Do I have a margin call today?", "demo-grc-analyst")
    check("other role cannot be routed to it", r["status"] != "selected"
          or r["resource"]["identity"]["id"] != "margin-collateral-agent")
    r = route("What business process handles OFAC screening?", "demo-all-access")
    check("existing GRC routing unchanged", r["status"] == "selected"
          and r["resource"]["identity"]["id"] == "grc-process-governance-agent")


if __name__ == "__main__":
    test_inference_handlers()
    test_adapter()
    test_routing()
    print(f"\nALL {len(PASSED)} CHECKS PASSED")
