# Agent Router Optimization Summary

Objective: reduce agent-selection latency and cost while preserving routing quality and reliable output. Negative efficiency changes indicate reductions. Each table names its own comparison baseline.

## 1  Use a lower cost model

Why we explored it: A smaller model might perform candidate assessment adequately at a lower price and potentially respond faster.

What we tested: Nova Micro and Haiku as alternatives to Sonnet.

### Nova Micro compared with original Sonnet

| Configuration | Correct / 1,378 | Mean latency change | Cost change |
| --- | --- | --- | --- |
| Original Sonnet | 1,264 (91.73%) | Baseline | Baseline |
| Nova Micro | 1,144 (83.02%) | −71% | −99% |

False accepts increased from 67 to 153. Efficiency changes use full-run measurements.

### Haiku compared with short reason Sonnet

| Configuration | Correct / 1,078 | Mean latency change | Cost change |
| --- | --- | --- | --- |
| Sonnet short reasons | 1,002 (92.95%) | Baseline | Baseline |
| Haiku short reasons | 995 (92.30%) | +32.0% | −93.4% |

| Configuration | Answerable correct / 689 | False accepts | Errors |
| --- | --- | --- | --- |
| Sonnet short reasons | 654 | 40 | 4 |
| Haiku short reasons | 613 | 6 | 18 |

Haiku quality uses the reserved evaluation set. Efficiency uses 99 commonly successful pairs from fresh development controls; all 18 evaluation errors were malformed JSON. The Nova and Haiku tables use different baselines and samples.

Conclusion: Neither tested configuration was an equivalent replacement across quality, speed and reliability. Haiku rejected unsuitable requests more successfully, but also handled fewer answerable requests correctly. These findings do not rule out all smaller models.

## 2  Shorten the model output

Why we explored it: Long explanations consume output tokens and generation time. Shortening them could reduce overhead while preserving the information used for judgment.

What we tested: Sonnet with short reasons or predefined reason codes, retaining complete metadata and Top-5 candidates.

| Configuration | Correct / 1,378 | Mean latency change | Cost change |
| --- | --- | --- | --- |
| Original Sonnet | 1,264 (91.73%) | Baseline | Baseline |
| Sonnet short reasons | 1,273 (92.38%) | −28% | −13% |
| Sonnet reason codes | 1,268 (92.02%) | −55% | −24% |

Quality uses the full benchmark. Efficiency uses contemporaneous successful control pairs. The observed accuracy differences do not establish an improvement. Reason codes produced code–score inconsistencies in 34 requests.

Conclusion: Short reasons are the preferred next implementation candidate: they offer efficiency gains and retain useful explanations. Reason codes require additional consistency validation.

## 3  Reduce input and candidate count

Why we explored it: Reading less metadata and comparing fewer agents could reduce model workload, provided the removed information is not needed for correct decisions.

What we tested: Two separate changes: remove examples and skills from the reranker payload; reduce candidates from Top-5 to Top-3. Retrieval retained complete metadata.

| Configuration | Correct / 1,078 | Mean latency change | Cost change |
| --- | --- | --- | --- |
| Short-reason baseline | 1,002 (92.95%) | Baseline | Baseline |
| Remove examples and skills | 989 (91.74%) | −4.3% | −10.7% |
| Top-3 candidates | 984 (91.28%) | −23.6% | −33.4% |

Correct selections on answerable requests: baseline 654/689; metadata trimming 648/689; Top-3 635/689. Efficiency uses 98 and 99 successful control pairs, respectively. Removing examples alone and Top-4 were screened on 300 queries only; their reserved-set performance remains untested.

Conclusion: Both changes saved money but reduced quality. The removed information or candidates contributed to some correct decisions. Neither is supported as a quality-preserving default.

## 4  Adjust retrieval fusion

Why we explored it: Even with a vector database, retrieval must place the correct agent in the shortlist. The reranker cannot select an agent that retrieval excludes.

What we tested: Different parameters and keyword weights for combining semantic and keyword rankings, with development selection followed by reserved evaluation.

| Retrieval configuration | Top-1 correct / 689 | Recall@5 / 689 |
| --- | --- | --- |
| Current fusion baseline | 554 (80.41%) | 663 (96.23%) |
| RRF k=20 and double keyword weight | 571 (82.87%) | 656 (95.21%) |

Recall@5 measures whether the correct agent is anywhere in the five-candidate shortlist. Results use cached vectors on answerable evaluation requests. No live database latency or cost improvement was measured.

Conclusion: The selected configuration did not improve shortlist coverage and was not advanced to additional reranker testing. This experiment assessed retrieval quality, not database query speed.

## 5  Raise the acceptance threshold

Why we explored it: Requiring a stronger match before selecting an agent could reduce false accepts, where the router selects an agent despite no suitable match.

What we tested: Offline replay of existing scores with the minimum acceptance score raised from 2 to 3.

| Configuration | Correct / 1,078 | Answerable correct / 689 | False accepts |
| --- | --- | --- | --- |
| Threshold 2 baseline | 1,002 (92.95%) | 654 | 40 |
| Threshold 3 replay | 1,019 (94.53%) | 641 | 10 |

Offline replay using the same model scores. Changing the acceptance threshold does not reduce inference work, so there is no model latency or token-cost saving. Historical threshold exploration limits the independence of this evaluation.

Conclusion: This is a policy tradeoff: fewer unsuitable selections, but more rejection of requests that could be handled. Adoption depends on the business cost of each error type.

## 6  Escalate uncertain requests to Sonnet

Why we explored it: A smaller model could handle clear cases, reserving the more expensive model for uncertain requests.

What we tested: Offline replay of a Haiku-to-Sonnet cascade. Accept Haiku only when one candidate scores 3 and leads the runner-up by at least 1; otherwise escalate.

| Configuration | Correct / 1,078 | Mean latency change | Cost change |
| --- | --- | --- | --- |
| Short-reason Sonnet baseline | 1,002 (92.95%) | Baseline | Baseline |
| Haiku to Sonnet replay | 1,006 (93.32%) | +66.9% | −41.5% |

| Configuration | Mean latency seconds | USD per 1,000 queries | Model calls |
| --- | --- | --- | --- |
| Sonnet baseline | 3.054 | 8.574 | 1,077 |
| Cascade replay estimate | 5.098 | 5.014 | 1,640 |

Of 1,078 requests, 563 escalated to Sonnet. Cascade cost and latency sum recorded component calls; these are not live cascade measurements. Three of the four correctness gains came from avoiding recorded baseline failures. One empty shortlist required no inference.

Conclusion: The cascade is a potential cost-saving option when extra latency is acceptable. Escalated requests require two sequential model calls.

## Recommendation and evidence limits

Prioritize short reasons while retaining Sonnet, complete metadata and Top-5 candidates. Validate on new, human-reviewed requests before adoption. Consider a stricter threshold or a cascade separately, according to business priorities.

The benchmark contains 1,378 synthetic queries across 46 agents. Later configuration selection used 300 development queries and 1,078 reserved queries; the dataset had been used previously and is not an unseen production holdout. Model and prompt experiments used real calls; threshold and cascade results are offline replays.

Relative efficiency changes use the controls specified under each table. They are not end-to-end production measurements and must not be added or multiplied. Costs are estimates from known token usage; missing usage is not treated as free. No production configuration was changed.

Source data: the aggregate metric ledger is [metrics.csv](metrics.csv) (one row per configuration and split). Per-query responses, manifests and replay outputs are kept in the private experiment archive.
