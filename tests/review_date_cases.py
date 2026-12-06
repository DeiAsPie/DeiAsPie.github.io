"""Shared review date cases, read by the content lint and watchdog tests."""

import json
import pathlib

CASES_PATH = pathlib.Path(__file__).with_name("review_date_cases.json")


def load_cases():
    return json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]


def case_by_id(case_id):
    """Return the shared case with this id."""
    return next(case for case in load_cases() if case["id"] == case_id)


def render_page(case):
    """Return the front matter and body of a page for one case, with values unquoted as written."""
    lines = ["---", "title: Review Date Case", f"date: {case['publishDate']}"]
    for entry in case["dates"]:
        lines.append(f"{entry['key']}: {entry['value']}")
    lines += ["---", "Body text", ""]
    return "\n".join(lines)
