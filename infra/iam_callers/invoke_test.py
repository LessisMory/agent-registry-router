"""Live IAM test: assume each capstone caller role and invoke an AgentCore runtime. Changes no AWS resources.
Only AssumeRole is retried (new-role propagation). Each invoke is sent exactly once (SDK retries disabled).
Account IDs and ARNs are scrubbed from all output; the account ID is held in memory only.
usage: invoke_test.py"""
import json, re, time, uuid
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

REGION = "us-east-2"
base = boto3.Session(profile_name="default", region_name=REGION)
ACCT = base.client("sts").get_caller_identity()["Account"]
RISK = f"arn:aws:bedrock-agentcore:{REGION}:{ACCT}:runtime/DTCCRiskAgent_CounterpartyCreditRiskAssistant-EXAMPLE01"
SETTLEMENT = f"arn:aws:bedrock-agentcore:{REGION}:{ACCT}:runtime/DTCCSettlementAgent_SettlementExceptionAssistant-PWLEnW5uwP"
RISK_Q, SETTLEMENT_Q = "How should I triage a margin shortfall?", "What does a failed settlement status mean?"
CASES = [
    ("a", "capstone-caller-risk-analyst", "Risk", RISK, RISK_Q, "demo-risk-analyst", "success"),
    ("b", "capstone-caller-ops-analyst", "Risk", RISK, RISK_Q, "demo-risk-analyst", "AccessDeniedException"),
    ("c", "capstone-caller-ops-analyst", "Settlement", SETTLEMENT, SETTLEMENT_Q, None, "IAM allows"),
    ("d", "capstone-caller-risk-analyst", "Settlement", SETTLEMENT, SETTLEMENT_Q, None, "AccessDeniedException"),
]


def scrub(s):
    return re.sub(r"\b\d{12}\b", "<acct>", re.sub(r"arn:aws[a-z-]*:[^\s\"',]*", "<arn>", str(s)))


def assume(role, attempts=8, wait=10):
    """Retry AssumeRole only; a new role can take a few seconds to become assumable."""
    sts = base.client("sts")
    for i in range(1, attempts + 1):
        try:
            c = sts.assume_role(RoleArn=f"arn:aws:iam::{ACCT}:role/{role}", RoleSessionName="capstone-invoke-test",
                                DurationSeconds=900)["Credentials"]
            return boto3.Session(aws_access_key_id=c["AccessKeyId"], aws_secret_access_key=c["SecretAccessKey"],
                                 aws_session_token=c["SessionToken"], region_name=REGION), i
        except ClientError as e:
            if e.response["Error"]["Code"] != "AccessDenied" or i == attempts:
                raise
            time.sleep(wait)


def text_of(raw):
    """Join streamed text deltas, if the reply is an event stream of the router's format."""
    parts = []
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            try:
                ev = json.loads(line[5:].strip())
                parts.append(ev["event"]["contentBlockDelta"]["delta"]["text"])
            except (ValueError, KeyError, TypeError):
                pass
    return "".join(parts)


one_shot = Config(retries={"total_max_attempts": 1, "mode": "standard"}, read_timeout=300, connect_timeout=30)
for case, role, target, arn, q, user_role, expect in CASES:
    print(f"\n=== case {case}: assume {role} -> invoke {target} | user_role={user_role or '(not sent)'} | expected: {expect}")
    try:
        sess, tries = assume(role)
    except ClientError as e:
        print(f"AssumeRole FAILED: {e.response['Error']['Code']}: {scrub(e.response['Error']['Message'])}")
        continue
    who = sess.client("sts").get_caller_identity()["Arn"].split("/")
    print(f"assumed on attempt {tries}: identity role={who[1]}")
    payload = {"prompt": q}
    if user_role:
        payload["user_role"] = user_role
    client = sess.client("bedrock-agentcore", config=one_shot)
    start = time.perf_counter()
    try:
        r = client.invoke_agent_runtime(agentRuntimeArn=arn, runtimeSessionId=str(uuid.uuid4()),
                                        payload=json.dumps(payload).encode("utf-8"))
        chunks = []
        for chunk in r["response"]:
            chunks.append(chunk.encode("utf-8") if isinstance(chunk, str) else chunk)
        raw = b"".join(chunks).decode("utf-8", errors="replace")
        print(f"RESULT: IAM allowed. HTTP {r['ResponseMetadata']['HTTPStatusCode']} statusCode={r.get('statusCode')} "
              f"contentType={r.get('contentType')} {time.perf_counter() - start:.1f}s, {len(raw)} chars")
        if '"decision"' in raw and '"deny"' in raw:
            print("APP LAYER: IAM 放行、应用层拒绝")
        print("first 200 chars of raw reply: " + repr(scrub(raw[:200])))
        text = text_of(raw)
        if text:
            print("first 200 chars of assembled text: " + repr(scrub(text[:200])))
    except ClientError as e:
        err = e.response["Error"]
        print(f"RESULT: {err['Code']} (HTTP {e.response['ResponseMetadata']['HTTPStatusCode']}, {time.perf_counter() - start:.1f}s)")
        print("message: " + scrub(err["Message"]))
