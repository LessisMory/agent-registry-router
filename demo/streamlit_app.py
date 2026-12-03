"""Interactive comparison demo for Aurora routing and AWS Agent Registry search."""
import json
import uuid

import pandas as pd
import streamlit as st

from app.execution import invoke_routing_results
from demo.conversation import contextualize_query
from registry.aws_agent_registry import AwsAgentRegistry
from router.retrieval.aurora import AuroraRetriever
from router.retrieval.aws_agent_registry import AwsAgentRegistryRetriever
from router.router import route


POLICY_SOURCE_LABELS = {
    "constraints": "IAM-style constraints", "access.roles": "access.roles",
    "demo-bypass": "demo bypass", "lifecycle": "lifecycle",
}
STAGE_LABELS = {
    "catalog": "Catalog loaded", "policy_eligibility": "Policy eligibility evaluated",
    "keyword": "Keyword retrieval completed", "semantic": "Semantic retrieval completed",
    "hybrid": "Hybrid retrieval completed", "aws_search": "AWS Registry search completed",
    "shortlist": "Rerank shortlist created", "rerank": "LLM reranking completed",
}
ROLES = ["demo-all-access", "demo-grc-analyst", "demo-ops-analyst", "demo-risk-analyst",
         "demo-margin-analyst", "demo-unauthorized-user"]
BACKEND_OPTIONS = {
    "Custom Aurora retrieval": "aurora",
    "AWS Agent Registry search": "aws",
    "Side-by-side comparison": "comparison",
}
EXECUTION_OPTIONS = ("Routing only", "Invoke when a deployed agent is selected")


def stage(trace, name):
    return trace.get("stages", {}).get(name, {})


def retrieval_stage(trace):
    for name in ("hybrid", "semantic", "keyword", "aws_search"):
        found = stage(trace, name)
        if found:
            return name, found
    return "", {}


def policy_rows(candidates):
    return [{
        "Agent": c["resource_id"], "Decision": c.get("decision", "unknown").upper(),
        "Policy source": POLICY_SOURCE_LABELS.get(c.get("policy_source"), c.get("policy_source", "—")),
        "Reason": c.get("reason", "—"),
    } for c in candidates]


def catalog_table(candidates):
    rows = [{"Agent": c["resource_id"], "Pipeline status": "Active"} for c in candidates]
    return pd.DataFrame(rows)


def policy_table(candidates):
    frame = pd.DataFrame(policy_rows(candidates))
    if frame.empty:
        return frame
    return frame.style.apply(
        lambda row: ["color: #9ca3af; background-color: #f3f4f6"] * len(row)
        if row["Decision"] != "ALLOW" else [""] * len(row), axis=1,
    )


def ranking_rows(candidates, source, reranked=False):
    rows = []
    for c in candidates:
        if source == "aws_search":
            row = {
                "Agent": c["resource_id"], "Displayed rank": c.get("rank", "—"),
                "AWS native rank": c.get("aws_rank", "—"),
                "Rank proxy (1 / AWS rank)": c.get("score", "—"),
            }
        else:
            row = {
                "Agent": c["resource_id"], "Rank": c.get("rank", "—"),
                "Hybrid score": c.get("hybrid_score", c.get("score", "—")),
                "Keyword rank": c.get("keyword_rank", "—"), "Keyword score": c.get("keyword_score", "—"),
                "Semantic rank": c.get("semantic_rank", "—"), "Semantic score": c.get("semantic_score", "—"),
            }
        if reranked:
            row["Rerank score (0–3)"] = c.get("score", "—")
            row["Rerank reason"] = c.get("rerank_reason", "—")
        rows.append(row)
    return rows


