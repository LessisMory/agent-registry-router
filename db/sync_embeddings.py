"""Generate and persist Titan embeddings for a catalog already imported to Aurora."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import boto3

from import_catalog import DEFAULT_CATALOG, load_catalog, text_parameter


EMBEDDING_MODEL = "amazon.titan-embed-text-v2:0"


def searchable_text(record: dict) -> str:
    """Match v4's retrieval text exactly; structured fields remain rerank-only."""
    discovery = record["discovery"]
    fields = [
        record["identity"]["id"],
        discovery["description"],
        *discovery["skills"],
        *discovery.get("example_queries", []),
    ]
    return " ".join(fields).lower()


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize(vector: list[float]) -> list[float]:
    if not vector or any(not math.isfinite(value) for value in vector):
        raise ValueError("Embedding must be a nonempty finite vector")
    length = math.sqrt(sum(value * value for value in vector))
    if not length:
        raise ValueError("Embedding must have nonzero length")
    return [value / length for value in vector]


def vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(format(value, ".9g") for value in vector) + "]"


def execute(client, args, sql: str, parameters=None):
    return client.execute_statement(
        resourceArn=args.resource_arn,
        secretArn=args.secret_arn,
        database=args.database,
        sql=sql,
        parameters=parameters or [],
    )


def existing_embedding_hash(client, args, agent_id: str, model_id: str) -> str | None:
    response = execute(
        client,
        args,
        """
        SELECT search_text_sha256
        FROM agent_registry.agent_embeddings
        WHERE agent_id = :agent_id
          AND embedding_model_id = :embedding_model_id
          AND embedding_status = 'ready'
        """,
        [
            text_parameter("agent_id", agent_id),
            text_parameter("embedding_model_id", model_id),
        ],
    )
    rows = response.get("records", [])
    return rows[0][0]["stringValue"] if rows else None


UPSERT_EMBEDDING = """
INSERT INTO agent_registry.agent_embeddings (
    agent_id, embedding_model_id, embedding, embedding_dimension,
    search_text, search_text_sha256, embedding_status, embedded_at
) VALUES (
    :agent_id, :embedding_model_id, CAST(:embedding AS vector), CAST(:embedding_dimension AS integer),
    :search_text, :search_text_sha256, 'ready', CURRENT_TIMESTAMP
)
ON CONFLICT (agent_id, embedding_model_id) DO UPDATE SET
    embedding = EXCLUDED.embedding,
    embedding_dimension = EXCLUDED.embedding_dimension,
    search_text = EXCLUDED.search_text,
    search_text_sha256 = EXCLUDED.search_text_sha256,
    embedding_status = 'ready',
    embedded_at = CURRENT_TIMESTAMP
"""


def sync_records(data_client, bedrock_client, args, records: list[dict]) -> tuple[int, int]:
    updated = skipped = 0
    for position, record in enumerate(records, 1):
        agent_id = record["identity"]["id"]
        text = searchable_text(record)
        digest = sha256(text)
        if existing_embedding_hash(data_client, args, agent_id, args.embedding_model) == digest:
            skipped += 1
            continue
        response = bedrock_client.invoke_model(
            modelId=args.embedding_model,
            contentType="application/json",
            accept="application/json",
            body=json.dumps({"inputText": text, "normalize": True}),
        )
        vector = normalize(json.loads(response["body"].read())["embedding"])
        execute(
            data_client,
            args,
            UPSERT_EMBEDDING,
            [
                text_parameter("agent_id", agent_id),
                text_parameter("embedding_model_id", args.embedding_model),
                text_parameter("embedding", vector_literal(vector)),
                text_parameter("embedding_dimension", len(vector)),
                text_parameter("search_text", text),
                text_parameter("search_text_sha256", digest),
            ],
        )
        updated += 1
        print(f"embedded {position}/{len(records)}: {agent_id}", flush=True)
    return updated, skipped


def ready_count(data_client, args) -> int:
    response = execute(
        data_client,
        args,
        """
        SELECT COUNT(*)::text
        FROM agent_registry.agent_embeddings
        WHERE embedding_model_id = :embedding_model_id
          AND embedding_status = 'ready'
        """,
        [text_parameter("embedding_model_id", args.embedding_model)],
    )
    return int(response["records"][0][0]["stringValue"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resource-arn", required=True)
    parser.add_argument("--secret-arn", required=True)
    parser.add_argument("--database", default="postgres")
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--embedding-model", default=EMBEDDING_MODEL)
    parser.add_argument("--profile", default=None)
    parser.add_argument("--region", default="us-east-2")
    args = parser.parse_args()
    records = load_catalog(args.catalog)
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    updated, skipped = sync_records(
        session.client("rds-data"),
        session.client("bedrock-runtime"),
        args,
        records,
    )
    if ready_count(session.client("rds-data"), args) != len(records):
        raise RuntimeError("Ready embedding count does not match the supplied catalog")
    print(f"Embeddings verified: {len(records)} ready ({updated} generated, {skipped} unchanged).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
