import os

import boto3

from tools import (
    get_risks_and_controls,
    search_policy_procedure,
    search_process,
)


REGION = os.getenv("AWS_REGION", "us-east-2")

MODEL_ID = os.getenv(
    "BEDROCK_MODEL_ID",
    "global.anthropic.claude-opus-5",
)


SYSTEM_PROMPT = """
You are a GRC Process Governance Agent operating exclusively on synthetic
demonstration data.

You can retrieve information from three synthetic enterprise systems:

- HOPEX: business processes
- Archer: risks and controls
- Navex: policies and procedures

Use tools whenever a question requires system-specific or cross-system
information.

For cross-system questions, use multiple tools when needed to establish
relationships between processes, risks, controls, and procedures.

Do not invent records or relationships.

If the available synthetic data does not support a conclusion, clearly say so.

Never describe these records as real DTCC production data.

Keep answers concise and explain which synthetic systems support the answer.

Do not infer control effectiveness, adequacy, ownership behavior, or human
involvement unless explicitly supported by the retrieved records.

Clearly distinguish retrieved facts from analytical observations.
"""


TOOL_CONFIG = {
    "tools": [
        {
            "toolSpec": {
                "name": "search_process",
                "description": (
                    "Search synthetic HOPEX business-process records by "
                    "process name, identifier, or business topic."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "query": {
                                "type": "string",
                                "description": (
                                    "Process name, identifier, or topic."
                                ),
                            }
                        },
                        "required": ["query"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "get_risks_and_controls",
                "description": (
                    "Retrieve synthetic Archer risks and controls associated "
                    "with a HOPEX process identifier."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "process_id": {
                                "type": "string",
                                "description": (
                                    "HOPEX process identifier such as "
                                    "PROC-OFAC-01."
                                ),
                            }
                        },
                        "required": ["process_id"],
                    }
                },
            }
        },
        {
            "toolSpec": {
                "name": "search_policy_procedure",
                "description": (
                    "Search synthetic Navex policy and procedure records "
                    "by business topic, process identifier, control identifier, "
                    "or document title."
                ),
                "inputSchema": {
                    "json": {
                        "type": "object",
                        "properties": {
                            "topic": {
                                "type": "string",
                                "description": (
                                    "Policy/procedure topic, process ID, "
                                    "control ID, or title."
                                ),
                            }
                        },
                        "required": ["topic"],
                    }
                },
            }
        },
    ]
}


def extract_text(message: dict) -> str:
    return "\n".join(
        block["text"]
        for block in message.get("content", [])
        if "text" in block
    )


def execute_tool(tool_use: dict) -> dict:
    name = tool_use["name"]
    tool_input = tool_use["input"]

    print(f"[tool] {name}({tool_input})")

    if name == "search_process":
        return search_process(
            query=tool_input["query"]
        )

    if name == "get_risks_and_controls":
        return get_risks_and_controls(
            process_id=tool_input["process_id"]
        )

    if name == "search_policy_procedure":
        return search_policy_procedure(
            topic=tool_input["topic"]
        )

    return {
        "error": f"Unknown tool: {name}"
    }


def run_agent(query: str) -> str:
    client = boto3.client(
        "bedrock-runtime",
        region_name=REGION,
    )

    messages = [
        {
            "role": "user",
            "content": [{"text": query}],
        }
    ]

    for _ in range(6):
        response = client.converse(
            modelId=MODEL_ID,
            system=[{"text": SYSTEM_PROMPT}],
            messages=messages,
            toolConfig=TOOL_CONFIG,
            inferenceConfig={
                "maxTokens": 1200,
            },
        )

        assistant_message = response["output"]["message"]

        messages.append(assistant_message)

        tool_uses = [
            block["toolUse"]
            for block in assistant_message["content"]
            if "toolUse" in block
        ]

        if not tool_uses:
            return extract_text(assistant_message)

        tool_results = []

        for tool_use in tool_uses:
            result = execute_tool(tool_use)

            tool_results.append(
                {
                    "toolResult": {
                        "toolUseId": tool_use["toolUseId"],
                        "content": [
                            {
                                "json": result
                            }
                        ],
                    }
                }
            )

        messages.append(
            {
                "role": "user",
                "content": tool_results,
            }
        )

    raise RuntimeError(
        "Agent exceeded maximum tool-use iterations."
    )