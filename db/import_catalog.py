"""Idempotently import the benchmark agent catalog into Aurora PostgreSQL."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import boto3


PROJECT_ROOT = Path(__file__).resolve().parents[1]
# The production v3 registry is the only default catalog. Callers can still
# explicitly supply a fixture directory for isolated tests.
DEFAULT_CATALOG = PROJECT_ROOT / "registry" / "records"


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def record_hash(record: dict) -> str:
    return hashlib.sha256(canonical_json(record).encode("utf-8")).hexdigest()


def load_catalog(directory: Path) -> list[dict]:
    records = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(directory.glob("*.json"))]
    ids = [record.get("identity", {}).get("id") for record in records]
    if not records or None in ids or len(ids) != len(set(ids)):
        raise ValueError("Catalog must contain records with unique identity.id values")
    return records


def text_parameter(name: str, value: object) -> dict:
    return {"name": name, "value": {"stringValue": str(value)}}


def execute(client, args, sql: str, parameters=None):
    return client.execute_statement(
        resourceArn=args.resource_arn,
        secretArn=args.secret_arn,
        database=args.database,
        sql=sql,
        parameters=parameters or [],
    )


def existing_hash(client, args, agent_id: str) -> str | None:
    response = execute(
        client,
        args,
        "SELECT record_sha256 FROM agent_registry.agents WHERE agent_id = :agent_id",
        [text_parameter("agent_id", agent_id)],
    )
    rows = response.get("records", [])
    return rows[0][0]["stringValue"] if rows else None


UPSERT = """
INSERT INTO agent_registry.agents (
    agent_id, version, owner, description, lifecycle_status, review_date,
    data_class, binding, export_config, input_requirements, output_format, schema_version,
    record_sha256
) VALUES (
    :agent_id, :version, :owner, :description, :lifecycle_status, NULLIF(:review_date, '')::date,
    NULLIF(:data_class, ''), CAST(:binding AS jsonb), CAST(:export_config AS jsonb),
    NULLIF(:input_requirements, ''), NULLIF(:output_format, ''), :schema_version,
    :record_sha256
)
ON CONFLICT (agent_id) DO UPDATE SET
    version = EXCLUDED.version,
    owner = EXCLUDED.owner,
    description = EXCLUDED.description,
    lifecycle_status = EXCLUDED.lifecycle_status,
    review_date = EXCLUDED.review_date,
    data_class = EXCLUDED.data_class,
    binding = EXCLUDED.binding,
    export_config = EXCLUDED.export_config,
    input_requirements = EXCLUDED.input_requirements,
    output_format = EXCLUDED.output_format,
    schema_version = EXCLUDED.schema_version,
    record_sha256 = EXCLUDED.record_sha256,
    updated_at = CURRENT_TIMESTAMP
"""


def upsert_parameters(record: dict) -> list[dict]:
    identity = record["identity"]
    discovery = record["discovery"]
    lifecycle = record["lifecycle"]
    access = record["access"]
    return [
        text_parameter("agent_id", identity["id"]),
        text_parameter("version", identity["version"]),
        text_parameter("owner", identity["owner"]),
        text_parameter("description", discovery["description"]),
        text_parameter("lifecycle_status", lifecycle["status"]),
        text_parameter("review_date", lifecycle.get("review_date") or ""),
        text_parameter("data_class", access.get("data_class") or ""),
        text_parameter("binding", canonical_json(record["binding"])),
        text_parameter("export_config", canonical_json(record["export"])),
        text_parameter("input_requirements", discovery.get("input_requirements") or ""),
        text_parameter("output_format", discovery.get("output_format") or ""),
        text_parameter("schema_version", record.get("schema_version", "1.0")),
        text_parameter("record_sha256", record_hash(record)),
    ]


def import_records(client, args, records: list[dict]) -> tuple[int, int]:
    inserted_or_updated = 0
    unchanged = 0
    for record in records:
        agent_id = record["identity"]["id"]
        digest = record_hash(record)
        if existing_hash(client, args, agent_id) == digest:
            unchanged += 1
            continue
        execute(client, args, UPSERT, upsert_parameters(record))
        execute(
            client,
            args,
            """
            INSERT INTO agent_registry.agent_versions (agent_id, catalog_version, record_sha256, raw_record)
            VALUES (:agent_id, :catalog_version, :record_sha256, CAST(:raw_record AS jsonb))
            ON CONFLICT (agent_id, record_sha256) DO NOTHING
            """,
            [
                text_parameter("agent_id", agent_id),
                text_parameter("catalog_version", record["identity"]["version"]),
                text_parameter("record_sha256", digest),
                text_parameter("raw_record", canonical_json(record)),
            ],
        )
        inserted_or_updated += 1
    return inserted_or_updated, unchanged


def database_ids(client, args) -> list[str]:
    response = execute(client, args, "SELECT agent_id FROM agent_registry.agents ORDER BY agent_id")
    return [row[0]["stringValue"] for row in response.get("records", [])]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resource-arn", required=True)
    parser.add_argument("--secret-arn", required=True)
    parser.add_argument("--database", default="postgres")
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--profile", default=None)
    parser.add_argument("--region", default="us-east-2")
    args = parser.parse_args()
    records = load_catalog(args.catalog)
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    client = session.client("rds-data")
    changed, unchanged = import_records(client, args, records)
    expected_ids = sorted(record["identity"]["id"] for record in records)
    actual_ids = database_ids(client, args)
    if actual_ids != expected_ids:
        raise RuntimeError("Database agent IDs do not match the supplied catalog")
    print(f"Catalog verified: {len(actual_ids)} agents ({changed} inserted/updated, {unchanged} unchanged).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
