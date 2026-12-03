"""
Smoke test for the deployed endpoint: one allowed request, one denied role, one out-of-scope request.

    python samples/margin_agent/sagemaker/invoke_endpoint.py
    python samples/margin_agent/sagemaker/invoke_endpoint.py --query "Why did my margin go up?" --role demo-margin-analyst
"""

import argparse
import json
import os
import time

import boto3
from botocore.config import Config

CASES = [
    ("Do I have a margin call today, and why did my margin change?", "demo-margin-analyst", "ok"),
    ("Do I have a margin call today?", "demo-trader", "denied"),
    ("Please release 20k of collateral", "demo-margin-analyst", "out_of_scope"),
]


def invoke(rt, endpoint, query, role):
    t0 = time.time()
    r = rt.invoke_endpoint(EndpointName=endpoint, ContentType="application/json", Accept="application/json",
                           Body=json.dumps({"query": query, "user_role": role}))
    return json.loads(r["Body"].read()), time.time() - t0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=os.environ.get("AWS_PROFILE", "default"))
    ap.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-2"))
    ap.add_argument("--endpoint-name", default="margin-collateral-agent")
    ap.add_argument("--query")
    ap.add_argument("--role", default="demo-margin-analyst")
    a = ap.parse_args()
    rt = boto3.Session(profile_name=a.profile, region_name=a.region).client(
        "sagemaker-runtime", config=Config(read_timeout=75, retries={"max_attempts": 1}))
    cases = [(a.query, a.role, None)] if a.query else CASES
    ok = True
    for q, role, expected in cases:
        out, secs = invoke(rt, a.endpoint_name, q, role)
        status = out.get("status")
        mark = "" if expected is None else ("PASS" if status == expected else f"FAIL (expected {expected})")
        ok &= expected is None or status == expected
        print(f"\n[{role}] {q}\n  status: {status} {mark}  ({secs:.1f}s)  tools: {out.get('tools', [])}")
        print("  " + (out.get("answer") or out.get("reason") or "").replace("\n", "\n  "))
    print("\nALL PASS" if ok else "\nSOME CHECKS FAILED")


if __name__ == "__main__":
    main()
