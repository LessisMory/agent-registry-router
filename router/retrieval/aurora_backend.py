"""Aurora-backed runtime retrieval.

The database is the runtime source of truth.  It filters non-published and
unauthorized agents before producing keyword, semantic or RRF
hybrid candidates.  JSON records are returned only as the canonical snapshot
stored in Aurora, never read from ``registry/records`` during a request.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

from db.import_catalog import text_parameter
from router.retrieval.custom import new_trace, trace_candidates
from router.retrieval.hybrid import RRF_K
from router.retrieval.lexical import BM25_B, BM25_K1, BM25_MIN_SCORE, STOP_WORDS, tokenize
from router.retrieval.reranker import RERANK_SHORTLIST, RERANK_THRESHOLD, LLMReranker
from router.retrieval.semantic import EMBEDDING_MODEL, SEMANTIC_THRESHOLD, TitanEmbedder
from router.authz import authorize_record


INVOKE_ACTION = "registry:InvokeAgent"
DEMO_ALL_ACCESS_ROLE = "demo-all-access"


def field_value(field: dict):
    """Extract a scalar returned by the RDS Data API."""
    for key in ("stringValue", "doubleValue", "longValue", "booleanValue"):
        if key in field:
            return field[key]
    if field.get("isNull"):
        return None
    raise ValueError(f"Unsupported RDS Data API field: {field}")


def vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(format(value, ".9g") for value in vector) + "]"

# The allow/deny CTE is intentionally shared by all three methods.  A policy
# condition that runtime cannot evaluate is fail-closed.  The present catalog
# uses StringEquals dtcc:DataClass, evaluated against agents.data_class.
AUTHORIZED_AGENTS = """
WITH authorized_agents AS (
    SELECT a.agent_id, v.raw_record, e.embedding,
           to_tsvector('english', COALESCE(e.search_text, '')) AS search_document
    FROM agent_registry.agents AS a
    JOIN agent_registry.agent_embeddings AS e USING (agent_id)
    -- Migration 006 deliberately removed agents.raw_record.  The immutable
    -- snapshot matching the current record hash is the canonical JSON source.
    JOIN agent_registry.agent_versions AS v
      ON v.agent_id = a.agent_id AND v.record_sha256 = a.record_sha256
    WHERE a.lifecycle_status = 'published'
      AND e.embedding_model_id = :embedding_model_id
      AND e.embedding_status = 'ready'
      AND (
          :caller_role = 'demo-all-access'
          OR (
              EXISTS (
                  SELECT 1
                  FROM agent_registry.agent_policy_statements AS allow_statement
                  JOIN agent_registry.policy_statement_roles AS allow_role_link
                    ON allow_role_link.policy_statement_id = allow_statement.policy_statement_id
                  JOIN agent_registry.roles AS allow_role ON allow_role.role_id = allow_role_link.role_id
                  JOIN agent_registry.policy_statement_actions AS allow_action_link
                    ON allow_action_link.policy_statement_id = allow_statement.policy_statement_id
                  JOIN agent_registry.policy_actions AS allow_action ON allow_action.policy_action_id = allow_action_link.policy_action_id
                  JOIN agent_registry.policy_statement_resources AS allow_resource_link
                    ON allow_resource_link.policy_statement_id = allow_statement.policy_statement_id
                  JOIN agent_registry.resources AS allow_resource ON allow_resource.resource_id = allow_resource_link.resource_id
                  WHERE allow_statement.agent_id = a.agent_id
                    AND allow_statement.policy_type = 'invocation'
                    AND allow_statement.effect = 'Allow'
                    AND allow_role.role_name = :caller_role
                    AND :invoke_action LIKE replace(replace(allow_action.action_pattern, '*', '%'), '?', '_')
                    AND ('dtcc:registry:agent/' || a.agent_id) LIKE replace(replace(allow_resource.resource_pattern, '*', '%'), '?', '_')
                    AND NOT EXISTS (
                        SELECT 1 FROM agent_registry.policy_conditions AS condition
                        WHERE condition.policy_statement_id = allow_statement.policy_statement_id
                          AND NOT (
                              condition.operator = 'StringEquals'
                              AND condition.condition_key = 'dtcc:DataClass'
                              AND condition.expected_value = a.data_class
                          )
                    )
              )
              AND NOT EXISTS (
                  SELECT 1
                  FROM agent_registry.agent_policy_statements AS deny_statement
                  LEFT JOIN agent_registry.policy_statement_roles AS deny_role_link
                    ON deny_role_link.policy_statement_id = deny_statement.policy_statement_id
                  LEFT JOIN agent_registry.roles AS deny_role ON deny_role.role_id = deny_role_link.role_id
                  JOIN agent_registry.policy_statement_actions AS deny_action_link
                    ON deny_action_link.policy_statement_id = deny_statement.policy_statement_id
                  JOIN agent_registry.policy_actions AS deny_action ON deny_action.policy_action_id = deny_action_link.policy_action_id
                  JOIN agent_registry.policy_statement_resources AS deny_resource_link
                    ON deny_resource_link.policy_statement_id = deny_statement.policy_statement_id
                  JOIN agent_registry.resources AS deny_resource ON deny_resource.resource_id = deny_resource_link.resource_id
                  WHERE deny_statement.agent_id = a.agent_id
                    AND deny_statement.policy_type = 'invocation'
                    AND deny_statement.effect = 'Deny'
                    AND (deny_role.role_name IS NULL OR deny_role.role_name = :caller_role)
                    AND :invoke_action LIKE replace(replace(deny_action.action_pattern, '*', '%'), '?', '_')
                    AND ('dtcc:registry:agent/' || a.agent_id) LIKE replace(replace(deny_resource.resource_pattern, '*', '%'), '?', '_')
                    AND NOT EXISTS (
                        SELECT 1 FROM agent_registry.policy_conditions AS condition
                        WHERE condition.policy_statement_id = deny_statement.policy_statement_id
                          AND NOT (
                              condition.operator = 'StringEquals'
                              AND condition.condition_key = 'dtcc:DataClass'
                              AND condition.expected_value = a.data_class
                          )
                    )
              )
          )
      )
)
"""

# BM25 statistics deliberately use every published Agent with a
# ready embedding, not the caller's authorized subset. This keeps a score
# stable across roles; only the returned candidates are policy-filtered.
BM25_GLOBAL_CTES = """
, global_docs AS (
    SELECT a.agent_id, e.search_text
    FROM agent_registry.agents AS a
    JOIN agent_registry.agent_embeddings AS e USING (agent_id)
    WHERE a.lifecycle_status = 'published'
      AND e.embedding_model_id = :embedding_model_id
      AND e.embedding_status = 'ready'
), query_terms AS (
    SELECT term
    FROM unnest(string_to_array(:bm25_terms, '|')) AS term
    WHERE :bm25_terms <> ''
), tokens AS (
    SELECT d.agent_id, token.token
    FROM global_docs AS d
    CROSS JOIN LATERAL regexp_split_to_table(
        lower(COALESCE(d.search_text, '')), '[^a-z0-9]+'
    ) AS token(token)
    WHERE token.token <> ''
      AND token.token <> ALL(string_to_array(:bm25_stopwords, '|'))
), document_lengths AS (
    SELECT d.agent_id, count(t.token)::double precision AS document_length
    FROM global_docs AS d
    LEFT JOIN tokens AS t USING (agent_id)
    GROUP BY d.agent_id
), corpus AS (
    SELECT count(*)::double precision AS document_count,
           GREATEST(COALESCE(avg(document_length), 1.0), 1.0) AS average_document_length
    FROM document_lengths
), term_frequencies AS (
    SELECT t.agent_id, t.token AS term, count(*)::double precision AS term_frequency
    FROM tokens AS t
    JOIN query_terms AS q ON q.term = t.token
    GROUP BY t.agent_id, t.token
), document_frequencies AS (
    SELECT term, count(*)::double precision AS document_frequency
    FROM term_frequencies
    GROUP BY term
), bm25 AS (
    SELECT tf.agent_id,
           sum(
               ln(1.0 + ((c.document_count - df.document_frequency + 0.5)
                         / (df.document_frequency + 0.5)))
               * tf.term_frequency * (CAST(:bm25_k1 AS double precision) + 1.0)
               / (tf.term_frequency + CAST(:bm25_k1 AS double precision) * (
                   1.0 - CAST(:bm25_b AS double precision)
                   + CAST(:bm25_b AS double precision) * dl.document_length / c.average_document_length
               ))
           ) AS keyword_score
    FROM term_frequencies AS tf
    JOIN document_frequencies AS df USING (term)
    JOIN document_lengths AS dl USING (agent_id)
    CROSS JOIN corpus AS c
    GROUP BY tf.agent_id
)
"""

SQL_KEYWORD = AUTHORIZED_AGENTS + BM25_GLOBAL_CTES + """
SELECT a.agent_id, b.keyword_score, a.raw_record::text
FROM authorized_agents AS a
JOIN bm25 AS b USING (agent_id)
ORDER BY b.keyword_score DESC, a.agent_id ASC
LIMIT CAST(:limit AS integer)
"""

SQL_SEMANTIC = AUTHORIZED_AGENTS + """
, query_vector AS (SELECT CAST(:query_embedding AS vector) AS embedding)
SELECT agent_id,
       1 - (authorized_agents.embedding <=> query_vector.embedding) AS semantic_score,
       raw_record::text
