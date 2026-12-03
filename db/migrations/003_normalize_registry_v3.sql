-- Normalize the v3 canonical registry while retaining agents.raw_record and
-- agent_versions as immutable audit snapshots.

ALTER TABLE agent_registry.agents
    ADD COLUMN IF NOT EXISTS schema_version TEXT NOT NULL DEFAULT '1.0';

ALTER TABLE agent_registry.agent_embeddings
    ADD COLUMN IF NOT EXISTS snapshot_id BIGINT REFERENCES agent_registry.agent_versions (snapshot_id);

CREATE TABLE IF NOT EXISTS agent_registry.agent_skills (
    agent_id TEXT NOT NULL REFERENCES agent_registry.agents (agent_id) ON DELETE CASCADE,
    position SMALLINT NOT NULL,
    skill TEXT NOT NULL,
    PRIMARY KEY (agent_id, position),
    UNIQUE (agent_id, skill)
);

CREATE TABLE IF NOT EXISTS agent_registry.agent_capabilities (
    agent_id TEXT NOT NULL REFERENCES agent_registry.agents (agent_id) ON DELETE CASCADE,
    capability_id TEXT NOT NULL,
    statement TEXT NOT NULL,
    kind TEXT NOT NULL,
    actions JSONB NOT NULL DEFAULT '[]'::jsonb,
    object_text TEXT NOT NULL,
    conflict TEXT,
    PRIMARY KEY (agent_id, capability_id)
);

CREATE TABLE IF NOT EXISTS agent_registry.agent_scopes (
    agent_id TEXT NOT NULL REFERENCES agent_registry.agents (agent_id) ON DELETE CASCADE,
    scope_type TEXT NOT NULL CHECK (scope_type IN ('time', 'covers')),
    position SMALLINT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (agent_id, scope_type, position)
);

CREATE TABLE IF NOT EXISTS agent_registry.agent_execution_identities (
    agent_id TEXT PRIMARY KEY REFERENCES agent_registry.agents (agent_id) ON DELETE CASCADE,
    identity_type TEXT NOT NULL,
    mode TEXT NOT NULL,
    principal_ref TEXT NOT NULL,
    owner TEXT NOT NULL,
    credentials_notice TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_registry.agent_policy_statements (
    policy_statement_id BIGSERIAL PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agent_registry.agents (agent_id) ON DELETE CASCADE,
    policy_type TEXT NOT NULL CHECK (policy_type IN ('invocation', 'permissions')),
    sid TEXT NOT NULL,
    effect TEXT NOT NULL CHECK (effect IN ('Allow', 'Deny')),
    conditions JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (agent_id, policy_type, sid)
);

CREATE TABLE IF NOT EXISTS agent_registry.agent_invocation_roles (
    policy_statement_id BIGINT NOT NULL REFERENCES agent_registry.agent_policy_statements (policy_statement_id) ON DELETE CASCADE,
    role_name TEXT NOT NULL,
    PRIMARY KEY (policy_statement_id, role_name)
);

CREATE TABLE IF NOT EXISTS agent_registry.agent_permissions (
    policy_statement_id BIGINT NOT NULL REFERENCES agent_registry.agent_policy_statements (policy_statement_id) ON DELETE CASCADE,
    action_pattern TEXT NOT NULL,
    resource_pattern TEXT NOT NULL,
    PRIMARY KEY (policy_statement_id, action_pattern, resource_pattern)
);

CREATE INDEX IF NOT EXISTS agent_skills_skill_idx ON agent_registry.agent_skills (skill);
CREATE INDEX IF NOT EXISTS agent_capabilities_actions_idx ON agent_registry.agent_capabilities USING GIN (actions);
CREATE INDEX IF NOT EXISTS agent_permissions_action_idx ON agent_registry.agent_permissions (action_pattern);
CREATE INDEX IF NOT EXISTS agent_embeddings_snapshot_idx ON agent_registry.agent_embeddings (snapshot_id);
