# Normalized registry target schema

`004_refine_normalized_schema.sql` adds normalized master and junction tables.
`005_remove_duplicated_operational_jsonb.sql` then removes the duplicated
runtime JSONB columns after parity validation. Migration `006` removes
`agents.raw_record`; `agent_versions.raw_record` remains the immutable audit
and rollback snapshot.

```mermaid
erDiagram
  AGENTS ||--o{ AGENT_SKILL_LINKS : has
  SKILLS ||--o{ AGENT_SKILL_LINKS : assigned
  AGENTS ||--o{ AGENT_EXAMPLE_QUERIES : has
  AGENTS ||--o{ AGENT_ROLE_ASSIGNMENTS : allows
  ROLES ||--o{ AGENT_ROLE_ASSIGNMENTS : assigned
  AGENT_CAPABILITIES ||--o{ AGENT_CAPABILITY_ACTIONS : supports
  ACTIONS ||--o{ AGENT_CAPABILITY_ACTIONS : classifies
  AGENT_POLICY_STATEMENTS ||--o{ POLICY_STATEMENT_ROLES : grants
  ROLES ||--o{ POLICY_STATEMENT_ROLES : principal
  AGENT_POLICY_STATEMENTS ||--o{ POLICY_STATEMENT_ACTIONS : controls
  POLICY_ACTIONS ||--o{ POLICY_STATEMENT_ACTIONS : action
  AGENT_POLICY_STATEMENTS ||--o{ POLICY_STATEMENT_RESOURCES : controls
  RESOURCES ||--o{ POLICY_STATEMENT_RESOURCES : resource
  AGENT_POLICY_STATEMENTS ||--o{ POLICY_CONDITIONS : requires
```

The junction tables implement the many-to-many relationships. For example,
one skill can belong to many agents and one agent can have many skills.
