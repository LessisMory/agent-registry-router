"""Delete the AWS Agent Registry records that scripts/import_aws_registry.py created.

Dry run by default; --execute deletes. Only records whose name equals an identity.id in the local
records folder (default registry/records/) are deleted. Every other record in the registry is left
alone and only counted. The registry itself is never changed or deleted.
Output shows record names and statuses only.

    python scripts/cleanup_aws_registry.py --registry-id <id>             # dry run
    python scripts/cleanup_aws_registry.py --registry-id <id> --execute   # delete
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from import_aws_registry import (  # noqa: E402
    DEFAULT_PROFILE,
    DEFAULT_RECORDS,
    DEFAULT_REGION,
    list_existing,
    load_records,
    scrub,
)


def run(args, control=None, out=print) -> int:
    if not args.registry_id:
        raise SystemExit("--registry-id or AWS_AGENT_REGISTRY_ID is required")
    local_ids = {r["identity"]["id"] for r in load_records(args.records)}
    existing = list_existing(control, args.registry_id)
    targets = sorted(name for name in existing if name in local_ids)
    others = len(existing) - len(targets)

    out(f"{'EXECUTE' if args.execute else 'DRY RUN'}: registry has {len(existing)} records; "
        f"{len(targets)} match local ids; {others} other records left untouched")
    failed = []
    for name in targets:
        status = existing[name]["status"]
        if not args.execute:
            out(f"  {name}: would delete (status {status})")
            continue
        try:
            control.delete_registry_record(registryId=args.registry_id, recordId=existing[name]["recordId"])
            out(f"  {name}: deleted (was {status})")
        except Exception as exc:
            code = getattr(exc, "response", {}).get("Error", {}).get("Code", type(exc).__name__)
            failed.append(name)
            out(f"  {name}: ERROR {code}: {scrub(exc)[:200]}")
    if args.execute:
        out(f"deleted {len(targets) - len(failed)}/{len(targets)}" + (f"; failed: {failed}" if failed else ""))
    return 1 if failed else 0


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--registry-id", default=os.environ.get("AWS_AGENT_REGISTRY_ID"))
    p.add_argument("--region", default=DEFAULT_REGION)
    p.add_argument("--profile", default=DEFAULT_PROFILE)
    p.add_argument("--records", type=Path, default=DEFAULT_RECORDS)
    p.add_argument("--execute", action="store_true", help="delete (default: dry run)")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    import boto3

    control = boto3.Session(profile_name=args.profile, region_name=args.region).client("agent-registry-control")
    return run(args, control)


if __name__ == "__main__":
    sys.exit(main())
