"""
Delete the margin agent's SageMaker endpoint, its endpoint configs and models (stops the hourly charge).

    python samples/margin_agent/sagemaker/teardown_sagemaker.py
    python samples/margin_agent/sagemaker/teardown_sagemaker.py --delete-role   # also remove the IAM role
"""

import argparse
import json
import os
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

HERE = Path(__file__).resolve().parent
STATE = HERE / "sagemaker_deploy_state.json"
ROLE = "margin-agent-sagemaker-role"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=os.environ.get("AWS_PROFILE", "default"))
    ap.add_argument("--region", default=os.environ.get("AWS_REGION", "us-east-2"))
    ap.add_argument("--endpoint-name", default="margin-collateral-agent")
    ap.add_argument("--delete-role", action="store_true")
    a = ap.parse_args()
    s = boto3.Session(profile_name=a.profile, region_name=a.region)
    sm = s.client("sagemaker")

    try:
        sm.delete_endpoint(EndpointName=a.endpoint_name)
        sm.get_waiter("endpoint_deleted").wait(EndpointName=a.endpoint_name)
        print(f"deleted endpoint {a.endpoint_name}")
    except ClientError:
        print(f"no endpoint {a.endpoint_name}")
    for c in sm.list_endpoint_configs(NameContains=a.endpoint_name)["EndpointConfigs"]:
        sm.delete_endpoint_config(EndpointConfigName=c["EndpointConfigName"])
        print(f"deleted endpoint config {c['EndpointConfigName']}")
    for m in sm.list_models(NameContains=a.endpoint_name)["Models"]:
        sm.delete_model(ModelName=m["ModelName"])
        print(f"deleted model {m['ModelName']}")
    if a.delete_role:
        iam = s.client("iam")
        try:
            iam.delete_role_policy(RoleName=ROLE, PolicyName="bedrock-invoke")
            iam.detach_role_policy(RoleName=ROLE, PolicyArn="arn:aws:iam::aws:policy/AmazonSageMakerFullAccess")
            iam.delete_role(RoleName=ROLE)
            print(f"deleted role {ROLE}")
        except ClientError as e:
            print(f"role not deleted: {e}")
    STATE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
