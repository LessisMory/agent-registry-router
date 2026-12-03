"""Offline tests for scripts/import_aws_registry.py and scripts/cleanup_aws_registry.py (fake clients, no AWS)."""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "records"
sys.path.insert(0, str(SCRIPTS))


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


imp = load("import_aws_registry")
cleanup = load("cleanup_aws_registry")
WRITE_OPS = {"create_registry_record", "update_registry_record", "submit_registry_record_for_approval",
             "update_registry_record_status", "delete_registry_record"}
FAKE_ACCOUNT = "0" * 12  # placeholder, not a real account
FAKE_ARN = f"arn:aws:agent-registry:us-east-2:{FAKE_ACCOUNT}:registry/reg-1/record/"


class FakeControl:
    """Simulates the async record lifecycle: create/update -> CREATING/UPDATING -> (next get) DRAFT."""

    def __init__(self, existing=None, auto_approve=False):
        self.records = {}  # recordId -> dict
        self.calls = []
        self.auto_approve = auto_approve
        for i, rec in enumerate(existing or []):
            self.records[f"rec{i:09d}xx"[:12]] = dict(rec)

    def _log(self, op, **kw):
        self.calls.append((op, kw))

    def list_registry_records(self, **kw):
        self._log("list_registry_records", **kw)
        return {"registryRecords": [{"recordId": rid, "name": r["name"], "status": r["status"]}
                                    for rid, r in self.records.items()]}

    def get_registry_record(self, registryId, recordId):
        self._log("get_registry_record", recordId=recordId)
        r = self.records[recordId]
        out = dict(r)
        if r["status"] in ("CREATING", "UPDATING"):
            r["status"] = "DRAFT"  # settles after one poll
        return out

    def create_registry_record(self, registryId, clientToken, **params):
        self._log("create_registry_record", clientToken=clientToken, **params)
        rid = f"new{len(self.records):09d}"[:12]
        self.records[rid] = {**params, "status": "CREATING"}
        return {"recordArn": FAKE_ARN + rid, "status": "CREATING"}

    def update_registry_record(self, **kw):
        self._log("update_registry_record", **kw)
        r = self.records[kw["recordId"]]
        r["descriptors"] = kw["descriptors"]["optionalValue"]
        for key in ("displayName", "description"):
            if key in kw:
                r[key] = kw[key]["optionalValue"]
        r["status"] = "UPDATING"
        return {"status": "UPDATING"}

    def submit_registry_record_for_approval(self, registryId, recordId):
        self._log("submit_registry_record_for_approval", recordId=recordId)
        r = self.records[recordId]
        r["status"] = "APPROVED" if self.auto_approve else "PENDING_APPROVAL"
        return {"status": r["status"]}

    def update_registry_record_status(self, registryId, recordId, status, statusReason):
        self._log("update_registry_record_status", recordId=recordId, status=status, statusReason=statusReason)
        self.records[recordId]["status"] = status
        return {"status": status, "statusReason": statusReason}

    def delete_registry_record(self, registryId, recordId):
        self._log("delete_registry_record", recordId=recordId)
        del self.records[recordId]
        return {}


class FakeData:
    def __init__(self, control, hide=()):
        self.control, self.hide, self.polls = control, set(hide), 0

    def list_discoverable_registry_records(self, **kw):
        self.polls += 1
        return {"registryRecords": [{"name": r["name"]} for r in self.control.records.values()
                                    if r["status"] == "APPROVED" and r["name"] not in self.hide]}


def args(module, *argv):
    return module.parse_args(["--registry-id", "reg-1", "--records", str(FIXTURE_DIR), *argv])


def writes(control):
    return [op for op, _ in control.calls if op in WRITE_OPS]


