"""Diagnostic CLI for Aurora pgvector semantic Top-K retrieval.

The production keyword, semantic and hybrid backend is ``router/retrieval/aurora.py``.
This command remains a small read-only tool for inspecting raw semantic matches.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import boto3

from import_catalog import DEFAULT_CATALOG, load_catalog, text_parameter
from sync_embeddings import EMBEDDING_MODEL, normalize, vector_literal


@dataclass(frozen=True)
class SemanticCandidate:
    agent_id: str
    cosine_similarity: float
    record: dict


SQL_SEMANTIC_TOP_K = """
WITH query_vector AS (
    SELECT CAST(:query_embedding AS vector) AS embedding
), ranked AS (
    SELECT e.agent_id,
           1 - (e.embedding <=> query_vector.embedding) AS cosine_similarity
    FROM agent_registry.agent_embeddings AS e
    CROSS JOIN query_vector
    WHERE e.embedding_model_id = :embedding_model_id
      AND e.embedding_status = 'ready'
    ORDER BY e.embedding <=> query_vector.embedding
    LIMIT CAST(:limit AS integer)
)
SELECT ranked.agent_id, ranked.cosine_similarity
FROM ranked
ORDER BY ranked.cosine_similarity DESC, ranked.agent_id ASC
"""


def execute(client, args, sql: str, parameters=None):
    return client.execute_statement(
        resourceArn=args.resource_arn,
        secretArn=args.secret_arn,
        database=args.database,
        sql=sql,
        parameters=parameters or [],
    )


def field_value(field: dict):
    """Extract the one scalar type RDS Data API returned."""
    for key in ("stringValue", "doubleValue", "longValue", "booleanValue"):
        if key in field:
            return field[key]
    if field.get("isNull"):
        return None
    raise ValueError(f"Unsupported RDS Data API field: {field}")


def semantic_top_k(client, args, query_embedding: list[float], records: list[dict], limit: int = 5) -> list[SemanticCandidate]:
    """Return Aurora-ranked candidates with records loaded from the canonical catalog."""
    if limit < 1:
        raise ValueError("limit must be positive")
    vector = normalize(query_embedding)
    response = execute(
        client,
        args,
        SQL_SEMANTIC_TOP_K,
        [
            text_parameter("query_embedding", vector_literal(vector)),
            text_parameter("embedding_model_id", args.embedding_model),
            text_parameter("limit", limit),
        ],
    )
    records_by_id = {record['identity']['id']: record for record in records}
    candidates = []
    for row in response.get("records", []):
        agent_id = field_value(row[0])
        if agent_id not in records_by_id:
            raise ValueError(f'Aurora returned agent missing from catalog: {agent_id}')
        candidates.append(
            SemanticCandidate(
                agent_id=agent_id,
                cosine_similarity=float(field_value(row[1])),
                record=records_by_id[agent_id],
            )
        )
    return candidates


def embed_query(client, model_id: str, query: str) -> list[float]:
    response = client.invoke_model(
        modelId=model_id,
        contentType="application/json",
        accept="application/json",
        body=json.dumps({"inputText": query, "normalize": True}),
    )
    return normalize(json.loads(response["body"].read())["embedding"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resource-arn", required=True)
    parser.add_argument("--secret-arn", required=True)
    parser.add_argument("--database", default="postgres")
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--query", required=True)
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--embedding-model", default=EMBEDDING_MODEL)
    parser.add_argument("--profile", default=None)
    parser.add_argument("--region", default="us-east-2")
    args = parser.parse_args()
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    vector = embed_query(session.client("bedrock-runtime"), args.embedding_model, args.query)
    candidates = semantic_top_k(session.client("rds-data"), args, vector, load_catalog(args.catalog), args.limit)
    print(json.dumps([
        {"rank": position, "agent_id": item.agent_id,
         "cosine_similarity": item.cosine_similarity,
         "description": item.record["discovery"]["description"]}
        for position, item in enumerate(candidates, 1)
    ], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
