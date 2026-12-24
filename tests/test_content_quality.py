import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest

from review_date_cases import load_cases, render_page

ROOT = pathlib.Path(__file__).resolve().parents[1]
NODE = shutil.which("node") or "node"
EXPECTED_ERROR = (
    "Invalid lastReviewed date format in front matter "
    "(expected valid calendar date YYYY-MM-DD)"
)

LINT_SCRIPT = """
const fs = require('fs');
const { checkFrontMatter, lintFile } = require('./scripts/check_content_quality.js');
const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
const isReviewIssue = (i) => \
i.type === 'frontmatter' && i.message.startsWith('Invalid lastReviewed date format');
const isDuplicateIssue = (i) => \
i.type === 'frontmatter' && i.message.startsWith('Duplicate review date keys');
const messages = (issues, keep) => issues.filter(keep).map((i) => i.message);
const isError = (i) => i.severity === 'error';
const out = cases.map((c) => {
  const frontMatter = { title: 'Test', date: c.publishDate };
  for (const d of c.dates) frontMatter[d.key] = d.value;
  const frontMatterIssues = \
checkFrontMatter(frontMatter, fs.readFileSync(c.path, 'utf8'));
  const lint = lintFile(c.path);
  return {
    id: c.id,
    oneValue: messages(frontMatterIssues, isReviewIssue),
    file: messages(lint.issues, isReviewIssue),
    duplicateFrontMatter: messages(frontMatterIssues, isDuplicateIssue),
    duplicateFile: messages(lint.issues, isDuplicateIssue),
    filePath: lint.filePath,
    fileErrors: messages(lint.issues, isError),
  };
});
console.log(JSON.stringify(out));
"""


class TestContentQualityReviewDateCases(unittest.TestCase):
    def test_lint_reports_review_date_error_for_each_shared_case(self) -> None:
        cases = load_cases()
        with tempfile.TemporaryDirectory() as tmp:
            payload = []
            for case in cases:
                path = pathlib.Path(tmp, f"{case['id']}.md")
                path.write_text(render_page(case), encoding="utf-8")
                payload.append({**case, "path": str(path)})
            proc = subprocess.run(
                [NODE, "-e", LINT_SCRIPT],
                cwd=ROOT,
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                check=True,
            )
        results = {r["id"]: r for r in json.loads(proc.stdout)}
        for case in cases:
            with self.subTest(case=case["id"]):
                expected = [EXPECTED_ERROR] if case["lint"]["error"] else []
                assert results[case["id"]]["oneValue"] == expected
                assert results[case["id"]]["file"] == expected
                if not case["lint"]["error"] and not case["lint"]["duplicateKeys"]:
                    # One spelling, valid or absent:
                    # the whole lint result for the page has no error
                    assert results[case["id"]]["fileErrors"] == []

    def test_lint_reports_duplicate_key_error_naming_both_spellings_and_the_file(
        self,
    ) -> None:
        cases = load_cases()
        with tempfile.TemporaryDirectory() as tmp:
            payload = []
            for case in cases:
                path = pathlib.Path(tmp, f"{case['id']}.md")
                path.write_text(render_page(case), encoding="utf-8")
                payload.append({**case, "path": str(path)})
            proc = subprocess.run(
                [NODE, "-e", LINT_SCRIPT],
                cwd=ROOT,
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                check=True,
            )
        results = {r["id"]: r for r in json.loads(proc.stdout)}
        for case in cases:
            result = results[case["id"]]
            spellings = case["lint"]["duplicateKeys"]
            with self.subTest(case=case["id"]):
                if not spellings:
                    assert result["duplicateFrontMatter"] == []
                    assert result["duplicateFile"] == []
                    continue
                assert len(result["duplicateFile"]) == 1
                assert result["duplicateFrontMatter"] == result["duplicateFile"]
                for spelling in spellings:
                    assert f"'{spelling}'" in result["duplicateFile"][0]
                assert result["filePath"].endswith(f"{case['id']}.md")

    def test_lint_duplicate_key_message_reads_as_one_clear_sentence(self) -> None:
        page = (
            "---\ntitle: T\ndate: 2026-07-01\nlastReviewed: 2026-02-10\n"
            "lastreviewed: 2026-03-10\n---\nBody text\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp, "index.md")
            path.write_text(page, encoding="utf-8")
            script = (
                "const { lintFile } = require('./scripts/check_content_quality.js');"
                "console.log(JSON.stringify(lintFile(process.argv[1]).issues));"
            )
            proc = subprocess.run(
                [NODE, "-e", script, str(path)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=True,
            )
        issues = [i for i in json.loads(proc.stdout) if i["severity"] == "error"]
        assert [i["message"] for i in issues] == [
            (
                "Duplicate review date keys in front matter: "
                "'lastReviewed' and 'lastreviewed' "
                "(use one key, spelled lastReviewed)"
            ),
        ]


if __name__ == "__main__":
    unittest.main()
