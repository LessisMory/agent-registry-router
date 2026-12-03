"""Offline tests for registry connectors (registry/base.py, local.py, aurora.py, aws_agent_registry.py)."""
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from registry.aurora import AuroraRegistry
from registry.aws_agent_registry import AwsAgentRegistry, to_record
from registry.base import BaseRegistry
from registry.local import LocalRegistry

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "records"
REC_A = {"schema_version": "3", "identity": {"id": "agent-a"}, "discovery": {"description": "A"}}
REC_B = {"schema_version": "3", "identity": {"id": "agent-b"}, "discovery": {"description": "B"}}


class FakeAwsRegistryClient:
    """list_discoverable_registry_records pages by `page_size`; batch get returns the asked ids."""

    def __init__(self, items, page_size=2):
        self.items, self.page_size, self.calls = items, page_size, []

    def list_discoverable_registry_records(self, **kw):
        self.calls.append(("list", kw))
        start = int(kw.get("nextToken") or 0)
        chunk = self.items[start:start + self.page_size]
        out = {"registryRecords": [{"recordId": i["recordId"], "name": i["name"]} for i in chunk]}
        if start + self.page_size < len(self.items):
            out["nextToken"] = str(start + self.page_size)
        return out

    def batch_get_discoverable_registry_record(self, entries):
        self.calls.append(("batch", entries))
        ids = set(entries[0]["recordIds"])
        return {"registryRecords": [i for i in self.items if i["recordId"] in ids], "errors": []}


def aws_item(n, record=None):
    item = {"recordId": f"r{n}", "name": f"agent-{n}", "description": f"desc {n}",
            "recordType": "CUSTOM", "status": "APPROVED", "descriptors": {}}
    if record is not None:
        item["descriptors"] = {"custom": {"data": json.dumps(record)}}
    return item