FROM authorized_agents CROSS JOIN query_vector
ORDER BY authorized_agents.embedding <=> query_vector.embedding, agent_id ASC
LIMIT CAST(:limit AS integer)
"""

SQL_HYBRID = AUTHORIZED_AGENTS + BM25_GLOBAL_CTES + """
, query_vector AS (SELECT CAST(:query_embedding AS vector) AS embedding),
semantic AS (
    SELECT agent_id,
           row_number() OVER (ORDER BY authorized_agents.embedding <=> query_vector.embedding, agent_id) AS rank,
           1 - (authorized_agents.embedding <=> query_vector.embedding) AS semantic_score
    FROM authorized_agents CROSS JOIN query_vector
), keyword AS (
    SELECT a.agent_id,
           row_number() OVER (ORDER BY b.keyword_score DESC, a.agent_id) AS rank,
           b.keyword_score
    FROM authorized_agents AS a
    JOIN bm25 AS b USING (agent_id)
), fused AS (
    SELECT semantic.agent_id,
           1.0 / (CAST(:rrf_k AS integer) + semantic.rank)
             + COALESCE(1.0 / (CAST(:rrf_k AS integer) + keyword.rank), 0) AS score,
           semantic.semantic_score,
           keyword.keyword_score,
           semantic.rank AS semantic_rank,
           keyword.rank AS keyword_rank
    FROM semantic LEFT JOIN keyword USING (agent_id)
)
SELECT fused.agent_id, fused.score, fused.semantic_score, fused.keyword_score,
       fused.semantic_rank, fused.keyword_rank,
       authorized_agents.raw_record::text
