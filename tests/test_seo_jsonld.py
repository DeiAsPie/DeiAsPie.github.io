import html
import json
import re
import unittest
from collections.abc import Mapping

from hugo_site import ROOT, BuildResult, IsolatedSite, Page
from review_date_cases import case_by_id

REAL_RECOMMENDATIONS = ROOT / "content" / "recommendations"
REAL_PUBLIC = ROOT / "public"
# State of the real output folder before any test of this module runs.
PUBLIC_EXISTED_AT_START = REAL_PUBLIC.exists()

SAMPLE = "recommendations/_test_review_sample"
KEYS = "recommendations/_test_review_keys"
KEYS_PAGE = "---\ntitle: Test Review Keys\ndate: 2025-01-01\nlastmod: 2025-06-01\n{lines}description: Test fixture\n---\n# Test Review Keys\n"
SAMPLE_PAGE = (
    "---\n"
    "title: Test Review Sample\n"
    "date: 2025-01-01\n"
    "lastmod: {lastmod}\n"
    "lastReviewed: 2026-08-01\n"
    "description: Test fixture\n"
    "---\n"
    "# Test Review Sample\n"
)
# Minimal valid 1x1 transparent PNG
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00"
    b"\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _key_pages(pages: dict[str, list[str]]) -> dict[str, str]:
    """One fixture page per slug. Each value is a list of review date lines, in listing order."""
    return {
        f"{KEYS}/{slug}": KEYS_PAGE.format(lines="".join(f"{line}\n" for line in review_lines))
        for slug, review_lines in pages.items()
    }


def _extract_meta_content(rendered: str, attr: str, value: str) -> str | None:
    """Return unescaped content of the matching <meta> tag, or None if absent."""
    pattern = rf'<meta\s+{re.escape(attr)}=["\']?{re.escape(value)}["\']?\s+content=(?:"([^"]*)"|([^\s>]+))'
    match = re.search(pattern, rendered)
    if match is None:
        return None
    raw = match.group(1) if match.group(1) is not None else match.group(2)
    return html.unescape(raw)


def _json_ld(rendered: str) -> dict | None:
    """The JSON-LD data of a rendered page, or None if the page has no JSON-LD script."""
    match = re.search(r'<script type=["\']?application/ld\+json["\']?>(.*?)</script>', rendered, re.DOTALL)
    return json.loads(match.group(1)) if match else None


