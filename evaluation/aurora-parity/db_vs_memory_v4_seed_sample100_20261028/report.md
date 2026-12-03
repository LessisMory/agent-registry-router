# Aurora precomputed-embedding comparison

Queries: 100 | Catalog agents: 46

## Setup latency

| Path | ms |
| --- | ---: |
| Live catalog embeddings | 9641.54 |
| Aurora precomputed-vector load | 1033.38 |

## Result parity

- Matching catalog IDs: True
- Matching Top-5 Hybrid lists: 100/100
- Matching final Hybrid selections: 100/100
- Maximum absolute vector difference: 7.40773835328e-09

## Per-query latency

The same one query embedding is used for both paths. Ranking columns measure local Hybrid ranking only; they do not include LLM reranking.

| Component | Mean ms | p50 ms | p95 ms |
| --- | ---: | ---: | ---: |
| query_embedding | 107.858 | 94.152 | 148.149 |
| live_hybrid_ranking | 4.996 | 4.780 | 6.222 |
| aurora_loaded_hybrid_ranking | 4.926 | 4.735 | 5.964 |
