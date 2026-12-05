import json
import pathlib
import subprocess
import tempfile
import unittest

from review_date_cases import load_cases, render_page

ROOT = pathlib.Path(__file__).resolve().parents[1]
EXPECTED_ERROR = (
    "Invalid lastReviewed date format in front matter (expected valid calendar date YYYY-MM-DD)"
)

LINT_SCRIPT = """
const fs = require('fs');
const { checkFrontMatter, lintFile } = require('./scripts/check_content_quality.js');
const cases = JSON.parse(fs.readFileSync(0, 'utf8'));
const isReviewIssue = (i) => i.type === 'frontmatter' && i.message.startsWith('Invalid lastReviewed date format');
const out = cases.map((c) => {
  const frontMatter = { title: 'Test', date: c.publishDate };
  for (const d of c.dates) frontMatter[d.key] = d.value;
  return {
    id: c.id,
    oneValue: checkFrontMatter(frontMatter).filter(isReviewIssue).map((i) => i.message),
    file: lintFile(c.path).issues.filter(isReviewIssue).map((i) => i.message),
  };
});
console.log(JSON.stringify(out));
"""


class TestContentQualityReviewDateCases(unittest.TestCase):
    def test_lint_reports_review_date_error_for_each_shared_case(self):
        cases = load_cases()
        with tempfile.TemporaryDirectory() as tmp:
            payload = []
            for case in cases:
                path = pathlib.Path(tmp, f"{case['id']}.md")
                path.write_text(render_page(case), encoding="utf-8")
                payload.append({**case, "path": str(path)})
            proc = subprocess.run(
                ["node", "-e", LINT_SCRIPT],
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
                self.assertEqual(results[case["id"]]["oneValue"], expected)
                self.assertEqual(results[case["id"]]["file"], expected)


if __name__ == "__main__":
    unittest.main()