class ImportScriptTest(unittest.TestCase):
    def setUp(self):
        self.records = imp.load_records(FIXTURE_DIR)
        self.lines = []

    def out(self, line):
        self.lines.append(line)

    def test_build_params_mapping(self):
        rec = next(r for r in self.records if r["identity"]["id"] == "settlement-exception-triage")
        p = imp.build_params(rec)
        self.assertEqual(p["name"], rec["identity"]["id"])
        self.assertEqual(p["displayName"], rec["identity"]["name"])
        self.assertEqual(p["description"], rec["discovery"]["description"][:4096])
        self.assertEqual(p["recordType"], "CUSTOM")
        self.assertEqual(p["recordVersion"], rec["identity"]["version"])
        self.assertEqual(json.loads(p["descriptors"]["custom"]["data"]), rec)

    def test_description_is_truncated_and_size_limit_enforced(self):
        rec = json.loads(json.dumps(self.records[0]))
        rec["discovery"]["description"] = "x" * 5000
        self.assertEqual(len(imp.build_params(rec)["description"]), 4096)
        rec["discovery"]["padding"] = "y" * (100 * 1024)
        with self.assertRaises(ValueError):
            imp.build_params(rec)

    def test_invalid_name_is_rejected(self):
        rec = json.loads(json.dumps(self.records[0]))
        rec["identity"]["id"] = "-bad name"
        with self.assertRaises(ValueError):
            imp.build_params(rec)

    def test_client_token_is_deterministic(self):
        p = imp.build_params(self.records[0])
        t = imp.client_token("reg-1", p)
        self.assertEqual(t, imp.client_token("reg-1", imp.build_params(self.records[0])))
        self.assertNotEqual(t, imp.client_token("reg-2", p))
        self.assertTrue(33 <= len(t) <= 256)

    def test_dry_run_reads_but_never_writes(self):
        control = FakeControl()
        code = imp.run(args(imp), control, FakeData(control), out=self.out, sleep=lambda s: None)
        self.assertEqual(code, 0)
        self.assertEqual(writes(control), [])
        self.assertIn("actions: create=4", self.lines)

    def test_offline_dry_run_calls_nothing(self):
        code = imp.run(imp.parse_args(["--offline", "--records", str(FIXTURE_DIR)]), None, None, out=self.out)
        self.assertEqual(code, 0)
        self.assertEqual(sum("would create" in line for line in self.lines), 4)

    def test_execute_creates_submits_approves_and_waits_for_discovery(self):
        control = FakeControl()
        code = imp.run(args(imp, "--execute"), control, FakeData(control), out=self.out, sleep=lambda s: None)
        self.assertEqual(code, 0)
        ops = writes(control)
        self.assertEqual(ops.count("create_registry_record"), 4)
        self.assertEqual(ops.count("submit_registry_record_for_approval"), 4)
        self.assertEqual(ops.count("update_registry_record_status"), 4)
        approvals = [kw for op, kw in control.calls if op == "update_registry_record_status"]
        self.assertTrue(all(kw["status"] == "APPROVED" and kw["statusReason"] == "capstone catalog import"
                            for kw in approvals))
        # submit happens only after the record left CREATING
        first = [op for op, kw in control.calls if op != "list_registry_records"][:4]
        self.assertEqual(first, ["create_registry_record", "get_registry_record", "get_registry_record",
                                 "submit_registry_record_for_approval"])
        self.assertIn("discoverable: 4/4", self.lines)
        self.assertFalse(any("arn:" in line or FAKE_ACCOUNT in line for line in self.lines))

    def test_rerun_is_idempotent(self):
        control = FakeControl()
        imp.run(args(imp, "--execute"), control, FakeData(control), out=self.out, sleep=lambda s: None)
        before = len(writes(control))
        self.lines.clear()
        code = imp.run(args(imp, "--execute"), control, FakeData(control), out=self.out, sleep=lambda s: None)
        self.assertEqual(code, 0)
        self.assertEqual(len(writes(control)), before)  # nothing written the second time
        self.assertIn("actions: unchanged=4", self.lines)

    def test_changed_record_is_updated_with_optional_value_wrappers(self):
        control = FakeControl()
        imp.run(args(imp, "--execute"), control, FakeData(control), out=self.out, sleep=lambda s: None)
        with tempfile.TemporaryDirectory() as tmp:
            for rec in self.records:
                if rec["identity"]["id"] == "settlement-exception-triage":
                    rec = json.loads(json.dumps(rec))
                    rec["discovery"]["description"] += " (edited)"
                Path(tmp, rec["identity"]["id"] + ".json").write_text(json.dumps(rec), encoding="utf-8")
            self.lines.clear()
            a = imp.parse_args(["--registry-id", "reg-1", "--records", tmp, "--execute"])
            code = imp.run(a, control, FakeData(control), out=self.out, sleep=lambda s: None)
        self.assertEqual(code, 0)
        updates = [kw for op, kw in control.calls if op == "update_registry_record"]
        self.assertEqual(len(updates), 1)
        self.assertIn("optionalValue", updates[0]["descriptors"])
        self.assertTrue(updates[0]["description"]["optionalValue"].endswith("(edited)"))
        self.assertIn("actions: unchanged=3, update=1", self.lines)

    def test_missing_from_discovery_is_reported(self):
        control = FakeControl()
        data = FakeData(control, hide={"margin-collateral-agent"})
        a = args(imp, "--execute", "--timeout", "0")
        code = imp.run(a, control, data, out=self.out, sleep=lambda s: None)
        self.assertEqual(code, 1)
        self.assertTrue(any(line.startswith("discoverable: 3/4") and "margin-collateral-agent" in line
                            for line in self.lines))

    def test_registry_settings_are_never_touched(self):
        control = FakeControl()
        imp.run(args(imp, "--execute"), control, FakeData(control), out=self.out, sleep=lambda s: None)
        self.assertFalse(any("registry" in op and "record" not in op for op, _ in control.calls))

    def test_errors_are_scrubbed(self):
        self.assertEqual(imp.scrub(f"denied for arn:aws:iam::{FAKE_ACCOUNT}:role/x in {FAKE_ACCOUNT}"),
                         "denied for <arn> in <account>")


class CleanupScriptTest(unittest.TestCase):
    def setUp(self):
        local = [{"name": r["identity"]["id"], "status": "APPROVED"} for r in imp.load_records(FIXTURE_DIR)]
        self.control = FakeControl(local + [{"name": "someone-elses-agent", "status": "APPROVED"}])
        self.lines = []

    def test_dry_run_deletes_nothing(self):
        code = cleanup.run(args(cleanup), self.control, out=self.lines.append)
        self.assertEqual(code, 0)
        self.assertEqual(writes(self.control), [])
        self.assertTrue(self.lines[0].endswith("4 match local ids; 1 other records left untouched"))

    def test_execute_deletes_only_local_ids(self):
        code = cleanup.run(args(cleanup, "--execute"), self.control, out=self.lines.append)
        self.assertEqual(code, 0)
        self.assertEqual([r["name"] for r in self.control.records.values()], ["someone-elses-agent"])
        self.assertIn("deleted 4/4", self.lines)


if __name__ == "__main__":
    unittest.main()
