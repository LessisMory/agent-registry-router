# Front End: Explainable Routing Console

Source: [`demo/streamlit_app.py`](../demo/streamlit_app.py), [`demo/conversation.py`](../demo/conversation.py),
[`app/execution.py`](../app/execution.py).

## Who it is for

The console is built for the people who have to **approve** an AI router in a regulated firm: risk, compliance
and platform owners. They care less about the selected agent than about *why* it was selected, *who else was
considered*, and *whether anything was hidden from or exposed to the wrong caller*. Every design choice below
follows from that audience.

## Layout

```
┌──────────────── Sidebar ────────────────┐  ┌──────────────────── Conversation ─────────────────────┐
│ Routing backend                          │  │ user: "Why did my initial margin go up?"               │
│   ○ Custom Aurora retrieval              │  │   role: demo-margin-analyst · mode: Side-by-side       │
│   ○ AWS Agent Registry search            │  │ assistant: Both backends selected                      │
│   ● Side-by-side comparison              │  │            margin-collateral-agent                     │
│ Demo role       [demo-margin-analyst ▾]  │  │   Routing comparison summary (table)                  │
│ Agent execution [Routing only        ▾]  │  │   ▸ View Custom Aurora evidence                        │
│ [Clear conversation]                     │  │       0 Catalog │ 1 Policy │ 2 Retrieval │ 3 Rerank │ │
│ Conversation: 3f2a9c1e                   │  │       Decision evidence  [Download trace JSON]        │
└──────────────────────────────────────────┘  └────────────────────────────────────────────────────────┘
```

## Design principles

### 1. The UI mirrors the pipeline

The evidence view has one tab per routing stage, in execution order:

| Tab | Shows |
| :--- | :--- |
| 0 · Catalog | Every agent the backend returned, before any decision |
| 1 · Policy | Allow / deny per agent, the policy source (`constraints`, `access.roles`, `lifecycle`) and the exact rule (`explicit deny by …`, `implicit deny`) |
| 2 · Retrieval | Keyword rank and score, semantic rank and score, RRF score; or AWS native rank |
| 3 · Rerank | The Top-5 shortlist, then the reranker's 0–3 score and written reason for each |
| Decision evidence | The selected agent and score, or a statement that no permitted agent met the threshold |

A reviewer can follow a decision from catalog to answer without reading logs.

### 2. Access control is visible, not implied

Denied rows are greyed out and the caption states that denied agents *never entered ranking or reranking*. This
makes the policy-first property something a reviewer can see in every request rather than take on trust.

### 3. Compare on equal terms

Side-by-side mode runs our Aurora retrieval and AWS Agent Registry search with the **same** caller role,
**same** policy engine and **same** reranker. A summary table lists catalog size, policy-allowed count,
retrieved count, top retrieved agent, final decision, latency and status for each, so a difference in outcome
can be attributed to retrieval alone.

### 4. Never invent numbers

AWS Agent Registry search returns an order, not a relevance score. The UI labels its column *Rank proxy
(1 / AWS rank)* and says so in a caption, instead of presenting it as comparable to BM25 or cosine scores.

### 5. Safe by default

* The default execution mode is **Routing only**.
* *Invoke when a deployed agent is selected* is opt-in per session.
* `catalog-only` agents are reported as selected but never called.
* In comparison mode, the execution gate invokes an agent **only if every backend selected the same agent**.
  A UI comparison can therefore never call two different runtimes for one request.
* Invocation failures are shown separately from routing results, with adapter, invocation ID and latency.

### 6. Conversation context you can audit

Follow-up questions ("what about yesterday?", "and the collateral?") need the previous turn to route correctly.
Instead of asking an LLM to rewrite the query, `demo/conversation.py` uses four transparent regular-expression
rules to detect a follow-up and then prepends **only the immediately preceding** request and its routing
result. The UI flags that context was applied and shows the exact rewritten query. Identical input always
produces identical routing input.

### 7. No context across principals

Changing the role, backend or execution mode starts a new conversation with a new ID. A previous role's
requests can never shape another role's routing.

### 8. Every decision is exportable

Each evidence panel offers the full trace as JSON: request ID, query, caller role, method, per-stage candidates
and latencies, and the final decision. This is the artifact an audit or incident review would attach.

## What it deliberately is not

* Not an end-user chat product. It is a review and demonstration console for routing behavior.
* Not an identity system. The role selector stands in for an identity provider; production roles must come
  from a trusted IdP, and deployed agents re-check the role themselves.
