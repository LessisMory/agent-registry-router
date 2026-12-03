# Evaluation

How we measured the router, what we changed because of it, and what the numbers do not prove.

| Study | Question | Write-up |
| :--- | :--- | :--- |
| Routing method comparison | Which retrieval and selection method should production use? | This page |
| Router optimization | Can rerank latency and cost come down without losing quality? | [router-optimization/findings.md](router-optimization/findings.md) · [metrics.csv](router-optimization/metrics.csv) |
| Aurora parity | Does the database backend return exactly what the in-memory implementation does? | [aurora-parity/](aurora-parity/) |

## Benchmark

* **Catalog:** 46 synthetic agents across market data, counterparty and market risk, collateral, settlement
  operations and GRC. Many are closely related (for example gross vs. net vs. potential future exposure), so
  domain overlap alone does not produce a correct answer.
* **Queries:** natural-language requests labeled either with the one correct agent or as **no-match**: requests
  no agent should serve, for example an action no agent supports, a request too vague to route, or one outside
  every agent's scope.
* **Metrics:** *Answerable Top-1* (correct agent selected), *correct refusal* (no agent selected when none
  should be), *overall* (both), *false accepts* (an agent selected for a no-match request), latency and cost.
* **Authorization** is applied in every run, exactly as in production.

## Routing method comparison

1,151 queries (701 answerable, 450 no-match), October–November 2026.

| Method | Selection rule | Answerable Top-1 | Correct refusal | Overall | Mean latency |
| :--- | :--- | ---: | ---: | ---: | ---: |
| Keyword (BM25) | score ≥ 2 | 70.3% | 11.1% | 47.2% | 0.8 ms |
| Semantic (Titan V2) | cosine ≥ 0.35 | 52.1% | 71.8% | 59.8% | 100 ms |
| Hybrid (RRF, k = 60) | cosine ≥ 0.35 | 52.9% | 71.8% | 60.3% | 103 ms |
| Rerank, generic prompt | score ≥ 2 | 94.6% | 67.3% | 83.9% | 6.1 s |
| **Rerank, rules prompt** | score ≥ 2 | **94.6%** | **85.6%** | **91.1%** | 6.1 s |

**Reading the table.** Retrieval alone either matches too eagerly (keyword) or misses paraphrases (semantic).
An LLM reranker fixes selection, but a generic "is this relevant?" prompt still accepts a third of the requests
it should refuse. The rules prompt, which checks the requested **action** first, then **specificity**, then
**scope**, left selection unchanged and raised correct refusals from 67% to 86%. Most of that gain comes from
the action check: an agent that *records* a request is not an agent that *approves* it.

### Experiments not adopted

| Experiment | Result | Decision |
| :--- | :--- | :--- |
| Structured constraints given to the reranker | No change beyond run-to-run noise | Keep constraints for authorization and audit |
| Deterministic action pre-filter before the LLM | No gain over the rules prompt; first version caused false rejections | Not adopted |
| Aliases appended to descriptions | Semantic and hybrid Top-1 fell 12–14 points | Not adopted |
| Shortlist of 10 instead of 5 | Better on long messages, more false matches, +45% latency | Keep 5 |
| Structured capabilities in the catalog (1,378 queries) | 91.3% → 91.6%, not significant (McNemar p = 0.585) | Keep as schema |
| Rerank rule using capability actions (266 queries) | +3 correct refusals, net zero overall | Not adopted |
| Skills-only catalog variant | Mixed: +3 hybrid on 1,378, −3 rerank on 195, +0.2 s | Not adopted |

**Takeaway:** structured fields (capabilities, constraints) do not improve routing accuracy. Their value is a
consistent schema, a shared action vocabulary with the policy layer, and auditability.

## Router optimization study

1,378 queries; later rounds split into 300 development and 1,078 reserved queries. Six directions were tested
against an explicit baseline each; see [findings.md](router-optimization/findings.md) for every table.

| Direction | Best variant | Quality | Latency | Cost | Verdict |
| :--- | :--- | :--- | ---: | ---: | :--- |
| Smaller model | Haiku, short reasons | 92.3% vs 93.0%; 18 malformed outputs | +32% | −93% | Not equivalent |
| Shorter output | **Sonnet, short reasons** | 92.4% vs 91.7% | **−28%** | **−13%** | **Preferred next step** |
| Less input | Top-3 candidates | 91.3% vs 93.0% | −24% | −33% | Loses quality |
| Retrieval fusion | RRF k = 20, keyword ×2 | Recall@5 96.2% → 95.2% | n/a | n/a | Not advanced |
| Higher threshold (replay) | Accept at 3 instead of 2 | 94.5% vs 93.0%; false accepts 40 → 10 | none | none | Policy trade-off |
| Cascade (replay) | Haiku, escalate to Sonnet | 93.3% vs 93.0% | +67% | −42% | Option if latency allows |

## Limits

* Queries were generated and labeled by LLMs, not comprehensively reviewed by humans.
* The optimization study reused a dataset seen in earlier rounds; it is not an unseen production holdout.
* Rerank run-to-run noise is about 1–2 queries per 195.
* Threshold and cascade results are offline replays of recorded scores, not live measurements.
* Costs are estimates from recorded token usage at experiment-time prices.
* Vague and multi-intent requests remain the main error class; whether to clarify, refuse or split them is a
  product policy decision that is still open.

## Reproducibility

The experiment harness, frozen inputs, shortlists, embeddings and all raw model responses (~90 MB, SHA-256
manifested) are retained in the team's private archive alongside the exact router source snapshot that was
measured. This repository publishes the aggregate metric ledger and the written findings.
