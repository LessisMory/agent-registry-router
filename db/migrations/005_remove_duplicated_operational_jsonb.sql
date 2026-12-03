-- Runtime collections have been materialized into normalized master and
-- junction tables by migration 004 and sync_v3_relations.py. Immutable
-- raw_record snapshots remain the audit and rollback source.

DROP INDEX IF EXISTS agent_registry.agent_capabilities_actions_idx;

ALTER TABLE agent_registry.agents
    DROP COLUMN IF EXISTS skills,
    DROP COLUMN IF EXISTS example_queries,
    DROP COLUMN IF EXISTS roles,
    DROP COLUMN IF EXISTS capabilities,
    DROP COLUMN IF EXISTS constraints,
    DROP COLUMN IF EXISTS constraints_structured;

ALTER TABLE agent_registry.agent_capabilities
    DROP COLUMN IF EXISTS actions;

ALTER TABLE agent_registry.agent_policy_statements
    DROP COLUMN IF EXISTS conditions;
