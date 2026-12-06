import http.server
import pathlib
import re
import shutil
import tempfile
import tomllib
import unittest

from hugo_site import (
    FEED_SETTING,
    HANDLE,
    LIVE_FEED_BASE,
    ROOT,
    FeedSiteTestCase,
    build_site,
    copy_site,
    feed_test_config,
    start_server,
    stop_server,
)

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


class TestFeedSourceSetting(FeedSiteTestCase):
    handler = _FixtureFeed

    def _build(self, feed_base=None, env_extra=None):
        return self.build_in_new_work_dir(feed_test_config(feed_base=feed_base), env_extra)

    def test_build_setting_sets_feed_address(self):
        result, destination = self._build(env_extra={FEED_SETTING: self.feed_base})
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

    def test_missing_site_setting_fails_build_and_names_setting(self):
        # Drop the site setting from a copy of the site. The environment setting is unset by build_site.
        site = copy_site()
        self.addCleanup(shutil.rmtree, site, True)
        config = site / "hugo.toml"
        lines = config.read_text(encoding="utf-8").splitlines(keepends=True)
        kept = [line for line in lines if not line.lstrip().startswith("feedBase")]
        self.assertEqual(len(lines) - len(kept), 1, "hugo.toml must hold exactly one feedBase line")
        config.write_text("".join(kept), encoding="utf-8")
        result, _ = self.build_in_new_work_dir(feed_test_config(), site=site)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("params.odysee.feedBase", result.stderr)

    def test_second_config_file_sets_feed_address(self):
        result, destination = self._build(feed_base=self.feed_base)
        self.assertEqual(result.returncode, 0, result.stderr)
        html = (destination / "index.html").read_text(encoding="utf-8")
        self.assertIn(FIXTURE_TITLE, html)


def _feed_handler(title):
    """Request handler class that serves one feed item with this title."""
    body = FIXTURE_XML.replace(FIXTURE_TITLE, title).encode("utf-8")

    class _TitledFeed(_FixtureFeed):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return _TitledFeed


class TestFeedSourceChangeKeepsCache(unittest.TestCase):
    """Two builds share one Hugo cache folder. A changed feed address must not reuse the first answer."""

    @classmethod
    def setUpClass(cls):
        cls.server_a = start_server(_feed_handler("Source A item"))
        cls.server_b = start_server(_feed_handler("Source B item"))
        cls.site = copy_site()

    @classmethod
    def tearDownClass(cls):
        stop_server(cls.server_a)
        stop_server(cls.server_b)
        shutil.rmtree(cls.site, ignore_errors=True)

    @staticmethod
    def _base(server):
        return f"http://127.0.0.1:{server.server_address[1]}/rss/%s"

    def _build_twice(self, build_for):
        """Build with source A, then with source B, in the same work folder (same cache)."""
        work = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        pages = []
        for server in (self.server_a, self.server_b):
            config_text, env_extra = build_for(self._base(server))
            result, destination = build_site(self.site, work, config_text, env_extra)
            self.assertEqual(result.returncode, 0, result.stderr)
            pages.append((destination / "index.html").read_text(encoding="utf-8"))
        return pages

    def test_changed_build_setting_shows_new_source(self):
        first, second = self._build_twice(
            lambda base: (feed_test_config(), {FEED_SETTING: base})
        )
        self.assertIn("Source A item", first)
        self.assertIn("Source B item", second)
        self.assertNotIn("Source A item", second)

    def test_changed_config_file_setting_shows_new_source(self):
        first, second = self._build_twice(
            lambda base: (feed_test_config(feed_base=base), None)
        )
        self.assertIn("Source A item", first)
        self.assertIn("Source B item", second)
        self.assertNotIn("Source A item", second)


class TestFeedAddressInAllowedHosts(unittest.TestCase):
    """The default feed address must fall under the remote host allow-list."""

    def test_default_feed_address_matches_allowed_host_pattern(self):
        config = tomllib.loads((ROOT / "hugo.toml").read_text(encoding="utf-8"))
        allowed = config["security"]["http"]["urls"]
        odysee = config["params"]["odysee"]
        for channel in odysee["channels"]:
            address = odysee["feedBase"] % channel
            with self.subTest(channel=channel):
                self.assertTrue(
                    any(re.match(pattern, address) for pattern in allowed),
                    f"{address} is not under {allowed}",
                )


if __name__ == "__main__":
    unittest.main()
