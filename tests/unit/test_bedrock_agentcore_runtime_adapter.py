import json
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from adapters.bedrock_agentcore_runtime import BedrockAgentCoreRuntimeAdapter


class AgentCoreRuntimeAdapterTests(unittest.TestCase):
    @patch("adapters.bedrock_agentcore_runtime.boto3.client")
    def test_invokes_runtime_with_query_and_demo_role(self, client_factory):
        client = client_factory.return_value
        client.invoke_agent_runtime.return_value = {
            "response": [b"risk guidance"]
        }
        record = {"binding": {"region": "us-east-2", "runtime_arn": "arn:example"}}

        result = BedrockAgentCoreRuntimeAdapter().invoke(
            record, "triage margin shortfall", "demo-risk-analyst"
        )

        self.assertEqual(result, "risk guidance")
        self.assertEqual(
            client_factory.call_args.args,
            ("bedrock-agentcore",),
        )
        payload = json.loads(client.invoke_agent_runtime.call_args.kwargs["payload"])
        self.assertEqual(payload["user_role"], "demo-risk-analyst")


def sse(*events):
    return "".join(f"data: {json.dumps(event)}\n\n" for event in events)


# Simulated stream: message 1 (text + tool use), then message 2 (text).
STREAM = sse(
    {"init_event_loop": True},
    {"event": {"messageStart": {"role": "assistant"}}},
    {"event": {"contentBlockDelta": {"delta": {"text": "Margin shortfall: "}, "contentBlockIndex": 0}}},
    {"event": {"contentBlockDelta": {"delta": {"text": "checking guidance."}, "contentBlockIndex": 0}}},
    {"event": {"contentBlockStart": {"start": {"toolUse": {"toolUseId": "t1", "name": "get_counterparty_credit_guidance"}}, "contentBlockIndex": 1}}},
    {"event": {"contentBlockDelta": {"delta": {"toolUse": {"input": "{\"risk\": \"margin_shortfall\"}"}}, "contentBlockIndex": 1}}},
    {"event": {"contentBlockStop": {"contentBlockIndex": 1}}},
    {"event": {"messageStop": {"stopReason": "tool_use"}}},
    {"event": {"metadata": {"usage": {"inputTokens": 10, "outputTokens": 5}}}},
    {"event": {"messageStart": {"role": "assistant"}}},
    {"event": {"contentBlockDelta": {"delta": {"text": "Next step: "}, "contentBlockIndex": 0}}},
    {"event": {"contentBlockDelta": {"delta": {"text": "escalate to the credit officer."}, "contentBlockIndex": 0}}},
    {"event": {"messageStop": {"stopReason": "end_turn"}}},
) + 'data: "a plain string event"\ndata: not json\n: comment line\n'


class AgentCoreEventStreamTests(unittest.TestCase):
    def invoke(self, chunks, content_type):
        with patch("adapters.bedrock_agentcore_runtime.boto3.client") as client_factory:
            response = {"response": chunks}
            if content_type is not None:
                response["contentType"] = content_type
            client_factory.return_value.invoke_agent_runtime.return_value = response
            record = {"binding": {"region": "us-east-2", "runtime_arn": "arn:example"}}
            return BedrockAgentCoreRuntimeAdapter().invoke(record, "q", "demo-risk-analyst")

    def test_event_stream_text_is_joined_in_order(self):
        raw = STREAM.encode("utf-8")
        # Chunk boundaries fall in the middle of lines; one chunk arrives as str.
        chunks = [raw[:37], raw[37:401].decode("utf-8"), raw[401:]]
        result = self.invoke(chunks, "text/event-stream; charset=utf-8")
        self.assertEqual(
            result,
            "Margin shortfall: checking guidance.\n\nNext step: escalate to the credit officer.",
        )

    def test_heading_in_second_message_starts_a_line(self):
        body = sse(
            {"event": {"messageStart": {"role": "assistant"}}},
            {"event": {"contentBlockDelta": {"delta": {"text": "Looking up the guidance."}}}},
            {"event": {"messageStop": {"stopReason": "tool_use"}}},
            {"event": {"messageStart": {"role": "assistant"}}},
            {"event": {"contentBlockDelta": {"delta": {"text": "## Margin shortfall\n"}}}},
            {"event": {"contentBlockDelta": {"delta": {"text": "1. Confirm the call amount."}}}},
            {"event": {"messageStop": {"stopReason": "end_turn"}}},
        )
        result = self.invoke([body.encode()], "text/event-stream")
        self.assertEqual(result, "Looking up the guidance.\n\n## Margin shortfall\n1. Confirm the call amount.")
        self.assertIn("## Margin shortfall", result.splitlines())

    def test_no_extra_blank_lines_at_start_or_end(self):
        body = sse(
            # Message 1 is only a tool call: no text, so no separator before message 2.
            {"event": {"messageStart": {"role": "assistant"}}},
            {"event": {"contentBlockDelta": {"delta": {"toolUse": {"input": "{}"}}}}},
            {"event": {"messageStop": {"stopReason": "tool_use"}}},
            {"event": {"messageStart": {"role": "assistant"}}},
            {"event": {"contentBlockDelta": {"delta": {"text": "Answer."}}}},
            {"event": {"messageStop": {"stopReason": "end_turn"}}},
            # Message 3 has no text: nothing is added after the answer.
            {"event": {"messageStart": {"role": "assistant"}}},
            {"event": {"messageStop": {"stopReason": "end_turn"}}},
        )
        self.assertEqual(self.invoke([body.encode()], "text/event-stream"), "Answer.")

    def test_event_stream_without_text_returns_raw_body(self):
        body = sse({"event": {"messageStart": {"role": "assistant"}}}, {"event": {"messageStop": {}}})
        self.assertEqual(self.invoke([body.encode()], "text/event-stream"), body)

    def test_non_sse_responses_are_unchanged(self):
        for content_type in (None, "application/json", "text/plain"):
            # Even text that looks like SSE is returned as-is unless the content type says event-stream.
            self.assertEqual(self.invoke([STREAM.encode()], content_type), STREAM)
            self.assertEqual(self.invoke([b'{"result": "ok"}'], content_type), '{"result": "ok"}')


if __name__ == "__main__":
    unittest.main()
