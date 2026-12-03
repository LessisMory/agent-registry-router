"""Offline tests for semantic / hybrid / rerank routing (router/retrieval/ + router/router.py) with a fake Bedrock client.

    python -m tests.unit.test_router_methods      (from the repo root)
"""
import hashlib
import io
import json
import re
import unittest
from pathlib import Path

from registry.loader import load_records, searchable_text
from router.retrieval import custom as interface
from router.retrieval.semantic import SemanticIndex
from router.router import route

FIXTURE = load_records(Path(__file__).resolve().parents[1] / "fixtures" / "records")
MARGIN = "margin-collateral-agent"


def bag_of_words(text, dim=64):
    v = [0.0] * dim
    for w in re.findall(r"[a-z]+", text.lower()):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % dim] += 1.0
    return v if any(v) else [1.0] + [0.0] * (dim - 1)


class FakeBedrock:
    """invoke_model -> bag-of-words embedding; converse -> scripted rerank reply."""

    def __init__(self, rerank_reply=None):
        self.embed_calls = 0
        self.converse_calls = []
        self.rerank_reply = rerank_reply

    def invoke_model(self, **kw):
        self.embed_calls += 1
        text = json.loads(kw["body"])["inputText"]
        return {"body": io.BytesIO(json.dumps({"embedding": bag_of_words(text)}).encode())}

    def converse(self, **kw):
        payload = json.loads(kw["messages"][0]["content"][0]["text"])
        self.converse_calls.append({"system": kw["system"][0]["text"], "ids": [c["id"] for c in payload["candidates"]]})
        reply = self.rerank_reply(payload) if callable(self.rerank_reply) else self.rerank_reply
        return {"output": {"message": {"content": [{"text": reply}]}}}


def scores_for(target):
    return lambda p: json.dumps([{"id": c["id"], "score": 3 if c["id"] == target else 0, "reason": "test"}
                                 for c in p["candidates"]])


class RouterMethodsTest(unittest.TestCase):
    def setUp(self):
        interface._INDEX_CACHE.clear()

    def backend(self, reply=None):
        return interface.bedrock_backend(FakeBedrock(reply))

    def test_default_method_is_keyword(self):
        r = route("Do I have a margin call today?", "demo-margin-analyst", records=FIXTURE)
        self.assertEqual(r["method"], "keyword")
        self.assertEqual(r["resource"]["identity"]["id"], MARGIN)

    def test_hybrid_selects_margin_and_reports_cosine(self):
        r = route("Do I have a margin call today?", "demo-all-access", method="hybrid",
                  records=FIXTURE, backend=self.backend())
        self.assertEqual(r["resource"]["identity"]["id"], MARGIN)
        self.assertTrue(all("semantic_score" in c for c in r["candidates"]))
        self.assertEqual(len(r["candidates"]), len(FIXTURE))

    def test_rerank_uses_rules_prompt_and_selects_top_score(self):
        b = self.backend(scores_for(MARGIN))
        r = route("Why did my initial margin go up since yesterday?", "demo-all-access", method="rerank",
                  records=FIXTURE, backend=b)
        self.assertEqual((r["resource"]["identity"]["id"], r["score"]), (MARGIN, 3))
        call = b.reranker.client.converse_calls[0]
        self.assertIn("Apply these checks in order", call["system"])
        self.assertLessEqual(len(call["ids"]), 5)
        self.assertTrue(any(c.get("rerank_reason") == "test" for c in r["candidates"]))

    def test_rerank_only_sees_authorized_agents(self):
        b = self.backend(scores_for(MARGIN))
        r = route("Do I have a margin call today?", "demo-grc-analyst", method="rerank", records=FIXTURE, backend=b)
        self.assertNotIn(MARGIN, b.reranker.client.converse_calls[0]["ids"])
        self.assertNotEqual((r["resource"] or {}).get("identity", {}).get("id"), MARGIN)

    def test_all_low_scores_means_no_match(self):
        r = route("What's the weather in Durham?", "demo-all-access", method="rerank",
                  records=FIXTURE, backend=self.backend(scores_for("none")))
        self.assertEqual(r["status"], "no_match")

    def test_malformed_rerank_fails_closed(self):
        r = route("Do I have a margin call today?", "demo-all-access", method="rerank",
                  records=FIXTURE, backend=self.backend("not json"))
        self.assertEqual(r["status"], "no_match")
        self.assertIn("rerank failed", r["error"])

    def test_catalog_is_embedded_once_and_cached(self):
        b = self.backend()
        route("margin call", "demo-all-access", method="semantic", records=FIXTURE, backend=b)
        first = b.embedder.client.embed_calls
        route("collateral haircuts", "demo-all-access", method="semantic", records=FIXTURE, backend=b)
        self.assertEqual(b.embedder.client.embed_calls, first + 1)  # only the new query

    def test_precomputed_vectors_skip_catalog_embedding(self):
        b = self.backend()
        index = SemanticIndex(FIXTURE, b.embedder, vectors=[bag_of_words(searchable_text(r)) for r in FIXTURE])
        self.assertEqual(b.embedder.client.embed_calls, 0)
        self.assertEqual(index.rank("margin call")[0]["record"]["identity"]["id"], MARGIN)

    def test_unknown_method_rejected(self):
        with self.assertRaises(ValueError):
            route("x", "demo-all-access", method="magic", records=FIXTURE)


if __name__ == "__main__":
    unittest.main()
