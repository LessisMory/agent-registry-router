# Current Aurora registry schema

Schema: `agent_registry`; migrations `001`–`007`; current catalog: 50 v3 agents.
There are **21 current tables**: 1 migration ledger, 3 agent-root tables, 10
registry/discovery tables, and 7 authorization-policy tables.

![Current Aurora schema diagram](aurora_schema_diagram.svg)

```mermaid
erDiagram
  AGENTS ||--o{ AGENT_VERSIONS : snapshots
  AGENTS ||--o{ AGENT_EMBEDDINGS : vectors
  AGENT_VERSIONS o|--o{ AGENT_EMBEDDINGS : source_snapshot
  AGENTS ||--o{ AGENT_SKILL_LINKS : has
  SKILLS ||--o{ AGENT_SKILL_LINKS : shared_by
  AGENTS ||--o{ AGENT_EXAMPLE_QUERIES : has
  AGENTS ||--o{ AGENT_ROLE_ASSIGNMENTS : permits
  ROLES ||--o{ AGENT_ROLE_ASSIGNMENTS : assigned
  AGENTS ||--o{ AGENT_CAPABILITIES : declares
  AGENT_CAPABILITIES ||--o{ AGENT_CAPABILITY_ACTIONS : has
  ACTIONS ||--o{ AGENT_CAPABILITY_ACTIONS : classifies
  AGENTS ||--o{ AGENT_SCOPES : has
  AGENTS ||--o| AGENT_EXECUTION_IDENTITIES : runs_as
  AGENTS ||--o{ AGENT_POLICY_STATEMENTS : owns
  AGENT_POLICY_STATEMENTS ||--o{ POLICY_STATEMENT_ROLES : grants_to
  ROLES ||--o{ POLICY_STATEMENT_ROLES : principal
  AGENT_POLICY_STATEMENTS ||--o{ POLICY_STATEMENT_ACTIONS : permits
  POLICY_ACTIONS ||--o{ POLICY_STATEMENT_ACTIONS : action
  AGENT_POLICY_STATEMENTS ||--o{ POLICY_STATEMENT_RESOURCES : targets
  RESOURCES ||--o{ POLICY_STATEMENT_RESOURCES : resource
  AGENT_POLICY_STATEMENTS ||--o{ POLICY_CONDITIONS : requires
```

## Tables

### `schema_migrations`

| Field | Type | Key / meaning |
|---|---|---|
| `filename` | text | **PK**; migration filename |
| `applied_at` | timestamptz | application timestamp |

### `agents` — root registry record

| Field | Type | Key / meaning |
|---|---|---|
| `agent_id` | text | **PK**; stable registry ID |
| `version` | text | record version |
| `owner` | text | owning team/domain |
| `description` | text | primary retrieval description |
| `lifecycle_status` | text | lifecycle state; indexed |
| `review_date` | date | optional review date |
| `data_class` | text | classification for policy checks |
| `binding` | jsonb | runtime binding configuration; not normalized yet |
| `export_config` | jsonb | export/dependency configuration; not normalized yet |
| `input_requirements` | text | input contract |
| `output_format` | text | output contract |
| `schema_version` | text | currently `3.0` |
| `record_sha256` | char(64) | canonical record hash |
| `created_at` | timestamptz | created time |
| `updated_at` | timestamptz | latest import time |

All agent-specific tables reference `agents.agent_id`.

### `agent_versions` — immutable history

| Field | Type | Key / meaning |
|---|---|---|
| `snapshot_id` | bigserial | **PK** |
| `agent_id` | text | **FK** → `agents.agent_id` |
| `catalog_version` | text | source version |
| `record_sha256` | char(64) | snapshot hash |
| `raw_record` | jsonb | historical complete source record |
| `recorded_at` | timestamptz | snapshot time |

Unique: (`agent_id`, `record_sha256`). One agent has many snapshots.

### `agent_embeddings` — pgvector retrieval data

| Field | Type | Key / meaning |
|---|---|---|
| `agent_id` | text | **PK part**, **FK** → `agents.agent_id` |
| `embedding_model_id` | text | **PK part**; model identifier |
| `embedding` | vector | pgvector value |
| `embedding_dimension` | integer | vector dimension |
| `search_text` | text | text embedded for retrieval |
| `search_text_sha256` | char(64) | text change hash |
| `embedding_status` | text | e.g. `ready`; indexed |
| `embedded_at` | timestamptz | generation time |
| `snapshot_id` | bigint | optional **FK** → `agent_versions.snapshot_id` |

### `skills` and `agent_skill_links`

| Table | Field | Type | Key / meaning |
|---|---|---|---|
| `skills` | `skill_id` | bigserial | **PK** |
| `skills` | `skill_name` | text | unique shared skill name |
| `agent_skill_links` | `agent_id` | text | **PK part**, **FK** → `agents`, cascade |
| `agent_skill_links` | `skill_id` | bigint | **PK part**, **FK** → `skills` |
| `agent_skill_links` | `position` | smallint | source order; unique per agent |

This is the agent↔skill many-to-many relationship.

### `agent_example_queries`

| Field | Type | Key / meaning |
|---|---|---|
| `example_query_id` | bigserial | **PK** |
| `agent_id` | text | **FK** → `agents`, cascade |
| `position` | smallint | source order |
| `query_text` | text | example user query |

Unique: (`agent_id`, `position`) and (`agent_id`, `query_text`).

### `roles` and `agent_role_assignments`

| Table | Field | Type | Key / meaning |
|---|---|---|---|
| `roles` | `role_id` | bigserial | **PK** |
| `roles` | `role_name` | text | unique logical caller role |
| `agent_role_assignments` | `agent_id` | text | **PK part**, **FK** → `agents`, cascade |
| `agent_role_assignments` | `role_id` | bigint | **PK part**, **FK** → `roles` |

