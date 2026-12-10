import datetime
import email.utils
import http.server
import os
import pathlib
import re
import shutil
import socket
import subprocess
import tempfile
import unittest

from hugo_site import (
    FEED_SETTING,
    HANDLE,
    ROOT,
    FeedSiteTestCase,
    feed_test_config,
)

ITUNES_NS = "http://www.itunes.com/dtds/podcast-1.0.dtd"


def _pub_date(day):
    """RFC 822 date for 10:00 UTC on a day of September 2026."""
    when = datetime.datetime(2026, 9, day, 10, tzinfo=datetime.timezone.utc)
    return email.utils.format_datetime(when).replace("-0000", "+0000")


def _item(title, pub_date=None, link=None, image=None):
    parts = [f"<title>{title}</title>"] if title is not None else []
    if link is not None:
        parts.append(f"<link>{link}</link>")
    if pub_date is not None:
        parts.append(f"<pubDate>{pub_date}</pubDate>")
    if image is not None:
        parts.append(f'<itunes:image href="{image}"/>')
    return "<item>" + "".join(parts) + "</item>"


def _rss(*items, prolog=True):
    head = '<?xml version="1.0" encoding="UTF-8"?>\n' if prolog else ""
    return (
        head
        + f'<rss version="2.0" xmlns:itunes="{ITUNES_NS}"><channel>'
        + "".join(items)
        + "</channel></rss>\n"
    )


def _has_attr(card, name, value):
    """True when the card sets name to value. Hugo leaves simple values unquoted."""
    return re.search(rf'\s{name}="?{re.escape(value)}"?[\s>]', card) is not None


