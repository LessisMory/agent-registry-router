# Database: Aurora PostgreSQL + pgvector

The Git-managed catalog in `registry/records/` is the source of truth for authoring and review. Aurora is the
runtime store: it keeps immutable version history, a normalized relational projection of every record, Titan
embeddings, and serves policy-filtered retrieval through `router/retrieval/aurora.py`.

Operational instructions (migrations, import, embedding sync, verification): [`db/README.md`](../db/README.md).
Full table reference and ER diagram: [`db/schema/current_aurora_schema.md`](../db/schema/current_aurora_schema.md).

## Data model

```
agents ─┬─ agent_versions          immutable raw_record snapshots, keyed by record SHA-256
        ├─ agent_embeddings        Titan V2 vectors (pgvector) + the exact text that was embedded
        ├─ agent_skill_links ── skills
        ├─ agent_example_queries
        ├─ agent_role_assignments ── roles
        ├─ agent_capabilities ── agent_capability_actions ── actions
        ├─ agent_scopes
        ├─ agent_execution_identities
        └─ agent_policy_statements ─┬─ policy_statement_roles ── roles
                                    ├─ policy_statement_actions ── policy_actions
                                    ├─ policy_statement_resources ── resources
                                    └─ policy_conditions
```

21 tables in schema `agent_registry`, built by migrations `001`–`007`.

## Design decisions

| Decision | Reason |
| :--- | :--- |
| **Immutable versions.** `agent_versions.raw_record` is never updated; a changed record adds a row. | Audit: any past routing decision can be tied to the exact record text it used. |
| **Policies normalized into rows.** Statements, roles, actions, resources and conditions are separate tables. | Authorization becomes a SQL predicate, so unauthorized agents are excluded *before* ranking and never leave the database. |
| **Fail-closed conditions.** A policy condition the SQL cannot evaluate makes its Allow statement inapplicable. | An unrecognized condition must never widen access. |
| **Embeddings carry their source text and model ID.** | Re-embedding happens only when the text or model changes; stale vectors are never mixed with fresh ones. |
| **Exact pgvector scan, no HNSW index.** | At ~50 agents an exact scan is fast and deterministic. Approximate indexing is on the roadmap for larger catalogs. |
| **RDS Data API.** | No VPC networking or connection pooling needed from the router; IAM and Secrets Manager govern access. |
| **Incremental, idempotent tooling.** Import and embedding sync skip unchanged records; the relational sync rebuilds each agent's projection from its source JSON and can resume with `--offset/--limit`. | Safe to re-run after every catalog change. |

## Runtime query

`AuroraRetrievalBackend` (in `router/retrieval/aurora_backend.py`) issues one statement per method. All share an
`authorized_agents` CTE that keeps only published agents with ready embeddings whose invocation policy allows the
caller (Allow match, no Deny match, all conditions satisfied). On top of it:

* **keyword:** BM25 computed in SQL over the same `search_text` used for embeddings, with corpus statistics over
  all published agents so scores do not depend on who is asking;
* **semantic:** pgvector cosine distance against the query embedding;
* **hybrid:** both ranks fused with RRF;
* **rerank:** the hybrid Top-5 is passed to the shared LLM reranker.

## Parity with the in-memory implementation

Before Aurora served live traffic, its results were compared with the in-memory retriever on the benchmark:

| Check (195 queries, 46 agents) | Result |
| :--- | :--- |
| Identical semantic Top-5 lists | 195 / 195 |
| Identical hybrid Top-5 lists | 195 / 195 |
| Identical final selections | 195 / 195 |
| Max absolute difference between stored and live vectors | 7.4 × 10⁻⁹ |
| Ranking latency, mean (in-memory vs. pgvector) | 5.6 ms vs. 64.6 ms |

Reports: [`evaluation/aurora-parity/`](../evaluation/aurora-parity/).
