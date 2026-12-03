"""Registry connector for AWS Agent Registry (boto3 service "agent-registry").

Uses the discoverable-record APIs (field names checked against the botocore service model):
    list_discoverable_registry_records(registryId, maxResults<=100, nextToken, filters)
        -> registryRecords[{recordId, name, description, recordType, status, ...}], nextToken
    batch_get_discoverable_registry_record(entries=[{registryId, recordIds (<=100)}])
        -> registryRecords[{..., descriptors{custom{data}, a2aAgentCard{data}, ...}}], errors

Conversion to the canonical schema v3:
    - If descriptors.custom.data is a canonical registry record (JSON with "schema_version"), it is used as is.
    - Otherwise a minimal catalog-only record is built from name and description. Its lifecycle
      status is "external-unverified" (not "published") and it carries no access or constraints,
      so router authorization denies it (fail closed). Empty skills and example_queries keep
      keyword and semantic retrieval working on it.
"""
import json
import os

from registry.base import BaseRegistry

BATCH = 100
EXTERNAL_STATUS = "external-unverified"


def to_record(item: dict) -> dict:
    data = ((item.get("descriptors") or {}).get("custom") or {}).get("data")
    if data:
        try:
            parsed = json.loads(data)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict) and "schema_version" in parsed:
            return parsed
    return {
        "identity": {"id": item.get("name"), "display_name": item.get("displayName") or item.get("name")},
        "discovery": {"description": item.get("description") or "", "skills": [], "example_queries": []},
        "lifecycle": {"status": EXTERNAL_STATUS},
        "binding": {"adapter": "catalog-only"},
        "source": {
            "registry": "aws-agent-registry",
            "record_id": item.get("recordId"),
            "record_type": item.get("recordType"),
            "status": item.get("status"),
        },
    }


class AwsAgentRegistry(BaseRegistry):
    name = "aws-agent-registry"

    def __init__(self, registry_id=None, client=None, record_type=None):
        self.registry_id = registry_id or os.environ.get("AWS_AGENT_REGISTRY_ID")
        if not self.registry_id:
            raise ValueError("registry_id or AWS_AGENT_REGISTRY_ID is required")
        self.record_type = record_type
        self._client = client
        self.errors: list = []

    @property
    def client(self):
        if self._client is None:
            import boto3
            session = boto3.Session(profile_name=os.environ.get("AWS_PROFILE") or None)
            self._client = session.client(
                "agent-registry", region_name=os.environ.get("AWS_AGENT_REGISTRY_REGION", "us-east-2"))
        return self._client

    def list_record_ids(self) -> list[str]:
        ids, token = [], None
        while True:
            kwargs = {"registryId": self.registry_id, "maxResults": 100}
            if token:
                kwargs["nextToken"] = token
            if self.record_type:
                kwargs["filters"] = [{"name": "recordType", "values": [self.record_type]}]
            page = self.client.list_discoverable_registry_records(**kwargs)
            ids += [r["recordId"] for r in page.get("registryRecords", [])]
            token = page.get("nextToken")
            if not token:
                return ids

    def list_records(self) -> list[dict]:
        ids = self.list_record_ids()
        records, self.errors = [], []
        for i in range(0, len(ids), BATCH):
            resp = self.client.batch_get_discoverable_registry_record(
                entries=[{"registryId": self.registry_id, "recordIds": ids[i:i + BATCH]}])
            records += [to_record(item) for item in resp.get("registryRecords", [])]
            self.errors += resp.get("errors", [])
        return records

    def describe(self) -> dict:
        return {"registry": self.name, "registry_id": self.registry_id,
                "region": os.getenv("AWS_AGENT_REGISTRY_REGION", "us-east-2")}
