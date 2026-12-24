import http.server
import re
import tomllib
import unittest
from collections.abc import Callable, Mapping
from typing import override

from hugo_site import (
    FEED_SETTING,
    HANDLE,
    LIVE_FEED_BASE,
    ROOT,
    BuildResult,
    FeedSiteTestCase,
    IsolatedSite,
    feed_test_config,
    start_server,
    stop_server,
)

FIXTURE_TITLE = "Feed source fixture item"
FIXTURE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<item><title>Feed source fixture item</title>\
<link>https://example.com/fixture-item</link>\
<pubDate>Tue, 01 Sep 2026 10:00:00 +0000</pubDate></item>
</channel></rss>
"""


class _FixtureFeed(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = FIXTURE_XML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/xml")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @override
    def log_message(self, format: str, *args: str | int) -> None:
        pass


class TestFeedSourceSetting(FeedSiteTestCase):
    handler = _FixtureFeed

    def _build(
        self,
        feed_base: str | None = None,
        env_extra: Mapping[str, str] | None = None,
    ) -> BuildResult:
        return self.site.build(feed_test_config(feed_base=feed_base), env_extra)

    def test_build_setting_sets_feed_address(self) -> None:
        result = self._build(env_extra={FEED_SETTING: self.feed_base})
        assert result.returncode == 0, result.stderr
        html = result.page("")
        assert FIXTURE_TITLE in html

    def test_unset_setting_uses_live_address(self) -> None:
        # The allow-list blocks the live address, so the build fails before any
        # network call. The error names the live address, which proves the default.
        result = self._build()
        assert result.returncode != 0
        assert f"Odysee fetch error for channel {HANDLE}" in result.stderr
        assert LIVE_FEED_BASE % HANDLE in result.stderr

    def test_missing_site_setting_fails_build_and_names_setting(self) -> None:
        # Drop the site setting from a copy of the site.
        # Every isolated build unsets the environment setting.
        site = self.enterContext(IsolatedSite())
        config = site.path / "hugo.toml"
        lines = config.read_text(encoding="utf-8").splitlines(keepends=True)
        kept = [line for line in lines if not line.lstrip().startswith("feedBase")]
        assert len(lines) - len(kept) == 1, (
            "hugo.toml must hold exactly one feedBase line"
        )
        config.write_text("".join(kept), encoding="utf-8")
        result = site.build(feed_test_config())
        assert result.returncode != 0
        assert "params.odysee.feedBase" in result.stderr

    def test_second_config_file_sets_feed_address(self) -> None:
        result = self._build(feed_base=self.feed_base)
        assert result.returncode == 0, result.stderr
        html = result.page("")
        assert FIXTURE_TITLE in html


def _feed_handler(title: str) -> type[_FixtureFeed]:
    """Request handler class that serves one feed item with this title."""
    body = FIXTURE_XML.replace(FIXTURE_TITLE, title).encode("utf-8")

    class _TitledFeed(_FixtureFeed):
        @override
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return _TitledFeed


class TestFeedSourceChangeKeepsCache(unittest.TestCase):
    """Two builds share one Hugo cache folder.

    A changed feed address must not reuse the first answer.
    """

    @classmethod
    @override
    def setUpClass(cls) -> None:
        cls.server_a = start_server(_feed_handler("Source A item"))
        cls.addClassCleanup(stop_server, cls.server_a)
        cls.server_b = start_server(_feed_handler("Source B item"))
        cls.addClassCleanup(stop_server, cls.server_b)

    @override
    def setUp(self) -> None:
        self.site = self.enterContext(IsolatedSite())

    @staticmethod
    def _base(server: http.server.ThreadingHTTPServer) -> str:
        return f"http://127.0.0.1:{server.server_address[1]}/rss/%s"

    def _build_twice(
        self,
        build_for: Callable[[str], tuple[str, Mapping[str, str] | None]],
    ) -> list[str]:
        """Build with source A, then with source B, with the same cache."""
        pages = []
        for server in (self.server_a, self.server_b):
            config_text, env_extra = build_for(self._base(server))
            result = self.site.build(config_text, env_extra, shared_cache=True)
            assert result.returncode == 0, result.stderr
            pages.append(result.page(""))
        return pages

    def test_changed_build_setting_shows_new_source(self) -> None:
        first, second = self._build_twice(
            lambda base: (feed_test_config(), {FEED_SETTING: base}),
        )
        assert "Source A item" in first
        assert "Source B item" in second
        assert "Source A item" not in second

    def test_changed_config_file_setting_shows_new_source(self) -> None:
        first, second = self._build_twice(
            lambda base: (feed_test_config(feed_base=base), None),
        )
        assert "Source A item" in first
        assert "Source B item" in second
        assert "Source A item" not in second


class TestFeedAddressInAllowedHosts(unittest.TestCase):
    """The default feed address must fall under the remote host allow-list."""

    def test_default_feed_address_matches_allowed_host_pattern(self) -> None:
        config = tomllib.loads((ROOT / "hugo.toml").read_text(encoding="utf-8"))
        allowed = config["security"]["http"]["urls"]
        odysee = config["params"]["odysee"]
        for channel in odysee["channels"]:
            address = odysee["feedBase"] % channel
            with self.subTest(channel=channel):
                assert any(re.match(pattern, address) for pattern in allowed), (
                    f"{address} is not under {allowed}"
                )


if __name__ == "__main__":
    unittest.main()