def _card(html, title):
    """Return the card article that shows one feed title, or None."""
    for article in re.findall(r"<article\b.*?</article>", html, re.DOTALL):
        if f">{title}</h3>" in article:
            return article
    return None


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        status, content_type, body = self.server.reply
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class TestOdyseeFeedToday(FeedSiteTestCase):
    """Pins today's feed behavior. Each test serves one reply and builds the site."""

    handler = _Handler

    def setUp(self):
        self.server.reply = (200, "application/xml", _rss())

    def _serve(self, body, status=200, content_type="application/xml"):
        self.server.reply = (status, content_type, body.encode("utf-8"))

    def _build(self, timeout=None, feed_base=None):
        return self.build_in_new_work_dir(
            feed_test_config(timeout=timeout),
            {FEED_SETTING: feed_base or self.feed_base},
        )

    def _homepage(self, destination):
        return (destination / "index.html").read_text(encoding="utf-8")

    def _build_ok(self, body, **kwargs):
        self._serve(body)
        result, destination = self._build(**kwargs)
        self.assertEqual(result.returncode, 0, result.stderr)
        return self._homepage(destination), result.stderr

    def test_one_item_shows_title_link_date_and_thumbnail(self):
        html, _ = self._build_ok(_rss(_item(
            "Card fixture title",
            pub_date=_pub_date(1),
            link="https://odysee.com/@DeiAsPie:1/card-fixture",
            image="https://thumbs.example.com/card.jpg",
        )))
        self.assertIn("Latest on Odysee", html)
        card = _card(html, "Card fixture title")
        self.assertIsNotNone(card, "no card for the feed title")
        self.assertTrue(_has_attr(card, "href", "https://odysee.com/@DeiAsPie:1/card-fixture"), card)
        self.assertTrue(_has_attr(card, "src", "https://thumbs.example.com/card.jpg"), card)
        self.assertIn("Sep 1, 2026", card)

    def test_several_titles_each_get_their_own_card(self):
        html, _ = self._build_ok(_rss(
            _item("First fixture title", pub_date=_pub_date(1), link="https://odysee.com/@DeiAsPie:1/first"),
            _item("Second fixture title", pub_date=_pub_date(2), link="https://odysee.com/@DeiAsPie:1/second"),
            _item("Third fixture title", pub_date=_pub_date(3), link="https://odysee.com/@DeiAsPie:1/third"),
        ))
        for title, slug in (
            ("First fixture title", "first"),
            ("Second fixture title", "second"),
            ("Third fixture title", "third"),
        ):
            with self.subTest(title=title):
                card = _card(html, title)
                self.assertIsNotNone(card, "no card for the feed title")
                self.assertTrue(_has_attr(card, "href", f"https://odysee.com/@DeiAsPie:1/{slug}"), card)

    def test_missing_thumbnail_shows_card_without_image(self):
        html, _ = self._build_ok(_rss(_item(
            "No thumbnail fixture",
            pub_date=_pub_date(1),
            link="https://odysee.com/@DeiAsPie:1/no-thumb",
        )))
        card = _card(html, "No thumbnail fixture")
        self.assertIsNotNone(card, "no card for the feed title")
        self.assertTrue(_has_attr(card, "href", "https://odysee.com/@DeiAsPie:1/no-thumb"), card)
        self.assertNotIn("<img", card)

    def test_six_newest_items_show_in_date_order(self):
        # Eight items in a shuffled feed order. Days 01 and 02 are the two oldest.
        days = [4, 8, 1, 6, 3, 7, 2, 5]
        items = [
            _item(f"Order fixture {day:02d}", pub_date=_pub_date(day), link=f"https://odysee.com/@DeiAsPie:1/o{day}")
            for day in days
        ]
        html, _ = self._build_ok(_rss(*items))
        positions = []
        for day in (8, 7, 6, 5, 4, 3):
            title = f"Order fixture {day:02d}"
            with self.subTest(title=title):
                self.assertIsNotNone(_card(html, title), "newest six item missing")
                positions.append(html.index(f">{title}</h3>"))
        self.assertEqual(positions, sorted(positions), "cards are not in date order")
        for day in (1, 2):
            with self.subTest(day=day):
                self.assertNotIn(f"Order fixture {day:02d}</h3>", html)

    def test_bad_item_date_fails_build_and_names_channel(self):
        self._serve(_rss(_item("Bad date fixture", pub_date="not a date", link="https://odysee.com/@DeiAsPie:1/bad")))
        result, _ = self._build()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"Odysee pubDate parse error for channel {HANDLE}", result.stderr)

    def test_failed_fetch_fails_build_at_once_and_names_channel(self):
        # Reserve a local port, then close it so nothing listens there.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            closed_port = probe.getsockname()[1]
        result, _ = self._build(feed_base=f"http://127.0.0.1:{closed_port}/rss/%s")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"Odysee fetch error for channel {HANDLE}", result.stderr)

    def test_http_500_and_503_are_skipped_with_warning_after_retry(self):
        replies = {
            "500": (500, "text/plain", "Internal Server Error"),
            "503": (503, "text/html", "<html>Service Unavailable</html>"),
        }
        for status, (code, content_type, body) in replies.items():
            with self.subTest(status=status):
                self.server.reply = (code, content_type, body.encode("utf-8"))
                result, destination = self._build(timeout="5s")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(f"Odysee feed for channel {HANDLE}", result.stderr)
                self.assertIn("skipping", result.stderr)
                self.assertIn("configured to 5s", result.stderr)
                self.assertNotIn("Latest on Odysee", self._homepage(destination))

    def test_bad_xml_fails_build_and_names_channel(self):
        truncated = _rss(_item("Truncated fixture", pub_date=_pub_date(1), link="https://odysee.com/@DeiAsPie:1/t"))
        self._serve(truncated[: len(truncated) // 2])
        result, _ = self._build()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"Odysee XML unmarshal error for channel {HANDLE}", result.stderr)

    def test_reply_that_is_not_xml_is_skipped_with_warning(self):
        xml_item = _item("Skipped fixture", pub_date=_pub_date(1), link="https://odysee.com/@DeiAsPie:1/s")
        cases = {
            "text/html": ("text/html", "<html><body>Feed page</body></html>", "text/html"),
            "plain text": ("text/plain", "No content found in channel", "text/plain"),
        }
        for name, (content_type, body, media) in cases.items():
            with self.subTest(form=name):
                self._serve(body, content_type=content_type)
                result, destination = self._build()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(
                    f"Odysee feed for channel {HANDLE} returned {media} instead of XML, skipping",
                    result.stderr,
                )
                self.assertNotIn("Latest on Odysee", self._homepage(destination))

    def test_item_missing_title_link_or_date_is_dropped_silently(self):
        missing = {
            "title": _item(None, pub_date=_pub_date(1), link="https://odysee.com/@DeiAsPie:1/x"),
            "link": _item("Missing link fixture", pub_date=_pub_date(1)),
            "pubDate": _item("Missing date fixture", link="https://odysee.com/@DeiAsPie:1/y"),
        }
        for field, item in missing.items():
            with self.subTest(missing=field):
                html, stderr = self._build_ok(_rss(item))
                self.assertNotIn("Latest on Odysee", html)
                self.assertNotIn("Odysee", stderr)

    def test_empty_fetch_and_channel_without_items_give_no_items_and_no_error(self):
        for name, body in {
            "empty body": "",
            "no channel element": '<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"></rss>\n',
        }.items():
            with self.subTest(reply=name):
                html, stderr = self._build_ok(body)
                self.assertNotIn("Latest on Odysee", html)
                self.assertNotIn("Odysee", stderr)

    def test_live_feed_copy_shows_six_newest_items(self):
        # A copy of the live feed reply with 8 items. The six newest show; the two oldest do not.
        body = (ROOT / "tests" / "fixtures" / "odysee-live-feed.xml").read_text(encoding="utf-8")
        html, _ = self._build_ok(body)
        self.assertIn("Latest on Odysee", html)
        for title in (
            "Snowden killed it",
            "Why OpenMinded",
            "Its High Time now",
            "Tired of being TRACKED",
            "How To Be Secured When Connected",
            "Why Privacy?",
        ):
            with self.subTest(title=title):
                self.assertIn(title, html)
        for title in ("Block Mails On Gmail", "Let Us BEGIN"):
            with self.subTest(title=title):
                self.assertNotIn(title, html)


class TestBuildSiteCiAnnotation(unittest.TestCase):
    """Emits a GitHub Actions ::warning:: annotation for Odysee feed skip warnings."""

    def _run_build_script(self, stderr_lines, github_actions):
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="build-site-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        fake_hugo = tmp / "hugo"
        fake_hugo.write_text(
            "#!/bin/sh\n" + "".join(f'printf "%s\\n" "{line}" >&2\n' for line in stderr_lines),
            encoding="utf-8",
        )
        fake_hugo.chmod(0o755)
        env = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"}
        env["PATH"] = f"{tmp}:{env.get('PATH', '')}"
        if github_actions is not None:
            env["GITHUB_ACTIONS"] = github_actions
        return subprocess.run(
            ["node", str(ROOT / "scripts" / "build_site.js")],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_ci_emits_warning_annotation_for_feed_skip_only(self):
        result = self._run_build_script(
            [
                "WARN  deprecated: ignore me",
                "WARN  Odysee feed for channel @DeiAsPie:1 returned 5xx after retry, skipping: 503",
            ],
            github_actions="true",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            "\n::warning::Odysee feed for channel @DeiAsPie:1 returned 5xx after retry, skipping: 503\n",
            f"\n{result.stdout}",
        )
        self.assertNotIn("::warning::deprecated", result.stdout)

    def test_local_build_does_not_emit_ci_annotation(self):
        result = self._run_build_script(
            ["WARN  Odysee feed for channel @DeiAsPie:1 returned 5xx after retry, skipping: 503"],
            github_actions=None,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("::warning::", result.stdout)


if __name__ == "__main__":
    unittest.main()
