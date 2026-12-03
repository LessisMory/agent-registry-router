"""Offline tests for the Phase 4 runtime execution gate."""
import unittest

from app.execution import invoke_routing_results


def result(agent_id="agent-a", adapter="http-json"):
    return {"status": "selected", "resource": {
        "identity": {"id": agent_id},
        "binding": {"adapter": adapter, "protocol": "test-v1"},
    }}


class FakeAdapter:
    def __init__(self, fail=False):
        self.fail, self.calls = fail, []

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail:
            raise RuntimeError("endpoint unavailable")
        return "agent answer"


class ExecutionTest(unittest.TestCase):
    def test_routing_only_never_invokes(self):
        out = invoke_routing_results({"A": result()}, "q", "role", False,
                                     adapter_factory=lambda record: self.fail("must not call"))
        self.assertEqual(out["status"], "disabled")

    def test_single_backend_invokes_deployed_agent(self):
        adapter = FakeAdapter()
        out = invoke_routing_results({"A": result()}, "follow-up context", "role", True,
                                     adapter_factory=lambda record: adapter)
        self.assertEqual(out["status"], "success")
        self.assertEqual(out["response"], "agent answer")
        self.assertEqual(adapter.calls[0]["query"], "follow-up context")

    def test_comparison_consensus_invokes_only_once(self):
        adapter = FakeAdapter()
        out = invoke_routing_results({"Aurora": result(), "AWS": result()}, "q", "role", True,
                                     adapter_factory=lambda record: adapter)
        self.assertEqual(out["status"], "success")
        self.assertEqual(len(adapter.calls), 1)

    def test_comparison_disagreement_does_not_invoke(self):
        out = invoke_routing_results({"Aurora": result("a"), "AWS": result("b")}, "q", "role", True)
        self.assertEqual(out["status"], "no_consensus")

    def test_catalog_only_is_explained_without_invocation(self):
        out = invoke_routing_results({"A": result(adapter="catalog-only")}, "q", "role", True)
        self.assertEqual(out["status"], "catalog_only")

    def test_adapter_failure_preserves_safe_result(self):
        out = invoke_routing_results({"A": result()}, "q", "role", True,
                                     adapter_factory=lambda record: FakeAdapter(fail=True))
        self.assertEqual(out["status"], "error")
        self.assertIn("endpoint unavailable", out["error"])


if __name__ == "__main__":
    unittest.main()
