"""Offline tests for router/authz.py and select_candidates on tests/fixtures/records. No network, no adapter calls, no model."""
import contextlib
import copy
import io
import itertools
import os
import unittest
from pathlib import Path
from unittest import mock

from registry.loader import constraints_problems, load_records
from router import authz
from router.authz import authorize_candidates, authorize_record
from router.policy import is_allowed
from router.router import MIN_ROUTING_SCORE, route, select_candidates


ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "records"
FIXTURE_RECORDS = load_records(FIXTURE_DIR)
DEMO_ROLES = [
    "demo-all-access",
    "demo-grc-analyst",
    "demo-ops-analyst",
    "demo-risk-analyst",
    "demo-unauthorized-user",
]
RECORDS = {record["identity"]["id"]: record for record in FIXTURE_RECORDS}
RISK = RECORDS["counterparty-credit-risk-agent"]
GRC = RECORDS["grc-process-governance-agent"]
SETTLEMENT = RECORDS["settlement-exception-triage"]


def plain_record(resource_id, roles, status="published"):
    """A record without constraints, so authorization falls back to access.roles."""
    return {
        "identity": {"id": resource_id},
        "lifecycle": {"status": status},
        "access": {"roles": roles, "data_class": "synthetic"},
        "binding": {"adapter": "http-json", "protocol": "https"},
    }


def with_statements(record, statements):
    record = copy.deepcopy(record)
    record["constraints"]["invocation_policy"]["Statement"] = statements
    return record


class AuthorizeRecordTest(unittest.TestCase):
    def test_constraints_allow_and_implicit_deny(self):
        self.assertEqual(authorize_record(RISK, "demo-risk-analyst"), {
            "decision": "allow",
            "reason": "allowed by AllowRegisteredCallerRoles",
            "policy_source": "constraints",
        })
        self.assertEqual(authorize_record(RISK, "demo-ops-analyst"), {
            "decision": "deny",
            "reason": "implicit deny (no matching Allow)",
            "policy_source": "constraints",
        })

    def test_fallback_to_access_roles_without_constraints(self):
        record = plain_record("plain-agent", ["demo-ops-analyst"])
        self.assertEqual(authorize_record(record, "demo-ops-analyst"), {
            "decision": "allow", "reason": "role in access.roles", "policy_source": "access.roles"})
        self.assertEqual(authorize_record(record, "demo-risk-analyst"), {
            "decision": "deny", "reason": "role not in access.roles", "policy_source": "access.roles"})
        other_schema = dict(record, constraints={"schema": "something-else"})
        self.assertEqual(authorize_record(other_schema, "demo-ops-analyst")["policy_source"], "access.roles")

    def test_demo_all_access_bypass_is_labelled(self):
        for record in RECORDS.values():
            result = authorize_record(record, "demo-all-access")
            self.assertEqual(result["decision"], "allow")
            self.assertEqual(result["policy_source"], "demo-bypass")
            self.assertIn("demo only", result["reason"])

    def test_unpublished_is_denied_even_for_demo_all_access(self):
        for record in (copy.deepcopy(RISK), plain_record("draft-agent", ["demo-all-access"])):
            record["lifecycle"]["status"] = "draft"
            for role in ("demo-all-access", "demo-risk-analyst"):
                self.assertEqual(authorize_record(record, role), {
                    "decision": "deny", "reason": "lifecycle status is draft", "policy_source": "lifecycle"})

    def test_explicit_deny_wins_over_allow(self):
        statements = RISK["constraints"]["invocation_policy"]["Statement"] + [{
            "Sid": "FreezeAgent", "Effect": "Deny", "Action": "registry:InvokeAgent",
            "Resource": "dtcc:registry:agent/counterparty-credit-risk-agent",
        }]
        result = authorize_record(with_statements(RISK, statements), "demo-risk-analyst")
        self.assertEqual((result["decision"], result["reason"]), ("deny", "explicit deny by FreezeAgent"))

    def test_data_class_condition_mismatch_is_denied(self):
        record = copy.deepcopy(RISK)
        record["access"]["data_class"] = "confidential"
        self.assertEqual(authorize_record(record, "demo-risk-analyst")["decision"], "deny")

    def test_authorize_candidates_keeps_order_and_fields(self):
        candidates = [{"record": SETTLEMENT, "score": 7, "extra": "x"}, {"record": RISK, "score": 1}]
        result = authorize_candidates(candidates, "demo-ops-analyst")
        self.assertEqual([r["record"]["identity"]["id"] for r in result],
                         ["settlement-exception-triage", "counterparty-credit-risk-agent"])
        self.assertEqual(result[0]["extra"], "x")
        self.assertEqual([r["decision"] for r in result], ["allow", "deny"])
        self.assertNotIn("decision", candidates[0])  # input is not modified


class SelectCandidatesTest(unittest.TestCase):
    def test_denied_top_candidate_is_skipped(self):
        candidates = [{"record": RISK, "score": 9}, {"record": SETTLEMENT, "score": 5}]
        result = select_candidates(candidates, "demo-ops-analyst", MIN_ROUTING_SCORE)
        self.assertEqual(result["status"], "selected")
        self.assertEqual(result["resource"]["identity"]["id"], "settlement-exception-triage")
        trace = {row["resource_id"]: row for row in result["candidates"]}
        self.assertEqual(trace["counterparty-credit-risk-agent"]["decision"], "deny")
        self.assertFalse(trace["counterparty-credit-risk-agent"]["allowed"])
        for row in result["candidates"]:
            for key in ("resource_id", "score", "allowed", "decision", "reason", "policy_source",
                        "meets_threshold", "adapter", "protocol"):
                self.assertIn(key, row)

    def test_float_scores_from_any_retriever(self):
        candidates = [{"record": GRC, "score": 0.83}, {"record": RISK, "score": 0.41}]
        result = select_candidates(candidates, "demo-risk-analyst", 0.4)
        self.assertEqual(result["resource"]["identity"]["id"], "counterparty-credit-risk-agent")
        self.assertEqual(result["score"], 0.41)
        none = select_candidates(candidates, "demo-unauthorized-user", 0.4)
        self.assertEqual((none["status"], none["resource"]), ("no_match", None))
        self.assertEqual(len(none["candidates"]), 2)


