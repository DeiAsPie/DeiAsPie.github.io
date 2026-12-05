import http.server
import re
import tomllib
import unittest

from hugo_site import (
    FEED_SETTING,
    HANDLE,
    LIVE_FEED_BASE,
    ROOT,
    FeedSiteTestCase,
    feed_test_config,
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

    def test_second_config_file_sets_feed_address(self):
        result, destination = self._build(feed_base=self.feed_base)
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
