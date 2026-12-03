"""
SageMaker inference entry point for the Margin & Collateral Agent.

Runs inside the AWS pre-built scikit-learn serving container (script mode). The container calls:
  model_fn   once at start-up          -> nothing to load (the agent has no trained model)
  input_fn   per request               -> parse {"query": "...", "user_role": "..."}
  predict_fn per request               -> run the agent loop (authorize -> Bedrock tool loop -> audit)
  output_fn  per request               -> JSON response in the router's shared response shape

Request  (InvokeEndpoint, ContentType application/json):
  {"query": "Do I have a margin call today?", "user_role": "demo-margin-analyst"}
Response:
  {"schema_version": "1", "agent_id": "margin-collateral-agent", "status": "ok|denied|invalid_input|out_of_scope|error",
   "answer" or "reason", "data_source": "synthetic_demo", "request_id": "...", "tools": [...]}

Only callers with IAM permission sagemaker:InvokeEndpoint can reach the endpoint. user_role is the demo role chosen
in the router UI (same convention as the HTTP and AgentCore adapters), not a verified enterprise identity.
"""

from __future__ import annotations

import json
import os
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault("NO_AWS_PROFILE", "1")                     # use the endpoint's IAM execution role
os.environ.setdefault("MARGIN_AUDIT_LOG", "/tmp/margin_audit_log.jsonl")

PUBLIC = ("schema_version", "agent_id", "request_id", "status", "answer", "reason", "data_source")


def _ensure_recent_boto3():
    """The Bedrock Converse API needs boto3 >= 1.34.116. If the container's boto3 is older (requirements.txt not
    installed), install a newer one into /tmp at start-up. The endpoint is not in a VPC, so it can reach PyPI."""
    import boto3
    if hasattr(boto3.client("bedrock-runtime", region_name=os.environ.get("BEDROCK_REGION", "us-east-2")), "converse"):
        return
    import subprocess
    target = "/tmp/pydeps"
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "--target", target, "boto3>=1.35"])
    sys.path.insert(0, target)
    for name in [m for m in sys.modules if m.split(".")[0] in ("boto3", "botocore", "s3transfer")]:
        del sys.modules[name]
    print(json.dumps({"startup": "installed newer boto3 into /tmp/pydeps"}))


def model_fn(model_dir):
    _ensure_recent_boto3()
    import agent  # noqa: F401  (fail fast at start-up if the package is incomplete)
    return {"ready": True}


def input_fn(request_body, request_content_type="application/json"):
    if isinstance(request_body, (bytes, bytearray)):
        request_body = request_body.decode("utf-8")
    try:
        data = json.loads(request_body or "null")
    except json.JSONDecodeError:
        return {"_invalid": "body is not valid JSON"}
    if not isinstance(data, dict):
        return {"_invalid": 'body must be a JSON object like {"query": "..."}'}
    return data


def predict_fn(data, model):
    import agent
    if "_invalid" in data:
        return {"schema_version": "1", "agent_id": agent.AGENT_ID, "status": "invalid_input",
                "reason": data["_invalid"], "data_source": "synthetic_demo"}
    try:
        out = agent.run_agent(data.get("query"), data.get("user_role"))
    except Exception as e:  # details go to CloudWatch, not to the caller
        print(json.dumps({"error": type(e).__name__, "detail": str(e), "trace": traceback.format_exc()}))
        return {"schema_version": "1", "agent_id": agent.AGENT_ID, "status": "error",
                "reason": "agent invocation failed; see endpoint logs", "data_source": "synthetic_demo"}
    resp = {k: out[k] for k in PUBLIC if k in out}
    if out.get("trace"):
        resp["tools"] = [t["tool"] for t in out["trace"]]
    print(json.dumps({"audit": resp.get("status"), "request_id": resp.get("request_id"), "role": data.get("user_role"),
                      "tools": resp.get("tools", [])}))
    return resp


def output_fn(prediction, accept="application/json"):
    return json.dumps(prediction)
