"""The JavaScript lint (npm run lint) scans directory contents directly and skips gitignored caches.

Each case builds a copy of the tracked files in a new git repository, as a
clean clone would hold them, then adds the local state under test.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

# A JSON array that biome rewrites onto one line, so biome reports a format error.
MISFORMATTED_JSON = '{\n  "items": [\n    "one"\n  ]\n}\n'


def clean_env():
    """The environment without GIT_* variables.

    A git hook sets GIT_DIR, GIT_INDEX_FILE and similar variables. A child git
    command that inherits them works on the hook's repository, not on the copy.
    """
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def run_git(cwd, *args):
    subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, env=clean_env()
    )


class LintScopeTest(unittest.TestCase):
    def setUp(self):
        self.node_modules = REPO / "node_modules"
        self.assertTrue(self.node_modules.exists(), "run npm ci in the repo first")
        self.tmp = Path(tempfile.mkdtemp(prefix="lint-scope-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.copy = self.tmp / "copy"
        self.copy.mkdir()
        listed = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=REPO,
            check=True,
            capture_output=True,
            env=clean_env(),
        ).stdout.split(b"\0")
        for raw in listed:
            if not raw:
                continue
            rel = Path(raw.decode())
            target = self.copy / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO / rel, target)
        run_git(self.copy, "init", "-q")
        self.assertTrue((self.copy / ".git").exists(), "git init made no .git")
        run_git(self.copy, "add", "-A")
        os.symlink(self.node_modules, self.copy / "node_modules")

    def lint(self):
        return subprocess.run(
            ["npm", "run", "lint"],
            cwd=self.copy,
            capture_output=True,
            text=True,
            env=clean_env(),
        )

    def test_passes_on_clean_copy(self):
        result = self.lint()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_ignores_gitignored_resources_cache(self):
        cache_dir = self.copy / "resources" / "_gen"
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "cached.json").write_text(MISFORMATTED_JSON)
        result = self.lint()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_fails_on_format_error(self):
        (self.copy / "tracked-state.json").write_text(MISFORMATTED_JSON)
        result = self.lint()
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("tracked-state.json", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
