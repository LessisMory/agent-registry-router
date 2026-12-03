# Local vs Aurora pgvector parity

```json
{
  "queries": 195,
  "catalog_records": 46,
  "local_embedding_setup_ms": 6302.678833002574,
  "parity": {
    "semantic_top5_match": 195,
    "hybrid_top5_match": 195,
    "semantic_selection_match": 195,
    "hybrid_selection_match": 195
  },
  "accuracy": {
    "local_semantic_correct": 126,
    "aurora_semantic_correct": 126,
    "local_hybrid_correct": 130,
    "aurora_hybrid_correct": 130
  },
  "latency_ms": {
    "query_embedding": {
      "mean_ms": 127.90610472826909,
      "p50_ms": 130.97858300170628,
      "p95_ms": 173.7732080000569
    },
    "local_ranking": {
      "mean_ms": 5.607504282036247,
      "p50_ms": 6.009999997331761,
      "p95_ms": 6.55508300405927
    },
    "aurora_pgvector_ranking": {
      "mean_ms": 64.55559162064813,
      "p50_ms": 49.38024999864865,
      "p95_ms": 173.3303340006387
    }
  }
}
```
