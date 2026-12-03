# Enterprise Agent Registry & Smart Router

![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)
![AWS](https://img.shields.io/badge/AWS-Bedrock%20%7C%20AgentCore%20%7C%20SageMaker%20%7C%20ECS-FF9900.svg)
![PostgreSQL](https://img.shields.io/badge/Aurora%20PostgreSQL-pgvector-336791.svg)
![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B.svg)
![Tests](https://img.shields.io/badge/unit%20tests-107%20passing-brightgreen.svg)

A platform-neutral registry for enterprise AI agents and a policy-first router that, for each
natural-language request, finds the right agent, checks whether the caller may use it, explains the
decision, and invokes the agent on whichever platform it runs on.

> Built as a Duke University × DTCC industry capstone (Fall 2026). All agents, records and data in this
> repository are **synthetic**. This is not a DTCC product and contains no DTCC systems or data. The live
> deployment ran in a sponsor-provided AWS account; see [Running it](#-running-it) for what works offline.

---

## 🚀 Project Overview

Large financial institutions are accumulating AI agents built by different teams on different platforms:
Bedrock AgentCore, SageMaker endpoints, containers on ECS, plain HTTP services, vendor registries. Each comes
with its own metadata, its own access model and its own calling convention. Two questions become hard to
answer:

1. **"Which agent should handle this request, and am I allowed to use it?"** Users should not need to
   know the catalog, and an agent should never be offered to someone who is not entitled to it.
2. **"How do we keep that answer stable as agents move between platforms and vendors?"** The router
   should not be rewritten every time an agent is redeployed or a new registry product appears.

This project answers both with three pieces:

| Piece | What it does |
| :--- | :--- |
| **Common interface** | One versioned agent record (schema v3) and three small contracts (`BaseRegistry`, `BaseRetriever`, `BaseAdapter`) that decouple *where agents are listed*, *how they are found* and *how they are called*. |
| **Smart router** | Authorize → retrieve (BM25 + semantic, fused) → LLM rerank with explicit rules → select or refuse. Every stage emits a trace. Fails closed. |
| **Explainable front end** | A Streamlit console that shows each routing stage as evidence, compares our retrieval with AWS Agent Registry search side by side, and only executes an agent when it is safe to. |

**Headline results** (synthetic benchmark, 46 agents; details in [Evaluation](#-evaluation)):

* **91.1%** overall routing accuracy on 1,151 labeled queries, up from 47–60% for keyword / semantic / hybrid
  retrieval alone, driven mostly by correctly **refusing** requests no agent should serve (11% → 86%).
* **Exact parity** between in-memory retrieval and the Aurora PostgreSQL + pgvector backend (195/195 identical
  Top-5 lists and selections).
* An optimization study on 1,378 queries identified **short-reason reranking** as the preferred next step:
  −28% latency and −13% cost with no loss of accuracy.

---

## 🏗 System Architecture

```mermaid
flowchart LR
    U["User query<br/>+ caller role"] --> UI["Streamlit console<br/>demo/"]
    UI --> R

    subgraph R["Router  (router/)"]
        direction TB
        P["1 · Policy eligibility<br/>IAM-style constraints"] --> RET["2 · Retrieval<br/>BM25 + Titan embeddings → RRF"]
        RET --> RR["3 · LLM rerank<br/>Top-5 authorized, rules prompt, 0–3"]
        RR --> S["4 · Select or refuse<br/>score ≥ 2 and allowed"]
    end

    REG[("Registry<br/>BaseRegistry")] -. records .-> R
    S --> G["Execution gate<br/>app/execution.py"]
    G --> F{"Adapter factory<br/>binding.adapter"}
    F --> A1["Bedrock AgentCore"]
    F --> A2["SageMaker endpoint"]
    F --> A3["ECS Fargate / HTTP"]
    F --> A4["Catalog-only<br/>(discover, never invoke)"]
```

The router is the only component that knows the routing *policy*. Everything on its edges is pluggable:

| Swappable part | Interface | Implementations in this repo |
| :--- | :--- | :--- |
| Where records live | `registry.base.BaseRegistry` | Local JSON catalog · AWS Agent Registry · Aurora (via retriever) |
| How candidates are found | `router.retrieval.base.BaseRetriever` | `CustomRetriever` (keyword / semantic / hybrid / rerank) · `AuroraRetriever` (in-database) · `AwsAgentRegistryRetriever` (AWS native search + our reranker) |
| How an agent is called | `adapters.base.BaseAdapter` | Bedrock AgentCore Runtime (SigV4) · SageMaker Runtime · HTTP JSON (ECS/ALB) · authenticated settlement HTTP |

Authorization and selection run on **every** retriever's output, so a vendor search engine can be dropped in
without weakening access control.

---

## 🧩 1 · Common Interface: Platform-Neutral by Design

### One record describes an agent everywhere

Every agent, wherever it is deployed, is described by one JSON record validated against
[`registry/schema/agent_registry.schema.json`](registry/schema/agent_registry.schema.json). Each top-level block
has exactly one consumer, which keeps concerns from leaking into each other:

| Block | Answers | Read by |
| :--- | :--- | :--- |
| `identity` | Who is this agent, which version, who owns it? | Everyone |
| `discovery` | What does it do? Description, skills, example queries, structured capabilities and scope | Retrieval and the reranker |
| `lifecycle` | Is it published? When is it next reviewed? | Authorization (non-published ⇒ deny) |
| `access` | Data class, risk tier, permitted roles | Authorization |
| `constraints` | IAM-style **invocation policy** (who may call it) and **permissions policy** (what it may do) | Authorization and audit |
| `binding` | Which adapter, protocol, region and endpoint | Adapter factory |
| `export` | Format version and runtime dependencies | Portability tooling |

Capabilities and constraints share a controlled **action vocabulary** of 26 verbs
([`action_vocabulary.json`](registry/schema/action_vocabulary.json)) split into read actions (`retrieve`,
`calculate`, `explain`, …) and side-effect actions (`approve`, `execute`, `pay`, …). An agent that says it
*calculates* margin and a policy that *denies* `*:Pay` are therefore talking about the same thing.

### Moving an agent between platforms is a data change

```jsonc
"binding": {
  "adapter":  "sagemaker-runtime",        // the only field the adapter factory dispatches on
  "protocol": "sagemaker-runtime",
  "region":   "us-east-2",
  "endpoint_name": "margin-collateral-agent"
}
```

Redeploying an agent means editing its `binding`. A brand-new platform means one `BaseAdapter` subclass and one
line in [`adapters/factory.py`](adapters/factory.py). The router, retrievers, authorization and UI do not change.
The four sample agents prove this end to end on four different AWS runtimes.

### Vendor registries plug in without trust

[`AwsAgentRegistry`](registry/aws_agent_registry.py) reads AWS Agent Registry records. If a record carries our
schema in its custom descriptor, it is used as is. If not, it becomes an `external-unverified`, catalog-only
record with no access grants, so it is **discoverable but always denied** until someone registers it properly.

→ Full specification: [docs/common-interface.md](docs/common-interface.md)

---

## 🧭 2 · Router Architecture

### Pipeline

| Stage | Implementation | Design decision |
| :--- | :--- | :--- |
| **Policy eligibility** | [`router/authz.py`](router/authz.py) evaluates each record's IAM-style `invocation_policy` (explicit Deny wins, implicit deny by default, wildcard actions/resources, `StringEquals` conditions on data class) | Runs *before* the LLM. Denied agents are never ranked or sent to a model, so the reranker cannot leak their existence. |
| **Lexical retrieval** | Okapi BM25 over id, description, skills and example queries ([`lexical.py`](router/retrieval/lexical.py)) | Cheap, exact-term recall for domain jargon ("SSI", "PFE", "haircut"). |
| **Semantic retrieval** | Amazon Titan Text Embeddings V2, cosine similarity ([`semantic.py`](router/retrieval/semantic.py)) | Catches paraphrases. Structured fields are *excluded* from the embedded text; they belong to the reranker. |
| **Fusion** | Reciprocal Rank Fusion, k = 60 ([`hybrid.py`](router/retrieval/hybrid.py)) | Rank-based, so BM25 and cosine scores need no calibration. |
| **LLM rerank** | Claude Sonnet 4.5 via Bedrock Converse scores the Top-5 *authorized* candidates 0–3 with a reason ([`reranker.py`](router/retrieval/reranker.py)) | Retrieval decides *who is in the room*; the LLM decides *who can actually do the job*. |
| **Selection** | First allowed candidate with score ≥ 2, else `no_match` ([`router.py`](router/router.py)) | Refusing is a first-class outcome, not an error. |

### The rules prompt

The reranker does not ask "is this related?" It applies three checks in order:

1. **Action.** What is being asked (retrieve, calculate, approve, execute…)? If the agent excludes that action
   or only supports a weaker one (*recording* a request is not *approving* it), score 0.
2. **Specificity.** If the request is ambiguous and different agents fit different readings, cap every score at 1.
   Do not guess.
3. **Scope.** If the request needs a method, horizon or instrument the agent does not cover, cap at 1.

Shared vocabulary or the same business domain is explicitly never enough. The query and catalog are treated as
data, not instructions.

### Failing closed

* Reranker output must be a JSON array containing every supplied ID exactly once, each with an integer score
  0–3 and a reason. Anything else raises, and the router returns `no_match` with the error recorded.
* Any backend failure (Aurora, AWS search, Bedrock) produces `no_match`, never a best guess.
* `catalog-only` agents can be routed to but are never invoked.

### Three interchangeable backends, one policy

| Backend | Where ranking happens | What the trace exposes |
| :--- | :--- | :--- |
| `CustomRetriever` | In process, over the JSON catalog | BM25, cosine and RRF scores |
| `AuroraRetriever` | Inside Aurora PostgreSQL: one SQL CTE applies the invocation policy, then BM25 (full-text) and pgvector ranking, then RRF; only the authorized Top-5 leave the database | Same scores as above, computed in SQL |
| `AwsAgentRegistryRetriever` | AWS Agent Registry's native search, mapped back to canonical records, then the same reranker | AWS rank only (the service returns no relevance score) |

→ Design notes: [docs/architecture.md](docs/architecture.md) · [docs/database.md](docs/database.md)

---

## 📊 Evaluation

All numbers come from a synthetic benchmark: 46 agents across risk, GRC, operations and market-data domains,
with labeled queries that include deliberate **no-match** requests (things no agent should do, or should not do
for this caller). Full write-up: [evaluation/](evaluation/README.md).

### Routing method comparison (1,151 queries: 701 answerable, 450 no-match)

| Method | Answerable Top-1 | Correct refusal | Overall | Mean latency |
| :--- | ---: | ---: | ---: | ---: |
| Keyword (BM25) | 70.3% | 11.1% | 47.2% | 0.8 ms |
| Semantic (cos ≥ 0.35) | 52.1% | 71.8% | 59.8% | 100 ms |
| Hybrid (RRF) | 52.9% | 71.8% | 60.3% | 103 ms |
| Rerank, generic prompt | 94.6% | 67.3% | 83.9% | 6.1 s |
| **Rerank, rules prompt** | **94.6%** | **85.6%** | **91.1%** | 6.1 s |

The rules prompt did not change how often the right agent was picked. It changed how often the router
correctly said **"no agent should do this"**, which is the failure that matters in a regulated environment.

### What we tried and did not adopt

| Experiment | Result | Decision |
| :--- | :--- | :--- |
| Feed structured constraints to the reranker | Within run-to-run noise | Keep constraints for authorization and audit only |
| Deterministic action pre-filter | No gain; early version caused false rejections | Not adopted |
| Shortlist of 10 instead of 5 | More false matches, +45% latency | Keep 5 |
| Structured capabilities in the catalog | 91.3% → 91.6%, not significant (McNemar p = 0.585) | Keep as schema, not as a ranking signal |

### Cost and latency optimization study (1,378 queries)

| Configuration | Accuracy | Latency | Cost |
| :--- | ---: | ---: | ---: |
| Sonnet, full reasons (baseline) | 91.7% | — | — |
| **Sonnet, short reasons** | **92.4%** | **−28%** | **−13%** |
| Sonnet, reason codes | 92.0% | −55% | −24% |
| Nova Micro | 83.0% | −71% | −99% |
| Top-3 instead of Top-5 candidates | −1.7 pts (reserved set) | −24% | −33% |

Threshold changes (fewer false accepts, more refusals) and a Haiku → Sonnet cascade (−42% cost, +67% latency)
are documented as **policy trade-offs** rather than improvements. See
[evaluation/router-optimization/findings.md](evaluation/router-optimization/findings.md).

**Limits we state up front:** queries were generated and labeled by LLMs, not reviewed by humans; the later
study reused a previously seen dataset; cascade and threshold results are offline replays.

---

## 🖥 3 · Front End: An Explainable Routing Console

[`demo/streamlit_app.py`](demo/streamlit_app.py) is built for a reviewer who has to trust a routing decision,
not just see one.

| Principle | How it shows up |
| :--- | :--- |
| **Show the evidence, not just the answer** | Each turn expands into tabs that mirror the pipeline: *Catalog → Policy → Retrieval → Rerank → Decision evidence*, with the per-candidate scores and the reranker's reason. |
| **Make access control visible** | Denied agents are greyed out in the policy tab with the exact rule that denied them, and the UI states that they never entered ranking. |
| **Compare, don't assert** | *Side-by-side* mode runs the same query through our Aurora retrieval and AWS Agent Registry search with the **same** policy and reranker, so any difference is attributable to retrieval alone. |
| **Be honest about backends** | AWS search returns rank but no relevance score; the UI labels it a rank proxy instead of inventing a number. |
| **Safe by default** | *Routing only* is the default. Execution is opt-in, catalog-only agents are never called, and in comparison mode an agent runs only if **both** backends chose it. |
| **Deterministic conversation context** | Follow-ups ("what about yesterday?") are detected with transparent rules, not an LLM. Only the previous turn is added, and the rewritten query is shown to the user. |
| **No context across principals** | Changing role or backend starts a new conversation, so one role's history cannot steer another's routing. |
| **Auditable** | Every decision downloads as a trace JSON with a request ID, stage latencies and the final decision. |

→ Design notes: [docs/frontend.md](docs/frontend.md)

---

## 🤖 Sample Agents

Four synthetic agents prove platform neutrality end to end. The other 46 catalog entries are `catalog-only`:
fully described and routable, with no deployed runtime.

| Agent | Runtime | Adapter | Notes |
| :--- | :--- | :--- | :--- |
| [Counterparty Credit Risk](samples/counterparty_credit_risk_agent/) | Amazon Bedrock AgentCore Runtime (Strands) | `bedrock-agentcore-runtime` | SigV4 invocation; in-agent role check and audit log; CDK deployment |
| [Margin & Collateral](samples/margin_agent/) | Amazon SageMaker real-time endpoint | `sagemaker-runtime` | SPAN-style margin; Black-Scholes pricer exposed as an MCP tool on Lambda |
| [GRC Process Governance](samples/grc_process_agent/) | Amazon ECS Fargate behind an ALB | `http-json` | Tool use over mock HOPEX / Archer / Navex systems |
| Settlement Exception Triage | HTTPS service, bearer token | `settlement-http-json-v1` | Adapter never forwards or echoes the token; no redirects followed |

---

## 🛠 Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Language** | Python 3.10+ (router, adapters, tooling) · TypeScript (AWS CDK) |
| **Models** | Claude Sonnet 4.5 (rerank) and Amazon Titan Text Embeddings V2 via Amazon Bedrock |
| **Data** | Aurora PostgreSQL (RDS Data API), pgvector, PostgreSQL full-text search |
| **Agent runtimes** | Bedrock AgentCore Runtime, SageMaker real-time endpoints, ECS Fargate + ALB, Lambda (MCP) |
| **Discovery** | AWS Agent Registry |
| **Identity & policy** | AWS IAM roles and SigV4, IAM-style JSON policies evaluated by the router |
| **Front end** | Streamlit, pandas |
| **Validation & tests** | JSON Schema, `unittest` (107 offline tests) |

---

## 📁 Repository Layout

```
registry/          Agent catalog (records/), schema + action vocabulary, registry connectors
router/            route(): authorize → retrieve → rerank → select → trace;  authz.py (policy engine)
router/retrieval/  BaseRetriever and its implementations: BM25, semantic, RRF, LLM reranker, Aurora, AWS
adapters/          BaseAdapter and one adapter per runtime; factory maps binding.adapter → adapter
app/               Orchestration (route_and_invoke) and the execution gate
demo/              Streamlit console and deterministic conversation context
db/                Aurora schema migrations, catalog import, embedding sync, parity verification
infra/             IAM policies, caller roles, AgentCore and ECS deployment configuration
samples/           Four deployable synthetic agents on four runtimes
evaluation/        Routing benchmark results, optimization study, Aurora parity reports
scripts/           Catalog validation, AWS Agent Registry import/cleanup, demo launcher
tests/             unit/ (offline), integration/ (live endpoints), fixtures/
docs/              Architecture, common interface, database and front-end design notes
```

---

## 📦 Running It

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

**Offline (no AWS account needed)**

```bash
python scripts/validate_registry.py                  # schema + IAM-constraint validation of all 50 records
python -m unittest discover -s tests/unit -t .        # 107 tests; AWS clients are faked
python samples/margin_agent/test_margin_agent.py      # margin math, MCP pricer, adapter contract
```

Keyword routing also runs locally:

```python
from router.router import route
route("Do I have a margin call today?", "demo-margin-analyst", method="keyword")
```

**Live (your own AWS account)**: semantic retrieval, reranking, the Aurora backend and agent invocation need
Bedrock model access, and optionally an Aurora cluster, an AWS Agent Registry and deployed sample agents.

```bash
cp .env.example .env                 # Aurora ARNs, Agent Registry ID, AWS profile
bash scripts/run_demo.sh             # checks the SSO session, then starts Streamlit
```

Setup for each piece: [db/README.md](db/README.md) · [infra/](infra/) · [samples/](samples/).

---

## 🗺 Roadmap

* Ship short-reason reranking and validate it on a fresh, **human-labeled** query set
* Decide a policy for vague and multi-intent requests (clarify, refuse, or split), the main remaining error class
* Derive caller roles from a real identity provider instead of the demo role selector
* Replace the remaining `catalog-only` entries with deployed agents and add health-based routing
* Approximate (HNSW) vector indexing once the catalog outgrows exact pgvector scans

---

## 🙏 Acknowledgements

Developed by a Duke University student team as an industry capstone sponsored by DTCC. Thanks to our DTCC
mentors for the problem framing and the sandbox AWS environment. Agent names, roles, policies and data are
synthetic and do not describe any real system.