class BehaviourUnchangedTest(unittest.TestCase):
    def test_parity_with_is_allowed_for_every_record_and_demo_role(self):
        for record, role in itertools.product(RECORDS.values(), DEMO_ROLES):
            self.assertEqual(
                authorize_record(record, role)["decision"] == "allow",
                is_allowed(record, role),
                (record["identity"]["id"], role),
            )

    def test_routing_results_unchanged(self):
        trd = "Why did TRD-1001 fail, and which mock review queue is recommended?"
        margin = "How should I triage a margin shortfall?"
        expected = [
            (trd, "demo-all-access", "settlement-exception-triage"),
            (trd, "demo-ops-analyst", "settlement-exception-triage"),
            (trd, "demo-risk-analyst", None),
            ("What is a settlement exception?", "demo-all-access", "settlement-exception-triage"),
            (margin, "demo-ops-analyst", None),
            (margin, "demo-risk-analyst", "counterparty-credit-risk-agent"),
        ]
        for query, role, resource_id in expected:
            result = route(query=query, caller_role=role, records=FIXTURE_RECORDS)
            chosen = result["resource"]["identity"]["id"] if result["resource"] else None
            self.assertEqual(chosen, resource_id, (query, role))
            self.assertEqual(len(result["candidates"]), len(RECORDS))


class RecordConstraintsTest(unittest.TestCase):
    def test_constraints_checks_pass_on_fixture_records(self):
        for record in FIXTURE_RECORDS:
            self.assertEqual(constraints_problems(record), [], record["identity"]["id"])

    def test_every_record_has_constraints_matching_access_roles(self):
        self.assertEqual(len(RECORDS), 4)
        for record in RECORDS.values():
            constraints = record["constraints"]
            self.assertEqual(constraints["schema"], "iam-style-v1")
            roles = constraints["invocation_policy"]["Statement"][0]["Principal"]["DtccRole"]
            self.assertEqual(roles, record["access"]["roles"])
        self.assertEqual(RISK["constraints"]["aws_enforcement"]["caller_iam_role"], "capstone-caller-risk-analyst")


class DemoAuthorizationSectionTest(unittest.TestCase):
    """Exercises the policy table in the Streamlit comparison UI without live AWS calls."""

    @staticmethod
    def fake_route(query, caller_role, **kwargs):
        from router.retrieval.custom import trace_candidates
        from router.authz import authorize_candidates

        routed = route(query=query, caller_role=caller_role, records=FIXTURE_RECORDS)
        policy = authorize_candidates([{"record": record, "score": 0} for record in FIXTURE_RECORDS], caller_role)
        routed["trace"] = {
            "request_id": "fixture", "latency_ms": 1,
            "decision": {"resource_id": (routed["resource"] or {}).get("identity", {}).get("id"),
                         "score": routed["score"]},
            "stages": {
                "catalog": {"candidates": trace_candidates(policy)},
                "policy_eligibility": {"candidates": trace_candidates(policy)},
                "hybrid": {"candidates": []}, "shortlist": {"candidates": []},
                "rerank": {"candidates": []},
            },
        }
        return routed

    def run_page(self, role, query):
        from streamlit.testing.v1 import AppTest

        with mock.patch("router.router.route", side_effect=self.fake_route):
            at = AppTest.from_file(os.path.join(ROOT, "demo", "streamlit_app.py"), default_timeout=30).run()
            at.selectbox[1].set_value(role).run()
            at.chat_input[0].set_value(query).run()
        return at

    def test_authorization_section_for_risk_analyst(self):
        at = self.run_page("demo-risk-analyst", "How should I triage a margin shortfall?")
        self.assertEqual(len(at.exception), 0)
        table = at.dataframe[1].value
        rows = {row["Agent"]: row for row in table.to_dict("records")}
        self.assertEqual(rows["counterparty-credit-risk-agent"]["Decision"], "ALLOW")
        self.assertEqual(rows["counterparty-credit-risk-agent"]["Reason"], "allowed by AllowRegisteredCallerRoles")
        self.assertEqual(rows["settlement-exception-triage"]["Decision"], "DENY")
        self.assertEqual(rows["settlement-exception-triage"]["Policy source"], "IAM-style constraints")

    def test_demo_all_access_caption_and_no_match_path(self):
        at = self.run_page("demo-all-access", "Why did TRD-1001 fail?")
        self.assertTrue(any("demo only" in c.value for c in at.caption))
        rows = at.dataframe[1].value.to_dict("records")
        self.assertTrue(all(row["Policy source"] == "demo bypass" for row in rows))
        at = self.run_page("demo-unauthorized-user", "Why did TRD-1001 fail?")
        self.assertEqual(len(at.exception), 0)
        self.assertTrue(all(row["Decision"] == "DENY" for row in at.dataframe[1].value.to_dict("records")))
        self.assertTrue(any("No authorized candidate" in w.value for w in at.warning))


if __name__ == "__main__":
    unittest.main()
