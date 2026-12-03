"""Read-only: simulate the draft caller policies (iam simulate-custom-policy) and validate all drafts (access-analyzer
validate-policy). The account ID is read from STS into memory and substituted for ${ACCT}; it is never written to disk
and every printed line has it replaced back with ${ACCT}.
usage: real_iam_sim.py [REAL_IAM_DIR]   (default: this script's directory)"""
import json, re, sys
from pathlib import Path
import boto3

D = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent
s = boto3.Session(profile_name="default", region_name="us-east-2")
ACCT = s.client("sts").get_caller_identity()["Account"]
iam, aa = s.client("iam"), s.client("accessanalyzer")


def scrub(x):
    return re.sub(r"\b\d{12}\b", "${ACCT}", str(x))


def doc(name):
    return (D / name).read_text(encoding="utf-8").replace("${ACCT}", ACCT)


RT = {
    "Risk": "arn:aws:bedrock-agentcore:us-east-2:${ACCT}:runtime/DTCCRiskAgent_CounterpartyCreditRiskAssistant-EXAMPLE01",
    "Settlement": "arn:aws:bedrock-agentcore:us-east-2:${ACCT}:runtime/DTCCSettlementAgent_SettlementExceptionAssistant-PWLEnW5uwP",
}
CASES = [("risk-analyst", "caller-risk-analyst.json", "Risk", "allowed"),
         ("risk-analyst", "caller-risk-analyst.json", "Settlement", "implicitDeny"),
         ("ops-analyst", "caller-ops-analyst.json", "Settlement", "allowed"),
         ("ops-analyst", "caller-ops-analyst.json", "Risk", "implicitDeny")]

print("== iam simulate-custom-policy  action=bedrock-agentcore:InvokeAgentRuntime")
print(f"{'caller':13s} {'target':11s} {'resource':17s} {'decision':13s} {'expected':13s} match  matched-statements")
ok_all, n_rows = True, 0
for caller, f, target, expect in CASES:
    arns = [RT[target], RT[target] + "/runtime-endpoint/DEFAULT"]
    r = iam.simulate_custom_policy(PolicyInputList=[doc(f)], ActionNames=["bedrock-agentcore:InvokeAgentRuntime"],
                                   ResourceArns=[a.replace("${ACCT}", ACCT) for a in arns])
    # one EvaluationResult per action; per-resource decisions are in ResourceSpecificResults
    rows = [rr for ev in r["EvaluationResults"] for rr in (ev.get("ResourceSpecificResults") or [
        {"EvalResourceName": ev["EvalResourceName"], "EvalResourceDecision": ev["EvalDecision"],
         "MatchedStatements": ev.get("MatchedStatements", [])}])]
    for res in rows:
        kind = "runtime-endpoint" if "/runtime-endpoint/" in res["EvalResourceName"] else "runtime"
        dec = res["EvalResourceDecision"]
        ok = dec == expect
        ok_all &= ok
        n_rows += 1
        sids = [f"{m.get('SourcePolicyId')}:{m.get('StartPosition', {}).get('Line')}" for m in res.get("MatchedStatements", [])]
        print(scrub(f"{caller:13s} {target:11s} {kind:17s} {dec:13s} {expect:13s} {'OK' if ok else 'FAIL':5s}  {sids}"))
print(f"all {n_rows} rows match expectation: {ok_all}")

print("\n== access-analyzer validate-policy (findings; empty = none)")
for f, ptype in (("caller-risk-analyst.json", "IDENTITY_POLICY"), ("caller-ops-analyst.json", "IDENTITY_POLICY"),
                 ("trust-caller.json", "RESOURCE_POLICY"), ("trust-caller-v2.json", "RESOURCE_POLICY")):
    kw = {"validatePolicyResourceType": "AWS::IAM::AssumeRolePolicyDocument"} if f.startswith("trust") else {}
    fs = aa.validate_policy(policyDocument=doc(f), policyType=ptype, **kw)["findings"]
    print(scrub(f"{f:26s} {ptype:16s} findings={len(fs)}"))
    for x in fs:
        print(scrub(f"   [{x['findingType']}] {x['issueCode']}: {x['findingDetails']}"))

print("\n== files on disk contain the account ID? ", any(ACCT in p.read_text(encoding="utf-8") for p in D.glob("*.json")))
