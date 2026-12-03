"""The production catalog (registry/records/) must be valid: unique IDs, IAM constraints, and the JSON schema.

    python -m tests.unit.test_registry_catalog
"""
import unittest

from registry.loader import constraints_problems, load_records, load_schema, schema_problems

RECORDS = load_records()


class RegistryCatalogTest(unittest.TestCase):
    def test_identity_ids_are_unique(self):
        ids = [r["identity"]["id"] for r in RECORDS]
        self.assertEqual(len(ids), len(set(ids)))

    def test_constraints_are_valid(self):
        bad = {r["identity"]["id"]: constraints_problems(r) for r in RECORDS if constraints_problems(r)}
        self.assertEqual(bad, {})

    def test_every_record_matches_schema(self):
        schema = load_schema()
        bad = {r["identity"]["id"]: schema_problems(r, schema)[:3] for r in RECORDS if schema_problems(r, schema)}
        self.assertEqual(bad, {}, f"{len(bad)} records fail registry/schema/agent_registry.schema.json")


if __name__ == "__main__":
    unittest.main()
