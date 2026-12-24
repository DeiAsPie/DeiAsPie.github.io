#!/usr/bin/env python3
# Copyright (c) 2026 DeiAsPie
"""
check_stale_reviews.py
Scans recommendation page bundles under content/recommendations/ to identify
items that have not been reviewed within the specified threshold (default: 90 days).
Evaluates 'lastReviewed' from front matter, falling back to 'date'.
"""

import argparse
import datetime as dt
import json
import operator
import pathlib
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, TypedDict

ROOT = pathlib.Path(__file__).resolve().parents[1]
REC_DIR = ROOT / "content" / "recommendations"
DATE_PATTERN = re.compile(r"(\d{4}-\d{2}-\d{2})")
CALENDAR_DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
ISSUE_LABEL = "review-overdue"
ISSUE_LABEL_DESCRIPTION = "Tracks overdue recommendation reviews"
ISSUE_LABEL_COLOR = "d73a4a"
ISSUE_TITLE = "Recommendation Review Overdue"


class InvalidDate(TypedDict):
    """A review date that is not a calendar date, with the page and key that hold it."""

    file: str
    key: str
    value: str


class ReviewEntry(TypedDict):
    """The review state of one recommendation page."""

    slug: str
    file: str
    last_reviewed: str | None
    date: str | None
    effective_date: str
    source_field: str | None
    days_elapsed: int
    is_overdue: bool


@dataclass(frozen=True)
class ScanResult:
    """
    What a scan finds: one entry per dated page, and every invalid review date
    (also on pages left out).
    """

    entries: list[ReviewEntry]
    invalid_dates: list[InvalidDate]


def parse_frontmatter_dates(
    file_path: pathlib.Path,
) -> tuple[list[tuple[str, str]], str | None]:
    """
    Extracts ([(key, value), ...] review dates in listing order, publish_date) from
    front matter.
    A review date value is the whole value, minus a YAML comment, so extra text makes
    it invalid.
    The publish date value is the first YYYY-MM-DD found. The review date key is read
    in any letter case.
    An unreadable file, or a file with no front matter, gives ([], None).
    """
    try:
        text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        sys.stderr.write(f"Warning: failed to read {file_path}: {exc}\n")
        return [], None

    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return [], None

    review_dates: list[tuple[str, str]] = []
    publish_date: str | None = None

    for line in lines[1:]:
        stripped = line.strip()
        if stripped == "---":
            break
        key, _, rest = stripped.partition(":")
        key_lower = key.strip().lower()
        if key_lower == "lastreviewed":
            val = rest.split("#", 1)[0].strip().strip("\"'")
            if val:
                review_dates.append((key.strip(), val))
        elif key_lower == "date":
            val = rest.strip().strip("\"'")
            m = DATE_PATTERN.search(val)
            if m:
                publish_date = m.group()

    return review_dates, publish_date


def pick_last_reviewed(review_dates: Sequence[tuple[str, str]]) -> str | None:
    """
    The canonical lastReviewed value wins when the page has more than one review date
    key.
    Without that key, the last listed value is used.
    """
    # Backstop only: the content lint rejects a page with two spellings of the key
    # (scripts/check_content_quality.js), so no page should reach this rule.
    # Hugo gives no stable winner between two non-canonical keys.
    for key, value in review_dates:
        if key == "lastReviewed":
            return value
    return review_dates[-1][1] if review_dates else None


def parse_calendar_date(value: str) -> dt.date | None:
    """The date for a value that is a whole YYYY-MM-DD calendar date, otherwise None."""
    if not CALENDAR_DATE_PATTERN.fullmatch(value):
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        return None


def display_path(file_path: pathlib.Path) -> str:
    try:
        return str(file_path.relative_to(ROOT))
    except ValueError:
        return str(file_path)


