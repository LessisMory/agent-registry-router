"""
Deploy the Margin & Collateral Agent to an Amazon SageMaker real-time endpoint.

    pip install "sagemaker>=2.200,<3"
    aws sso login --profile <your-sso-profile>
    python samples/margin_agent/sagemaker/deploy_sagemaker.py                 # pricer = bs-option-pricer MCP tool on Lambda
    python samples/margin_agent/sagemaker/deploy_sagemaker.py --pricer local  # same math inside the container

What it creates (tags owner=agent-router, project=DTCC_DUKE_Capstone):
  - IAM role   margin-agent-sagemaker-role   (SageMaker execution role + bedrock:InvokeModel)
  - Model      margin-collateral-agent-<timestamp> (AWS pre-built scikit-learn serving container, script mode,
                                              entry point inference.py; no trained model is loaded)
  - Endpoint   margin-collateral-agent            (1 x ml.t2.medium by default; it is billed per hour while it exists)
The endpoint name is saved to sagemaker_deploy_state.json (gitignored). Remove everything with teardown_sagemaker.py.

The MCP pricer URL and key are read from samples/options_risk_agent/mcp_lambda/mcp_deploy_state.json (gitignored) or
from MCP_URL / MCP_API_KEY, and passed to the container as environment variables. They are never written to the repo.
"""

import argparse
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

HERE = Path(__file__).resolve().parent
AGENT_DIR = HERE.parent
REPO = AGENT_DIR.parents[1]
STATE = HERE / "sagemaker_deploy_state.json"
MCP_STATE = REPO / "samples" / "options_risk_agent" / "mcp_lambda" / "mcp_deploy_state.json"
ROLE = "margin-agent-sagemaker-role"
TAGS = [{"Key": "owner", "Value": "agent-router"}, {"Key": "project", "Value": "DTCC_DUKE_Capstone"}]
PACKAGE_FILES = ["agent.py", "margin_core.py", "pricer.py", "bs_math.py"]
PACKAGE_DIRS = ["data", "records"]


def log(m):
    print(f"  {m}", flush=True)


def ensure_role(iam) -> str:
    trust = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "sagemaker.amazonaws.com"},
                                                     "Action": "sts:AssumeRole"}]}
    try:
        arn = iam.get_role(RoleName=ROLE)["Role"]["Arn"]
        log(f"role exists: {ROLE}")
    except iam.exceptions.NoSuchEntityException:
        arn = iam.create_role(RoleName=ROLE, AssumeRolePolicyDocument=json.dumps(trust), Tags=TAGS,
                              Description="Execution role for the margin agent SageMaker endpoint (demo)")["Role"]["Arn"]
        log(f"created role {ROLE}; waiting for IAM propagation")
        time.sleep(15)
    iam.attach_role_policy(RoleName=ROLE, PolicyArn="arn:aws:iam::aws:policy/AmazonSageMakerFullAccess")
    iam.put_role_policy(RoleName=ROLE, PolicyName="bedrock-invoke", PolicyDocument=json.dumps({
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Action": ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
                       "Resource": "*"}]}))
    return arn


def build_source_dir() -> Path:
    """Only the files the endpoint needs (no tests, .env, audit logs or caches)."""
    src = Path(tempfile.mkdtemp(prefix="margin_src_"))
    shutil.copy(HERE / "inference.py", src)
    (src / "requirements.txt").write_text("boto3>=1.35\n")  # Bedrock Converse API needs a recent boto3
    for f in PACKAGE_FILES:
        shutil.copy(AGENT_DIR / f, src)
    for d in PACKAGE_DIRS:
        shutil.copytree(AGENT_DIR / d, src / d)
    return src


def empty_model_tar() -> Path:
    p = Path(tempfile.mkdtemp()) / "model.tar.gz"
    with tarfile.open(p, "w:gz") as t:
        info = tarfile.TarInfo("README.txt")
        data = b"No trained model: the margin agent is code-only. See code/inference.py.\n"
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))
    return p


def mcp_settings():
    url, key = os.environ.get("MCP_URL"), os.environ.get("MCP_API_KEY")
    if (not url or not key) and MCP_STATE.exists():
        st = json.loads(MCP_STATE.read_text())
        url, key = url or st.get("url"), key or st.get("api_key")
    return url, key


