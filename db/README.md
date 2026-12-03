# Agent registry database

This directory contains the Aurora PostgreSQL schema and utilities for the
persistent agent registry. The Git-managed `registry/records/` catalog is the
current source of truth; Aurora keeps immutable `agent_versions` snapshots and
materializes the fields that need relational queries.

## Prerequisites

The Aurora PostgreSQL cluster must have the RDS Data API enabled and its master
credential stored in AWS Secrets Manager. Use a named AWS profile with
permission to call `rds-data:ExecuteStatement` and read the referenced secret.

## Apply the schema

```sh
python db/apply_migrations.py \
  --resource-arn 'YOUR_CLUSTER_ARN' \
  --secret-arn 'YOUR_SECRET_ARN' \
  --database postgres \
  --profile <your-sso-profile> \
  --region us-east-2
```

## Import the catalog

```sh
python db/import_catalog.py \
  --resource-arn 'YOUR_CLUSTER_ARN' \
  --secret-arn 'YOUR_SECRET_ARN' \
  --database postgres \
  --profile <your-sso-profile> \
  --region us-east-2
```

The importer defaults to `registry/records/`, the production v3 catalog. It is
idempotent: unchanged records are left alone; changed records are updated and a
new immutable snapshot is recorded in `agent_versions`.

## Materialize the standardized v3 registry

Migrations `003` and `004` build the relational projections without removing
the `agents` root record or immutable `agent_versions` data. The current
normalized structure is:

```text
agents
 ├── agent_skill_links ── skills
 ├── agent_example_queries
 ├── agent_role_assignments ── roles
 ├── agent_capabilities ── agent_capability_actions ── actions
 ├── agent_scopes
 ├── agent_execution_identities
 └── agent_policy_statements
      ├── policy_statement_roles ── roles
      ├── policy_statement_actions ── policy_actions
      ├── policy_statement_resources ── resources
      └── policy_conditions
```

Apply migrations, import the canonical v3 JSON, then build the relational
projections. The adapter accepts only `schema_version: "3.0"` records and is
safe to re-run; each agent's child projection is rebuilt from its source JSON.

```sh
python db/apply_migrations.py ...
python db/import_catalog.py \
  --catalog registry/records ...
python db/sync_v3_relations.py \
  --catalog registry/records ...
```

The IAM-style entries are deliberately logical policies (`DtccRole`, `dtcc:`
resources) rather than deployed AWS IAM ARNs. They can later be joined to a
real IAM role/policy mapping without changing the v3 catalog or its history.

## Refined relational projections

Migration `004_refine_normalized_schema.sql` replaces nested operational
collections with lookup and junction tables. Migration `005` removes the
duplicated operational JSONB columns once the normalized projections pass
parity validation. Migration `006` adds the runtime full-text index; immutable
`agent_versions.raw_record` remains the history and audit source. The full
target relationship diagram is in
[`schema/normalized_registry_er_diagram.md`](schema/normalized_registry_er_diagram.md).

After importing a changed v3 catalog, run the materializer and then the
read-only parity check. `--offset` and `--limit` let a long sync resume in
small batches when needed.

```sh
python db/sync_v3_relations.py \
  --catalog registry/records ...
python db/verify_normalized_registry.py \
  --catalog registry/records ...
```

The verifier checks the v3 agent count and parity for skills, examples,
direct role assignments, capability actions, and policy actions/resources.

## Sync embeddings

Persist Titan vectors for the canonical retrieval text: agent ID, description,
skills, and example queries. Structured capabilities and constraints are
deliberately kept out of the vector text because they belong in LLM reranking,
not similarity ranking.

```sh
python db/sync_embeddings.py \
  --resource-arn 'YOUR_CLUSTER_ARN' \
  --secret-arn 'YOUR_SECRET_ARN' \
  --database postgres \
  --catalog registry/records \
  --profile <your-sso-profile> \
  --region us-east-2
```

The embedding sync is incremental. An embedding is regenerated only when its
canonical retrieval text or the embedding model ID changes.

## Runtime retrieval

Migration `006_add_runtime_retrieval.sql` creates the GIN full-text index over
the same `search_text` used for embeddings. The production router uses
`router/retrieval/aurora.py`: it filters published, executable, policy-authorized
agents in Aurora, runs keyword and pgvector semantic ranking there, fuses them
with RRF, and returns only the authorized Top-5 for LLM reranking. No request
path reads `registry/records/`.

Apply the migration, import/materialize records, and sync embeddings before
enabling runtime retrieval:

```sh
python db/apply_migrations.py ...
python db/import_catalog.py --catalog registry/records ...
python db/sync_v3_relations.py --catalog registry/records ...
python db/sync_embeddings.py --catalog registry/records ...
python db/verify_normalized_registry.py --catalog registry/records ...
```

`aurora_retrieval.py` remains a read-only semantic CLI for diagnostics. It sends a
query to Titan V2, then asks Aurora pgvector for exact cosine Top-K matches.

```sh
python db/aurora_retrieval.py \
  --resource-arn 'YOUR_CLUSTER_ARN' \
  --secret-arn 'YOUR_SECRET_ARN' \
  --query 'Retrieve today’s benchmark fixing rate' \
  --limit 5 \
  --profile <your-sso-profile> \
  --region us-east-2
```

At the current 46-agent scale this intentionally uses an exact pgvector scan,
not an approximate HNSW index. Parity with the in-memory semantic and hybrid
retrievers is documented in [`evaluation/aurora-parity/`](../evaluation/aurora-parity/).