FROM fused JOIN authorized_agents USING (agent_id)
ORDER BY fused.score DESC, fused.agent_id ASC
LIMIT CAST(:limit AS integer)
"""

# This query is used only when a caller explicitly requests an explanatory
# trace.  It is not used for ranking or routing.  Production retrieval keeps
# its fail-closed authorization filter inside AUTHORIZED_AGENTS above.
SQL_POLICY_EVIDENCE = """
SELECT a.agent_id, v.raw_record::text
FROM agent_registry.agents AS a
JOIN agent_registry.agent_versions AS v
  ON v.agent_id = a.agent_id AND v.record_sha256 = a.record_sha256
ORDER BY a.agent_id ASC
"""


@dataclass(frozen=True)
class AuroraSettings:
    resource_arn: str
    secret_arn: str
    database: str = "postgres"
    region: str = "us-east-2"
    embedding_model: str = EMBEDDING_MODEL

    @classmethod
    def from_env(cls):
        resource_arn = os.getenv("ROUTER_AURORA_RESOURCE_ARN")
        secret_arn = os.getenv("ROUTER_AURORA_SECRET_ARN")
        if not resource_arn or not secret_arn:
            raise RuntimeError("Set ROUTER_AURORA_RESOURCE_ARN and ROUTER_AURORA_SECRET_ARN for Aurora retrieval")
        return cls(resource_arn, secret_arn, os.getenv("ROUTER_AURORA_DATABASE", "postgres"),
                   os.getenv("ROUTER_AWS_REGION", "us-east-2"),
                   os.getenv("ROUTER_EMBEDDING_MODEL", EMBEDDING_MODEL))


@dataclass
class AuroraRetrievalResult:
    """Result plus optional evidence for a single Aurora routing request."""

    candidates: list[dict]
    min_score: float
    passes: object = None
    error: str | None = None
    trace: dict | None = None


class AuroraRetrievalBackend:
    """Runtime backend on RDS Data API and Bedrock clients."""

    def __init__(self, settings: AuroraSettings, data_client, bedrock_client):
        self.settings = settings
        self.data_client = data_client
        self.embedder = TitanEmbedder(bedrock_client, settings.embedding_model)
        self.reranker = LLMReranker(bedrock_client)

    @classmethod
    def from_env(cls):
        import boto3
        from botocore.config import Config
        settings = AuroraSettings.from_env()
        session = boto3.Session(profile_name=os.getenv("AWS_PROFILE") or None)
        config = Config(connect_timeout=5, read_timeout=60, retries={"total_max_attempts": 2})
        return cls(settings, session.client("rds-data", region_name=settings.region, config=config),
                   session.client("bedrock-runtime", region_name=settings.region, config=config))

    def _parameters(self, caller_role: str, limit: int, query: str, vector=None):
        values = [
            text_parameter("embedding_model_id", self.settings.embedding_model),
            text_parameter("caller_role", caller_role),
            text_parameter("invoke_action", INVOKE_ACTION),
            text_parameter("query", query),
            text_parameter("limit", limit),
        ]
        if vector is not None:
            values.append(text_parameter("query_embedding", vector_literal(vector)))
        return values

    @staticmethod
    def _bm25_parameters(query: str):
        return [
            text_parameter("bm25_terms", "|".join(sorted(tokenize(query)))),
            text_parameter("bm25_stopwords", "|".join(sorted(STOP_WORDS))),
            text_parameter("bm25_k1", BM25_K1),
            text_parameter("bm25_b", BM25_B),
        ]

    def _execute(self, sql: str, parameters):
        return self.data_client.execute_statement(resourceArn=self.settings.resource_arn,
                                                  secretArn=self.settings.secret_arn,
                                                  database=self.settings.database, sql=sql,
                                                  parameters=parameters)

    @staticmethod
    def _rows(response, fields):
        candidates = []
        for row in response.get("records", []):
            values = [field_value(column) for column in row]
            candidate = {name: value for name, value in zip(fields, values)}
            candidate["record"] = json.loads(candidate.pop("raw_record"))
            candidates.append(candidate)
        return candidates

    def keyword(self, query: str, caller_role: str, limit: int = RERANK_SHORTLIST):
        params = self._parameters(caller_role, limit, query) + self._bm25_parameters(query)
        response = self._execute(SQL_KEYWORD, params)
        rows = self._rows(response, ("agent_id", "score", "raw_record"))
        return [{**row, "keyword_score": row["score"]} for row in rows]

    def semantic(self, query: str, caller_role: str, limit: int = RERANK_SHORTLIST):
        vector = self.embedder.embed(query)
        response = self._execute(SQL_SEMANTIC, self._parameters(caller_role, limit, query, vector))
        rows = self._rows(response, ("agent_id", "score", "raw_record"))
        return [{**row, "semantic_score": row["score"]} for row in rows]

    def hybrid(self, query: str, caller_role: str, limit: int = RERANK_SHORTLIST):
        vector = self.embedder.embed(query)
        params = self._parameters(caller_role, limit, query, vector) + self._bm25_parameters(query)
        params.append(text_parameter("rrf_k", RRF_K))
        response = self._execute(SQL_HYBRID, params)
        return self._rows(response, (
            "agent_id", "score", "semantic_score", "keyword_score",
            "semantic_rank", "keyword_rank", "raw_record",
        ))

    def policy_evidence(self, caller_role: str) -> list[dict]:
        """Return catalog, policy, and deployment evidence without changing routing."""
        response = self._execute(SQL_POLICY_EVIDENCE, [])
        rows = self._rows(response, ("agent_id", "raw_record"))
        evidence = []
        for row in rows:
            record = row["record"]
            policy = authorize_record(record, caller_role)
            adapter = record["binding"].get("adapter", "catalog-only")
            routing_status = (
                "policy_denied" if policy["decision"] != "allow" else
                "routable"
            )
            evidence.append({
                **row,
                **policy,
                "adapter": adapter,
                "catalog_status": "registered",
                "routing_status": routing_status,
            })
        return evidence

    def retrieve(self, query: str, caller_role: str, method: str):
        if method == "keyword":
            return self.keyword(query, caller_role), BM25_MIN_SCORE, None
        if method == "semantic":
            return self.semantic(query, caller_role), SEMANTIC_THRESHOLD, None
        candidates = self.hybrid(query, caller_role)
        if method == "hybrid":
            return candidates, 0, lambda candidate: candidate["semantic_score"] >= SEMANTIC_THRESHOLD
        if method != "rerank":
            raise ValueError(f"Unknown retrieval method: {method}")
        try:
            return self.reranker.rerank(query, candidates), RERANK_THRESHOLD, None
        except Exception as exc:
            return [], RERANK_THRESHOLD, None, f"rerank failed: {type(exc).__name__}: {exc}"[:300]

    def retrieve_with_trace(self, query: str, caller_role: str, method: str) -> AuroraRetrievalResult:
        """Retrieve from Aurora and return evidence suitable for an explainable demo.

        Eligibility evidence is deliberately separate from retrieval ranks:
        rank calculations still occur only in the SQL-authorized candidate set.
        """
        trace = new_trace(query, caller_role, method)

        started = time.perf_counter()
        eligibility = self.policy_evidence(caller_role)
        trace["stages"]["catalog"] = {
            "status": "completed",
            "candidates": trace_candidates(eligibility),
        }
        trace["stages"]["policy_eligibility"] = {
            "status": "completed",
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "ranking_scope": "not_ranked",
            "candidates": trace_candidates(eligibility),
        }

        started = time.perf_counter()
        if method == "keyword":
            candidates = self.keyword(query, caller_role)
            min_score, passes = BM25_MIN_SCORE, None
            retrieval_stage = "keyword"
        elif method == "semantic":
            candidates = self.semantic(query, caller_role)
            min_score, passes = SEMANTIC_THRESHOLD, None
            retrieval_stage = "semantic"
        else:
            candidates = self.hybrid(query, caller_role)
            min_score = 0
            passes = lambda candidate: candidate["semantic_score"] >= SEMANTIC_THRESHOLD
            retrieval_stage = "hybrid"
        trace["stages"][retrieval_stage] = {
            "status": "completed",
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "ranking_scope": "authorized_candidates_only",
            "candidates": trace_candidates(candidates),
        }

        if method != "rerank":
            return AuroraRetrievalResult(candidates, min_score, passes, trace=trace)

        shortlist = candidates[:RERANK_SHORTLIST]
        trace["stages"]["shortlist"] = {
            "status": "completed",
            "limit": RERANK_SHORTLIST,
            "candidates": trace_candidates(shortlist),
        }
        started = time.perf_counter()
        try:
            reranked = self.reranker.rerank(query, shortlist)
        except Exception as exc:
            error = f"rerank failed: {type(exc).__name__}: {exc}"[:300]
            trace["stages"]["rerank"] = {
                "status": "error",
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "candidates": [],
                "error": error,
            }
            return AuroraRetrievalResult([], RERANK_THRESHOLD, error=error, trace=trace)
        trace["stages"]["rerank"] = {
            "status": "completed",
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "candidates": trace_candidates(reranked),
        }
        return AuroraRetrievalResult(reranked, RERANK_THRESHOLD, trace=trace)
