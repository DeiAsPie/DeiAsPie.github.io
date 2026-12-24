"""The JavaScript lint (npm run lint) scans directory contents directly.

It skips gitignored caches.

Each case builds a copy of the tracked files in a new git repository, as a
clean clone would hold them, then adds the local state under test.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import override

REPO = Path(__file__).resolve().parent.parent
GIT = shutil.which("git") or "git"
NPM = shutil.which("npm") or "npm"

# A JSON array that biome rewrites onto one line, so biome reports a format error.
MISFORMATTED_JSON = '{\n  "items": [\n    "one"\n  ]\n}\n'


def clean_env() -> dict[str, str]:
    """The environment without GIT_* variables.

    A git hook sets GIT_DIR, GIT_INDEX_FILE and similar variables. A child git
    command that inherits them works on the hook's repository, not on the copy.
    """
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def run_git(cwd: Path, *args: str) -> None:
    subprocess.run(
        [GIT, *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        env=clean_env(),
    )


class LintScopeTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.node_modules = REPO / "node_modules"
        assert self.node_modules.exists(), "run npm ci in the repo first"
        self.tmp = Path(tempfile.mkdtemp(prefix="lint-scope-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.copy = self.tmp / "copy"
        self.copy.mkdir()
        listed = subprocess.run(
            [GIT, "ls-files", "-z"],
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
        assert (self.copy / ".git").exists(), "git init made no .git"
        run_git(self.copy, "add", "-A")
        Path(self.copy / "node_modules").symlink_to(self.node_modules)

    def lint(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [NPM, "run", "lint"],
            cwd=self.copy,
            capture_output=True,
            text=True,
            env=clean_env(),
            check=False,
        )

    def test_passes_on_clean_copy(self) -> None:
        result = self.lint()
        assert result.returncode == 0, result.stdout + result.stderr

    def test_ignores_gitignored_resources_cache(self) -> None:
        cache_dir = self.copy / "resources" / "_gen"
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "cached.json").write_text(MISFORMATTED_JSON)
        result = self.lint()
        assert result.returncode == 0, result.stdout + result.stderr

    def test_fails_on_format_error(self) -> None:
        (self.copy / "bad-format.json").write_text(MISFORMATTED_JSON)
        result = self.lint()
        assert result.returncode != 0, result.stdout + result.stderr
        assert "bad-format.json" in result.stdout + result.stderr


if __name__ == "__main__":
    unittest.main()
