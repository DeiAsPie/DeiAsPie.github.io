"""Shared setup for the Odysee feed tests: a copy of the site, a local feed server, and one Hugo build."""

import http.server
import os
import pathlib
import shutil
import subprocess
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parents[1]
FEED_SETTING = "HUGO_ODYSEE_FEED_BASE"
LIVE_FEED_BASE = "https://odysee.com/$/rss/%s"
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


def copy_site():
    """A copy of the repo with one empty content page, for feed builds."""
    site = pathlib.Path(tempfile.mkdtemp())
    shutil.copytree(
        ROOT,
        site,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(
            ".git", ".claude", "content", "docs", "node_modules",
            "public", "resources", "tests",
        ),
    )
    (site / "content").mkdir()
    shutil.copy(ROOT / "content" / "_index.md", site / "content" / "_index.md")
    return site


def build_site(site, work, config_text, env_extra=None):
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
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, destination
