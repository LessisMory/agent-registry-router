"""Offline contracts for Phase 1's swappable Aurora/AWS routing backends."""
import json
import unittest
from pathlib import Path

from registry.aws_agent_registry import AwsAgentRegistry, to_record
from registry.loader import load_records
from router.retrieval.aws_agent_registry import AwsAgentRegistryRetriever
from router.router import route


FIXTURE = load_records(Path(__file__).resolve().parents[1] / "fixtures" / "records")
MARGIN = next(record for record in FIXTURE if record["identity"]["id"] == "margin-collateral-agent")


class FakeRegistryClient:
    def __init__(self, records):
        self.records = records

    def list_discoverable_registry_records(self, **kwargs):
        return {"registryRecords": [{"recordId": r["recordId"]} for r in self.records]}

    def batch_get_discoverable_registry_record(self, entries):
        return {"registryRecords": self.records, "errors": []}


class FakeSearchClient:
    def __init__(self, names):
        self.names = names

    def search_discoverable_registry_records(self, **kwargs):
        return {"registryRecords": [{"name": name} for name in self.names]}


class FakeReranker:
    def rerank(self, query, candidates):
        return [{**candidate, "score": 3, "rerank_reason": "fixture match"} for candidate in candidates]


class RegistryBackendsTest(unittest.TestCase):
    def test_aws_registry_rehydrates_custom_descriptor(self):
        item = {"recordId": "r1", "name": MARGIN["identity"]["id"], "descriptors": {
            "custom": {"data": json.dumps(MARGIN)}}}
        registry = AwsAgentRegistry("registry-1", client=FakeRegistryClient([item]))
        self.assertEqual(registry.list_records(), [MARGIN])

    def test_record_without_descriptor_fails_closed_shape(self):
        record = to_record({"recordId": "r1", "name": "bare-agent", "description": "only text"})
        self.assertEqual(record["binding"]["adapter"], "catalog-only")
        self.assertNotIn("access", record)

    def test_aws_search_uses_only_policy_allowed_candidates_and_emits_trace(self):
        retriever = AwsAgentRegistryRetriever("registry-1", client=FakeSearchClient([
            MARGIN["identity"]["id"]]), rerank=True, reranker=FakeReranker())
        out = route("margin call", "demo-margin-analyst", records=FIXTURE,
                    retriever=retriever, include_trace=True)
        self.assertEqual(out["status"], "selected")
        self.assertEqual(out["resource"]["identity"]["id"], MARGIN["identity"]["id"])
        self.assertEqual(out["trace"]["stages"]["aws_search"]["ranking_scope"], "authorized_candidates_only")
        self.assertIn("policy_eligibility", out["trace"]["stages"])

    def test_denied_aws_hit_never_reaches_reranker(self):
        retriever = AwsAgentRegistryRetriever("registry-1", client=FakeSearchClient([
            MARGIN["identity"]["id"]]), rerank=True, reranker=FakeReranker())
        out = route("margin call", "demo-grc-analyst", records=FIXTURE,
                    retriever=retriever, include_trace=True)
        self.assertEqual(out["status"], "no_match")
        self.assertEqual(out["trace"]["stages"]["shortlist"]["candidates"], [])


if __name__ == "__main__":
    unittest.main()