def scan_recommendations(
    rec_dir: pathlib.Path,
    current_date: dt.date,
    threshold_days: int = 90,
) -> ScanResult:
    """
    Scans rec_dir for index.md files and identifies stale reviews.
    Each invalid review date is listed in invalid_dates, also for pages that the scan
    then leaves out.
    """
    results: list[ReviewEntry] = []
    invalid_dates: list[InvalidDate] = []
    files = sorted(rec_dir.glob("**/index.md"))

    for file_path in files:
        slug = str(file_path.parent.relative_to(rec_dir))
        review_dates, publish_date = parse_frontmatter_dates(file_path)
        for key, value in review_dates:
            if parse_calendar_date(value) is None:
                sys.stderr.write(
                    f"Warning: invalid date '{value}' for key '{key}' in {file_path}\n",
                )
                invalid_dates.append(
                    {"file": display_path(file_path), "key": key, "value": value},
                )

        last_reviewed = pick_last_reviewed(review_dates)
        # Both values are None or non-empty.
        source_field = "date" if publish_date is not None else None
        effective_date_str = publish_date
        if last_reviewed is not None:
            source_field = "lastReviewed"
            effective_date_str = last_reviewed

        if effective_date_str is None:
            continue

        effective_date = parse_calendar_date(effective_date_str)
        if effective_date is None:
            # An invalid lastReviewed was warned above.
            # Fall back to a valid publish date.
            publish_parsed = (
                parse_calendar_date(publish_date) if publish_date is not None else None
            )
            if (
                source_field == "lastReviewed"
                and publish_date is not None
                and publish_parsed is not None
            ):
                effective_date = publish_parsed
                source_field = "date"
                effective_date_str = publish_date
            else:
                if source_field == "date":
                    sys.stderr.write(
                        f"Warning: invalid date '{effective_date_str}' "
                        f"in {file_path}\n",
                    )
                continue

        days_elapsed = (current_date - effective_date).days
        is_overdue = days_elapsed > threshold_days

        results.append(
            {
                "slug": slug,
                "file": display_path(file_path),
                "last_reviewed": last_reviewed,
                "date": publish_date,
                "effective_date": effective_date_str,
                "source_field": source_field,
                "days_elapsed": days_elapsed,
                "is_overdue": is_overdue,
            },
        )

    return ScanResult(entries=results, invalid_dates=invalid_dates)


def escape_table_cell(text: str) -> str:
    return text.replace("|", "\\|")


def format_invalid_dates_section(invalid_dates: Sequence[InvalidDate]) -> list[str]:
    if not invalid_dates:
        return []
    lines = [
        "",
        "### Invalid review dates",
        "",
        (
            "These review dates are not calendar dates (YYYY-MM-DD). "
            "The watchdog does not use them. Fix each one."
        ),
        "",
        "| Page | Key | Value |",
        "|---|---|---|",
    ]
    for item in invalid_dates:
        key, value = escape_table_cell(item["key"]), escape_table_cell(item["value"])
        lines.append(f"| `{item['file']}` | {key} | {value} |")
    return lines


def format_markdown_report(
    results: Sequence[ReviewEntry],
    threshold_days: int,
    current_date: dt.date,
    invalid_dates: Sequence[InvalidDate] = (),
) -> str:
    total = len(results)
    overdue = [r for r in results if r["is_overdue"]]
    overdue_count = len(overdue)

    lines = [
        "## Recommendation Review Watchdog Report",
        "",
        f"- **Audit date:** {current_date.isoformat()}",
        f"- **Threshold:** {threshold_days} days",
        f"- **Total recommendations scanned:** {total}",
        f"- **Overdue items:** {overdue_count}",
        "",
    ]

    if overdue_count == 0:
        if invalid_dates:
            lines.append(
                f"No recommendation is overdue within the {threshold_days}-day window.",
            )
        else:
            lines.append(
                "All recommendations have been reviewed within the "
                f"{threshold_days}-day window.",
            )
        lines.extend(format_invalid_dates_section(invalid_dates))
        return "\n".join(lines) + "\n"

    lines.extend(
        [
            "The following recommendation pages exceed the review threshold:",
            "",
            "| Recommendation | Effective Date | Source | Days Elapsed |",
            "|---|---|---|---|",
        ],
    )

    # Sort by days elapsed descending (most overdue first)
    lines.extend(
        f"| `{item['slug']}` | {item['effective_date']} "
        f"| {item['source_field']} | {item['days_elapsed']} |"
        for item in sorted(
            overdue,
            key=operator.itemgetter("days_elapsed"),
            reverse=True,
        )
    )

    lines.extend(
        (
            "",
            (
                "_Note: To refresh an item, verify its recommendations and update "
                "`lastReviewed: YYYY-MM-DD` in its front matter._"
            ),
        ),
    )
    lines.extend(format_invalid_dates_section(invalid_dates))
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class CreateIssueAction:
    """Create a new tracking issue with the given title, label, and body."""

    title: str
    label: str
    body: str


