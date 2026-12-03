# Aurora precomputed-embedding comparison

Queries: 195 | Catalog agents: 46

## Setup latency

| Path | ms |
| --- | ---: |
| Live catalog embeddings | 6818.06 |
| Aurora precomputed-vector load | 2768.72 |

## Result parity

- Matching catalog IDs: True
- Matching Top-5 Hybrid lists: 195/195
- Matching final Hybrid selections: 195/195
- Maximum absolute vector difference: 7.40773835328e-09

## Per-query latency

The same one query embedding is used for both paths. Ranking columns measure local Hybrid ranking only; they do not include LLM reranking.

| Component | Mean ms | p50 ms | p95 ms |
| --- | ---: | ---: | ---: |
| query_embedding | 185.524 | 128.920 | 203.043 |
| live_hybrid_ranking | 5.746 | 6.154 | 6.869 |
| aurora_loaded_hybrid_ranking | 5.106 | 5.342 | 5.932 |
