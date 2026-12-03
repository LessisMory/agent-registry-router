"""route_and_invoke must not call an adapter for catalog-only agents."""
import unittest
from unittest import mock

from app import orchestration
from registry.loader import load_records

CATALOG_ONLY_RECORD = next(r for r in load_records() if r["binding"]["adapter"] == "catalog-only")


class OrchestrationTest(unittest.TestCase):
    def test_catalog_only_agent_is_reported_not_invoked(self):
        routed = {"status": "selected", "resource": CATALOG_ONLY_RECORD, "score": 3, "candidates": []}
        with mock.patch.object(orchestration, "route", return_value=routed), \
             mock.patch.object(orchestration, "get_adapter") as get_adapter:
            result = orchestration.route_and_invoke("q", "demo-all-access", method="keyword")
        get_adapter.assert_not_called()
        self.assertEqual(result["adapter"], "catalog-only")
        self.assertIn("not invoked", result["response"])


if __name__ == "__main__":
    unittest.main()
