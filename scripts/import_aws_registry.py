"""Import registry/records/*.json into an AWS Agent Registry as CUSTOM records.

Dry run by default: reads the registry (list/get) and prints what would happen; writes nothing.
With --execute, for each record:
    create (new name, with a deterministic clientToken) or update (same name, content changed),
    wait until it leaves CREATING/UPDATING, submit_registry_record_for_approval, then
    update_registry_record_status(APPROVED). Registry settings are never changed.
Finally polls list_discoverable_registry_records until every record is discoverable or the
timeout passes, and reports the missing names.

Record mapping:
    name=identity.id, displayName=identity.name, description=discovery.description[:4096],
    recordType=CUSTOM, descriptors={"custom": {"data": json.dumps(record)}}, recordVersion=identity.version

Output shows record names and statuses only (no ARNs, account IDs or record IDs).

    python scripts/import_aws_registry.py --registry-id <id>             # dry run
    python scripts/import_aws_registry.py --registry-id <id> --execute   # write
    python scripts/import_aws_registry.py --offline                      # dry run without AWS
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RECORDS = ROOT / "registry" / "records"
DEFAULT_REGION = "us-east-2"
DEFAULT_PROFILE = "default"

RECORD_TYPE = "CUSTOM"
MAX_DATA_BYTES = 100 * 1024          # descriptors.custom.data limit (102,400)
MAX_DESCRIPTION = 4096
MAX_NAME = 255
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-/]*$")
APPROVE_REASON = "capstone catalog import"
DISCOVERY_TIMEOUT_S = 300
DISCOVERY_INTERVAL_S = 10
TRANSITION_TIMEOUT_S = 120
TRANSITION_INTERVAL_S = 2


def scrub(text) -> str:
    """Remove ARNs and 12-digit account IDs from error text before printing."""
    text = re.sub(r"arn:aws[^\s\"',]*", "<arn>", str(text))
    return re.sub(r"(?<!\d)\d{12}(?!\d)", "<account>", text)


# ---------------------------------------------------------------- local records

def load_records(records_dir) -> list[dict]:
    records = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(Path(records_dir).glob("*.json"))]
    if not records:
        raise SystemExit(f"No records found in {records_dir}")
    ids = [r.get("identity", {}).get("id") for r in records]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise SystemExit(f"Duplicate identity.id values: {dupes}")
    return records


def build_params(record: dict) -> dict:
    """CreateRegistryRecord parameters (without registryId/clientToken). Raises ValueError if invalid."""
    identity, discovery = record.get("identity", {}), record.get("discovery", {})
    name = identity.get("id")
    if not isinstance(name, str) or not name or len(name) > MAX_NAME or not NAME_PATTERN.match(name):
        raise ValueError(f"identity.id is not a valid registry record name: {name!r}")
    data = json.dumps(record)
    size = len(data.encode("utf-8"))
    if size > MAX_DATA_BYTES:
        raise ValueError(f"{name}: record JSON is {size} bytes, over the {MAX_DATA_BYTES}-byte custom descriptor limit")
    params = {"name": name, "recordType": RECORD_TYPE, "descriptors": {"custom": {"data": data}}}
    if identity.get("name"):
        params["displayName"] = identity["name"][:MAX_NAME]
    if discovery.get("description"):
        params["description"] = discovery["description"][:MAX_DESCRIPTION]
    if identity.get("version"):
        params["recordVersion"] = str(identity["version"])[:MAX_NAME]
    return params


def client_token(registry_id: str, params: dict) -> str:
    """Deterministic idempotency token: the same registry + same content gives the same token."""
    content = json.dumps(params, sort_keys=True)
    return hashlib.sha256(f"{registry_id}|{content}".encode("utf-8")).hexdigest()  # 64 chars


def summary(params: dict) -> dict:
    """What the dry run prints for one record (custom.data shown as its length only)."""
    return {
        "name": params["name"],
        "displayName": params.get("displayName"),
        "description_chars": len(params.get("description", "")),
        "recordType": params["recordType"],
        "recordVersion": params.get("recordVersion"),
        "custom.data_bytes": len(params["descriptors"]["custom"]["data"].encode("utf-8")),
    }


# ---------------------------------------------------------------- AWS helpers

def record_id_from_arn(arn: str) -> str:
    return arn.rsplit("/", 1)[-1]


def list_existing(control, registry_id: str) -> dict:
    """name -> {"recordId", "status"} for every record in the registry (control plane, all statuses)."""
    found, token = {}, None
    while True:
        kwargs = {"registryId": registry_id, "maxResults": 100}
        if token:
            kwargs["nextToken"] = token
        page = control.list_registry_records(**kwargs)
        for r in page.get("registryRecords", []):
            found[r["name"]] = {"recordId": r["recordId"], "status": r["status"]}
        token = page.get("nextToken")
        if not token:
            return found


def is_unchanged(current: dict, params: dict) -> bool:
    data = (((current.get("descriptors") or {}).get("custom")) or {}).get("data")
    return (
        current.get("recordType") == params["recordType"]
        and data == params["descriptors"]["custom"]["data"]
        and current.get("displayName") == params.get("displayName")
        and current.get("description") == params.get("description")
        and current.get("recordVersion") == params.get("recordVersion")
    )


def update_request(registry_id: str, record_id: str, params: dict) -> dict:
    """UpdateRegistryRecord uses optionalValue wrappers (PATCH semantics)."""
    request = {
        "registryId": registry_id,
        "recordId": record_id,
        "recordType": params["recordType"],
        "descriptors": {"optionalValue": params["descriptors"]},
    }
    for key in ("displayName", "description"):
        if key in params:
            request[key] = {"optionalValue": params[key]}
    if "recordVersion" in params:
        request["recordVersion"] = params["recordVersion"]
    return request


def wait_for_settled(control, registry_id: str, record_id: str, sleep=time.sleep,
                     timeout: float = TRANSITION_TIMEOUT_S, interval: float = TRANSITION_INTERVAL_S) -> str:
    """Wait until the record leaves CREATING/UPDATING; return its status."""
    deadline = time.monotonic() + timeout
    while True:
        status = control.get_registry_record(registryId=registry_id, recordId=record_id)["status"]
        if status not in ("CREATING", "UPDATING") or time.monotonic() >= deadline:
            return status
        sleep(interval)


def approve(control, registry_id: str, record_id: str, status: str) -> str:
    """Move a settled record to APPROVED via submit + UpdateRegistryRecordStatus. Returns the final status."""
    if status == "DRAFT":
        status = control.submit_registry_record_for_approval(registryId=registry_id, recordId=record_id)["status"]
    if status in ("PENDING_APPROVAL", "REJECTED"):
        status = control.update_registry_record_status(
            registryId=registry_id, recordId=record_id, status="APPROVED", statusReason=APPROVE_REASON)["status"]
    return status


def discoverable_names(data_client, registry_id: str) -> set:
    names, token = set(), None
    while True:
        kwargs = {"registryId": registry_id, "maxResults": 100}
        if token:
            kwargs["nextToken"] = token
        page = data_client.list_discoverable_registry_records(**kwargs)
        names |= {r["name"] for r in page.get("registryRecords", [])}
        token = page.get("nextToken")
        if not token:
            return names


def wait_discoverable(data_client, registry_id: str, expected: set, sleep=time.sleep,
                      timeout: float = DISCOVERY_TIMEOUT_S, interval: float = DISCOVERY_INTERVAL_S) -> set:
    """Poll until every expected name is discoverable or the timeout passes; return the missing names."""
    deadline = time.monotonic() + timeout
    while True:
        missing = expected - discoverable_names(data_client, registry_id)
        if not missing or time.monotonic() >= deadline:
            return missing
        sleep(interval)


# ---------------------------------------------------------------- main flow

def plan(records: list[dict], existing: dict | None, control=None, registry_id: str | None = None) -> list[dict]:
    """One entry per record: {"params", "action", "status", "recordId"}; action is create/update/unchanged/invalid."""
    rows = []
    for record in records:
        try:
            params = build_params(record)
        except ValueError as exc:
            rows.append({"name": record.get("identity", {}).get("id"), "action": "invalid", "error": str(exc)})
            continue
        row = {"name": params["name"], "params": params, "action": "create", "status": None, "recordId": None}
        if existing is not None and params["name"] in existing:
            row["recordId"] = existing[params["name"]]["recordId"]
            row["status"] = existing[params["name"]]["status"]
            current = control.get_registry_record(registryId=registry_id, recordId=row["recordId"])
            row["action"] = "unchanged" if is_unchanged(current, params) else "update"
        rows.append(row)
    return rows


def execute_row(control, registry_id: str, row: dict, sleep=time.sleep) -> str:
    """Write one record and approve it. Returns the final status."""
    params = row["params"]
    if row["action"] == "create":
        response = control.create_registry_record(
            registryId=registry_id, clientToken=client_token(registry_id, params), **params)
        row["recordId"] = record_id_from_arn(response["recordArn"])
    elif row["action"] == "update":
        control.update_registry_record(**update_request(registry_id, row["recordId"], params))
    elif row["status"] == "APPROVED":  # unchanged and already approved
        return "APPROVED"
    status = wait_for_settled(control, registry_id, row["recordId"], sleep=sleep)
    if status in ("CREATING", "UPDATING", "CREATE_FAILED", "UPDATE_FAILED", "DEPRECATED"):
        return status
    return approve(control, registry_id, row["recordId"], status)


def run(args, control=None, data_client=None, out=print, sleep=time.sleep) -> int:
    records = load_records(args.records)
    if args.offline:
        existing = None
    else:
        if not args.registry_id:
            raise SystemExit("--registry-id or AWS_AGENT_REGISTRY_ID is required (or use --offline)")
        existing = list_existing(control, args.registry_id)
    rows = plan(records, existing, control, args.registry_id)

    mode = "EXECUTE" if args.execute else ("DRY RUN (offline)" if args.offline else "DRY RUN")
    out(f"{mode}: {len(records)} local records; registry has {len(existing) if existing is not None else '?'} records")
    counts, failed = {}, []
    for row in rows:
        counts[row["action"]] = counts.get(row["action"], 0) + 1
        if row["action"] == "invalid":
            failed.append(row["name"])
            out(f"  {row['name']}: INVALID - {row['error']}")
            continue
        if not args.execute:
            current = f" (current status {row['status']})" if row["status"] else ""
            out(f"  {row['name']}: would {row['action']}{current}")
            continue
        try:
            final = execute_row(control, args.registry_id, row, sleep=sleep)
        except Exception as exc:  # report and continue with the next record
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", type(exc).__name__)
            final = f"ERROR {code}: {scrub(exc)[:200]}"
        if final != "APPROVED":
            failed.append(row["name"])
        out(f"  {row['name']}: {row['action']} -> {final}")
    out("actions: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))

    if args.execute:
        expected = {row["name"] for row in rows if row["action"] != "invalid" and row["name"] not in failed}
        missing = wait_discoverable(data_client, args.registry_id, expected, sleep=sleep, timeout=args.timeout)
        out(f"discoverable: {len(expected) - len(missing)}/{len(expected)}"
            + (f"; missing after {args.timeout}s: {sorted(missing)}" if missing else ""))
        if failed:
            out(f"not approved: {sorted(failed)}")
        return 1 if failed or missing else 0
    return 1 if failed else 0


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--registry-id", default=os.environ.get("AWS_AGENT_REGISTRY_ID"))
    p.add_argument("--region", default=DEFAULT_REGION)
    p.add_argument("--profile", default=DEFAULT_PROFILE)
    p.add_argument("--records", type=Path, default=DEFAULT_RECORDS)
    p.add_argument("--execute", action="store_true", help="write to AWS (default: dry run)")
    p.add_argument("--offline", action="store_true", help="dry run without calling AWS")
    p.add_argument("--timeout", type=int, default=DISCOVERY_TIMEOUT_S, help="seconds to wait for discovery")
    args = p.parse_args(argv)
    if args.execute and args.offline:
        p.error("--execute and --offline cannot be combined")
    return args


def clients(args):
    import boto3
    from botocore.config import Config

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    config = Config(retries={"mode": "adaptive", "max_attempts": 5})
    return session.client("agent-registry-control", config=config), session.client("agent-registry", config=config)


def main(argv=None) -> int:
    args = parse_args(argv)
    control, data_client = (None, None) if args.offline else clients(args)
    return run(args, control, data_client)


if __name__ == "__main__":
    sys.exit(main())
