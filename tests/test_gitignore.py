import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
GIT = shutil.which("git") or "git"
# Drop hook variables (GIT_DIR, GIT_INDEX_FILE), the global git config, and the global
# ignore file (the git() helper sets core.excludesFile), so only .gitignore decides.
GIT_ENV = {
    **{key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def git(cwd: pathlib.Path, *args: str) -> str:
    return subprocess.run(
        [GIT, "-c", f"core.excludesFile={os.devnull}", *args],
        cwd=cwd,
        env=GIT_ENV,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


class TestGitignore(unittest.TestCase):
    def test_local_settings_file_is_not_listed_by_git_status(self) -> None:
        """Only .gitignore may hide the file.

        The temporary repository has no other ignore rules.
        """
        with tempfile.TemporaryDirectory() as tmp:
            repo = pathlib.Path(tmp)
            git(repo, "init", "--quiet")
            shutil.copy(ROOT / ".gitignore", repo / ".gitignore")
            settings = repo / ".claude" / "settings.local.json"
            settings.parent.mkdir()
            settings.write_text("{}\n", encoding="utf-8")
            status = git(repo, "status", "--short", "--untracked-files=all")
        assert "settings.local.json" not in status
        assert ".claude" not in status


if __name__ == "__main__":
    unittest.main()
