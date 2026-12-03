CREATE EXTENSION IF NOT EXISTS vector;

CREATE SCHEMA IF NOT EXISTS agent_registry;

CREATE TABLE IF NOT EXISTS agent_registry.schema_migrations (
    filename TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS agent_registry.agents (
    agent_id TEXT PRIMARY KEY,
    version TEXT NOT NULL,
    owner TEXT NOT NULL,
    description TEXT NOT NULL,
    skills JSONB NOT NULL,
    example_queries JSONB NOT NULL DEFAULT '[]'::jsonb,
    lifecycle_status TEXT NOT NULL,
    review_date DATE,
    roles JSONB NOT NULL DEFAULT '[]'::jsonb,
    data_class TEXT,
    binding JSONB NOT NULL,
    export_config JSONB NOT NULL,
    raw_record JSONB NOT NULL,
    record_sha256 CHAR(64) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS agents_lifecycle_status_idx
    ON agent_registry.agents (lifecycle_status);

CREATE TABLE IF NOT EXISTS agent_registry.agent_versions (
    snapshot_id BIGSERIAL PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agent_registry.agents (agent_id),
    catalog_version TEXT NOT NULL,
    record_sha256 CHAR(64) NOT NULL,
    raw_record JSONB NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (agent_id, record_sha256)
);

CREATE TABLE IF NOT EXISTS agent_registry.agent_embeddings (
    agent_id TEXT NOT NULL REFERENCES agent_registry.agents (agent_id),
    embedding_model_id TEXT NOT NULL,
    embedding vector,
    embedding_dimension INTEGER,
    search_text TEXT,
    search_text_sha256 CHAR(64),
    embedding_status TEXT NOT NULL DEFAULT 'pending',
    embedded_at TIMESTAMPTZ,
    PRIMARY KEY (agent_id, embedding_model_id),
    CHECK ((embedding IS NULL) = (embedding_dimension IS NULL))
);

CREATE INDEX IF NOT EXISTS agent_embeddings_status_idx
    ON agent_registry.agent_embeddings (embedding_status);
