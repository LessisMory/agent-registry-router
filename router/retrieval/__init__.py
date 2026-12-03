"""Candidate retrieval for the router.

`BaseRetriever` (base.py) is the interface every retriever implements:

    retrieve(query, records, authorize=None) -> RetrievalResult

Implementations:
    CustomRetriever            (custom.py)             built-in keyword / BM25 / semantic / hybrid / rerank
    AuroraRetriever            (aurora.py)             in-database policy filter + BM25 + pgvector + RRF, then rerank
    AwsAgentRegistryRetriever  (aws_agent_registry.py)  wraps AWS Agent Registry's built-in search

Retrievers only rank and score. Authorization (router/authz.py) and selection
(router/router.py) are applied to every retriever's output.
"""
from router.retrieval.base import BaseRetriever, RetrievalResult

__all__ = ["BaseRetriever", "RetrievalResult"]
