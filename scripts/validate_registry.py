"""Validate registry/records/ (schema, IAM constraints, duplicate IDs). Exit code 1 on any problem.

    python scripts/validate_registry.py [RECORDS_DIR]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from registry.loader import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main([sys.argv[0], "validate", *sys.argv[1:]]))
