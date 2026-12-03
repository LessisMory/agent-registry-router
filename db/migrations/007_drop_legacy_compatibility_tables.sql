-- These tables were only compatibility projections from migration 003.
-- Their data has been materialized into the normalized master and junction
-- tables since migration 004. The current synchronizer never reads or writes
-- them. Drop the dependent indexes first, then the obsolete tables.
DROP INDEX IF EXISTS agent_registry.agent_skills_skill_idx;
DROP INDEX IF EXISTS agent_registry.agent_permissions_action_idx;

DROP TABLE IF EXISTS agent_registry.agent_permissions;
DROP TABLE IF EXISTS agent_registry.agent_invocation_roles;
DROP TABLE IF EXISTS agent_registry.agent_skills;
