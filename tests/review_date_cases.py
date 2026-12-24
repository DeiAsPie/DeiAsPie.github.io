"""Shared review date cases, read by the content lint and watchdog tests."""

import json
import pathlib
from typing import TypedDict

CASES_PATH = pathlib.Path(__file__).with_name("review_date_cases.json")


class DateLine(TypedDict):
    """One review date line of the front matter."""

    key: str
    value: str


class LintExpectation(TypedDict):
    """What the content lint must report."""

    error: bool
    duplicateKeys: list[str]


class WatchdogExpectation(TypedDict):
    """What the stale-review watchdog must report."""

    entry: bool
    effectiveDate: str | None
    sourceField: str | None
    warning: bool
    invalidDates: list[DateLine]


class ReviewDateCase(TypedDict):
    """One shared case."""

    id: str
    name: str
    dates: list[DateLine]
    publishDate: str
    lint: LintExpectation
    watchdog: WatchdogExpectation


def _date_lines(raw: list[dict[str, str]]) -> list[DateLine]:
    return [{"key": str(line["key"]), "value": str(line["value"])} for line in raw]


def _optional_text(raw: str | None) -> str | None:
    return None if raw is None else str(raw)


def load_cases() -> list[ReviewDateCase]:
    document = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    return [
        {
            "id": str(case["id"]),
            "name": str(case["name"]),
            "dates": _date_lines(case["dates"]),
            "publishDate": str(case["publishDate"]),
            "lint": {
                "error": bool(case["lint"]["error"]),
                "duplicateKeys": [str(key) for key in case["lint"]["duplicateKeys"]],
            },
            "watchdog": {
                "entry": bool(case["watchdog"]["entry"]),
                "effectiveDate": _optional_text(case["watchdog"]["effectiveDate"]),
                "sourceField": _optional_text(case["watchdog"]["sourceField"]),
                "warning": bool(case["watchdog"]["warning"]),
                "invalidDates": _date_lines(case["watchdog"]["invalidDates"]),
            },
        }
        for case in document["cases"]
    ]


def case_by_id(case_id: str) -> ReviewDateCase:
    """Return the shared case with this id."""
    return next(case for case in load_cases() if case["id"] == case_id)


def render_page(case: ReviewDateCase) -> str:
    """
    Return the front matter and body of a page for one case, with values unquoted as
    written.
    """
    lines = ["---", "title: Review Date Case", f"date: {case['publishDate']}"]
    lines.extend(f"{entry['key']}: {entry['value']}" for entry in case["dates"])
    lines += ["---", "Body text", ""]
    return "\n".join(lines)