@dataclass(frozen=True)
class UpdateIssueAction:
    """Update an existing open tracking issue with the latest report body."""

    number: int
    title: str
    body: str


@dataclass(frozen=True)
class CloseIssueAction:
    """Close an open tracking issue with a comment."""

    number: int
    comment: str


IssueAction = CreateIssueAction | UpdateIssueAction | CloseIssueAction


class IssuePort(Protocol):
    """Port for GitHub tracking issue lifecycle operations."""

    def ensure_label(self, name: str, description: str, color: str) -> None: ...
    def list_open_issues(self, label: str) -> list[int]: ...
    def create_issue(self, title: str, label: str, body: str) -> None: ...
    def update_issue(self, number: int, title: str, body: str) -> None: ...
    def close_issue(self, number: int, comment: str) -> None: ...


def plan_issue_actions(
    scan_result: ScanResult,
    open_issues: Sequence[int],
    threshold_days: int = 90,
    current_date: dt.date | None = None,
    report_body: str | None = None,
) -> list[IssueAction]:
    """Map scan findings and open tracking issue numbers to ordered issue actions."""
    overdue_count = sum(1 for entry in scan_result.entries if entry["is_overdue"])
    issue_count = overdue_count + len(scan_result.invalid_dates)
    sorted_issues = sorted(open_issues)

    if issue_count > 0:
        body = report_body
        if body is None:
            effective_date = current_date or dt.datetime.now(dt.UTC).date()
            body = format_markdown_report(
                scan_result.entries,
                threshold_days=threshold_days,
                current_date=effective_date,
                invalid_dates=scan_result.invalid_dates,
            )
        if not sorted_issues:
            return [CreateIssueAction(title=ISSUE_TITLE, label=ISSUE_LABEL, body=body)]
        primary = sorted_issues[0]
        actions: list[IssueAction] = [
            UpdateIssueAction(number=primary, title=ISSUE_TITLE, body=body),
        ]
        actions.extend(
            CloseIssueAction(
                number=duplicate,
                comment=f"Closed in favor of #{primary}.",
            )
            for duplicate in sorted_issues[1:]
        )
        return actions

    resolution_comment = (
        "All recommendations have been reviewed within the "
        f"{threshold_days}-day window."
    )
    return [
        CloseIssueAction(number=issue_num, comment=resolution_comment)
        for issue_num in sorted_issues
    ]


def sync_issues(
    scan_result: ScanResult,
    issue_port: IssuePort,
    threshold_days: int = 90,
    current_date: dt.date | None = None,
    report_body: str | None = None,
) -> list[IssueAction]:
    """
    Ensure the tracking label exists, reconcile open tracking issues, and return
    executed actions.
    """
    issue_port.ensure_label(ISSUE_LABEL, ISSUE_LABEL_DESCRIPTION, ISSUE_LABEL_COLOR)
    open_issues = issue_port.list_open_issues(ISSUE_LABEL)
    actions = plan_issue_actions(
        scan_result,
        open_issues,
        threshold_days=threshold_days,
        current_date=current_date,
        report_body=report_body,
    )
    for action in actions:
        if isinstance(action, CreateIssueAction):
            issue_port.create_issue(action.title, action.label, action.body)
        elif isinstance(action, UpdateIssueAction):
            issue_port.update_issue(action.number, action.title, action.body)
        else:
            issue_port.close_issue(action.number, action.comment)
    return actions


