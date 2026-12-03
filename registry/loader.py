"""Load and validate the production agent catalog (registry/records/).

    python -m registry.loader validate            # schema + IAM constraints + duplicate IDs
    python -m registry.loader validate DIR        # another catalog directory

registry/records/ is the only production catalog. Each record must match
registry/schema/agent_registry.schema.json, carry an iam-style-v1 `constraints` block whose
invocation roles equal access.roles, and have a unique identity.id.
"""
import json
import re
import sys
from pathlib import Path

from router.authz import CONSTRAINTS_SCHEMA, as_list

REGISTRY_DIR = Path(__file__).resolve().parent
RECORDS_DIR = REGISTRY_DIR / "records"
SCHEMA_PATH = REGISTRY_DIR / "schema" / "agent_registry.schema.json"

SECRET = re.compile(r"arn:aws|\b\d{12}\b|AKIA|ASIA[A-Z0-9]{12}|secret|password|token\s*[:=]", re.I)


def load_records(records_dir: Path | str | None = None) -> list[dict]:
    directory = Path(records_dir) if records_dir is not None else RECORDS_DIR
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(directory.glob("*.json"))]


def get_record(records: list[dict], resource_id: str) -> dict | None:
    return next((r for r in records if r["identity"]["id"] == resource_id), None)


def searchable_text(record: dict) -> str:
    """Text used by keyword and semantic retrieval: id, description, skills, example queries."""
    discovery = record["discovery"]
    return " ".join([
        record["identity"]["id"],
        discovery["description"],
        *discovery["skills"],
        *discovery.get("example_queries", []),
    ]).lower()


def load_schema(schema_path: Path | str | None = None) -> dict:
    return json.loads(Path(schema_path or SCHEMA_PATH).read_text(encoding="utf-8"))


def _validator(schema: dict):
    import jsonschema

    cls = getattr(jsonschema, "Draft202012Validator", None) or jsonschema.Draft7Validator
    return cls(schema)


def schema_problems(record: dict, schema: dict) -> list[str]:
    return [f"{'/'.join(map(str, e.path)) or '(root)'}: {e.message}"
            for e in sorted(_validator(schema).iter_errors(record), key=lambda e: list(e.path))]


def constraints_problems(record: dict) -> list[str]:
    """IAM-style constraints checks: policy shape, invocation roles == access.roles, no secrets or ARNs."""
    c = record.get("constraints")
    if not isinstance(c, dict) or c.get("schema") != CONSTRAINTS_SCHEMA:
        return [f"missing {CONSTRAINTS_SCHEMA} constraints"]
    problems = [f"missing constraints.{k}" for k in ("execution_identity", "invocation_policy", "permissions_policy")
                if k not in c]
    for policy in ("invocation_policy", "permissions_policy"):
        for s in c.get(policy, {}).get("Statement", []):
            if s.get("Effect") not in ("Allow", "Deny") or "Action" not in s:
                problems.append(f"bad statement in {policy}: {s.get('Sid')}")
    roles = set()
    for s in c.get("invocation_policy", {}).get("Statement", []):
        if s.get("Effect") == "Allow":
            roles |= set(as_list(s.get("Principal", {}).get("DtccRole", [])))
    if roles != set(record.get("access", {}).get("roles", [])):
        problems.append(f"invocation roles {sorted(roles)} != access.roles {record.get('access', {}).get('roles')}")
    hit = SECRET.search(json.dumps(c).replace("credentials", "").replace("never stored", ""))
    if hit:
        problems.append(f"possible secret/ARN in constraints: {hit.group(0)!r}")
    return problems


def validate_catalog(records_dir: Path | str | None = None, schema_path: Path | str | None = None) -> dict:
    """Return {"records": n, "problems": {agent_id: [...]}, "duplicates": [...]}."""
    records = load_records(records_dir)
    schema = load_schema(schema_path)
    problems, seen, duplicates = {}, set(), []
    for r in records:
        rid = r.get("identity", {}).get("id", "<missing id>")
        if rid in seen:
            duplicates.append(rid)
        seen.add(rid)
        found = schema_problems(r, schema) + constraints_problems(r)
        if found:
            problems[rid] = found
    return {"records": len(records), "problems": problems, "duplicates": duplicates}


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] != "validate":
        print(__doc__)
        return 2
    report = validate_catalog(argv[2] if len(argv) > 2 else None)
    n_bad = len(report["problems"])
    print(f"{report['records']} records, {n_bad} with problems, {len(report['duplicates'])} duplicate ids")
    for rid in report["duplicates"]:
        print(f"  DUPLICATE {rid}")
    for rid, items in report["problems"].items():
        print(f"  {rid}")
        for item in items:
            print(f"    - {item}")
    return 1 if n_bad or report["duplicates"] else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
