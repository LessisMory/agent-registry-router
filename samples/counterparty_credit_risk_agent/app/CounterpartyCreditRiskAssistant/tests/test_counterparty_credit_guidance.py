import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from counterparty_credit_guidance import get_counterparty_credit_guidance


class CounterpartyCreditGuidanceTests(unittest.TestCase):
    def test_known_risk_returns_checks_and_next_step(self):
        result = get_counterparty_credit_guidance("margin_shortfall")

        self.assertEqual(result["title"], "Margin shortfall")
        self.assertGreater(len(result["recommended_checks"]), 0)
        self.assertIn("next_step", result)

    def test_unknown_risk_is_safe_and_explains_supported_values(self):
        result = get_counterparty_credit_guidance("unknown")

        self.assertEqual(result["error"], "Unknown counterparty credit-risk scenario.")
        self.assertIn("margin_shortfall", result["supported_risk_scenarios"])


if __name__ == "__main__":
    unittest.main()
