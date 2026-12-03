-- Fully normalized operational projections. Existing JSONB columns remain
-- temporarily as migration/audit sources, and a later migration removes only the
-- duplicated operational columns after importer and parity validation.

CREATE TABLE IF NOT EXISTS agent_registry.skills (
    skill_id BIGSERIAL PRIMARY KEY,
    skill_name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS agent_registry.agent_skill_links (
    agent_id TEXT NOT NULL REFERENCES agent_registry.agents(agent_id) ON DELETE CASCADE,
    skill_id BIGINT NOT NULL REFERENCES agent_registry.skills(skill_id),
    position SMALLINT NOT NULL,
    PRIMARY KEY (agent_id, skill_id),
    UNIQUE (agent_id, position)
);

CREATE TABLE IF NOT EXISTS agent_registry.agent_example_queries (
    example_query_id BIGSERIAL PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agent_registry.agents(agent_id) ON DELETE CASCADE,
    position SMALLINT NOT NULL,
    query_text TEXT NOT NULL,
    UNIQUE (agent_id, position),
    UNIQUE (agent_id, query_text)
);

CREATE TABLE IF NOT EXISTS agent_registry.roles (
    role_id BIGSERIAL PRIMARY KEY,
    role_name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS agent_registry.agent_role_assignments (
    agent_id TEXT NOT NULL REFERENCES agent_registry.agents(agent_id) ON DELETE CASCADE,
    role_id BIGINT NOT NULL REFERENCES agent_registry.roles(role_id),
    PRIMARY KEY (agent_id, role_id)
);

CREATE TABLE IF NOT EXISTS agent_registry.actions (
    action_id BIGSERIAL PRIMARY KEY,
    action_name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS agent_registry.agent_capability_actions (
    agent_id TEXT NOT NULL,
    capability_id TEXT NOT NULL,
    action_id BIGINT NOT NULL REFERENCES agent_registry.actions(action_id),
    PRIMARY KEY (agent_id, capability_id, action_id),
    FOREIGN KEY (agent_id, capability_id)
        REFERENCES agent_registry.agent_capabilities(agent_id, capability_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS agent_registry.resources (
    resource_id BIGSERIAL PRIMARY KEY,
    resource_pattern TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS agent_registry.policy_statement_roles (
    policy_statement_id BIGINT NOT NULL REFERENCES agent_registry.agent_policy_statements(policy_statement_id) ON DELETE CASCADE,
    role_id BIGINT NOT NULL REFERENCES agent_registry.roles(role_id),
    PRIMARY KEY (policy_statement_id, role_id)
);

CREATE TABLE IF NOT EXISTS agent_registry.policy_actions (
    policy_action_id BIGSERIAL PRIMARY KEY,
    action_pattern TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS agent_registry.policy_statement_actions (
    policy_statement_id BIGINT NOT NULL REFERENCES agent_registry.agent_policy_statements(policy_statement_id) ON DELETE CASCADE,
    policy_action_id BIGINT NOT NULL REFERENCES agent_registry.policy_actions(policy_action_id),
    PRIMARY KEY (policy_statement_id, policy_action_id)
);

CREATE TABLE IF NOT EXISTS agent_registry.policy_statement_resources (
    policy_statement_id BIGINT NOT NULL REFERENCES agent_registry.agent_policy_statements(policy_statement_id) ON DELETE CASCADE,
    resource_id BIGINT NOT NULL REFERENCES agent_registry.resources(resource_id),
    PRIMARY KEY (policy_statement_id, resource_id)
);

CREATE TABLE IF NOT EXISTS agent_registry.policy_conditions (
    condition_id BIGSERIAL PRIMARY KEY,
    policy_statement_id BIGINT NOT NULL REFERENCES agent_registry.agent_policy_statements(policy_statement_id) ON DELETE CASCADE,
    operator TEXT NOT NULL,
    condition_key TEXT NOT NULL,
    expected_value TEXT NOT NULL,
    UNIQUE (policy_statement_id, operator, condition_key, expected_value)
);

-- Backfill skills, examples, roles, structured capability actions, policies,
-- and StringEquals conditions from the v3 projections already in Aurora.
INSERT INTO agent_registry.skills (skill_name)
SELECT DISTINCT skill FROM agent_registry.agent_skills ON CONFLICT (skill_name) DO NOTHING;
INSERT INTO agent_registry.agent_skill_links (agent_id, skill_id, position)
SELECT s.agent_id, k.skill_id, s.position FROM agent_registry.agent_skills s JOIN agent_registry.skills k ON k.skill_name=s.skill
ON CONFLICT DO NOTHING;
INSERT INTO agent_registry.agent_example_queries (agent_id, position, query_text)
SELECT a.agent_id, x.ordinality::smallint, x.value FROM agent_registry.agents a CROSS JOIN LATERAL jsonb_array_elements_text(a.example_queries) WITH ORDINALITY x(value, ordinality)
ON CONFLICT DO NOTHING;
INSERT INTO agent_registry.roles (role_name)
SELECT DISTINCT role_name FROM agent_registry.agent_invocation_roles ON CONFLICT DO NOTHING;
INSERT INTO agent_registry.roles (role_name)
SELECT DISTINCT x.value FROM agent_registry.agents a CROSS JOIN LATERAL jsonb_array_elements_text(a.roles) x(value) ON CONFLICT DO NOTHING;
INSERT INTO agent_registry.agent_role_assignments (agent_id, role_id)
SELECT a.agent_id, r.role_id FROM agent_registry.agents a CROSS JOIN LATERAL jsonb_array_elements_text(a.roles) x(value) JOIN agent_registry.roles r ON r.role_name=x.value ON CONFLICT DO NOTHING;
INSERT INTO agent_registry.actions (action_name)
SELECT DISTINCT jsonb_array_elements_text(actions) FROM agent_registry.agent_capabilities ON CONFLICT DO NOTHING;
INSERT INTO agent_registry.agent_capability_actions (agent_id, capability_id, action_id)
SELECT c.agent_id, c.capability_id, a.action_id FROM agent_registry.agent_capabilities c CROSS JOIN LATERAL jsonb_array_elements_text(c.actions) x(value) JOIN agent_registry.actions a ON a.action_name=x.value ON CONFLICT DO NOTHING;
INSERT INTO agent_registry.policy_actions (action_pattern)
SELECT DISTINCT action_pattern FROM agent_registry.agent_permissions ON CONFLICT DO NOTHING;
INSERT INTO agent_registry.resources (resource_pattern)
SELECT DISTINCT resource_pattern FROM agent_registry.agent_permissions ON CONFLICT DO NOTHING;
INSERT INTO agent_registry.policy_statement_actions (policy_statement_id, policy_action_id)
SELECT p.policy_statement_id, a.policy_action_id FROM agent_registry.agent_permissions p JOIN agent_registry.policy_actions a ON a.action_pattern=p.action_pattern ON CONFLICT DO NOTHING;
INSERT INTO agent_registry.policy_statement_resources (policy_statement_id, resource_id)
SELECT p.policy_statement_id, r.resource_id FROM agent_registry.agent_permissions p JOIN agent_registry.resources r ON r.resource_pattern=p.resource_pattern ON CONFLICT DO NOTHING;
INSERT INTO agent_registry.policy_statement_roles (policy_statement_id, role_id)
SELECT i.policy_statement_id, r.role_id FROM agent_registry.agent_invocation_roles i JOIN agent_registry.roles r ON r.role_name=i.role_name ON CONFLICT DO NOTHING;
INSERT INTO agent_registry.policy_conditions (policy_statement_id, operator, condition_key, expected_value)
SELECT p.policy_statement_id, 'StringEquals', e.key, e.value FROM agent_registry.agent_policy_statements p CROSS JOIN LATERAL jsonb_each_text(p.conditions->'StringEquals') e WHERE p.conditions ? 'StringEquals' ON CONFLICT DO NOTHING;
