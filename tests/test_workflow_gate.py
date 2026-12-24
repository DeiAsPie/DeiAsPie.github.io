import json
import pathlib
import re
import tomllib
import unittest
from typing import override

import pytest
from fast_checks_list import load_list

ROOT = pathlib.Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = ROOT / ".github" / "workflows"

FAST_CHECKS = load_list()

JOB_KEY = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")


def job_blocks(workflow_text: str) -> dict[str, str]:
    """Split workflow text into {job name: block text} for keys under jobs:."""
    blocks: dict[str, list[str]] = {}
    current: str | None = None
    in_jobs = False
    for line in workflow_text.splitlines():
        if line == "jobs:":
            in_jobs = True
            continue
        if line and not line[0].isspace() and not line.startswith("#"):
            in_jobs = False
        if not in_jobs:
            continue
        key = JOB_KEY.match(line)
        if key:
            current = str(key.group(1))
            blocks[current] = []
        elif current is not None:
            blocks[current].append(line)
    return {name: "\n".join(lines) for name, lines in blocks.items()}


def job_block(workflow_text: str, name: str) -> str:
    """Return one job block; fail with a message naming the job if it is absent."""
    blocks = job_blocks(workflow_text)
    if name not in blocks:
        msg = f"job {name!r} not found under jobs: in workflow text"
        raise AssertionError(msg)
    return blocks[name]


def needs_of(block: str) -> list[str]:
    match = re.search(r"^    needs:[ \t]*(.*)$", block, re.MULTILINE)
    if match is None:
        return []
    return [
        item.strip()
        for item in match.group(1).strip("[] \t").split(",")
        if item.strip()
    ]


def publish_needs_only_verify(workflow_text: str) -> bool:
    return needs_of(job_block(workflow_text, "publish")) == ["verify"]


def has_run_line(block: str, command: str) -> bool:
    values = re.findall(
        r"^[ \t]*(?:-[ \t]+)?run:[ \t]*(.*?)[ \t]*$",
        block,
        re.MULTILINE,
    )
    return command in values


def has_named_step(block: str, name: str, command: str) -> bool:
    """True when a step named name in block runs command."""
    for step in re.split(r"^      - name:", block, flags=re.MULTILINE)[1:]:
        step_name = step.split("\n", 1)[0].strip()
        if step_name == name and has_run_line(step, command):
            return True
    return False


def publish_if(block: str) -> str:
    match = re.search(r"^    if:[ \t]*(.*)$", block, re.MULTILINE)
    return str(match.group(1)) if match else ""


