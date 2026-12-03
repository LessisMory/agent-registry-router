"""Registry connectors.

`BaseRegistry` is the interface every registry connector implements. A connector only
loads agent records (schema v3 dicts); retrieval, authorization and selection live in router/.

Implementations:
    LocalRegistry     (local.py)               JSON records in registry/records/
    AuroraRegistry    (aurora.py)              Aurora PostgreSQL (read path served by router/retrieval/aurora.py)
    AwsAgentRegistry  (aws_agent_registry.py)  AWS Agent Registry discoverable records
"""
from abc import ABC, abstractmethod


def record_id(record: dict) -> str | None:
    return (record.get("identity") or {}).get("id")


class BaseRegistry(ABC):
    name: str = "base"

    @abstractmethod
    def list_records(self) -> list[dict]:
        """Return every record the caller may discover, as schema v3 dicts."""

    def get_record(self, agent_id: str) -> dict | None:
        for record in self.list_records():
            if record_id(record) == agent_id:
                return record
        return None

    def describe(self) -> dict:
        return {"registry": self.name}
