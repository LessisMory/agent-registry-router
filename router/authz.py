"""Per-candidate authorization for discovered agents.

Runs after candidates are generated and before one is selected, so it does not
depend on how candidates were retrieved (lexical, semantic or Aurora). Records
with an iam-style-v1 `constraints` block are checked against their
invocation_policy; records without one fall back to `access.roles`.

These policies are declarative registry metadata evaluated in Python. They do
not call AWS and do not replace the agent's own IAM or token checks.
"""
import fnmatch

from router.policy import DEMO_ALL_ACCESS_ROLE


INVOKE_ACTION = "registry:InvokeAgent"
CONSTRAINTS_SCHEMA = "iam-style-v1"


# evaluate(), matches() and as_list() are the single implementation of the IAM-style policy check;
# registry/loader.py reuses as_list() for catalog validation.
def as_list(x):
    return x if isinstance(x, list) else [x]


def matches(patterns, value):
    return any(fnmatch.fnmatchcase(value.lower(), p.lower()) for p in as_list(patterns))


def evaluate(statements, action, resource, principal_role=None, context=None):
    context = context or {}
    allowed, why = False, "implicit deny (no matching Allow)"
    for s in statements:
        if not matches(s["Action"], action) or not matches(s.get("Resource", "*"), resource):
            continue
        if "Principal" in s and principal_role not in as_list(s["Principal"].get("DtccRole", [])):
            continue
        cond = s.get("Condition", {}).get("StringEquals", {})
        if any(context.get(k) != v for k, v in cond.items()):
            continue
        if s["Effect"] == "Deny":
            return False, f"explicit deny by {s.get('Sid', '?')}"
        allowed, why = True, f"allowed by {s.get('Sid', '?')}"
    return allowed, why


def authorize_record(record: dict, caller_role: str) -> dict:
    status = record["lifecycle"]["status"]
    if status != "published":
        return {
            "decision": "deny",
            "reason": f"lifecycle status is {status}",
            "policy_source": "lifecycle",
        }

    if caller_role == DEMO_ALL_ACCESS_ROLE:
        return {
            "decision": "allow",
            "reason": "demo-all-access bypass (demo only)",
            "policy_source": "demo-bypass",
        }

    constraints = record.get("constraints")
    if isinstance(constraints, dict) and constraints.get("schema") == CONSTRAINTS_SCHEMA:
        resource_id = record["identity"]["id"]
        allowed, why = evaluate(
            constraints["invocation_policy"]["Statement"],
            INVOKE_ACTION,
            f"dtcc:registry:agent/{resource_id}",
            principal_role=caller_role,
            context={"dtcc:DataClass": record["access"].get("data_class")},
        )
        return {
            "decision": "allow" if allowed else "deny",
            "reason": why,
            "policy_source": "constraints",
        }

    allowed = caller_role in record["access"].get("roles", [])
    return {
        "decision": "allow" if allowed else "deny",
        "reason": "role in access.roles" if allowed else "role not in access.roles",
        "policy_source": "access.roles",
    }


def authorize_candidates(candidates: list[dict], caller_role: str) -> list[dict]:
    """Return the candidates in the same order, each with decision, reason and policy_source added."""
    return [
        {**candidate, **authorize_record(candidate["record"], caller_role)}
        for candidate in candidates
    ]