class RegistryConnectorsTest(unittest.TestCase):
    def test_base_is_abstract(self):
        with self.assertRaises(TypeError):
            BaseRegistry()

    def test_local_registry_with_records(self):
        reg = LocalRegistry(records=[REC_A, REC_B])
        self.assertEqual(reg.list_records(), [REC_A, REC_B])
        self.assertEqual(reg.get_record("agent-b"), REC_B)
        self.assertIsNone(reg.get_record("missing"))

    def test_local_registry_reads_a_records_folder(self):
        records = LocalRegistry(FIXTURE_DIR).list_records()
        self.assertTrue(records)
        self.assertTrue(all("identity" in r for r in records))

    def test_aurora_is_a_skeleton(self):
        with self.assertRaises(NotImplementedError):
            AuroraRegistry().list_records()

    def test_to_record_uses_our_custom_descriptor(self):
        self.assertEqual(to_record(aws_item(1, REC_A)), REC_A)

    def test_to_record_fallback_has_no_access_rules(self):
        rec = to_record(aws_item(2))
        self.assertEqual(rec["identity"]["id"], "agent-2")
        self.assertEqual(rec["binding"]["adapter"], "catalog-only")
        self.assertEqual(rec["lifecycle"]["status"], "external-unverified")
        self.assertEqual((rec["discovery"]["skills"], rec["discovery"]["example_queries"]), ([], []))
        self.assertNotIn("access", rec)
        self.assertNotIn("constraints", rec)

    def test_aws_registry_paginates_filters_and_converts(self):
        client = FakeAwsRegistryClient([aws_item(1, REC_A), aws_item(2), aws_item(3, REC_B)], page_size=2)
        reg = AwsAgentRegistry(registry_id="reg-1", client=client, record_type="CUSTOM")
        self.assertEqual([r["identity"]["id"] for r in reg.list_records()], ["agent-a", "agent-2", "agent-b"])
        lists = [kw for kind, kw in client.calls if kind == "list"]
        self.assertEqual(len(lists), 2)
        self.assertEqual(lists[1]["nextToken"], "2")
        self.assertEqual(lists[0]["filters"], [{"name": "recordType", "values": ["CUSTOM"]}])

    def test_aws_registry_batches_by_100(self):
        client = FakeAwsRegistryClient([aws_item(n) for n in range(250)], page_size=100)
        AwsAgentRegistry(registry_id="reg-1", client=client).list_records()
        sizes = [len(e[0]["recordIds"]) for kind, e in client.calls if kind == "batch"]
        self.assertEqual(sizes, [100, 100, 50])

    def test_aws_registry_requires_an_id(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                AwsAgentRegistry(client=object())


class MixedAwsClient(FakeAwsRegistryClient):
    """Discoverable records plus search: one of our records (custom descriptor) and one external record without one."""

    def search_discoverable_registry_records(self, **kw):
        self.calls.append(("search", kw))
        return {"registryRecords": [{"name": i["name"], "recordType": i["recordType"]} for i in self.items]}


class FallbackRecordRoutingTest(unittest.TestCase):
    """A record without our custom data must not crash retrieval and must be denied."""

    QUERY = "Why did the settlement of TRD-1001 fail and which review queue?"

    def setUp(self):
        from router.retrieval.aws_agent_registry import AwsAgentRegistryRetriever

        ours = json.loads((FIXTURE_DIR / "settlement-exception-triage.json").read_text(encoding="utf-8"))
        external = {"recordId": "r9", "name": "external-settlement-bot", "recordType": "AGENT", "status": "APPROVED",
                    "description": "Explains why a settlement failed and picks a review queue", "descriptors": {}}
        ours_item = {"recordId": "r1", "name": ours["identity"]["id"], "recordType": "CUSTOM", "status": "APPROVED",
                     "descriptors": {"custom": {"data": json.dumps(ours)}}}
        client = MixedAwsClient([external, ours_item])
        self.registry = AwsAgentRegistry(registry_id="reg-1", client=client)
        self.retriever = AwsAgentRegistryRetriever(registry_id="reg-1", client=client)

    def check(self, out, role):
        trace = {c["resource_id"]: c for c in out["candidates"]}
        self.assertEqual(trace["external-settlement-bot"]["decision"], "deny", role)
        self.assertEqual(trace["external-settlement-bot"]["reason"], "lifecycle status is external-unverified")
        self.assertEqual(trace["external-settlement-bot"]["policy_source"], "lifecycle")
        self.assertEqual(out["resource"]["identity"]["id"], "settlement-exception-triage")

    def test_keyword_retrieval_does_not_crash_and_denies_external_record(self):
        from router.router import route

        for role in ("demo-ops-analyst", "demo-all-access"):
            out = route(self.QUERY, role, method="keyword", registry=self.registry)
            self.assertGreater(
                next(c["score"] for c in out["candidates"] if c["resource_id"] == "external-settlement-bot"), 0)
            self.check(out, role)

    def test_aws_retrieval_does_not_crash_and_denies_external_record(self):
        from router.router import route

        for role in ("demo-ops-analyst", "demo-all-access"):
            # The external record is AWS rank 1. The AWS retriever authorizes the catalog before matching hits,
            # so the external record is denied there (lifecycle) and dropped: it never becomes a candidate,
            # and routing still selects our record.
            out = route(self.QUERY, role, retriever=self.retriever, registry=self.registry, include_trace=True)
            self.assertNotIn("external-settlement-bot", [c["resource_id"] for c in out["candidates"]], role)
            self.assertIn("external-settlement-bot", out["retrieval_extra"]["unmatched_aws_records"])
            policy = {c["resource_id"]: c for c in out["trace"]["stages"]["policy_eligibility"]["candidates"]}
            self.assertEqual(policy["external-settlement-bot"]["decision"], "deny", role)
            self.assertEqual(policy["external-settlement-bot"]["reason"], "lifecycle status is external-unverified")
            self.assertEqual(policy["external-settlement-bot"]["policy_source"], "lifecycle")
            self.assertEqual(out["status"], "selected")
            self.assertEqual(out["resource"]["identity"]["id"], "settlement-exception-triage")


if __name__ == "__main__":
    unittest.main()
