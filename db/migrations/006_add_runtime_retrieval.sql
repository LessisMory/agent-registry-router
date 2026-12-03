-- Runtime retrieval uses the same canonical search_text that is embedded by
-- sync_embeddings.py.  Aurora owns both lexical and vector indexes; no JSON
-- catalog is consulted on the request path.
ALTER TABLE agent_registry.agent_embeddings
    ADD COLUMN IF NOT EXISTS search_document tsvector
    GENERATED ALWAYS AS (to_tsvector('english', COALESCE(search_text, ''))) STORED;

CREATE INDEX IF NOT EXISTS agent_embeddings_search_document_gin_idx
    ON agent_registry.agent_embeddings USING GIN (search_document);

CREATE INDEX IF NOT EXISTS agent_embeddings_runtime_lookup_idx
    ON agent_registry.agent_embeddings (embedding_model_id, embedding_status, agent_id);
