import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

from fast_checks_list import load_list
from hugo_site import copy_fast_checks_site, stage_article

ROOT = pathlib.Path(__file__).resolve().parents[1]
RUNNER = ROOT / "scripts" / "run_fast_checks.js"
PRE_PUSH = ROOT / ".husky" / "pre-push"
MISE_TOML = ROOT / "mise.toml"

# The pinned seven: order, names and commands are the contract. A check that
# is removed or reworded from the list fails the equality test below.
PINNED = [
    ("Lint content quality", "npm run lint:content"),
    ("Build site (production)", "npm run build"),
    ("Enforce CSS size budget", "node scripts/check_css_size.js"),
    ("Check image quality budgets", "npm run size:images:check"),
    ("Lint markdown", "npm run lint:markdown"),
    ("Lint JavaScript", "npm run lint"),
    ("Run tests", "pytest -q"),
]


class FastChecksListTest(unittest.TestCase):
    def test_list_holds_the_seven_checks_in_order(self):
        """The shared list has the pinned seven checks, in order, with the same wording."""
        self.assertEqual(load_list(), PINNED)

    def test_pre_push_runs_the_shared_runner(self):
        """The pre-push hook hands the seven checks to the shared runner."""
        text = PRE_PUSH.read_text(encoding="utf-8")
        self.assertIn("node scripts/run_fast_checks.js", text)

    def test_pre_push_has_no_literal_fast_check_commands(self):
        """The pre-push hook no longer repeats the commands from the list."""
        text = PRE_PUSH.read_text(encoding="utf-8")
        for _, command in PINNED:
            with self.subTest(command=command):
                self.assertNotRegex(text, re.escape(command))

    def test_mise_check_task_runs_the_shared_runner(self):
        """The mise check task runs the same shared runner, with no literal copy."""
        text = MISE_TOML.read_text(encoding="utf-8")
        self.assertIn("node scripts/run_fast_checks.js", text)
        for _, command in PINNED:
            with self.subTest(command=command):
                self.assertNotIn(f'"{command}"', text)


class FastChecksRunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="fast-checks-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def run_runner(self, checks, root=None):
        list_path = self.tmp / "checks.json"
        list_path.write_text(
            json.dumps([{"name": n, "command": c} for n, c in checks]),
            encoding="utf-8",
        )
        cmd = ["node", str(RUNNER), str(list_path)]
        if root is not None:
            cmd.append(str(root))
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=self.tmp,
        )

    def test_all_passing_checks_exit_zero(self):
        """A list of passing checks exits 0 and names each check it runs."""
        result = self.run_runner([("First check", "true"), ("Second check", "true")])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("First check", result.stdout)
        self.assertIn("Second check", result.stdout)

    def test_failing_check_stops_run_and_shows_its_name(self):
        """A failing check stops the run, shows its own name, and later checks do not run."""
        result = self.run_runner(
            [
                ("First check", "true"),
                ("Broken check", "false"),
                ("Later check", f"touch {self.tmp / 'later.marker'}"),
            ]
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Broken check", result.stdout + result.stderr)
        self.assertFalse((self.tmp / "later.marker").exists())

    def test_exit_code_of_failing_check_is_kept(self):
        """The runner exits with the failing check's own exit code, so set -e in the hook stops the push."""
        result = self.run_runner([("Exit three", "exit 3")])
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)

    def test_defaults_to_repo_root_when_no_root_override_is_passed(self):
        """Without a root override, checks run in the repository root even when invoked from another cwd."""
        result = self.run_runner([("Print root", "pwd")])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(str(ROOT.resolve()), result.stdout)

    def test_uses_explicit_root_override_when_passed(self):
        """An explicit root override sets the working directory for every check."""
        override = self.tmp / "custom-root"
        override.mkdir()
        result = self.run_runner([("Print root", "pwd")], root=override)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(str(override.resolve()), result.stdout)

    def test_impossible_review_date_surfaces_content_lint_error_before_build(self):
        """An impossible review date fails Lint content quality before Build site (production) runs."""
        site = copy_fast_checks_site()
        self.addCleanup(shutil.rmtree, site, True)
        stage_article(
            site,
            "recommendations/_test_fast_checks_bad_date",
            "---\ntitle: Bad Review Date\ndate: 2026-01-01\nlastReviewed: 2026-02-31\n---\n# Bad Review Date\n",
        )
        checks = [(name, cmd) for name, cmd in load_list() if name != "Run tests"]
        result = self.run_runner(checks, root=site)
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("Fast check failed: Lint content quality", output)
        self.assertIn("Invalid lastReviewed date format in front matter", output)
        self.assertNotIn("Build site (production)", output)
        self.assertNotIn("unable to parse date", output)
        self.assertFalse(
            (ROOT / "content" / "recommendations" / "_test_fast_checks_bad_date").exists()
        )


class BiomeConfigTest(unittest.TestCase):
    def test_biome_version_and_lint(self):
        """Package manifest, Biome schema, and installed Biome binary all use 2.6.10."""
        expected = "2.6.10"
        package_data = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
        biome_spec = package_data["devDependencies"]["@biomejs/biome"]
        self.assertEqual(biome_spec.lstrip("^~"), expected)

        biome_config = json.loads((ROOT / "biome.json").read_text(encoding="utf-8"))
        self.assertEqual(
            biome_config["$schema"],
            f"https://biomejs.dev/schemas/{expected}/schema.json",
        )

        biome_bin = ROOT / "node_modules" / ".bin" / "biome"
        result = subprocess.run(
            [str(biome_bin), "--version"],
            capture_output=True,
            text=True,
            cwd=ROOT,
            check=True,
        )
        self.assertIn(expected, result.stdout)


if __name__ == "__main__":
    unittest.main()
