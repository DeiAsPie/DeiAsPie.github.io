"""Shared setup for the Hugo site tests: a copy of the site, a local feed server, and one Hugo build."""

import http.server
import os
import pathlib
import shutil
import subprocess
import tempfile
import threading
import tomllib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
FEED_SETTING = "HUGO_ODYSEE_FEED_BASE"
LIVE_FEED_BASE = tomllib.loads((ROOT / "hugo.toml").read_text(encoding="utf-8"))["params"]["odysee"]["feedBase"]
HANDLE = "@DeiAsPie:1"


def feed_test_config(timeout=None, feed_base=None):
    # Hugo checks every remote URL against security.http.urls. The test config
    # allows only the local fixture server, so no test reaches Odysee.
    lines = []
    if timeout:
        lines.append(f"timeout = '{timeout}'")
    lines += [
        "[security.http]",
        "  methods = ['GET', 'HEAD']",
        r"  urls = ['^http://127\.0\.0\.1:\d+/.*$']",
        "[params.odysee]",
        f"  channels = ['{HANDLE}']",
    ]
    if feed_base:
        lines.append(f"  feedBase = '{feed_base}'")
    return "\n".join(lines) + "\n"


def start_server(handler):
    """Serve handler on a free local port in a background thread."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def stop_server(server):
    server.shutdown()
    server.server_close()


# The only parts of the repo that a Hugo build reads. Local tool state
# (.claude, .mcp.json) is not in this list, so it never reaches a test site.
# NOTE: add a new Hugo input folder (for example data or i18n) to SITE_PARTS.
SITE_PARTS = ("hugo.toml", "archetypes", "assets", "layouts", "static")


def _copy_entry(source, dest):
    """Copy a file or directory tree from source to dest."""
    if source.is_dir():
        shutil.copytree(source, dest)
    elif source.is_file():
        shutil.copy(source, dest)


def copy_site(content_dirs=()):
    """A copy of the site parts of ROOT with one empty content page and any requested content dirs."""
    site = pathlib.Path(tempfile.mkdtemp())
    try:
        for name in SITE_PARTS:
            _copy_entry(ROOT / name, site / name)
        (site / "content").mkdir()
        shutil.copy(ROOT / "content" / "_index.md", site / "content" / "_index.md")
        for name in content_dirs:
            _copy_entry(ROOT / "content" / name, site / "content" / name)
    except BaseException:
        shutil.rmtree(site, ignore_errors=True)
        raise
    return site


def stage_article(site, relative_dir, content):
    """Write an index.md fixture under site/content/<relative_dir>/index.md."""
    article_dir = site / "content" / relative_dir
    article_dir.mkdir(parents=True, exist_ok=True)
    (article_dir / "index.md").write_text(content, encoding="utf-8")


def copy_fast_checks_site():
    """Copy the site plus package.json, scripts, and a node_modules link for fast-checks runs."""
    site = copy_site()
    try:
        shutil.copy(ROOT / "package.json", site / "package.json")
        shutil.copytree(ROOT / "scripts", site / "scripts")
        node_modules = ROOT / "node_modules"
        if node_modules.exists():
            (site / "node_modules").symlink_to(node_modules)
    except BaseException:
        shutil.rmtree(site, ignore_errors=True)
        raise
    return site


def build_site(site, work, config_text="", env_extra=None, extra_args=()):
    """Build site into work/public with a test config. Returns (CompletedProcess, destination)."""
    config = work / "feed-test.toml"
    config.write_text(config_text, encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key != FEED_SETTING}
    env["HUGO_CACHEDIR"] = str(work / "cache")
    env.update(env_extra or {})
    destination = work / "public"
    result = subprocess.run(
        [
            "hugo", "-s", str(site), "-d", str(destination),
            "--config", f"{site / 'hugo.toml'},{config}",
            *extra_args,
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, destination


class FeedSiteTestCase(unittest.TestCase):
    """Base class: one local feed server and one site copy for all tests of a class.

    A subclass sets handler to the request handler class of the server.
    """

    handler = None

    @classmethod
    def setUpClass(cls):
        cls.server = start_server(cls.handler)
        cls.feed_base = f"http://127.0.0.1:{cls.server.server_address[1]}/rss/%s"
        cls.site = copy_site()

    @classmethod
    def tearDownClass(cls):
        stop_server(cls.server)
        shutil.rmtree(cls.site, ignore_errors=True)

    def build_in_new_work_dir(self, config_text, env_extra=None, site=None):
        """Build the site copy (or site, when given) in a fresh work folder. Returns (CompletedProcess, destination)."""
        work = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        return build_site(self.site if site is None else site, work, config_text, env_extra)