def render_trace(trace, backend_label):
    source, retrieval = retrieval_stage(trace)
    source_label = "AWS Agent Registry" if source == "aws_search" else "Aurora"
    st.caption(
        f"{backend_label} · Request {trace.get('request_id', '—')} · {trace.get('latency_ms', '—')} ms · "
        "ranking scope: authorized candidates only"
    )
    catalog, policy = stage(trace, "catalog"), stage(trace, "policy_eligibility")
    shortlist, rerank = stage(trace, "shortlist"), stage(trace, "rerank")
    tabs = st.tabs(["0. Catalog", "1. Policy", f"2. {source_label} retrieval", "3. Rerank", "Decision evidence"])

    with tabs[0]:
        st.caption(f"The registry starts with every agent available from {source_label}. No eligibility decision has been applied yet.")
        st.dataframe(catalog_table(catalog.get("candidates", [])), hide_index=True, width="stretch")
    with tabs[1]:
        st.caption("Denied agents are greyed out and never enter ranking or reranking.")
        policy_candidates = policy.get("candidates", [])
        st.dataframe(policy_table(policy_candidates), hide_index=True, width="stretch")
        if any(candidate.get("policy_source") == "demo-bypass" for candidate in policy_candidates):
            st.caption("demo-all-access bypasses role checks (demo only).")
    with tabs[2]:
        if source == "aws_search":
            st.caption("AWS provides native rank, not raw keyword, semantic, or hybrid relevance scores.")
            if retrieval.get("unmatched_aws_records"):
                st.warning("AWS returned records that could not be mapped to a canonical policy record: "
                           + ", ".join(filter(None, retrieval["unmatched_aws_records"])))
        else:
            st.caption("Custom Aurora exposes BM25, semantic, and reciprocal-rank fusion evidence.")
        st.dataframe(ranking_rows(retrieval.get("candidates", []), source), hide_index=True, width="stretch")
    with tabs[3]:
        if shortlist:
            st.caption(f"Top {shortlist.get('limit', '—')} authorized candidates enter the same LLM reranker.")
            st.dataframe(ranking_rows(shortlist.get("candidates", []), source), hide_index=True, width="stretch")
        if rerank.get("status") == "error":
            st.error(rerank.get("error", "Reranking failed."))
        elif rerank:
            st.dataframe(ranking_rows(rerank.get("candidates", []), source, reranked=True),
                         hide_index=True, width="stretch")
    with tabs[4]:
        decision = trace.get("decision", {})
        if decision.get("resource_id"):
            st.success(f"Selected **{decision['resource_id']}** with rerank score **{decision.get('score', '—')}**.")
        else:
            st.warning("No authorized candidate met the required relevance threshold.")
        st.download_button(
            f"Download {backend_label} trace JSON", json.dumps(trace, indent=2),
            file_name=f"routing-trace-{backend_label.lower().replace(' ', '-')}-{trace.get('request_id', 'run')}.json",
            mime="application/json", key=f"download-{backend_label}-{trace.get('request_id', 'run')}",
        )


def normalise_result(routed):
    record = routed.get("resource") or {}
    binding = record.get("binding", {})
    return {**routed, "resource_id": record.get("identity", {}).get("id"),
            "adapter": binding.get("adapter"), "protocol": binding.get("protocol")}


def run_backend(query, role, backend):
    if backend == "aurora":
        return normalise_result(route(query=query, caller_role=role, method="rerank",
                                      retriever=AuroraRetriever(), include_trace=True))
    try:
        registry = AwsAgentRegistry()
        retriever = AwsAgentRegistryRetriever(rerank=True, max_results=20)
        return normalise_result(route(query=query, caller_role=role, method="rerank", include_trace=True,
                                      registry=registry, retriever=retriever))
    except Exception as exc:
        return normalise_result({"status": "no_match", "resource": None, "score": 0,
                                 "candidates": [], "latency_ms": 0,
                                 "error": f"AWS Registry setup failed: {type(exc).__name__}: {exc}"})