def delete_endpoint_if_exists(sm, name):
    try:
        cfg = sm.describe_endpoint(EndpointName=name)["EndpointConfigName"]
    except ClientError:
        return
    log(f"endpoint {name} exists; replacing it")
    sm.delete_endpoint(EndpointName=name)
    sm.get_waiter("endpoint_deleted").wait(EndpointName=name)
    try:
        sm.delete_endpoint_config(EndpointConfigName=cfg)
    except ClientError:
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=os.environ.get("AWS_PROFILE", "default"))
    ap.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-2"))
    ap.add_argument("--bedrock-region", default=os.environ.get("BEDROCK_REGION", "us-east-2"))
    ap.add_argument("--endpoint-name", default="margin-collateral-agent")
    ap.add_argument("--instance-type", default="ml.t2.medium")
    ap.add_argument("--framework-version", default="1.2-1", help="pre-built scikit-learn serving container version")
    ap.add_argument("--pricer", choices=["mcp", "local"], default="mcp")
    a = ap.parse_args()

    try:
        import sagemaker
        from sagemaker.sklearn import SKLearnModel
    except ImportError:
        sys.exit('Install the SageMaker SDK first:  pip install "sagemaker>=2.200,<3"')

    boto = boto3.Session(profile_name=a.profile, region_name=a.region)
    sess = sagemaker.Session(boto_session=boto)
    env = {"AWS_REGION": a.region, "BEDROCK_REGION": a.bedrock_region, "NO_AWS_PROFILE": "1",
           "MARGIN_AUDIT_LOG": "/tmp/margin_audit_log.jsonl",
           "SAGEMAKER_MODEL_SERVER_TIMEOUT": "120", "SAGEMAKER_MODEL_SERVER_WORKERS": "1"}
    if a.pricer == "mcp":
        url, key = mcp_settings()
        if not (url and key):
            sys.exit("No MCP pricer URL/key found (mcp_deploy_state.json or MCP_URL/MCP_API_KEY). Use --pricer local.")
        env.update({"MCP_URL": url, "MCP_API_KEY": key})
    else:
        env["MARGIN_PRICER"] = "local"

    try:
        print("1/4 IAM execution role")
        role_arn = ensure_role(boto.client("iam"))

        print("2/4 Package")
        src = build_source_dir()
        model_s3 = sess.upload_data(str(empty_model_tar()), key_prefix=f"{a.endpoint_name}/model")
        log(f"source files: {sorted(p.name for p in src.iterdir())}")
        log(f"model data: {model_s3}")

        print("3/4 Endpoint (takes about 5-10 minutes)")
        sm = boto.client("sagemaker")
        delete_endpoint_if_exists(sm, a.endpoint_name)
        model = SKLearnModel(model_data=model_s3, role=role_arn, entry_point="inference.py", source_dir=str(src),
                             framework_version=a.framework_version, py_version="py3", env=env, sagemaker_session=sess,
                             name=f"{a.endpoint_name}-{time.strftime('%Y%m%d-%H%M%S')}")
        model.deploy(initial_instance_count=1, instance_type=a.instance_type, endpoint_name=a.endpoint_name, tags=TAGS)

        print("4/4 Save state")
        STATE.write_text(json.dumps({"endpoint_name": a.endpoint_name, "region": a.region, "model_name": model.name,
                                     "instance_type": a.instance_type, "pricer": a.pricer,
                                     "deployed_at": time.strftime("%Y-%m-%dT%H:%M:%S")}, indent=2))
        log(f"saved {STATE.name} (gitignored)")
    except ClientError as e:
        sys.exit(f"\nAWS error: {e}\n(If the token expired: aws sso login --profile {a.profile})")

    print(f"\nEndpoint ready: {a.endpoint_name} ({a.region}, {a.instance_type})")
    print("Smoke test:  python samples/margin_agent/sagemaker/invoke_endpoint.py")
    print("Cost: billed per instance-hour while the endpoint exists. Remove it with teardown_sagemaker.py.")


if __name__ == "__main__":
    main()
