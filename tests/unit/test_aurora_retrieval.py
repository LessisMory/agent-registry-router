"""Offline contract tests for the Aurora runtime retrieval backend."""
import io
import json
import unittest
from pathlib import Path

from registry.loader import load_records
from router.retrieval.aurora import AuroraRetriever
from router.retrieval.aurora_backend import (
    AuroraRetrievalBackend, AuroraRetrievalResult, AuroraSettings, SQL_HYBRID, SQL_KEYWORD,
)
from router.router import route


FIXTURE = load_records(Path(__file__).resolve().parents[1] / "fixtures" / "records")
MARGIN = next(record for record in FIXTURE if record["identity"]["id"] == "margin-collateral-agent")


class FakeBedrock:
    def __init__(self):
        self.embedded = []

    def invoke_model(self, **kwargs):
        self.embedded.append(json.loads(kwargs["body"])["inputText"])
        return {"body": io.BytesIO(json.dumps({"embedding": [1.0, 0.0]}).encode())}


class FakeDataApi:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def execute_statement(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def text(value):
    return {"stringValue": value}


class AuroraRetrievalTest(unittest.TestCase):
    def backend(self, response):
        data = FakeDataApi(response)
        backend = AuroraRetrievalBackend(
            AuroraSettings("cluster", "secret"), data, FakeBedrock()
        )
        return backend, data

    def test_keyword_uses_database_bm25_and_returns_database_record(self):
        backend, data = self.backend({"records": [[text(MARGIN["identity"]["id"]), {"doubleValue": 0.8}, text(json.dumps(MARGIN))]]})
        result = backend.keyword("margin call", "demo-margin-analyst")
        self.assertEqual(result[0]["record"]["identity"]["id"], MARGIN["identity"]["id"])
        self.assertEqual(result[0]["keyword_score"], 0.8)
        self.assertIn("term_frequencies", data.calls[0]["sql"])
        self.assertIn("CAST(:bm25_k1 AS double precision)", data.calls[0]["sql"])
        self.assertNotIn("catalog-only", data.calls[0]["sql"])
        self.assertIn("allow_statement", data.calls[0]["sql"])

    def test_hybrid_embeds_query_once_and_uses_database_rrf(self):
        backend, data = self.backend({"records": [[
            text(MARGIN["identity"]["id"]), {"doubleValue": 0.03}, {"doubleValue": 0.9},
            {"doubleValue": 0.4}, {"longValue": 1}, {"longValue": 2}, text(json.dumps(MARGIN)),
        ]]})
        result = backend.hybrid("margin call", "demo-margin-analyst")
        self.assertEqual(len(backend.embedder.client.embedded), 1)
        self.assertEqual(result[0]["semantic_score"], 0.9)
        self.assertEqual(result[0]["keyword_score"], 0.4)
        self.assertEqual(result[0]["semantic_rank"], 1)
        self.assertEqual(result[0]["keyword_rank"], 2)
        self.assertIn("row_number()", data.calls[0]["sql"])
        self.assertIn("CAST(:rrf_k AS integer) + semantic.rank", data.calls[0]["sql"])

    def test_sql_contract_filters_before_ranking(self):
        for sql in (SQL_KEYWORD, SQL_HYBRID):
            self.assertLess(sql.index("authorized_agents"), sql.index("ORDER BY"))
            self.assertIn("a.lifecycle_status = 'published'", sql)
            self.assertIn("embedding_status = 'ready'", sql)
            self.assertIn("deny_statement", sql)

    def test_trace_keeps_policy_evidence_separate_from_authorized_ranking(self):
        policy_response = {"records": [[text(MARGIN["identity"]["id"]), text(json.dumps(MARGIN))]]}
        hybrid_response = {"records": [[
            text(MARGIN["identity"]["id"]), {"doubleValue": 0.03}, {"doubleValue": 0.9},
            {"doubleValue": 0.4}, {"longValue": 1}, {"longValue": 2}, text(json.dumps(MARGIN)),
        ]]}

        class TraceDataApi:
            def __init__(self):
                self.responses = [policy_response, hybrid_response]

            def execute_statement(self, **kwargs):
                return self.responses.pop(0)

        backend = AuroraRetrievalBackend(AuroraSettings("cluster", "secret"), TraceDataApi(), FakeBedrock())
        result = backend.retrieve_with_trace("margin call", "demo-margin-analyst", "hybrid")

        self.assertEqual(result.trace["stages"]["policy_eligibility"]["ranking_scope"], "not_ranked")
        self.assertEqual(result.trace["stages"]["hybrid"]["ranking_scope"], "authorized_candidates_only")
        candidate = result.trace["stages"]["hybrid"]["candidates"][0]
        self.assertEqual(candidate["semantic_rank"], 1)
        self.assertEqual(candidate["keyword_rank"], 2)

    def test_production_router_uses_injected_aurora_backend_without_loading_json(self):
        class Backend:
            def __init__(self):
                self.calls = []

            def retrieve(self, query, caller_role, method):
                self.calls.append((query, caller_role, method))
                return ([{"record": MARGIN, "score": 3, "rerank_reason": "test"}], 2, None)

        backend = Backend()
        result = route("margin call", "demo-margin-analyst",
                       retriever=AuroraRetriever(backend))
        self.assertEqual(backend.calls, [("margin call", "demo-margin-analyst", "rerank")])
        self.assertEqual(result["resource"]["identity"]["id"], MARGIN["identity"]["id"])

    def test_production_router_exposes_trace_only_when_requested(self):
        class Backend:
            def retrieve_with_trace(self, query, caller_role, method):
                return AuroraRetrievalResult(
                    [{"record": MARGIN, "score": 3, "rerank_reason": "test"}],
                    2,
                    trace={"schema_version": 1, "stages": {"rerank": {"status": "completed"}}},
                )

        result = route("margin call", "demo-margin-analyst",
                       retriever=AuroraRetriever(Backend()), include_trace=True)
        self.assertIn("trace", result)
        self.assertEqual(result["trace"]["decision"]["resource_id"], MARGIN["identity"]["id"])
        self.assertIn("request_id", result["trace"])

    def test_production_router_fails_closed_when_aurora_errors(self):
        class BrokenBackend:
            def retrieve(self, *args):
                raise RuntimeError("database unavailable")

        result = route("margin call", "demo-margin-analyst",
                       retriever=AuroraRetriever(BrokenBackend()))
        self.assertEqual(result["status"], "no_match")
        self.assertIn("Aurora retrieval failed", result["error"])


if __name__ == "__main__":
    unittest.main()
