DEMO_ALL_ACCESS_ROLE = "demo-all-access"


def is_allowed(record: dict, caller_role: str) -> bool:
    # Only published resources are eligible.
    if record["lifecycle"]["status"] != "published":
        return False

    # Demo-only role used to test routing independently
    # from resource-specific authorization.
    if caller_role == DEMO_ALL_ACCESS_ROLE:
        return True

    allowed_roles = record["access"].get("roles", [])

    return caller_role in allowed_roles