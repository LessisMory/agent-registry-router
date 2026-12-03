"""Registry connector interface for Aurora PostgreSQL (`agent_registry` schema).

Runtime reads against Aurora are served by `router.retrieval.aurora.AuroraRetriever`, which
filters, ranks and authorizes inside the database and returns canonical record snapshots
(`agent_versions.raw_record`). This connector reserves the `BaseRegistry` slot for direct
catalog enumeration and is intentionally not implemented:

    list_records()  -> current schema v3 record per agent
    get_record(id)  -> one record by agent_id

Precomputed embeddings (`agent_embeddings`) are consumed by retrievers, not by this connector.
"""
from registry.base import BaseRegistry


class AuroraRegistry(BaseRegistry):
    name = "aurora"

    def __init__(self, connect=None):
        self._connect = connect

    def list_records(self) -> list[dict]:
        raise NotImplementedError("AuroraRegistry.list_records: use AuroraRetriever for Aurora-backed routing")

    def get_record(self, agent_id: str) -> dict | None:
        raise NotImplementedError("AuroraRegistry.get_record: use AuroraRetriever for Aurora-backed routing")
