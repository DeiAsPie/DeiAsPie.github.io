import http.server
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading
import tomllib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
FEED_SETTING = "HUGO_ODYSEE_FEED_BASE"
LIVE_FEED_BASE = "https://odysee.com/$/rss/%s"
HANDLE = "@DeiAsPie:1"
FIXTURE_TITLE = "Feed source fixture item"
FIXTURE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<item><title>Feed source fixture item</title><link>https://example.com/fixture-item</link><pubDate>Tue, 01 Sep 2026 10:00:00 +0000</pubDate></item>
</channel></rss>
"""


class _FixtureFeed(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = FIXTURE_XML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/xml")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def _test_config(feed_base=None):
    # Hugo checks every remote URL against security.http.urls. The test
    # config allows only the local fixture server, so no test reaches Odysee.
    lines = [
        "[security.http]",
        "  methods = ['GET', 'HEAD']",
        r"  urls = ['^http://127\.0\.0\.1:\d+/.*$']",
        "[params.odysee]",
        f"  channels = ['{HANDLE}']",
    ]
    if feed_base:
        lines.append(f"  feedBase = '{feed_base}'")
    return "\n".join(lines) + "\n"


class TestFeedSourceSetting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FixtureFeed)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.fixture_base = f"http://127.0.0.1:{cls.server.server_address[1]}/rss/%s"
        cls.site = pathlib.Path(tempfile.mkdtemp())
        shutil.copytree(
            ROOT,
            cls.site,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(
                ".git", ".claude", "content", "docs", "node_modules",
                "public", "resources", "tests",
            ),
        )
        (cls.site / "content").mkdir()
        shutil.copy(ROOT / "content" / "_index.md", cls.site / "content" / "_index.md")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.site, ignore_errors=True)

    def _build(self, feed_base=None, env_extra=None):
        work = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        config = work / "feed-test.toml"
        config.write_text(_test_config(feed_base), encoding="utf-8")
        env = {key: value for key, value in os.environ.items() if key != FEED_SETTING}
        env["HUGO_CACHEDIR"] = str(work / "cache")
        env.update(env_extra or {})
        destination = work / "public"
        result = subprocess.run(
            [
                "hugo", "-s", str(self.site), "-d", str(destination),
                "--config", f"{self.site / 'hugo.toml'},{config}",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        return result, destination

    def test_build_setting_sets_feed_address(self):
        result, destination = self._build(env_extra={FEED_SETTING: self.fixture_base})
        self.assertEqual(result.returncode, 0, result.stderr)
        html = (destination / "index.html").read_text(encoding="utf-8")
        self.assertIn(FIXTURE_TITLE, html)

    def test_unset_setting_uses_live_address(self):
        # The allow-list blocks the live address, so the build fails before any
        # network call. The error names the live address, which proves the default.
        result, _ = self._build()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"Odysee fetch error for channel {HANDLE}", result.stderr)
        self.assertIn(LIVE_FEED_BASE % HANDLE, result.stderr)

    def test_second_config_file_sets_feed_address(self):
        result, destination = self._build(feed_base=self.fixture_base)
        self.assertEqual(result.returncode, 0, result.stderr)
        html = (destination / "index.html").read_text(encoding="utf-8")
        self.assertIn(FIXTURE_TITLE, html)


class TestFeedAddressInAllowedHosts(unittest.TestCase):
    """The default feed address must fall under the remote host allow-list."""

    def test_default_feed_address_matches_allowed_host_pattern(self):
        config = tomllib.loads((ROOT / "hugo.toml").read_text(encoding="utf-8"))
        allowed = config["security"]["http"]["urls"]
        channels = config["params"]["odysee"]["channels"]
        partial = (ROOT / "layouts" / "partials" / "odysee-feed.html").read_text(
            encoding="utf-8"
        )
        defaults = re.findall(r'"(https?://[^"]*%s)"', partial)
        self.assertEqual(len(defaults), 1, defaults)
        for channel in channels:
            address = defaults[0] % channel
            with self.subTest(channel=channel):
                self.assertTrue(
                    any(re.match(pattern, address) for pattern in allowed),
                    f"{address} is not under {allowed}",
                )


if __name__ == "__main__":
    unittest.main()
