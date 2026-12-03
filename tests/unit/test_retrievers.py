"""Offline tests for the retriever interface (router/retrieval/base.py) and the AWS Agent Registry
retriever, and for route() with a retriever / registry passed in."""
import unittest
from pathlib import Path

from registry.loader import load_records
from registry.local import LocalRegistry
from router.retrieval.aws_agent_registry import AwsAgentRegistryRetriever
from router.retrieval.base import BaseRetriever, RetrievalResult
from router.retrieval.custom import CustomRetriever
from router.router import route

FIXTURE = load_records(Path(__file__).resolve().parents[1] / "fixtures" / "records")
MARGIN = "margin-collateral-agent"


class FakeSearchClient:
    def __init__(self, names=None, fail=False):
        self.names, self.fail, self.requests = names or [], fail, []

    def search_discoverable_registry_records(self, **kw):
        self.requests.append(kw)
        if self.fail:
            raise RuntimeError("AccessDenied")
        return {"registryRecords": [{"name": n, "recordType": "CUSTOM"} for n in self.names]}


class FakeReranker:
    def __init__(self, target):
        self.target, self.seen = target, []

    def rerank(self, query, shortlist):
        self.seen = [c["record"]["identity"]["id"] for c in shortlist]
        return [{**c, "score": 3 if c["record"]["identity"]["id"] == self.target else 0} for c in shortlist]


class RetrieversTest(unittest.TestCase):
    def test_base_is_abstract(self):
        with self.assertRaises(TypeError):
            BaseRetriever()

    def test_custom_retriever_rejects_unknown_method(self):
        with self.assertRaises(ValueError):
            CustomRetriever("magic")

    def test_aws_search_request_and_rank_scores(self):
        client = FakeSearchClient([MARGIN, "not-in-our-catalog"])
        r = AwsAgentRegistryRetriever(registry_id="reg-1", client=client, max_results=5)
        result = r.retrieve("x" * 300, FIXTURE)
        self.assertEqual(client.requests[0], {"registryIds": ["reg-1"], "searchQuery": "x" * 256, "maxResults": 5})
        self.assertEqual([c["record"]["identity"]["id"] for c in result.candidates], [MARGIN])
        self.assertEqual(result.candidates[0]["aws_rank"], 1)
        self.assertEqual(result.extra["unmatched_aws_records"], ["not-in-our-catalog"])

    def test_aws_failure_fails_closed(self):
        r = AwsAgentRegistryRetriever(registry_id="reg-1", client=FakeSearchClient(fail=True))
        result = r.retrieve("margin call", FIXTURE)
        self.assertEqual(result.candidates, [])
        self.assertIn("aws search failed", result.error)

    def test_aws_max_results_limit(self):
        with self.assertRaises(ValueError):
            AwsAgentRegistryRetriever(registry_id="reg-1", client=FakeSearchClient(), max_results=21)

    def test_route_with_aws_retriever_selects_top_hit(self):
        r = AwsAgentRegistryRetriever(registry_id="reg-1", client=FakeSearchClient([MARGIN]))
        out = route("Do I have a margin call today?", "demo-all-access", records=FIXTURE, retriever=r)
        self.assertEqual(out["resource"]["identity"]["id"], MARGIN)
        self.assertEqual(out["method"], "aws-agent-registry")
        self.assertEqual(out["retriever"]["registry_id"], "reg-1")

    def test_route_with_aws_retriever_and_rerank_can_say_no_match(self):
        rr = FakeReranker("none")
        r = AwsAgentRegistryRetriever(registry_id="reg-1", client=FakeSearchClient([MARGIN]), rerank=True, reranker=rr)
        out = route("What's the weather in Durham?", "demo-all-access", records=FIXTURE, retriever=r)
        self.assertEqual(out["status"], "no_match")
        self.assertEqual(rr.seen, [MARGIN])

    def test_aws_rerank_only_sees_authorized_agents(self):
        rr = FakeReranker(MARGIN)
        r = AwsAgentRegistryRetriever(registry_id="reg-1", client=FakeSearchClient([MARGIN]), rerank=True, reranker=rr)
        route("Do I have a margin call today?", "demo-grc-analyst", records=FIXTURE, retriever=r)
        self.assertNotIn(MARGIN, rr.seen)

    def test_route_reads_records_from_the_registry(self):
        out = route("Do I have a margin call today?", "demo-margin-analyst", registry=LocalRegistry(records=FIXTURE))
        self.assertEqual(out["resource"]["identity"]["id"], MARGIN)
        self.assertEqual(out["registry"]["registry"], "local")

    def test_result_dataclass_defaults(self):
        self.assertEqual(RetrievalResult([], 0).extra, {})


if __name__ == "__main__":
    unittest.main()
