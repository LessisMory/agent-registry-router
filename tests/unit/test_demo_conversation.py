"""Offline tests for contextual routing in the Streamlit conversation."""
import unittest

from demo.conversation import contextualize_query, is_follow_up, selected_agents


TURN = {
    "query": "Why did TRD-1001 fail?",
    "results": {
        "Custom Aurora": {"resource_id": "settlement-exception-triage"},
        "AWS Agent Registry": {"resource_id": "settlement-exception-triage"},
    },
}


class DemoConversationTest(unittest.TestCase):
    def test_follow_up_uses_previous_query_and_deduplicated_agent(self):
        query, evidence = contextualize_query("What should I do next?", [TURN])
        self.assertIn("Why did TRD-1001 fail?", query)
        self.assertIn("settlement-exception-triage", query)
        self.assertEqual(evidence["previous_selected_agents"], ["settlement-exception-triage"])

    def test_unrelated_new_request_does_not_inherit_context(self):
        query, evidence = contextualize_query("Book a vacation hotel in Tokyo.", [TURN])
        self.assertEqual(query, "Book a vacation hotel in Tokyo.")
        self.assertIsNone(evidence)

    def test_first_turn_never_has_context(self):
        self.assertEqual(contextualize_query("What should I do next?", []),
                         ("What should I do next?", None))

    def test_follow_up_markers(self):
        self.assertTrue(is_follow_up("How about the penalties?"))
        self.assertTrue(is_follow_up("Can you explain that?"))
        self.assertFalse(is_follow_up("Explain initial margin requirements."))

    def test_selected_agents_keeps_disagreement_visible(self):
        turn = {"results": {"A": {"resource_id": "agent-a"}, "B": {"resource_id": "agent-b"}}}
        self.assertEqual(selected_agents(turn), ["agent-a", "agent-b"])


if __name__ == "__main__":
    unittest.main()
