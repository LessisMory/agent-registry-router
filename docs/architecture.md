# Architecture

## Request flow

```mermaid
sequenceDiagram
    autonumber
    participant UI as Streamlit console
    participant R as router.route()
    participant Reg as BaseRegistry
    participant Ret as BaseRetriever
    participant Az as router/authz.py
    participant LLM as Bedrock reranker
    participant Gate as app/execution.py
    participant Ad as BaseAdapter

    UI->>R: query, caller_role, backend
    R->>Reg: list_records()
    R->>Ret: retrieve(query, records, authorize)
    Ret->>Az: authorize every catalog record
    Az-->>Ret: allow / deny + reason
    Ret->>Ret: BM25 + semantic → RRF (authorized only)
    Ret->>LLM: Top-5 authorized candidates
    LLM-->>Ret: score 0–3 + reason per candidate
    Ret-->>R: RetrievalResult(candidates, threshold, trace)
    R->>Az: re-authorize ranked candidates
    R-->>UI: selected | no_match, candidate trace, latency
    UI->>Gate: invoke? (opt-in)
    Gate->>Ad: invoke(record, query, role)  only if deployed and agreed
    Ad-->>UI: agent response
```

Authorization runs twice on purpose: once inside the retriever so that denied agents never reach ranking or a
model, and once in `select_candidates()` so that a third-party retriever that ignores the `authorize` callback
still cannot cause a denied agent to be selected.

## Components and responsibilities

| Module | Responsibility |
| :--- | :--- |
| `registry/loader.py` | Load records, build the canonical `searchable_text`, validate schema and policy structure |
| `registry/local.py` | `LocalRegistry`: the Git-managed catalog in `registry/records/` |
| `registry/aws_agent_registry.py` | `AwsAgentRegistry`: list and batch-get AWS Agent Registry records; convert to schema v3; unknown records become `external-unverified` (always denied) |
| `router/authz.py` | IAM-style policy engine: action/resource wildcards, principal roles, `StringEquals` conditions, explicit Deny precedence, implicit deny |
| `router/policy.py` | Shared policy constants (demo bypass role) |
| `router/router.py` | `route()`: wires registry and retriever, applies selection, attaches trace and latency, converts any exception into a fail-closed `no_match` |
| `router/retrieval/lexical.py` | Okapi BM25 with positive IDF and stop words |
| `router/retrieval/semantic.py` | Titan V2 embedder and cosine index; accepts precomputed vectors |
| `router/retrieval/hybrid.py` | Reciprocal rank fusion |
| `router/retrieval/reranker.py` | Rules prompt, Bedrock Converse call, strict output validation |
| `router/retrieval/custom.py` | `CustomRetriever`: keyword / semantic / hybrid / rerank over in-memory records, with index caching keyed by catalog fingerprint |
| `router/retrieval/aurora_backend.py` | SQL for in-database policy filtering, BM25, pgvector ranking and RRF via the RDS Data API |
| `router/retrieval/aws_agent_registry.py` | AWS native search, mapping hits back to canonical records, optional rerank |
| `adapters/*` | One adapter per runtime; `factory.py` maps `binding.adapter` to a class |
| `app/orchestration.py` | `route_and_invoke()` for CLI and programmatic use |
| `app/execution.py` | Execution gate: invoke at most one deployed agent, only on consensus in comparison mode |
| `demo/` | Streamlit console and deterministic follow-up contextualization |

## Result contract

`route()` always returns the same shape, whatever the backend:

```python
{
  "status": "selected" | "no_match",
  "resource": {...} | None,          # the selected schema v3 record
  "score": 3,
  "candidates": [                    # every ranked candidate, with its authorization decision
    {"resource_id": "...", "score": 3, "allowed": True, "decision": "allow",
     "reason": "allowed by AllowRegisteredCallerRoles", "policy_source": "constraints",
     "meets_threshold": True, "keyword_rank": 1, "semantic_rank": 2, "rerank_reason": "..."}
  ],
  "method": "rerank", "retriever": {...}, "registry": {...},
  "latency_ms": 3120.4,
  "error": "...",                    # present only when a stage failed closed
  "trace": {...}                     # with include_trace=True: per-stage evidence for the UI
}
```

## Extending

| Goal | Change |
| :--- | :--- |
| Move an agent to another runtime | Edit its record's `binding` |
| Support a new runtime | Subclass `BaseAdapter`, register it in `ADAPTERS` |
| Use another registry product | Subclass `BaseRegistry` (list and get schema v3 records) |
| Use another search engine | Subclass `BaseRetriever`; pass only authorized candidates to any external model |
| Change routing policy | `router/retrieval/reranker.py` (prompt, threshold, shortlist size) |
