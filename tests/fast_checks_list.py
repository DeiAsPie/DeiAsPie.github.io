"""The shared list of fast checks (scripts/fast-checks.json) as (name, command) pairs."""

import json
import pathlib

LIST_PATH = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "fast-checks.json"


def load_list(path=LIST_PATH):
    entries = json.loads(path.read_text(encoding="utf-8"))
    return [(entry["name"], entry["command"]) for entry in entries]
