import json

import boto3
from botocore.config import Config

from adapters.base import BaseAdapter


class SageMakerRuntimeAdapter(BaseAdapter):
    name = "sagemaker-runtime"
    """Invoke an agent hosted on a SageMaker real-time endpoint using the caller's IAM credentials.

    Binding fields: region, endpoint_name. Request body: {"query", "user_role"} (same demo convention as the
    other adapters; production deployments must derive roles from trusted identity claims).
    """

    def invoke(self, record, query, caller_role=None):
        binding = record["binding"]
        client = boto3.client(
            "sagemaker-runtime",
            region_name=binding["region"],
            config=Config(read_timeout=75, retries={"max_attempts": 1}),
        )
        payload = {"query": query}
        if caller_role:
            payload["user_role"] = caller_role

        response = client.invoke_endpoint(
            EndpointName=binding["endpoint_name"],
            ContentType="application/json",
            Accept="application/json",
            Body=json.dumps(payload).encode("utf-8"),
        )
        data = json.loads(response["Body"].read())

        if not isinstance(data, dict):
            return data
        if data.get("status") == "ok" and data.get("answer"):
            return data["answer"]
        return f"**{data.get('status', 'error')}**: {data.get('reason', 'no answer returned')}"
