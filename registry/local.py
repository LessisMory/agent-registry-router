"""Registry connector for the JSON records in registry/records/."""
from registry.base import BaseRegistry


class LocalRegistry(BaseRegistry):
    name = "local"

    def __init__(self, records_dir=None, records: list[dict] | None = None):
        self.records_dir = records_dir
        self._records = list(records) if records is not None else None

    def list_records(self) -> list[dict]:
        if self._records is None:
            from registry.loader import load_records
            self._records = load_records(self.records_dir) if self.records_dir else load_records()
        return self._records

    def describe(self) -> dict:
        return {"registry": self.name, "records_dir": str(self.records_dir) if self.records_dir else "default"}
