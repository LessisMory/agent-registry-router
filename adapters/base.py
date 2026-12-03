"""Base class for runtime adapters. One adapter per deployment platform / protocol.

A record's `binding.adapter` names its adapter; adapters/factory.py maps that name to a class.
Moving an agent to another platform means changing its record's binding (and adding an adapter
if the platform is new). The router and app/orchestration.py do not change.
"""
from abc import ABC, abstractmethod
from typing import Any

AgentRecord = dict[str, Any]


class BaseAdapter(ABC):
    name: str = "base"

    @abstractmethod
    def invoke(self, record: AgentRecord, query: str, caller_role: str | None = None) -> Any:
        """Call the agent described by `record` and return its answer."""
