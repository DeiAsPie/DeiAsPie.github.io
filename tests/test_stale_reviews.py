import contextlib
import datetime
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_stale_reviews
from review_date_cases import case_by_id, load_cases, render_page


class TestStaleReviews(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.rec_dir = pathlib.Path(self.temp_dir.name)
        self.ref_date = datetime.date(2026, 9, 4)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _create_bundle(self, slug: str, content: str):
        bundle_dir = self.rec_dir / slug
        bundle_dir.mkdir(parents=True, exist_ok=True)
        index_file = bundle_dir / "index.md"
        index_file.write_text(content, encoding="utf-8")
        return index_file

    def test_overdue_and_fresh_entries(self):
        """Verify items older than 90 days are flagged as overdue, while fresh items are not."""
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
            self.rec_dir, current_date=self.ref_date, threshold_days=90
        ).entries
        res_by_slug = {r["slug"]: r for r in results}

        self.assertTrue(res_by_slug["old-tool"]["is_overdue"])
        self.assertEqual(res_by_slug["old-tool"]["days_elapsed"], 95)
        self.assertFalse(res_by_slug["fresh-tool"]["is_overdue"])
        self.assertEqual(res_by_slug["fresh-tool"]["days_elapsed"], 45)

    def test_last_reviewed_overrides_date(self):
        """Verify lastReviewed takes precedence over date when both are present."""
        self._create_bundle(
            "updated-tool",
            "---\ntitle: Updated Tool\ndate: 2024-01-01\nlastReviewed: 2026-08-15\n---\nBody text\n",
        )

        results = check_stale_reviews.scan_recommendations(
            self.rec_dir, current_date=self.ref_date, threshold_days=90
        ).entries
        self.assertEqual(len(results), 1)
        item = results[0]
        self.assertEqual(item["source_field"], "lastReviewed")
        self.assertEqual(item["effective_date"], "2026-08-15")
        self.assertEqual(item["days_elapsed"], 20)
        self.assertFalse(item["is_overdue"])

    def test_fallback_to_date_when_last_reviewed_missing(self):
        """Verify fallback to date when lastReviewed is omitted."""
        self._create_bundle(
            "fallback-tool",
            "---\ntitle: Fallback Tool\ndate: 2025-08-13\n---\nBody text\n",
        )

        results = check_stale_reviews.scan_recommendations(
            self.rec_dir, current_date=self.ref_date, threshold_days=90
        ).entries
        self.assertEqual(len(results), 1)
        item = results[0]
        self.assertEqual(item["source_field"], "date")
        self.assertEqual(item["effective_date"], "2025-08-13")
        self.assertTrue(item["is_overdue"])

    def test_markdown_report_formatting(self):
        """Verify format_markdown_report outputs table when overdue items exist, and clean message when none."""
        self._create_bundle(
            "stale-item",
            "---\ntitle: Stale Item\ndate: 2025-01-01\n---\nBody text\n",
        )
        results = check_stale_reviews.scan_recommendations(
            self.rec_dir, current_date=self.ref_date, threshold_days=90
        ).entries
        report = check_stale_reviews.format_markdown_report(
            results, threshold_days=90, current_date=self.ref_date
        )
        self.assertIn("Recommendation Review Watchdog Report", report)
        self.assertIn("| `stale-item` | 2025-01-01 | date |", report)
        self.assertIn("**Overdue items:** 1", report)

        # Empty overdue report
        clean_results = [
            {
                "slug": "clean-item",
                "effective_date": "2026-09-01",
                "source_field": "date",
                "days_elapsed": 3,
                "is_overdue": False,
            }
        ]
        clean_report = check_stale_reviews.format_markdown_report(
            clean_results, threshold_days=90, current_date=self.ref_date
        )
        self.assertIn("All recommendations have been reviewed within the 90-day window.", clean_report)

        custom_report = check_stale_reviews.format_markdown_report(
            clean_results, threshold_days=45, current_date=self.ref_date
        )
        self.assertIn("All recommendations have been reviewed within the 45-day window.", custom_report)

    def test_review_watchdog_workflow_configuration(self):
        """Verify .github/workflows/review-watchdog.yml contains required permissions and trigger."""
        wf_path = ROOT / ".github" / "workflows" / "review-watchdog.yml"
        self.assertTrue(wf_path.exists(), "review-watchdog.yml workflow must exist")
        text = wf_path.read_text(encoding="utf-8")
        self.assertIn("issues: write", text)
        self.assertIn("contents: read", text)
        self.assertIn("cron: '0 8 * * 1'", text)
        self.assertIn("workflow_dispatch:", text)
        self.assertIn("review-overdue", text)

    def test_cli_report_file_with_json(self):
        """Verify CLI --report-file writes markdown report while --json outputs JSON to stdout."""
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
        self.assertTrue(report_file.exists(), "--report-file must be created")
        report_text = report_file.read_text(encoding="utf-8")
        self.assertIn("Recommendation Review Watchdog Report", report_text)
        self.assertIn("`cli-tool`", report_text)

        data = json.loads(proc.stdout)
        self.assertEqual(data["total_scanned"], 1)
        self.assertEqual(data["overdue_count"], 1)

    def test_shared_review_date_cases(self):
        """Verify the watchdog result and warning for each shared review date case."""
        for case in load_cases():
            with self.subTest(case=case["id"]), tempfile.TemporaryDirectory() as tmp:
                rec_dir = pathlib.Path(tmp)
                bundle = rec_dir / case["id"]
                bundle.mkdir()
                (bundle / "index.md").write_text(render_page(case), encoding="utf-8")
                with contextlib.redirect_stderr(io.StringIO()) as err:
                    results = check_stale_reviews.scan_recommendations(
                        rec_dir, current_date=self.ref_date, threshold_days=90
                    ).entries
                expected = case["watchdog"]
                if expected["entry"]:
                    self.assertEqual(len(results), 1)
                    self.assertEqual(results[0]["effective_date"], expected["effectiveDate"])
                    self.assertEqual(results[0]["source_field"], expected["sourceField"])
                else:
                    self.assertEqual(results, [])
                self.assertEqual("Warning: invalid date" in err.getvalue(), expected["warning"])

    def test_report_lists_each_invalid_review_date_with_its_path(self):
        """Verify the watchdog report names the page path, key, and value of each invalid review date."""
        for case in load_cases():
            with self.subTest(case=case["id"]), tempfile.TemporaryDirectory() as tmp:
                rec_dir = pathlib.Path(tmp)
                bundle = rec_dir / case["id"]
                bundle.mkdir()
                index_file = bundle / "index.md"
                index_file.write_text(render_page(case), encoding="utf-8")
                with contextlib.redirect_stderr(io.StringIO()):
                    scan = check_stale_reviews.scan_recommendations(
                        rec_dir, current_date=self.ref_date, threshold_days=90
                    )
                report = check_stale_reviews.format_markdown_report(
                    scan.entries,
                    threshold_days=90,
                    current_date=self.ref_date,
                    invalid_dates=scan.invalid_dates,
                )
                expected = case["watchdog"]["invalidDates"]
                if not expected:
                    self.assertNotIn("Invalid review dates", report)
                    continue
                self.assertIn("Invalid review dates", report)
                for entry in expected:
                    row = f"| `{index_file}` | {entry['key']} | {entry['value']} |"
                    self.assertIn(row, report)
                self.assertEqual(report.count("| `" + str(index_file) + "` |"), len(expected))

    def test_report_escapes_a_pipe_in_the_key_and_value_of_an_invalid_date(self):
        """Verify a pipe in an invalid date key or value does not split the report table row."""
        invalid_date: check_stale_reviews.InvalidDate = {
            "file": "content/recommendations/pipe/index.md",
            "key": "last|Reviewed",
            "value": "2026-02-31|x",
        }
        report = check_stale_reviews.format_markdown_report(
            [], threshold_days=90, current_date=self.ref_date, invalid_dates=[invalid_date]
        )
        self.assertIn(
            "| `content/recommendations/pipe/index.md` | last\\|Reviewed | 2026-02-31\\|x |", report
        )

    def test_cli_lists_invalid_review_date_and_keeps_the_exit_code(self):
        """Verify the CLI report lists an invalid review date and the exit code stays 0."""
        index_file = self._create_bundle(
            "bad-review",
            "---\ntitle: Bad Review\ndate: 2026-09-01\nlastReviewed: 2026-02-31\n---\nBody text\n",
        )
        base = [
            sys.executable,
            str(ROOT / "scripts" / "check_stale_reviews.py"),
            "--content-dir",
            str(self.rec_dir),
            "--reference-date",
            self.ref_date.isoformat(),
        ]
        proc = subprocess.run(base, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("Invalid review dates", proc.stdout)
        self.assertIn(f"| `{index_file}` | lastReviewed | 2026-02-31 |", proc.stdout)

        as_json = subprocess.run([*base, "--json"], capture_output=True, text=True)
        self.assertEqual(as_json.returncode, 0)
        self.assertEqual(
            json.loads(as_json.stdout)["invalid_dates"],
            [{"file": str(index_file), "key": "lastReviewed", "value": "2026-02-31"}],
        )

    def test_review_watchdog_workflow_safe_null_and_single_scanner(self):
        """Verify review-watchdog.yml queries open issues and uses single scanner execution."""
        wf_path = ROOT / ".github" / "workflows" / "review-watchdog.yml"
        text = wf_path.read_text(encoding="utf-8")
        self.assertIn(".[].number", text)
        self.assertIn("--report-file", text)
        self.assertNotIn("subprocess.check_output", text)
        self.assertIn("THRESHOLD_DAYS: 90", text)
        self.assertIn('--days "$THRESHOLD_DAYS"', text)
        self.assertIn("within the ${THRESHOLD_DAYS}-day window.", text)
        self.assertIn("sort -n", text)

    def test_report_with_only_an_invalid_date_does_not_say_all_reviewed(self):
        """With no overdue page and an invalid review date, the report does not claim every page was reviewed."""
        self._create_bundle(
            "bad-date",
            "---\ntitle: Bad Date\nlastReviewed: 2026-02-31\n---\nBody text\n",
        )
        with contextlib.redirect_stderr(io.StringIO()):
            scan = check_stale_reviews.scan_recommendations(
                self.rec_dir, current_date=self.ref_date, threshold_days=90
            )
        report = check_stale_reviews.format_markdown_report(
            scan.entries, threshold_days=90, current_date=self.ref_date, invalid_dates=scan.invalid_dates
        )
        self.assertNotIn("All recommendations have been reviewed", report)
        self.assertIn("No recommendation is overdue within the 90-day window.", report)
        self.assertIn("Invalid review dates", report)

    def test_invalid_last_reviewed_without_publish_date_warns_once(self):
        """An invalid lastReviewed with no publish date prints one warning, not two."""
        self._create_bundle(
            "bad-review",
            "---\ntitle: Bad Review\nlastReviewed: 2026-02-31\n---\nBody text\n",
        )
        with contextlib.redirect_stderr(io.StringIO()) as err:
            results = check_stale_reviews.scan_recommendations(
                self.rec_dir, current_date=self.ref_date, threshold_days=90
            ).entries
        self.assertEqual(results, [])
        self.assertEqual(err.getvalue().count("Warning: invalid date"), 1, err.getvalue())

    def test_with_two_spellings_the_watchdog_still_picks_last_reviewed_as_a_backstop(self):
        """With two spellings the lint fails the page, but the watchdog does not crash and picks lastReviewed."""
        self._create_bundle(
            "two-spellings-backstop",
            "---\ntitle: Backstop\nlastReviewed: 2026-02-10\nlastreviewed: 2026-03-10\n---\nBody text\n",
        )
        scan = check_stale_reviews.scan_recommendations(
            self.rec_dir, current_date=self.ref_date, threshold_days=90
        )
        self.assertEqual(len(scan.entries), 1)
        self.assertEqual(scan.entries[0]["effective_date"], "2026-02-10")
        self.assertEqual(scan.entries[0]["source_field"], "lastReviewed")
        self.assertEqual(scan.invalid_dates, [])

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
        )

    def test_cli_skips_a_page_without_front_matter_and_keeps_the_exit_code(self):
        """A page with no front matter is skipped without a warning; the exit code stays 0."""
        self._create_bundle("no-front-matter", "Body text only\n")
        self._create_bundle("dated", "---\ntitle: Dated\ndate: 2025-01-01\n---\nBody text\n")
        proc = self._run_cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertEqual(proc.stderr, "")
        self.assertEqual([r["slug"] for r in json.loads(proc.stdout)["overdue"]], ["dated"])

    def test_cli_skips_an_unreadable_page_with_a_warning_and_keeps_the_exit_code(self):
        """A page that cannot be read (a directory, or bytes that are not UTF-8) is skipped with a warning."""
        (self.rec_dir / "directory-page" / "index.md").mkdir(parents=True)
        bad_bytes = self._create_bundle("bad-bytes", "")
        bad_bytes.write_bytes(b"---\ntitle: \xff\xfe\n---\n")
        self._create_bundle("dated", "---\ntitle: Dated\ndate: 2025-01-01\n---\nBody text\n")
        proc = self._run_cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn(f"Warning: failed to read {self.rec_dir / 'directory-page' / 'index.md'}", proc.stderr)
        self.assertIn(f"Warning: failed to read {bad_bytes}", proc.stderr)
        self.assertEqual([r["slug"] for r in json.loads(proc.stdout)["overdue"]], ["dated"])

    def test_without_last_reviewed_the_last_listed_key_wins(self):
        """Without the canonical key, the last listed review date key is used, as in the base code."""
        self._create_bundle(
            "two-spellings",
            "---\ntitle: Two Spellings\nlastreviewed: 2026-02-10\nLASTREVIEWED: 2026-03-10\n---\nBody text\n",
        )
        results = check_stale_reviews.scan_recommendations(
            self.rec_dir, current_date=self.ref_date, threshold_days=90
        ).entries
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["effective_date"], "2026-03-10")

    def test_cli_lists_time_part_review_date_with_its_page_and_key(self):
        """Verify the CLI warns about and lists a review date with a time part, and uses the publish date."""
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
        proc = subprocess.run(base, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(f"Warning: invalid date '{value}' for key '{key}' in {index_file}", proc.stderr)
        self.assertIn(f"| `{index_file}` | {key} | {value} |", proc.stdout)

        as_json = subprocess.run([*base, "--json"], capture_output=True, text=True)
        self.assertEqual(as_json.returncode, 0, as_json.stderr)
        self.assertEqual(
            json.loads(as_json.stdout)["invalid_dates"],
            [{"file": str(index_file), "key": key, "value": value}],
        )


class TestWatchdogWorkflowRun(unittest.TestCase):
    """Runs the scan step of review-watchdog.yml with a fake python3 and gh, and reads each gh call."""

    WORKFLOW = ROOT / ".github" / "workflows" / "review-watchdog.yml"
    INVALID = [{"file": "content/recommendations/bad/index.md", "key": "lastReviewed", "value": "2026-02-31"}]

    def setUp(self):
        if shutil.which("jq") is None:
            self.skipTest("jq is not installed")
        self.temp_dir = tempfile.TemporaryDirectory()
        self.work_dir = pathlib.Path(self.temp_dir.name)
        self.bin_dir = self.work_dir / "bin"
        self.bin_dir.mkdir()
        self.gh_log = self.work_dir / "gh.log"
        self._write_fake_tools()
        self.script_path = self.work_dir / "watchdog.sh"
        self.script_path.write_text(self._step_script(), encoding="utf-8")

    def tearDown(self):
        self.temp_dir.cleanup()

    def _step_script(self) -> str:
        text = self.WORKFLOW.read_text(encoding="utf-8")
        _, _, after_name = text.partition("      - name: Scan recommendations and update tracking issue\n")
        _, _, body = after_name.partition("        run: |\n")
        lines = []
        for line in body.splitlines():
            if line and not line.startswith(" " * 10):
                break
            lines.append(line[10:])
        return "\n".join(lines) + "\n"

    def _write_fake_tools(self):
        python_stub = self.bin_dir / "python3"
        python_stub.write_text(
            "#!/bin/bash\n"
            'cat "$FAKE_REPORT_JSON"\n'
            'cp "$FAKE_REPORT_MD" stale_report.md\n',
            encoding="utf-8",
        )
        gh_stub = self.bin_dir / "gh"
        gh_stub.write_text(
            "#!/bin/bash\n"
            'echo "$*" >> "$GH_LOG"\n'
            'if [ "$1 $2" = "issue list" ]; then\n'
            '  for number in $FAKE_OPEN_ISSUES; do echo "$number"; done\n'
            "fi\n",
            encoding="utf-8",
        )
        python_stub.chmod(0o755)
        gh_stub.chmod(0o755)

    def _run(self, report: dict, open_issues: list[int]) -> list[str]:
        report_json = self.work_dir / "report.json"
        report_json.write_text(json.dumps(report), encoding="utf-8")
        report_md = self.work_dir / "report.md"
        report_md.write_text("## Recommendation Review Watchdog Report\n", encoding="utf-8")
        env = {
            "PATH": f"{self.bin_dir}{os.pathsep}{os.environ['PATH']}",
            "THRESHOLD_DAYS": "90",
            "GITHUB_TOKEN": "test-token",
            "GH_LOG": str(self.gh_log),
            "FAKE_REPORT_JSON": str(report_json),
            "FAKE_REPORT_MD": str(report_md),
            "FAKE_OPEN_ISSUES": " ".join(str(number) for number in open_issues),
        }
        proc = subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", str(self.script_path)],
            cwd=self.work_dir,
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        if not self.gh_log.exists():
            return []
        return self.gh_log.read_text(encoding="utf-8").splitlines()

    def test_invalid_date_alone_opens_the_watchdog_issue(self):
        """An invalid review date with no overdue page creates the watchdog issue and closes nothing."""
        calls = self._run({"overdue_count": 0, "overdue": [], "invalid_dates": self.INVALID}, open_issues=[])
        self.assertIn(
            "issue create --title Recommendation Review Overdue --label review-overdue --body-file stale_report.md",
            calls,
        )
        self.assertFalse([call for call in calls if call.startswith("issue close")])

    def test_invalid_date_updates_the_open_issue_found_by_label(self):
        """An invalid review date updates the open review-overdue issue (#66) and does not close it."""
        calls = self._run({"overdue_count": 0, "overdue": [], "invalid_dates": self.INVALID}, open_issues=[66])
        self.assertIn("issue list --label review-overdue --state open", " ".join(calls))
        self.assertIn("issue edit 66 --title Recommendation Review Overdue --body-file stale_report.md", calls)
        self.assertFalse([call for call in calls if call.startswith("issue close") or call.startswith("issue create")])

    def test_open_issue_closes_only_when_overdue_and_invalid_counts_are_both_zero(self):
        """With zero overdue pages and zero invalid dates, the open issue is closed."""
        calls = self._run({"overdue_count": 0, "overdue": [], "invalid_dates": []}, open_issues=[66])
        self.assertTrue([call for call in calls if call.startswith("issue close 66 ")])
        self.assertFalse([call for call in calls if call.startswith("issue edit") or call.startswith("issue create")])

    def test_missing_invalid_dates_key_counts_as_zero(self):
        """A report without the invalid_dates key reads as zero invalid dates, as before."""
        calls = self._run({"overdue_count": 0, "overdue": []}, open_issues=[66])
        self.assertTrue([call for call in calls if call.startswith("issue close 66 ")])


if __name__ == "__main__":
    unittest.main()
