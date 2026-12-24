import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest
from typing import override

from fast_checks_list import load_list
from hugo_site import IsolatedSite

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
    def test_list_holds_the_seven_checks_in_order(self) -> None:
        """The shared list has the pinned seven checks.

        They are in order, with the same wording.
        """
        assert load_list() == PINNED

    def test_pre_push_runs_the_shared_runner(self) -> None:
        """The pre-push hook hands the seven checks to the shared runner."""
        text = PRE_PUSH.read_text(encoding="utf-8")
        assert "node scripts/run_fast_checks.js" in text

    def test_pre_push_has_no_literal_fast_check_commands(self) -> None:
        """The pre-push hook no longer repeats the commands from the list."""
        text = PRE_PUSH.read_text(encoding="utf-8")
        for _, command in PINNED:
            with self.subTest(command=command):
                assert not re.search(re.escape(command), text)

    def test_mise_check_task_runs_the_shared_runner(self) -> None:
        """The mise check task runs the same shared runner, with no literal copy."""
        text = MISE_TOML.read_text(encoding="utf-8")
        assert "node scripts/run_fast_checks.js" in text
        for _, command in PINNED:
            with self.subTest(command=command):
                assert f'"{command}"' not in text


class FastChecksRunnerTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="fast-checks-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def run_runner(
        self,
        checks: list[tuple[str, str]],
        root: pathlib.Path | None = None,
    ) -> subprocess.CompletedProcess[str]:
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
            check=False,
        )

    def test_all_passing_checks_exit_zero(self) -> None:
        """A list of passing checks exits 0 and names each check it runs."""
        result = self.run_runner([("First check", "true"), ("Second check", "true")])
        assert result.returncode == 0, result.stdout + result.stderr
        assert "First check" in result.stdout
        assert "Second check" in result.stdout

    def test_failing_check_stops_run_and_shows_its_name(self) -> None:
        """A failing check stops the run and shows its own name.

        Later checks do not run.
        """
        result = self.run_runner(
            [
                ("First check", "true"),
                ("Broken check", "false"),
                ("Later check", f"touch {self.tmp / 'later.marker'}"),
            ],
        )
        assert result.returncode != 0
        assert "Broken check" in result.stdout + result.stderr
        assert not (self.tmp / "later.marker").exists()

    def test_exit_code_of_failing_check_is_kept(self) -> None:
        """The runner exits with the failing check's own exit code.

        So set -e in the hook stops the push.
        """
        result = self.run_runner([("Exit three", "exit 3")])
        assert result.returncode == 3, result.stdout + result.stderr

    def test_defaults_to_repo_root_when_no_root_override_is_passed(self) -> None:
        """Without a root override, checks run in the repository root.

        This holds even when invoked from another cwd.
        """
        result = self.run_runner([("Print root", "pwd")])
        assert result.returncode == 0, result.stdout + result.stderr
        assert str(ROOT.resolve()) in result.stdout

    def test_uses_explicit_root_override_when_passed(self) -> None:
        """An explicit root override sets the working directory for every check."""
        override = self.tmp / "custom-root"
        override.mkdir()
        result = self.run_runner([("Print root", "pwd")], root=override)
        assert result.returncode == 0, result.stdout + result.stderr
        assert str(override.resolve()) in result.stdout

    def test_impossible_review_date_surfaces_content_lint_error_before_build(
        self,
    ) -> None:
        """An impossible review date fails Lint content quality.

        It fails before Build site (production) runs.
        """
        bad_page = (
            "---\ntitle: Bad Review Date\ndate: 2026-01-01\n"
            "lastReviewed: 2026-02-31\n---\n# Bad Review Date\n"
        )
        pages = {"recommendations/_test_fast_checks_bad_date": bad_page}
        site = self.enterContext(IsolatedSite(pages=pages, tooling=True))
        checks = [(name, cmd) for name, cmd in load_list() if name != "Run tests"]
        result = self.run_runner(checks, root=site.path)
        output = result.stdout + result.stderr
        assert result.returncode != 0, output
        assert "Fast check failed: Lint content quality" in output
        assert "Invalid lastReviewed date format in front matter" in output
        assert "Build site (production)" not in output
        assert "unable to parse date" not in output
        assert not (
            ROOT / "content" / "recommendations" / "_test_fast_checks_bad_date"
        ).exists()


class BiomeConfigTest(unittest.TestCase):
    def test_biome_version_and_lint(self) -> None:
        """Package manifest, Biome schema, and installed Biome binary all use 2.6.10."""
        expected = "2.6.10"
        package_data = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
        biome_spec = package_data["devDependencies"]["@biomejs/biome"]
        assert biome_spec.lstrip("^~") == expected

        biome_config = json.loads((ROOT / "biome.json").read_text(encoding="utf-8"))
        assert (
            biome_config["$schema"]
            == f"https://biomejs.dev/schemas/{expected}/schema.json"
        )

        biome_bin = ROOT / "node_modules" / ".bin" / "biome"
        result = subprocess.run(
            [str(biome_bin), "--version"],
            capture_output=True,
            text=True,
            cwd=ROOT,
            check=True,
        )
        assert expected in result.stdout


if __name__ == "__main__":
    unittest.main()