class TestWorkflowGate(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.ci_text = (WORKFLOWS_DIR / "ci.yml").read_text(encoding="utf-8")
        self.publish = job_block(self.ci_text, "publish")
        self.verify = job_block(self.ci_text, "verify")

    def test_publish_needs_only_verify(self) -> None:
        """publish must need verify and nothing else."""
        assert publish_needs_only_verify(self.ci_text), (
            "publish must need verify and nothing else"
        )

    def test_browser_audit_is_off_publish_path(self) -> None:
        """browser-audit is not a publish dependency and still runs smoke and audit."""
        assert "browser-audit" not in needs_of(self.publish)
        browser_audit = job_block(self.ci_text, "browser-audit")
        assert "npm run test:smoke" in browser_audit
        assert "scripts/run_audits.mjs" in browser_audit

    def test_publish_if_is_main_push_or_dispatch_only(self) -> None:
        """publish runs only for push or workflow_dispatch on refs/heads/main."""
        if_expr = publish_if(self.publish)
        assert "refs/heads/main" in if_expr
        assert "'push'" in if_expr
        assert "'workflow_dispatch'" in if_expr
        assert "pull_request" not in if_expr

    def test_verify_runs_each_fast_check_as_whole_line(self) -> None:
        """Each fast-check command is a whole run: line in verify."""
        for _, command in FAST_CHECKS:
            with self.subTest(command=command):
                assert has_run_line(self.verify, command), (
                    f"verify must run {command!r} as a whole run: line"
                )

    def test_verify_names_each_fast_check_step(self) -> None:
        """Each fast check is its own named step in verify, running its command."""
        for name, command in FAST_CHECKS:
            with self.subTest(name=name):
                assert has_named_step(self.verify, name, command), (
                    f"verify must have step {name!r} running {command!r}"
                )

    def test_verify_runs_fast_checks_in_order(self) -> None:
        """Fast-check steps in verify are in the exact order of the list.

        The list is scripts/fast-checks.json.
        """
        steps = re.split(r"^      - name:", self.verify, flags=re.MULTILINE)[1:]
        fast_check_names = {name for name, _ in FAST_CHECKS}
        found = [
            step.split("\n", 1)[0].strip()
            for step in steps
            if step.split("\n", 1)[0].strip() in fast_check_names
        ]
        assert found == [name for name, _ in FAST_CHECKS]

    def test_verify_has_no_continue_on_error(self) -> None:
        """verify failures must block publish."""
        assert "continue-on-error" not in self.verify

    def test_publish_cancel_in_progress_false(self) -> None:
        """publish must not cancel an in-flight Pages deploy."""
        assert "cancel-in-progress: false" in self.publish

    def test_pages_and_id_token_write_only_in_publish(self) -> None:
        """pages: write and id-token: write appear only in publish."""
        header = self.ci_text.split("\njobs:", 1)[0]
        assert "pages: write" not in header
        assert "id-token: write" not in header
        for name, block in job_blocks(self.ci_text).items():
            if name == "publish":
                continue
            with self.subTest(job=name):
                assert "pages: write" not in block
                assert "id-token: write" not in block
        assert "pages: write" in self.publish
        assert "id-token: write" in self.publish

    def test_no_deploy_workflow_or_second_pages_action(self) -> None:
        """deploy.yml is gone and no other workflow uses actions/deploy-pages."""
        assert not (WORKFLOWS_DIR / "deploy.yml").exists(), (
            ".github/workflows/deploy.yml must not exist"
        )
        for path in sorted(WORKFLOWS_DIR.glob("*.y*ml")):
            if path.name == "ci.yml":
                continue
            with self.subTest(workflow=path.name):
                assert "actions/deploy-pages" not in path.read_text(encoding="utf-8"), (
                    f"{path.name} must not reference actions/deploy-pages"
                )

    def test_publish_needs_check_fails_for_browser_audit_dependency(self) -> None:
        """Negative case: publish needing browser-audit must fail the needs check."""
        synthetic = (
            "jobs:\n"
            "  verify:\n"
            "    runs-on: ubuntu-latest\n"
            "  browser-audit:\n"
            "    runs-on: ubuntu-latest\n"
            "  publish:\n"
            "    needs: [verify, browser-audit]\n"
            "    runs-on: ubuntu-latest\n"
        )
        assert not publish_needs_only_verify(synthetic)

    def test_missing_publish_or_verify_job_is_named(self) -> None:
        """Edge case: a missing job fails with a message naming it."""
        no_publish = "jobs:\n  verify:\n    runs-on: ubuntu-latest\n"
        with pytest.raises(AssertionError, match="'publish'"):
            job_block(no_publish, "publish")
        no_verify = "jobs:\n  publish:\n    needs: verify\n"
        with pytest.raises(AssertionError, match="'verify'"):
            job_block(no_verify, "verify")


class TestWorkflowToolchain(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.ci_text = (WORKFLOWS_DIR / "ci.yml").read_text(encoding="utf-8")
        self.verify = job_block(self.ci_text, "verify")

    def test_mise_toolchain_versions(self) -> None:
        """mise.toml pins Node.js 26, standard hugo 0.172.0, and Python 3.13."""
        config = tomllib.loads((ROOT / "mise.toml").read_text(encoding="utf-8"))
        tools = config.get("tools", {})
        assert tools.get("node") == "26"
        assert tools.get("hugo") == "0.172.0"
        assert "hugo-extended" not in tools
        assert tools.get("python") == "3.13"

    def test_ci_uses_pinned_pytest_without_unpinned_pip(self) -> None:
        """pytest is pinned via uv/mise and CI installs it with uv sync --locked."""
        assert "pip install pytest" not in self.ci_text
        config = tomllib.loads((ROOT / "mise.toml").read_text(encoding="utf-8"))
        assert "uv" in config.get("tools", {})
        venv = config.get("env", {}).get("_", {}).get("python", {}).get("venv", {})
        assert venv.get("path") == ".venv"
        assert (ROOT / "pyproject.toml").is_file(), "pyproject.toml must exist"
        assert (ROOT / "uv.lock").is_file(), "uv.lock must exist"
        uv_lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
        packages = {
            pkg.get("name"): pkg.get("version") for pkg in uv_lock.get("package", [])
        }
        assert "pytest" in packages
        assert has_run_line(self.verify, "uv sync --locked")

    def test_mise_lock_and_ci_locked_install(self) -> None:
        """mise.lock locks all configured tools for linux-x64 and CI uses --locked."""
        lock_path = ROOT / "mise.lock"
        assert lock_path.is_file(), "mise.lock must exist"
        lock = tomllib.loads(lock_path.read_text(encoding="utf-8"))
        tools = lock.get("tools", {})
        for tool in ("node", "hugo", "python", "uv"):
            with self.subTest(tool=tool):
                assert tool in tools
                entries = tools[tool]
                assert any("platforms.linux-x64" in entry for entry in entries), (
                    f"mise.lock must include linux-x64 for {tool}"
                )
        for job_name in ("verify", "browser-audit"):
            block = job_block(self.ci_text, job_name)
            with self.subTest(job=job_name):
                assert "jdx/mise-action@" in block
                assert "install_args: --locked" in block

    def test_all_workflows_use_mise_action(self) -> None:
        """All tool-using workflows use SHA-pinned jdx/mise-action.

        None use setup-python/node.
        """
        for path in sorted(WORKFLOWS_DIR.glob("*.y*ml")):
            text = path.read_text(encoding="utf-8")
            with self.subTest(workflow=path.name):
                assert "actions/setup-python" not in text
                assert "actions/setup-node" not in text
        watchdog_text = (WORKFLOWS_DIR / "review-watchdog.yml").read_text(
            encoding="utf-8",
        )
        assert re.search(r"uses:\s+jdx/mise-action@[0-9a-f]{40}", watchdog_text)
        assert "install_args: --locked" in watchdog_text

    def test_codeql_action_v4_sha_pinned(self) -> None:
        """Every github/codeql-action step in codeql-analysis.yml uses SHA-pinned v4."""
        codeql_text = (WORKFLOWS_DIR / "codeql-analysis.yml").read_text(
            encoding="utf-8",
        )
        matches = re.findall(
            r"uses:\s+github/codeql-action/[^\s]+\s+#\s*[^\n]+",
            codeql_text,
        )
        assert len(matches) >= 3
        for line in matches:
            with self.subTest(line=line):
                assert re.search(
                    r"^uses:\s+github/codeql-action/[a-z]+@[0-9a-f]{40}"
                    r"\s+#\s*v4(?:\.\d+\.\d+)?\b",
                    line,
                )
        assert "1190a975f95ce23525efb6a3fc21ea29567c1b52" not in codeql_text

    def test_checkout_v6_and_persist_credentials_false(self) -> None:
        """Every actions/checkout uses SHA-pinned v6+.

        Each one sets persist-credentials: false.
        """
        checkout_workflows = ("ci.yml", "codeql-analysis.yml", "review-watchdog.yml")
        for path in sorted(WORKFLOWS_DIR.glob("*.y*ml")):
            text = path.read_text(encoding="utf-8")
            assert "fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09" not in text
            for line in re.findall(r"uses:\s+actions/checkout[^\n]+", text):
                with self.subTest(workflow=path.name, line=line):
                    assert re.search(
                        r"^uses:\s+actions/checkout@[0-9a-f]{40}"
                        r"\s+#\s*v(?:[6-9]|\d{2,})(?:\.\d+\.\d+)?\b",
                        line,
                    )
        for name in checkout_workflows:
            text = (WORKFLOWS_DIR / name).read_text(encoding="utf-8")
            for job_name, block in job_blocks(text).items():
                if "actions/checkout" not in block:
                    continue
                for step in re.split(r"^      - name:", block, flags=re.MULTILINE)[1:]:
                    if "actions/checkout" not in step:
                        continue
                    with self.subTest(workflow=name, job=job_name):
                        assert re.search(r"persist-credentials:\s*false", step)

    def test_ci_caches_npm(self) -> None:
        """CI jobs that run npm ci cache ~/.npm beforehand.

        They use SHA-pinned actions/cache.
        """
        for job_name in ("verify", "browser-audit"):
            block = job_block(self.ci_text, job_name)
            with self.subTest(job=job_name):
                assert re.search(r"uses:\s+actions/cache@[0-9a-f]{40}", block)
                assert "~/.npm" in block
                assert block.index("actions/cache@") < block.index("npm ci"), (
                    f"{job_name} must cache ~/.npm before npm ci"
                )

    def test_lighthouserc_core_web_vitals_assertions(self) -> None:
        """ci/lighthouserc.json enforces explicit Core Web Vitals thresholds."""
        cfg = json.loads(
            (ROOT / "ci" / "lighthouserc.json").read_text(encoding="utf-8"),
        )
        assertions = cfg.get("ci", {}).get("assert", {}).get("assertions", {})
        expected = {
            "largest-contentful-paint": 2500,
            "cumulative-layout-shift": 0.1,
            "total-blocking-time": 200,
        }
        for metric, threshold in expected.items():
            with self.subTest(metric=metric):
                assert metric in assertions
                level, opts = assertions[metric]
                assert level == "error"
                assert opts.get("maxNumericValue") == threshold

    def test_review_watchdog_uses_sync_flag_without_inline_reconciliation(self) -> None:
        """review-watchdog.yml syncs GitHub issues with the script only.

        It invokes check_stale_reviews.py --sync-github-issues with no inline jq
        or gh reconciliation.
        """
        watchdog_text = (WORKFLOWS_DIR / "review-watchdog.yml").read_text(
            encoding="utf-8",
        )
        watchdog_job = job_block(watchdog_text, "watchdog")
        assert has_run_line(
            watchdog_job,
            (
                'python3 scripts/check_stale_reviews.py --days "$THRESHOLD_DAYS" '
                "--sync-github-issues"
            ),
        ), (
            "watchdog job must invoke check_stale_reviews.py "
            "with --days and --sync-github-issues"
        )
        assert "jq" not in watchdog_text
        assert "gh issue" not in watchdog_text
        assert "gh label" not in watchdog_text


if __name__ == "__main__":
    unittest.main()