This is the direct agent↔caller-role many-to-many relationship.

### `agent_capabilities`, `actions`, and `agent_capability_actions`

| Table | Field | Type | Key / meaning |
|---|---|---|---|
| `agent_capabilities` | `agent_id` | text | **PK part**, **FK** → `agents`, cascade |
| `agent_capabilities` | `capability_id` | text | **PK part**; record-local ID |
| `agent_capabilities` | `statement` | text | capability prose |
| `agent_capabilities` | `kind` | text | capability type |
| `agent_capabilities` | `object_text` | text | business object |
| `agent_capabilities` | `conflict` | text | optional exclusion |
| `actions` | `action_id` | bigserial | **PK** |
| `actions` | `action_name` | text | unique action label |
| `agent_capability_actions` | `agent_id` | text | **PK part**, composite **FK** → capability |
| `agent_capability_actions` | `capability_id` | text | **PK part**, composite **FK** → capability |
| `agent_capability_actions` | `action_id` | bigint | **PK part**, **FK** → `actions` |

The composite capability FK cascades on delete. This is capability↔action
many-to-many; the old `actions JSONB` column is deleted.

### `agent_scopes` and `agent_execution_identities`

| Table | Field | Type | Key / meaning |
|---|---|---|---|
| `agent_scopes` | `agent_id` | text | **PK part**, **FK** → `agents`, cascade |
| `agent_scopes` | `scope_type` | text | **PK part**; `time` or `covers` |
| `agent_scopes` | `position` | smallint | **PK part**; source order |
| `agent_scopes` | `value` | text | scope value |
| `agent_execution_identities` | `agent_id` | text | **PK**, **FK** → `agents`, cascade |
| `agent_execution_identities` | `identity_type` | text | identity type |
| `agent_execution_identities` | `mode` | text | execution mode |
| `agent_execution_identities` | `principal_ref` | text | logical principal reference |
| `agent_execution_identities` | `owner` | text | identity owner |
| `agent_execution_identities` | `credentials_notice` | text | non-secret credential notice |

Scopes are one-to-many; execution identity is one-to-zero-or-one.

### `agent_policy_statements`

| Field | Type | Key / meaning |
|---|---|---|
| `policy_statement_id` | bigserial | **PK** |
| `agent_id` | text | **FK** → `agents`, cascade |
| `policy_type` | text | `invocation` or `permissions` |
| `sid` | text | source statement ID |
| `effect` | text | `Allow` or `Deny` |

Unique: (`agent_id`, `policy_type`, `sid`). The former conditions JSONB is
replaced by `policy_conditions`.

### Policy master tables and junctions

| Table | Field | Type | Key / meaning |
|---|---|---|---|
| `policy_statement_roles` | `policy_statement_id` | bigint | **PK part**, **FK** → statement, cascade |
| `policy_statement_roles` | `role_id` | bigint | **PK part**, **FK** → `roles` |
| `policy_actions` | `policy_action_id` | bigserial | **PK** |
| `policy_actions` | `action_pattern` | text | unique IAM-style action pattern |
| `policy_statement_actions` | `policy_statement_id` | bigint | **PK part**, **FK** → statement, cascade |
| `policy_statement_actions` | `policy_action_id` | bigint | **PK part**, **FK** → `policy_actions` |
| `resources` | `resource_id` | bigserial | **PK** |
| `resources` | `resource_pattern` | text | unique logical resource pattern |
| `policy_statement_resources` | `policy_statement_id` | bigint | **PK part**, **FK** → statement, cascade |
| `policy_statement_resources` | `resource_id` | bigint | **PK part**, **FK** → `resources` |
| `policy_conditions` | `condition_id` | bigserial | **PK** |
| `policy_conditions` | `policy_statement_id` | bigint | **FK** → statement, cascade |
| `policy_conditions` | `operator` | text | e.g. `StringEquals` |
| `policy_conditions` | `condition_key` | text | e.g. `dtcc:DataClass` |
| `policy_conditions` | `expected_value` | text | required value |

`policy_conditions` is unique on (`policy_statement_id`, `operator`,
`condition_key`, `expected_value`). Policy statement↔role/action/resource are
all many-to-many junction relationships.

## Removed legacy compatibility tables

Migration `007` removes the former `agent_skills`, `agent_invocation_roles`,
and `agent_permissions` tables. They were temporary migration-003 compatibility
projections; their normalized replacements are `skills` +
`agent_skill_links`, `roles` + `policy_statement_roles`, and the policy
action/resource master-plus-junction tables respectively. No current importer,
synchronizer, router, retrieval, or authorization code reads or writes them.

## Important JSONB status

- Retained: `agent_versions.raw_record` for audit and historical versioning.
- Removed by migration `006`: `agents.raw_record`; the Git-managed
  `registry/records/` catalog is the current-record source of truth.
- Temporarily retained but not normalized yet: `agents.binding`,
  `agents.export_config`.
- Deleted by migration `005`: `agents.skills`, `agents.example_queries`,
  `agents.roles`, `agents.capabilities`, `agents.constraints`,
  `agents.constraints_structured`, `agent_capabilities.actions`, and
  `agent_policy_statements.conditions`.

## Runtime paths

- Semantic retrieval: `agent_embeddings` → `agents` after pgvector ranking.
- Skill lookup: `agents` → `agent_skill_links` → `skills`.
- Caller access: `agents` → `agent_role_assignments` → `roles`.
- Authorization: policy statements plus their role/action/resource/condition
  tables; evaluate explicit `Deny` before `Allow`.