class TestSeoJsonLd(unittest.TestCase):
    def _build(self, pages: Mapping[str, str | Page] | None = None, content: tuple[str, ...] = ()) -> BuildResult:
        """Build an isolated site copy that holds only the given fixture pages and real content."""
        self.site = self.enterContext(IsolatedSite(pages=pages, content=content))
        return self.site.build(extra_args=("--minify",))

    def _article(self, rendered: str) -> dict:
        """The one Article object in the JSON-LD of a rendered page."""
        data = _json_ld(rendered)
        if data is None:
            self.fail("Rendered page must contain JSON-LD script")
        self.assertIn("@graph", data)
        articles = [item for item in data["@graph"] if item.get("@type") == "Article"]
        self.assertEqual(len(articles), 1, "Must contain exactly one Article object in @graph")
        return articles[0]

    def _date_modified(self, result: BuildResult, slug: str) -> str:
        return self._article(result.page(f"{KEYS}/{slug}"))["dateModified"]

    def test_bitwarden_article_jsonld(self):
        """Verify recommendation page outputs valid Article JSON-LD with dateModified."""
        result = self._build(content=("recommendations/bitwarden",))
        self.assertEqual(result.returncode, 0, result.stderr)

        article = self._article(result.page("recommendations/bitwarden"))
        self.assertEqual(article["headline"], "Bitwarden")
        self.assertIn("datePublished", article)
        self.assertIn("dateModified", article)
        self.assertRegex(article["datePublished"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(article["dateModified"], r"^\d{4}-\d{2}-\d{2}$")

    def test_isolated_build_holds_only_named_content(self):
        """Verify an SEO build renders the named real page and no other real recommendation."""
        result = self._build(content=("recommendations/bitwarden",))
        self.assertEqual(result.returncode, 0, result.stderr)
        section = result.destination / "recommendations"
        # "page" is the pagination folder of the section list, not a recommendation.
        rendered = {path.name for path in section.iterdir() if path.is_dir()} - {"page"}
        self.assertEqual(rendered, {"bitwarden"})

    def test_hugo_rendering_datemodified_precedence(self):
        """Verify Hugo template renders Article JSON-LD dateModified reflecting max(lastReviewed, lastmod)."""
        # Case 1: lastReviewed is newer than lastmod -> dateModified should be lastReviewed
        result = self._build({SAMPLE: SAMPLE_PAGE.format(lastmod="2025-06-01")})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self._article(result.page(SAMPLE))["dateModified"],
            "2026-08-01",
            "dateModified should use lastReviewed when it is newer than lastmod",
        )

        # Case 2: lastmod is newer than lastReviewed -> dateModified should be lastmod (avoids backdating)
        self.site.stage({SAMPLE: SAMPLE_PAGE.format(lastmod="2026-09-01")})
        result = self.site.build(extra_args=("--minify",))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self._article(result.page(SAMPLE))["dateModified"],
            "2026-09-01",
            "dateModified should use lastmod when it is newer than lastReviewed (avoiding backdating)",
        )

    def test_review_date_spellings_give_one_value(self):
        """Verify every spelling of the review date key gives the same dateModified in the SEO output."""
        spellings = {"camel": "lastReviewed", "lower": "lastreviewed", "upper": "LASTREVIEWED", "mixed": "LastReviewed"}
        result = self._build(_key_pages({f"spell-{name}": [f"{key}: 2026-08-01"] for name, key in spellings.items()}))
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in spellings:
            with self.subTest(spelling=name):
                self.assertEqual(self._date_modified(result, f"spell-{name}"), "2026-08-01")

    def test_two_review_date_keys_in_both_listing_orders(self):
        """Verify lastReviewed wins over lastreviewed in the SEO output, in both listing orders."""
        pages = {
            "pair-camel-first": ["lastReviewed: 2026-02-10", "lastreviewed: 2026-03-10"],
            "pair-lower-first": ["lastreviewed: 2026-03-10", "lastReviewed: 2026-02-10"],
        }
        result = self._build(_key_pages(pages))
        self.assertEqual(result.returncode, 0, result.stderr)
        for slug in pages:
            with self.subTest(page=slug):
                self.assertEqual(self._date_modified(result, slug), "2026-02-10")

    def test_impossible_review_date_under_winning_key_fails_build(self):
        """Verify an impossible lastReviewed date stops the Hugo build with the verified error."""
        result = self._build(_key_pages({"invalid-winner": ["lastReviewed: 2026-02-31", "lastreviewed: 2026-02-10"]}))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "error calling dateFormat: unable to parse date: 2026-02-31",
            result.stdout + result.stderr,
        )

    def test_time_part_review_date_gives_the_calendar_date_in_dateModified(self):
        """Verify the SEO output emits the calendar date of a review date with a time part. This pins the current SEO partial; the watchdog and the lint reject the time part."""
        value = case_by_id("invalid-time-part-with-zone")["dates"][0]["value"]
        result = self._build(_key_pages({"time-part": [f"lastReviewed: {value}"]}))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self._date_modified(result, "time-part"), value.split("T", 1)[0])

    def test_jsonld_description_preserves_raw_characters(self):
        """Verify JSON-LD description is not double-encoded when description has quotes and ampersands."""
        raw_desc = 'Privacy & security "essentials" for 2026'
        page = (
            "---\n"
            "title: Test Escaping Sample\n"
            "date: 2025-01-01\n"
            f"description: '{raw_desc}'\n"
            "---\n"
            "# Test Escaping Sample\n"
        )
        result = self._build({SAMPLE: page})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self._article(result.page(SAMPLE))["description"], raw_desc)

    def test_description_fallback_matches_across_meta_og_and_jsonld(self):
        """Verify description fallback matches across meta description, og:description, and Article JSON-LD."""
        cases = {
            "from-description": (
                "---\ntitle: Desc Case\ndate: 2025-01-01\ndescription: Explicit description\nsummary: Ignored summary\n---\nBody text\n",
                "Explicit description",
            ),
            "from-summary": (
                "---\ntitle: Summary Case\ndate: 2025-01-01\nsummary: Explicit summary\n---\nBody text\n",
                "Explicit summary",
            ),
            "from-auto-summary": (
                "---\ntitle: Auto Summary Case\ndate: 2025-01-01\n---\nAuto summary from body.\n",
                "Auto summary from body.",
            ),
            "from-site-fallback": (
                "---\ntitle: Empty Body Case\ndate: 2025-01-01\n---\n",
                None,
            ),
        }
        result = self._build({f"{KEYS}/{slug}": md_text for slug, (md_text, _) in cases.items()})
        self.assertEqual(result.returncode, 0, result.stderr)
        for slug, (_, expected) in cases.items():
            with self.subTest(case=slug):
                rendered = result.page(f"{KEYS}/{slug}")
                meta_desc = _extract_meta_content(rendered, "name", "description")
                og_desc = _extract_meta_content(rendered, "property", "og:description")
                self.assertIsNotNone(meta_desc, f"Missing meta description in {slug}")
                self.assertIsNotNone(og_desc, f"Missing og:description in {slug}")
                ld_desc = self._article(rendered)["description"]

                self.assertEqual(meta_desc, og_desc)
                self.assertEqual(ld_desc, meta_desc)
                if expected is not None:
                    self.assertEqual(ld_desc, expected)
                else:
                    self.assertTrue(len(ld_desc) > 0)

    def test_og_image_prefers_logo_in_page_bundle(self):
        """Verify og:image prefers logo.* over alphabetically earlier bundle images and falls back to default."""
        cases = {
            "with-logo": (["a-banner.png", "logo.png"], "logo.png"),
            "without-logo": (["a-banner.png", "z-second.png"], "a-banner.png"),
            "no-images": ([], "images/og-default.png"),
        }
        pages = {
            f"{KEYS}/{slug}": Page(
                f"---\ntitle: OG Image {slug}\ndate: 2025-01-01\ndescription: OG test\n---\n# OG\n",
                files={name: TINY_PNG for name in files},
            )
            for slug, (files, _) in cases.items()
        }
        result = self._build(pages)
        self.assertEqual(result.returncode, 0, result.stderr)
        for slug, (_, expected_suffix) in cases.items():
            with self.subTest(case=slug):
                og_img = _extract_meta_content(result.page(f"{KEYS}/{slug}"), "property", "og:image")
                if og_img is None:
                    self.fail(f"Missing og:image in {slug}")
                self.assertTrue(
                    og_img.endswith(expected_suffix),
                    f"Expected og:image to end with {expected_suffix!r}, got {og_img!r}",
                )


class TestSeoTestsLeaveWorkingTreeUntouched(unittest.TestCase):
    """Runs after TestSeoJsonLd in a run of this module."""

    def test_no_fixture_folder_in_real_content(self):
        fixtures = sorted(path.name for path in REAL_RECOMMENDATIONS.glob("_test_*"))
        self.assertEqual(fixtures, [], "SEO tests must not write fixture pages into the real content folder")

    def test_real_output_folder_is_not_created(self):
        self.assertEqual(REAL_PUBLIC.exists(), PUBLIC_EXISTED_AT_START)


if __name__ == "__main__":
    unittest.main()
