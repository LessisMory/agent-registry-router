import json
from pathlib import Path

from adapters.factory import get_adapter


RECORDS_DIR = Path("registry/records")


def load_record(filename):
    path = RECORDS_DIR / filename
    return json.loads(path.read_text())


def invoke(record, query, caller_role=None):
    adapter = get_adapter(record)

    return adapter.invoke(
        record=record,
        query=query,
        caller_role=caller_role,
    )


def test_record(filename):
    record = load_record(filename)

    resource_id = record["identity"]["id"]
    query = record["discovery"]["example_queries"][0]

    roles = record.get("access", {}).get("roles", [])
    caller_role = roles[0] if roles else None

    print(f"\n=== {resource_id} ===")
    print(f"Query: {query}")
    print(f"Role: {caller_role}")
    print(f"Adapter: {record['binding']['adapter']}\n")

    result = invoke(
        record=record,
        query=query,
        caller_role=caller_role,
    )

    print(result)


if __name__ == "__main__":
    test_record("counterparty-credit-risk-agent.v1.json")
    test_record("grc-process-governance-agent.v1.json")