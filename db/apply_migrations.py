"""Apply ordered SQL migrations to Aurora PostgreSQL through the RDS Data API."""

from __future__ import annotations

import argparse
from pathlib import Path

import boto3


MIGRATIONS = Path(__file__).with_name("migrations")


def split_statements(sql: str) -> list[str]:
    """Return the simple DDL statements used by this project's migrations."""
    return [statement.strip() for statement in sql.split(";") if statement.strip()]


def parameter(name: str, value: str) -> dict:
    return {"name": name, "value": {"stringValue": value}}


def execute(client, resource_arn: str, secret_arn: str, database: str, sql: str, parameters=None):
    return client.execute_statement(
        resourceArn=resource_arn,
        secretArn=secret_arn,
        database=database,
        sql=sql,
        parameters=parameters or [],
    )


def applied_migrations(client, resource_arn: str, secret_arn: str, database: str) -> set[str]:
    try:
        response = execute(
            client,
            resource_arn,
            secret_arn,
            database,
            "SELECT filename FROM agent_registry.schema_migrations",
        )
    except client.exceptions.DatabaseErrorException as exc:
        if "schema_migrations" not in str(exc):
            raise
        return set()
    return {row[0]["stringValue"] for row in response.get("records", [])}


def apply_all(client, resource_arn: str, secret_arn: str, database: str, migrations: Path = MIGRATIONS) -> list[str]:
    applied = applied_migrations(client, resource_arn, secret_arn, database)
    completed = []
    for path in sorted(migrations.glob("*.sql")):
        if path.name in applied:
            continue
        for statement in split_statements(path.read_text(encoding="utf-8")):
            execute(client, resource_arn, secret_arn, database, statement)
        execute(
            client,
            resource_arn,
            secret_arn,
            database,
            "INSERT INTO agent_registry.schema_migrations (filename) VALUES (:filename)",
            [parameter("filename", path.name)],
        )
        completed.append(path.name)
    return completed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resource-arn", required=True)
    parser.add_argument("--secret-arn", required=True)
    parser.add_argument("--database", default="postgres")
    parser.add_argument("--profile", default=None)
    parser.add_argument("--region", default="us-east-2")
    args = parser.parse_args()
    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    completed = apply_all(
        session.client("rds-data"), args.resource_arn, args.secret_arn, args.database
    )
    print("Applied: " + ", ".join(completed) if completed else "Schema is already current.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
