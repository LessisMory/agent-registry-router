import json
from pathlib import Path


BASE_DIR = Path(__file__).parent

HOPEX_PATH = BASE_DIR / "mock_hopex.json"
ARCHER_PATH = BASE_DIR / "mock_archer.json"
NAVEX_PATH = BASE_DIR / "mock_navex.json"


def load_json(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def search_process(query: str) -> dict:
    """Search synthetic HOPEX business-process records."""

    data = load_json(HOPEX_PATH)
    query_lower = query.lower()

    matches = []

    for process in data["processes"]:
        searchable = " ".join(
            [
                process["process_id"],
                process["name"],
                process["description"],
            ]
        ).lower()

        if query_lower in searchable or any(
            term in searchable
            for term in query_lower.split()
        ):
            matches.append(process)

    return {
        "source": "synthetic-hopex",
        "matches": matches,
    }


def get_risks_and_controls(process_id: str) -> dict:
    """Return synthetic Archer risks and controls for a process."""

    data = load_json(ARCHER_PATH)

    risks = [
        risk
        for risk in data["risks"]
        if process_id in risk.get("process_ids", [])
    ]

    controls = [
        control
        for control in data["controls"]
        if process_id in control.get("process_ids", [])
    ]

    return {
        "source": "synthetic-archer",
        "process_id": process_id,
        "risks": risks,
        "controls": controls,
    }


def search_policy_procedure(topic: str) -> dict:
    """Search synthetic Navex policy/procedure records."""

    data = load_json(NAVEX_PATH)
    topic_lower = topic.lower()

    matches = []

    for document in data["documents"]:
        searchable = " ".join(
            [
                document["document_id"],
                document["title"],
                document["description"],
                " ".join(document.get("process_ids", [])),
                " ".join(document.get("control_ids", [])),
            ]
        ).lower()

        if topic_lower in searchable or any(
            term in searchable
            for term in topic_lower.split()
        ):
            matches.append(document)

    return {
        "source": "synthetic-navex",
        "matches": matches,
    }