class GhIssuePort:
    """Thin GitHub CLI adapter implementing IssuePort."""

    def __init__(self) -> None:
        # The bare name keeps the usual "not found" error when gh is not on PATH.
        self._gh = shutil.which("gh") or "gh"

    def _run(
        self,
        *args: str,
        input_text: str | None = None,
        capture: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        # ruff: ignore[subprocess-without-shell-equals-true] - gh, no shell
        return subprocess.run(
            [self._gh, *args],
            input=input_text,
            capture_output=capture,
            text=True,
            check=True,
        )

    def ensure_label(self, name: str, description: str, color: str) -> None:
        self._run(
            "label",
            "create",
            name,
            "--description",
            description,
            "--color",
            color,
            "--force",
        )

    def list_open_issues(self, label: str) -> list[int]:
        proc = self._run(
            "issue",
            "list",
            "--label",
            label,
            "--state",
            "open",
            "--json",
            "number",
            capture=True,
        )
        items = json.loads(proc.stdout or "[]")
        return [int(item["number"]) for item in items]

    def create_issue(self, title: str, label: str, body: str) -> None:
        self._run(
            "issue",
            "create",
            "--title",
            title,
            "--label",
            label,
            "--body-file",
            "-",
            input_text=body,
        )

    def update_issue(self, number: int, title: str, body: str) -> None:
        self._run(
            "issue",
            "edit",
            str(number),
            "--title",
            title,
            "--body-file",
            "-",
            input_text=body,
        )

    def close_issue(self, number: int, comment: str) -> None:
        self._run("issue", "close", str(number), "--comment", comment)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Scan recommendation pages for stale review dates.",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=90,
        help="Review threshold in days (default: 90)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output results in JSON format",
    )
    parser.add_argument(
        "--reference-date",
        type=str,
        default=None,
        help="Override current date (format: YYYY-MM-DD) for deterministic testing",
    )
    parser.add_argument(
        "--content-dir",
        type=str,
        default=None,
        help="Override content directory path for testing",
    )
    parser.add_argument(
        "--report-file",
        type=str,
        default=None,
        help="Path to write the formatted markdown report to",
    )
    parser.add_argument(
        "--sync-github-issues",
        action="store_true",
        help="Reconcile GitHub tracking issues using the gh CLI",
    )

    args = parser.parse_args()

    if args.reference_date:
        try:
            current_date = dt.date.fromisoformat(args.reference_date)
        except ValueError:
            sys.stderr.write(
                "Error: invalid reference date format "
                f"'{args.reference_date}' (expected YYYY-MM-DD)\n",
            )
            sys.exit(2)
    else:
        current_date = dt.datetime.now(dt.UTC).date()

    rec_dir = pathlib.Path(args.content_dir).resolve() if args.content_dir else REC_DIR

    scan = scan_recommendations(
        rec_dir,
        current_date=current_date,
        threshold_days=args.days,
    )
    overdue = [r for r in scan.entries if r["is_overdue"]]
    report = format_markdown_report(
        scan.entries,
        threshold_days=args.days,
        current_date=current_date,
        invalid_dates=scan.invalid_dates,
    )

    if args.report_file:
        pathlib.Path(args.report_file).write_text(report, encoding="utf-8")

    if args.json:
        payload = {
            "audit_date": current_date.isoformat(),
            "threshold_days": args.days,
            "total_scanned": len(scan.entries),
            "overdue_count": len(overdue),
            "overdue": overdue,
            "invalid_dates": scan.invalid_dates,
        }
        sys.stdout.write(f"{json.dumps(payload, indent=2)}\n")
    else:
        sys.stdout.write(report)

    if args.sync_github_issues:
        sync_issues(
            scan,
            GhIssuePort(),
            threshold_days=args.days,
            current_date=current_date,
            report_body=report,
        )


if __name__ == "__main__":
    main()
