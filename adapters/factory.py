"""Adapter registry: binding.adapter name -> adapter class.

To add a platform: write a BaseAdapter subclass and add one line to ADAPTERS
(or call register_adapter from your own module). Nothing else changes.
"""
from adapters.base import AgentRecord, BaseAdapter
from adapters.bedrock_agentcore_runtime import BedrockAgentCoreRuntimeAdapter
from adapters.http_json import HttpJsonAdapter
from adapters.sagemaker_runtime import SageMakerRuntimeAdapter
from adapters.settlement_http_json_v1 import SettlementHttpJsonV1Adapter

ADAPTERS: dict[str, type[BaseAdapter]] = {
    "http-json": HttpJsonAdapter,
    "bedrock-agentcore-runtime": BedrockAgentCoreRuntimeAdapter,
    "settlement-http-json-v1": SettlementHttpJsonV1Adapter,
    "sagemaker-runtime": SageMakerRuntimeAdapter,
}


def register_adapter(name: str, adapter_cls: type[BaseAdapter]) -> None:
    if not issubclass(adapter_cls, BaseAdapter):
        raise TypeError(f"{adapter_cls!r} must subclass BaseAdapter")
    ADAPTERS[name] = adapter_cls


def get_adapter(record: AgentRecord) -> BaseAdapter:
    adapter_name = record["binding"]["adapter"]
    try:
        return ADAPTERS[adapter_name]()
    except KeyError:
        raise ValueError(f"Unsupported adapter: {adapter_name}") from None