def comparison_row(label, result):
    trace = result.get("trace", {})
    _, retrieval = retrieval_stage(trace)
    policy = stage(trace, "policy_eligibility").get("candidates", [])
    candidates = retrieval.get("candidates", [])
    return {
        "Backend": label,
        "Catalog agents": len(stage(trace, "catalog").get("candidates", [])),
        "Policy allowed": sum(c.get("decision") == "allow" for c in policy),
        "Retrieved candidates": len(candidates),
        "Top retrieved": candidates[0]["resource_id"] if candidates else "—",
        "Final decision": result.get("resource_id") or "No match",
        "Latency (ms)": result.get("latency_ms", "—"),
        "Status": "Error" if result.get("error") else result.get("status", "—"),
    }


def render_result(result, label):
    if result.get("error"):
        st.error(result["error"])
    if result.get("trace"):
        render_trace(result["trace"], label)
    if result.get("status") == "selected":
        st.success(f"Routed to **{result['resource_id']}**")
        st.caption(f"Adapter: `{result['adapter']}` · Protocol: `{result['protocol']}`")


def render_invocation(invocation):
    status = invocation.get("status")
    if status == "disabled":
        st.caption("Agent execution is disabled; this turn demonstrates routing only.")
    elif status == "catalog_only":
        st.info(f"**{invocation['agent_id']}** was selected but is catalog-only, so no runtime was called.")
    elif status in ("not_selected", "no_consensus"):
        st.info(f"Agent invocation skipped: {invocation['reason']}")
    elif status == "error":
        st.error(f"Routing succeeded, but invocation of **{invocation['agent_id']}** failed: {invocation['error']}")
        st.caption(f"Adapter: `{invocation.get('adapter')}` · Invocation: `{invocation.get('invocation_id')}` · "
                   f"{invocation.get('latency_ms')} ms")
    elif status == "success":
        st.subheader(f"Response from {invocation['agent_id']}")
        response = invocation.get("response")
        if isinstance(response, str):
            st.markdown(response)
        else:
            st.json(response)
        st.caption(f"Adapter: `{invocation.get('adapter')}` · Protocol: `{invocation.get('protocol')}` · "
                   f"Invocation: `{invocation.get('invocation_id')}` · {invocation.get('latency_ms')} ms")


def render_run(run):
    with st.chat_message("user"):
        st.markdown(run["query"])
        st.caption(f"Role: `{run['role']}` · Mode: `{run['mode']}`")
    with st.chat_message("assistant"):
        results = run["results"]
        if run.get("context"):
            st.caption("Conversation context from the previous turn was applied to routing.")
            with st.expander("View contextualized routing query", expanded=False):
                st.code(run["routing_query"], language=None)
        if len(results) == 1:
            label, result = next(iter(results.items()))
            if result.get("error"):
                st.error(f"{label} could not complete routing.")
            elif result.get("resource_id"):
                st.success(f"{label} selected **{result['resource_id']}**.")
            else:
                st.warning(f"{label} found no permitted, sufficiently relevant agent.")
            with st.expander(f"View {label} routing evidence", expanded=False):
                render_result(result, label)
            render_invocation(run["invocation"])
            return
        selected = {label: result.get("resource_id") for label, result in results.items()}
        selected_ids = {agent_id for agent_id in selected.values() if agent_id}
        if len(selected_ids) == 1 and all(selected.values()):
            st.success(f"Both backends selected **{next(iter(selected_ids))}**.")
        elif not selected_ids:
            st.warning("Neither backend selected a permitted, sufficiently relevant agent.")
        else:
            st.warning("The backends produced different final decisions; inspect the comparison evidence below.")
        st.subheader("Routing comparison summary")
        st.dataframe(pd.DataFrame([comparison_row(label, result) for label, result in results.items()]),
                     hide_index=True, width="stretch")
        render_invocation(run["invocation"])
        for label, result in results.items():
            with st.expander(f"View {label} evidence", expanded=False):
                render_result(result, label)


