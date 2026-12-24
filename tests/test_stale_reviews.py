import contextlib
import datetime as dt
import io
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from typing import TypedDict, override

import check_stale_reviews
from review_date_cases import case_by_id, load_cases, render_page

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestStaleReviews(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.rec_dir = pathlib.Path(self.temp_dir.name)
        self.ref_date = dt.date(2026, 9, 4)

    @override
    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _create_bundle(self, slug: str, content: str) -> pathlib.Path:
        bundle_dir = self.rec_dir / slug
        bundle_dir.mkdir(parents=True, exist_ok=True)
        index_file = bundle_dir / "index.md"
        index_file.write_text(content, encoding="utf-8")
        return index_file

    def test_overdue_and_fresh_entries(self) -> None:
        """
        Verify items older than 90 days are flagged as overdue, while fresh items are
        not.
        """
        # 95 days before 2026-09-04 is 2026-06-01
        self._create_bundle(
            "old-tool",
            "---\ntitle: Old Tool\ndate: 2026-06-01\n---\nBody text\n",
        )
        # 45 days before 2026-09-04 is 2026-07-21
        self._create_bundle(
            "fresh-tool",
            "---\ntitle: Fresh Tool\ndate: 2026-07-21\n---\nBody text\n",
        )

        results = check_stale_reviews.scan_recommendations(
            self.rec_dir,
            current_date=self.ref_date,
            threshold_days=90,
        ).entries
        res_by_slug = {r["slug"]: r for r in results}

        assert res_by_slug["old-tool"]["is_overdue"]
        assert res_by_slug["old-tool"]["days_elapsed"] == 95
        assert not res_by_slug["fresh-tool"]["is_overdue"]
        assert res_by_slug["fresh-tool"]["days_elapsed"] == 45

    def test_last_reviewed_overrides_date(self) -> None:
        """Verify lastReviewed takes precedence over date when both are present."""
        self._create_bundle(
            "updated-tool",
            (
                "---\ntitle: Updated Tool\ndate: 2024-01-01\n"
                "lastReviewed: 2026-08-15\n---\nBody text\n"
            ),
        )

        results = check_stale_reviews.scan_recommendations(
            self.rec_dir,
            current_date=self.ref_date,
            threshold_days=90,
        ).entries
        assert len(results) == 1
        item = results[0]
        assert item["source_field"] == "lastReviewed"
        assert item["effective_date"] == "2026-08-15"
        assert item["days_elapsed"] == 20
        assert not item["is_overdue"]

    def test_fallback_to_date_when_last_reviewed_missing(self) -> None:
        """Verify fallback to date when lastReviewed is omitted."""
        self._create_bundle(
            "fallback-tool",
            "---\ntitle: Fallback Tool\ndate: 2025-08-13\n---\nBody text\n",
        )

        results = check_stale_reviews.scan_recommendations(
            self.rec_dir,
            current_date=self.ref_date,
            threshold_days=90,
        ).entries
        assert len(results) == 1
        item = results[0]
        assert item["source_field"] == "date"
        assert item["effective_date"] == "2025-08-13"
        assert item["is_overdue"]

    def test_markdown_report_formatting(self) -> None:
        """
        Verify format_markdown_report outputs table when overdue items exist, and clean
        message when none.
        """
        self._create_bundle(
            "stale-item",
            "---\ntitle: Stale Item\ndate: 2025-01-01\n---\nBody text\n",
        )
        results = check_stale_reviews.scan_recommendations(
            self.rec_dir,
            current_date=self.ref_date,
            threshold_days=90,
        ).entries
        report = check_stale_reviews.format_markdown_report(
            results,
            threshold_days=90,
            current_date=self.ref_date,
        )
        assert "Recommendation Review Watchdog Report" in report
        assert "| `stale-item` | 2025-01-01 | date |" in report
        assert "**Overdue items:** 1" in report

        # Empty overdue report
        clean_results: list[check_stale_reviews.ReviewEntry] = [
            {
                "slug": "clean-item",
                "file": "content/recommendations/clean-item/index.md",
                "last_reviewed": None,
                "date": "2026-09-01",
                "effective_date": "2026-09-01",
                "source_field": "date",
                "days_elapsed": 3,
                "is_overdue": False,
            },
        ]
        clean_report = check_stale_reviews.format_markdown_report(
            clean_results,
            threshold_days=90,
            current_date=self.ref_date,
        )
        assert (
            "All recommendations have been reviewed within the 90-day window."
            in clean_report
        )

        custom_report = check_stale_reviews.format_markdown_report(
            clean_results,
            threshold_days=45,
            current_date=self.ref_date,
        )
        assert (
            "All recommendations have been reviewed within the 45-day window."
            in custom_report
        )

    def test_review_watchdog_workflow_configuration(self) -> None:
        """
        Verify .github/workflows/review-watchdog.yml contains required permissions and
        trigger.
        """
        wf_path = ROOT / ".github" / "workflows" / "review-watchdog.yml"
        assert wf_path.exists(), "review-watchdog.yml workflow must exist"
        text = wf_path.read_text(encoding="utf-8")
        assert "issues: write" in text
        assert "contents: read" in text
        assert "cron: '0 8 * * 1'" in text
        assert "workflow_dispatch:" in text
        assert "THRESHOLD_DAYS: 90" in text
        assert "--sync-github-issues" in text

    def test_cli_report_file_with_json(self) -> None:
        """
        Verify CLI --report-file writes markdown report while --json outputs JSON to
        stdout.
        """
        self._create_bundle(
            "cli-tool",
            "---\ntitle: CLI Tool\ndate: 2025-01-01\n---\nBody text\n",
        )
        report_file = self.rec_dir / "output_report.md"
        cmd = [
            sys.executable,
            str(ROOT / "scripts" / "check_stale_reviews.py"),
            "--content-dir",
            str(self.rec_dir),
            "--reference-date",
            self.ref_date.isoformat(),
            "--report-file",
            str(report_file),
            "--json",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
        assert report_file.exists(), "--report-file must be created"
        report_text = report_file.read_text(encoding="utf-8")
        assert "Recommendation Review Watchdog Report" in report_text
        assert "`cli-tool`" in report_text

        data = json.loads(proc.stdout)
        assert data["total_scanned"] == 1
        assert data["overdue_count"] == 1

    def test_shared_review_date_cases(self) -> None:
        """Verify the watchdog result and warning for each shared review date case."""
        for case in load_cases():
            with self.subTest(case=case["id"]), tempfile.TemporaryDirectory() as tmp:
                rec_dir = pathlib.Path(tmp)
                bundle = rec_dir / case["id"]
                bundle.mkdir()
                (bundle / "index.md").write_text(render_page(case), encoding="utf-8")
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    results = check_stale_reviews.scan_recommendations(
                        rec_dir,
                        current_date=self.ref_date,
                        threshold_days=90,
                    ).entries
                expected = case["watchdog"]
                if expected["entry"]:
                    assert len(results) == 1
                    assert results[0]["effective_date"] == expected["effectiveDate"]
                    assert results[0]["source_field"] == expected["sourceField"]
                else:
                    assert results == []
                assert ("Warning: invalid date" in err.getvalue()) == expected[
                    "warning"
                ]

    def test_report_lists_each_invalid_review_date_with_its_path(self) -> None:
        """
        Verify the watchdog report names the page path, key, and value of each invalid
        review date.
        """
        for case in load_cases():
            with self.subTest(case=case["id"]), tempfile.TemporaryDirectory() as tmp:
                rec_dir = pathlib.Path(tmp)
                bundle = rec_dir / case["id"]
                bundle.mkdir()
                index_file = bundle / "index.md"
                index_file.write_text(render_page(case), encoding="utf-8")
                with contextlib.redirect_stderr(io.StringIO()):
                    scan = check_stale_reviews.scan_recommendations(
                        rec_dir,
                        current_date=self.ref_date,
                        threshold_days=90,
                    )
                report = check_stale_reviews.format_markdown_report(
                    scan.entries,
                    threshold_days=90,
                    current_date=self.ref_date,
                    invalid_dates=scan.invalid_dates,
                )
                expected = case["watchdog"]["invalidDates"]
                if not expected:
                    assert "Invalid review dates" not in report
                    continue
                assert "Invalid review dates" in report
                for entry in expected:
                    row = f"| `{index_file}` | {entry['key']} | {entry['value']} |"
                    assert row in report
                assert report.count("| `" + str(index_file) + "` |") == len(expected)

    def test_report_escapes_a_pipe_in_the_key_and_value_of_an_invalid_date(
        self,
    ) -> None:
        """
        Verify a pipe in an invalid date key or value does not split the report table
        row.
        """
        invalid_date: check_stale_reviews.InvalidDate = {
            "file": "content/recommendations/pipe/index.md",
            "key": "last|Reviewed",
            "value": "2026-02-31|x",
        }
        report = check_stale_reviews.format_markdown_report(
            [],
            threshold_days=90,
            current_date=self.ref_date,
            invalid_dates=[invalid_date],
        )
        assert (
            "| `content/recommendations/pipe/index.md` | last\\|"
            "Reviewed | 2026-02-31\\|x |" in report
        )

    def test_cli_lists_invalid_review_date_and_keeps_the_exit_code(self) -> None:
        """
        Verify the CLI report lists an invalid review date and the exit code stays 0.
        """
        index_file = self._create_bundle(
            "bad-review",
            (
                "---\ntitle: Bad Review\ndate: 2026-09-01\n"
                "lastReviewed: 2026-02-31\n---\nBody text\n"
            ),
        )
        base = [
            sys.executable,
            str(ROOT / "scripts" / "check_stale_reviews.py"),
            "--content-dir",
            str(self.rec_dir),
            "--reference-date",
            self.ref_date.isoformat(),
        ]
        proc = subprocess.run(base, capture_output=True, text=True, check=False)
        assert proc.returncode == 0
        assert "Invalid review dates" in proc.stdout
        assert f"| `{index_file}` | lastReviewed | 2026-02-31 |" in proc.stdout

        as_json = subprocess.run(
            [*base, "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert as_json.returncode == 0
        assert json.loads(as_json.stdout)["invalid_dates"] == [
            {"file": str(index_file), "key": "lastReviewed", "value": "2026-02-31"},
        ]

    def test_report_with_only_an_invalid_date_does_not_say_all_reviewed(self) -> None:
        """
        With no overdue page and an invalid review date, the report does not claim every
        page was reviewed.
        """
        self._create_bundle(
            "bad-date",
            "---\ntitle: Bad Date\nlastReviewed: 2026-02-31\n---\nBody text\n",
        )
        with contextlib.redirect_stderr(io.StringIO()):
            scan = check_stale_reviews.scan_recommendations(
                self.rec_dir,
                current_date=self.ref_date,
                threshold_days=90,
            )
        report = check_stale_reviews.format_markdown_report(
            scan.entries,
            threshold_days=90,
            current_date=self.ref_date,
            invalid_dates=scan.invalid_dates,
        )
        assert "All recommendations have been reviewed" not in report
        assert "No recommendation is overdue within the 90-day window." in report
        assert "Invalid review dates" in report

    def test_invalid_last_reviewed_without_publish_date_warns_once(self) -> None:
        """An invalid lastReviewed with no publish date prints one warning, not two."""
        self._create_bundle(
            "bad-review",
            "---\ntitle: Bad Review\nlastReviewed: 2026-02-31\n---\nBody text\n",
        )
        with contextlib.redirect_stderr(io.StringIO()) as err:
            results = check_stale_reviews.scan_recommendations(
                self.rec_dir,
                current_date=self.ref_date,
                threshold_days=90,
            ).entries
        assert results == []
        assert err.getvalue().count("Warning: invalid date") == 1, err.getvalue()

    def test_with_two_spellings_the_watchdog_still_picks_last_reviewed_as_a_backstop(
        self,
    ) -> None:
        """
        With two spellings the lint fails the page, but the watchdog does not crash and
        picks lastReviewed.
        """
        self._create_bundle(
            "two-spellings-backstop",
            (
                "---\ntitle: Backstop\nlastReviewed: 2026-02-10\n"
                "lastreviewed: 2026-03-10\n---\nBody text\n"
            ),
        )
        scan = check_stale_reviews.scan_recommendations(
            self.rec_dir,
            current_date=self.ref_date,
            threshold_days=90,
        )
        assert len(scan.entries) == 1
        assert scan.entries[0]["effective_date"] == "2026-02-10"
        assert scan.entries[0]["source_field"] == "lastReviewed"
        assert scan.invalid_dates == []

    def _run_cli(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                str(ROOT / "scripts" / "check_stale_reviews.py"),
                "--content-dir",
                str(self.rec_dir),
                "--reference-date",
                self.ref_date.isoformat(),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_cli_skips_a_page_without_front_matter_and_keeps_the_exit_code(
        self,
    ) -> None:
        """
        A page with no front matter is skipped without a warning; the exit code stays 0.
        """
        self._create_bundle("no-front-matter", "Body text only\n")
        self._create_bundle(
            "dated",
            "---\ntitle: Dated\ndate: 2025-01-01\n---\nBody text\n",
        )
        proc = self._run_cli()
        assert proc.returncode == 0, proc.stderr
        assert "Traceback" not in proc.stderr
        assert not proc.stderr
        assert [r["slug"] for r in json.loads(proc.stdout)["overdue"]] == ["dated"]

    def test_cli_skips_an_unreadable_page_with_a_warning_and_keeps_the_exit_code(
        self,
    ) -> None:
        """
        A page that cannot be read (a directory, or bytes that are not UTF-8) is skipped
        with a warning.
        """
        (self.rec_dir / "directory-page" / "index.md").mkdir(parents=True)
        bad_bytes = self._create_bundle("bad-bytes", "")
        bad_bytes.write_bytes(b"---\ntitle: \xff\xfe\n---\n")
        self._create_bundle(
            "dated",
            "---\ntitle: Dated\ndate: 2025-01-01\n---\nBody text\n",
        )
        proc = self._run_cli()
        assert proc.returncode == 0, proc.stderr
        assert "Traceback" not in proc.stderr
        assert (
            f"Warning: failed to read {self.rec_dir / 'directory-page' / 'index.md'}"
            in proc.stderr
        )
        assert f"Warning: failed to read {bad_bytes}" in proc.stderr
        assert [r["slug"] for r in json.loads(proc.stdout)["overdue"]] == ["dated"]

    def test_without_last_reviewed_the_last_listed_key_wins(self) -> None:
        """
        Without the canonical key, the last listed review date key is used, as in the
        base code.
        """
        self._create_bundle(
            "two-spellings",
            (
                "---\ntitle: Two Spellings\nlastreviewed: 2026-02-10\n"
                "LASTREVIEWED: 2026-03-10\n---\nBody text\n"
            ),
        )
        results = check_stale_reviews.scan_recommendations(
            self.rec_dir,
            current_date=self.ref_date,
            threshold_days=90,
        ).entries
        assert len(results) == 1
        assert results[0]["effective_date"] == "2026-03-10"

    def test_cli_lists_time_part_review_date_with_its_page_and_key(self) -> None:
        """
        Verify the CLI warns about and lists a review date with a time part, and uses
        the publish date.
        """
        case = case_by_id("invalid-time-part-with-zone")
        key, value = case["dates"][0]["key"], case["dates"][0]["value"]
        index_file = self._create_bundle("time-part", render_page(case))
        base = [
            sys.executable,
            str(ROOT / "scripts" / "check_stale_reviews.py"),
            "--content-dir",
            str(self.rec_dir),
            "--reference-date",
            self.ref_date.isoformat(),
        ]
        proc = subprocess.run(base, capture_output=True, text=True, check=False)
        assert proc.returncode == 0, proc.stderr
        assert (
            f"Warning: invalid date '{value}' for key '{key}' in {index_file}"
            in proc.stderr
        )
        assert f"| `{index_file}` | {key} | {value} |" in proc.stdout

        as_json = subprocess.run(
            [*base, "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert as_json.returncode == 0, as_json.stderr
        assert json.loads(as_json.stdout)["invalid_dates"] == [
            {"file": str(index_file), "key": key, "value": value},
        ]


class UpdatedIssue(TypedDict):
    """One recorded update_issue call."""

    number: int
    title: str
    body: str


class ClosedIssue(TypedDict):
    """One recorded close_issue call."""

    number: int
    comment: str


class FakeIssuePort:
    """In-memory fake issue adapter recording lifecycle operations."""

    def __init__(self, open_issues: list[int] | None = None) -> None:
        self.open_issues: list[int] = list(open_issues or [])
        self.labels: list[tuple[str, str, str]] = []
        self.calls: list[tuple[str, ...]] = []
        self.created: list[dict[str, str]] = []
        self.updated: list[UpdatedIssue] = []
        self.closed: list[ClosedIssue] = []

    def ensure_label(self, name: str, description: str, color: str) -> None:
        self.calls.append(("ensure_label", name))
        self.labels.append((name, description, color))

    def list_open_issues(self, label: str) -> list[int]:
        self.calls.append(("list_open_issues", label))
        return list(self.open_issues)

    def create_issue(self, title: str, label: str, body: str) -> None:
        self.calls.append(("create_issue", title, label))
        self.created.append({"title": title, "label": label, "body": body})

    def update_issue(self, number: int, title: str, body: str) -> None:
        self.calls.append(("update_issue", str(number), title))
        self.updated.append({"number": number, "title": title, "body": body})

    def close_issue(self, number: int, comment: str) -> None:
        self.calls.append(("close_issue", str(number), comment))
        self.closed.append({"number": number, "comment": comment})


class TestWatchdogIssueLifecycle(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.ref_date = dt.date(2026, 9, 4)

    def _scan(
        self,
        overdue_count: int = 0,
        invalid_count: int = 0,
    ) -> check_stale_reviews.ScanResult:
        entries: list[check_stale_reviews.ReviewEntry] = [
            {
                "slug": f"stale-{i}",
                "file": f"content/recommendations/stale-{i}/index.md",
                "last_reviewed": None,
                "date": "2025-01-01",
                "effective_date": "2025-01-01",
                "source_field": "date",
                "days_elapsed": 200,
                "is_overdue": True,
            }
            for i in range(overdue_count)
        ]
        invalid_dates: list[check_stale_reviews.InvalidDate] = [
            {
                "file": f"content/recommendations/bad-{i}/index.md",
                "key": "lastReviewed",
                "value": "2026-02-31",
            }
            for i in range(invalid_count)
        ]
        return check_stale_reviews.ScanResult(
            entries=entries,
            invalid_dates=invalid_dates,
        )

    def test_creates_issue_after_ensuring_label_when_overdue_and_none_open(
        self,
    ) -> None:
        """
        When overdue >= 1 and no open issues exist, ensure label first then create one
        issue.
        """
        port = FakeIssuePort(open_issues=[])
        scan = self._scan(overdue_count=1)
        check_stale_reviews.sync_issues(
            scan,
            port,
            threshold_days=90,
            current_date=self.ref_date,
        )

        assert port.calls[:2] == [
            ("ensure_label", "review-overdue"),
            ("list_open_issues", "review-overdue"),
        ]
        assert len(port.created) == 1
        assert port.created[0]["title"] == "Recommendation Review Overdue"
        assert port.created[0]["label"] == "review-overdue"
        assert "`stale-0`" in port.created[0]["body"]
        assert port.updated == []
        assert port.closed == []

    def test_invalid_date_alone_creates_issue_and_does_not_close_open_issue(
        self,
    ) -> None:
        """
        With 0 overdue pages and >= 1 invalid review date, open or update issue and
        close nothing.
        """
        port_empty = FakeIssuePort(open_issues=[])
        scan = self._scan(overdue_count=0, invalid_count=1)
        check_stale_reviews.sync_issues(
            scan,
            port_empty,
            threshold_days=90,
            current_date=self.ref_date,
        )
        assert len(port_empty.created) == 1
        assert "Invalid review dates" in port_empty.created[0]["body"]
        assert port_empty.closed == []

        port_open = FakeIssuePort(open_issues=[66])
        check_stale_reviews.sync_issues(
            scan,
            port_open,
            threshold_days=90,
            current_date=self.ref_date,
        )
        assert len(port_open.updated) == 1
        assert port_open.updated[0]["number"] == 66
        assert port_open.created == []
        assert port_open.closed == []

    def test_updates_lowest_numbered_issue_and_closes_duplicates(self) -> None:
        """
        When multiple open tracking issues exist, update the lowest-numbered and close
        higher ones.
        """
        port = FakeIssuePort(open_issues=[78, 12, 45])
        scan = self._scan(overdue_count=1)
        check_stale_reviews.sync_issues(
            scan,
            port,
            threshold_days=90,
            current_date=self.ref_date,
        )

        assert port.created == []
        assert len(port.updated) == 1
        assert port.updated[0]["number"] == 12
        assert port.updated[0]["title"] == "Recommendation Review Overdue"
        assert port.closed == [
            {"number": 45, "comment": "Closed in favor of #12."},
            {"number": 78, "comment": "Closed in favor of #12."},
        ]

    def test_closes_all_open_issues_when_total_is_zero(self) -> None:
        """
        When overdue == 0 and invalid == 0, close all open tracking issues with
        resolution comment.
        """
        port = FakeIssuePort(open_issues=[45, 12])
        scan = self._scan(overdue_count=0, invalid_count=0)
        check_stale_reviews.sync_issues(
            scan,
            port,
            threshold_days=45,
            current_date=self.ref_date,
        )

        assert port.created == []
        assert port.updated == []
        assert port.closed == [
            {
                "number": 12,
                "comment": (
                    "All recommendations have been reviewed within the 45-day window."
                ),
            },
            {
                "number": 45,
                "comment": (
                    "All recommendations have been reviewed within the 45-day window."
                ),
            },
        ]

    def test_noop_issue_actions_when_total_is_zero_and_none_open(self) -> None:
        """
        When total == 0 and no open issues exist, ensure label and list issues without
        mutations.
        """
        port = FakeIssuePort(open_issues=[])
        scan = self._scan(overdue_count=0, invalid_count=0)
        actions = check_stale_reviews.sync_issues(
            scan,
            port,
            threshold_days=90,
            current_date=self.ref_date,
        )

        assert actions == []
        assert port.calls == [
            ("ensure_label", "review-overdue"),
            ("list_open_issues", "review-overdue"),
        ]

    def test_plan_issue_actions_pure_mapping(self) -> None:
        """
        plan_issue_actions maps (scan_result, open_issues, threshold_days) to ordered
        actions.
        """
        scan = self._scan(overdue_count=1)
        actions = check_stale_reviews.plan_issue_actions(
            scan,
            [30, 10],
            90,
            current_date=self.ref_date,
        )
        assert len(actions) == 2
        assert isinstance(actions[0], check_stale_reviews.UpdateIssueAction)
        assert actions[0].number == 10
        assert isinstance(actions[1], check_stale_reviews.CloseIssueAction)
        assert actions[1].number == 30
        assert actions[1].comment == "Closed in favor of #10."

    def test_cli_sync_github_issues_invokes_gh_adapter(self) -> None:
        """CLI --sync-github-issues reconciles issues through the gh CLI adapter."""
        with tempfile.TemporaryDirectory() as tmp:
            work_dir = pathlib.Path(tmp)
            rec_dir = work_dir / "content"
            (rec_dir / "old-tool").mkdir(parents=True)
            (rec_dir / "old-tool" / "index.md").write_text(
                "---\ntitle: Old Tool\ndate: 2025-01-01\n---\nBody\n",
                encoding="utf-8",
            )
            bin_dir = work_dir / "bin"
            bin_dir.mkdir()
            gh_log = work_dir / "gh.log"
            gh_stub = bin_dir / "gh"
            gh_stub.write_text(
                "#!/bin/bash\n"
                'printf "%s\\n" "$*" >> "$GH_LOG"\n'
                'if [ "$1 $2" = "issue list" ]; then\n'
                '  echo \'[{"number": 42}, {"number": 10}]\'\n'
                "fi\n",
                encoding="utf-8",
            )
            gh_stub.chmod(0o755)
            env = {
                **os.environ,
                "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                "GH_LOG": str(gh_log),
            }
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "check_stale_reviews.py"),
                    "--content-dir",
                    str(rec_dir),
                    "--reference-date",
                    self.ref_date.isoformat(),
                    "--days",
                    "90",
                    "--sync-github-issues",
                ],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, proc.stderr
            calls = gh_log.read_text(encoding="utf-8").splitlines()
            assert calls[0].startswith("label create review-overdue ")
            assert calls[1].startswith(
                "issue list --label review-overdue --state open --json number",
            )
            assert (
                "issue edit 10 --title Recommendation Review Overdue --body-file -"
                in calls[2]
            )
            assert "issue close 42 --comment Closed in favor of #10." in calls[3]


if __name__ == "__main__":
    unittest.main()
