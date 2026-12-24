"""The shared list of fast checks (scripts/fast-checks.json).

Each entry is a (name, command) pair.
"""

import json
import pathlib

LIST_PATH = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "fast-checks.json"


def load_list(path: pathlib.Path = LIST_PATH) -> list[tuple[str, str]]:
    entries = json.loads(path.read_text(encoding="utf-8"))
    return [(str(entry["name"]), str(entry["command"])) for entry in entries]