def clear_routing_history():
    """Start a new conversation when the principal or comparison mode changes."""
    st.session_state.conversation_turns = []
    st.session_state.conversation_id = str(uuid.uuid4())


st.set_page_config(page_title="DTCC Smart Router", layout="wide")
st.title("DTCC Enterprise Agent Registry & Smart Router")
st.caption("Policy-first, explainable routing: compare Custom Aurora retrieval with AWS Agent Registry search.")

if "conversation_turns" not in st.session_state:
    st.session_state.conversation_turns = []
if "conversation_id" not in st.session_state:
    st.session_state.conversation_id = str(uuid.uuid4())

with st.sidebar:
    st.subheader("Demo controls")
    mode_label = st.selectbox(
        "Routing backend", list(BACKEND_OPTIONS), index=0,
        key="routing_backend", on_change=clear_routing_history,
    )
    role = st.selectbox(
        "Demo role", ROLES, key="conversation_role", on_change=clear_routing_history,
    )
    execution_label = st.selectbox(
        "Agent execution", EXECUTION_OPTIONS, key="agent_execution", on_change=clear_routing_history,
        help="Execution is opt-in. Comparison mode invokes once only when both backends select the same deployed agent.",
    )
    if st.button("Clear conversation"):
        clear_routing_history()
        st.rerun()
    st.caption(f"Conversation: `{st.session_state.conversation_id[:8]}`")
    st.caption("Both paths use the same role policy and LLM reranker. Aurora exposes retrieval scores; AWS exposes rank only.")

mode_help = {
    "Custom Aurora retrieval": "Current mode: **Custom Aurora** — BM25 + semantic + hybrid retrieval, followed by LLM reranking.",
    "AWS Agent Registry search": "Current mode: **AWS Agent Registry** — AWS native search, followed by the same policy and LLM reranker.",
    "Side-by-side comparison": "Current mode: **Side-by-side** — the next request runs through both backends and compares their outcomes.",
}
st.info(mode_help[mode_label])

for turn in st.session_state.conversation_turns:
    render_run(turn)

query = st.chat_input("Ask the router which agent should handle your request…")

if query and query.strip():
    routing_query, context = contextualize_query(query, st.session_state.conversation_turns)
    backend = BACKEND_OPTIONS[mode_label]
    requested = ["aurora", "aws"] if backend == "comparison" else [backend]
    results = {}
    execution_enabled = execution_label == "Invoke when a deployed agent is selected"
    with st.status("Running routing evaluation…", expanded=True) as status:
        for active in requested:
            label = "Custom Aurora" if active == "aurora" else "AWS Agent Registry"
            status.write(f"Running {label}…")
            results[label] = run_backend(routing_query, role, active)
            state = "failed" if results[label].get("error") else "complete"
            status.write(f"{'✗' if state == 'failed' else '✓'} {label} {state}")
        if execution_enabled:
            status.write("Evaluating the selected agent runtime binding…")
        invocation = invoke_routing_results(
            results, routing_query, role, enabled=execution_enabled,
        )
        if execution_enabled:
            if invocation["status"] == "success":
                status.write(f"✓ Invoked {invocation['agent_id']} ({invocation['latency_ms']} ms)")
            elif invocation["status"] == "error":
                status.write(f"✗ Runtime invocation failed for {invocation['agent_id']}")
            else:
                status.write(f"• Invocation skipped: {invocation.get('reason', invocation['status'])}")
        failed = any(result.get("error") for result in results.values()) or invocation["status"] == "error"
        status.update(label="Routing workflow completed" if not failed else "Routing workflow completed with errors",
                      state="error" if failed else "complete")
    turn = {
        "query": query.strip(), "routing_query": routing_query, "context": context,
        "role": role, "mode": mode_label, "results": results,
        "turn": len(st.session_state.conversation_turns) + 1,
    }
    turn["invocation"] = invocation
    st.session_state.conversation_turns.append(turn)
    render_run(turn)
