-- registry/records is the current-record source of truth. Historical source
-- snapshots remain available in agent_versions.raw_record.
ALTER TABLE agent_registry.agents
    DROP COLUMN IF EXISTS raw_record;
