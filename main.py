"""Command-line entry point: route a query and invoke the selected agent.

Uses the same path as the demo (app/orchestration.py), so catalog-only agents and
retriever / registry choices behave the same everywhere.
"""
import json

from app.orchestration import route_and_invoke


def run(query: str, caller_role: str, method: str | None = None) -> dict:
    return route_and_invoke(query=query, caller_role=caller_role, method=method)


if __name__ == "__main__":
    query = input("Query: ")
    caller_role = input("Caller role: ")
    print(json.dumps(run(query=query, caller_role=caller_role), indent=2, default=str))
