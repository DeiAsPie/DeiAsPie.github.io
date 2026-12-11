import atexit
import html
import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

from review_date_cases import case_by_id

ROOT = pathlib.Path(__file__).resolve().parents[1]
PUBLIC_DIR = ROOT / "public"
FIXTURE_DIR = ROOT / "content" / "recommendations" / "_test_review_sample"
KEYS_FIXTURE_DIR = ROOT / "content" / "recommendations" / "_test_review_keys"
KEYS_PAGE = "---\ntitle: Test Review Keys\ndate: 2025-01-01\nlastmod: 2025-06-01\n{lines}description: Test fixture\n---\n# Test Review Keys\n"


def _cleanup_fixture():
    if FIXTURE_DIR.exists():
        shutil.rmtree(FIXTURE_DIR, ignore_errors=True)
    if KEYS_FIXTURE_DIR.exists():
        shutil.rmtree(KEYS_FIXTURE_DIR, ignore_errors=True)


atexit.register(_cleanup_fixture)


def _write_key_pages(pages):
    """Write one fixture page per slug. Each value is a list of review date lines, in listing order."""
    _cleanup_fixture()
    for slug, review_lines in pages.items():
        page_dir = KEYS_FIXTURE_DIR / slug
        page_dir.mkdir(parents=True, exist_ok=True)
        lines = "".join(f"{line}\n" for line in review_lines)
        (page_dir / "index.md").write_text(KEYS_PAGE.format(lines=lines), encoding="utf-8")


def _build_site(destination):
    return subprocess.run(
        ["hugo", "--minify", "-d", str(destination)],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )


def _date_modified(destination, slug):
    html = (pathlib.Path(destination) / "recommendations" / "_test_review_keys" / slug / "index.html").read_text(encoding="utf-8")
    match = re.search(r'<script type=["\']?application/ld\+json["\']?>(.*?)</script>', html, re.DOTALL)
    data = json.loads(match.group(1))
    articles = [item for item in data.get("@graph", []) if item.get("@type") == "Article"]
    return articles[0]["dateModified"]


class TestSeoJsonLd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _cleanup_fixture()
        # Ensure site is built
        if not (PUBLIC_DIR / "recommendations" / "bitwarden" / "index.html").exists():
            subprocess.run(["hugo", "--minify"], cwd=ROOT, check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        _cleanup_fixture()

    def test_bitwarden_article_jsonld(self):
        """Verify recommendation page outputs valid Article JSON-LD with dateModified."""
        html_path = PUBLIC_DIR / "recommendations" / "bitwarden" / "index.html"
        self.assertTrue(html_path.exists(), f"{html_path} must exist")
        content = html_path.read_text(encoding="utf-8")

        match = re.search(r'<script type=["\']?application/ld\+json["\']?>(.*?)</script>', content, re.DOTALL)
        self.assertIsNotNone(match, "Bitwarden page must contain application/ld+json script tag")

        data = json.loads(match.group(1))
        self.assertIn("@graph", data)
        article_nodes = [item for item in data["@graph"] if item.get("@type") == "Article"]
        self.assertEqual(len(article_nodes), 1, "Must contain exactly one Article object in @graph")

        article = article_nodes[0]
        self.assertEqual(article["headline"], "Bitwarden")
        self.assertIn("datePublished", article)
        self.assertIn("dateModified", article)
        self.assertRegex(article["datePublished"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertRegex(article["dateModified"], r"^\d{4}-\d{2}-\d{2}$")

    def test_hugo_rendering_datemodified_precedence(self):
        """Verify Hugo template renders Article JSON-LD dateModified reflecting max(lastReviewed, lastmod)."""
        FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
        fixture_file = FIXTURE_DIR / "index.md"

        try:
            # Case 1: lastReviewed is newer than lastmod -> dateModified should be lastReviewed
            fixture_file.write_text(
                "---\n"
                "title: Test Review Sample\n"
                "date: 2025-01-01\n"
                "lastmod: 2025-06-01\n"
                "lastReviewed: 2026-08-01\n"
                "description: Test fixture\n"
                "---\n"
                "# Test Review Sample\n",
                encoding="utf-8",
            )
            with tempfile.TemporaryDirectory() as tmp_dest:
                subprocess.run(
                    ["hugo", "--minify", "-d", tmp_dest],
                    cwd=ROOT,
                    check=True,
                    capture_output=True,
                )
                rendered_file = pathlib.Path(tmp_dest) / "recommendations" / "_test_review_sample" / "index.html"
                self.assertTrue(rendered_file.exists(), "Hugo must render fixture page")
                content = rendered_file.read_text(encoding="utf-8")
                match = re.search(r'<script type=["\']?application/ld\+json["\']?>(.*?)</script>', content, re.DOTALL)
                self.assertIsNotNone(match, "Rendered page must contain JSON-LD script")
                data = json.loads(match.group(1))
                articles = [item for item in data.get("@graph", []) if item.get("@type") == "Article"]
                self.assertEqual(len(articles), 1, "Must contain exactly one Article object")
                self.assertEqual(
                    articles[0]["dateModified"],
                    "2026-08-01",
                    "dateModified should use lastReviewed when it is newer than lastmod",
                )

            # Case 2: lastmod is newer than lastReviewed -> dateModified should be lastmod (avoids backdating)
            fixture_file.write_text(
                "---\n"
                "title: Test Review Sample\n"
                "date: 2025-01-01\n"
                "lastmod: 2026-09-01\n"
                "lastReviewed: 2026-08-01\n"
                "description: Test fixture\n"
                "---\n"
                "# Test Review Sample\n",
                encoding="utf-8",
            )
            with tempfile.TemporaryDirectory() as tmp_dest:
                subprocess.run(
                    ["hugo", "--minify", "-d", tmp_dest],
                    cwd=ROOT,
                    check=True,
                    capture_output=True,
                )
                rendered_file = pathlib.Path(tmp_dest) / "recommendations" / "_test_review_sample" / "index.html"
                self.assertTrue(rendered_file.exists(), "Hugo must render fixture page")
                content = rendered_file.read_text(encoding="utf-8")
                match = re.search(r'<script type=["\']?application/ld\+json["\']?>(.*?)</script>', content, re.DOTALL)
                self.assertIsNotNone(match, "Rendered page must contain JSON-LD script")
                data = json.loads(match.group(1))
                articles = [item for item in data.get("@graph", []) if item.get("@type") == "Article"]
                self.assertEqual(len(articles), 1, "Must contain exactly one Article object")
                self.assertEqual(
                    articles[0]["dateModified"],
                    "2026-09-01",
                    "dateModified should use lastmod when it is newer than lastReviewed (avoiding backdating)",
                )
        finally:
            _cleanup_fixture()

    def test_review_date_spellings_give_one_value(self):
        """Verify every spelling of the review date key gives the same dateModified in the SEO output."""
        spellings = {"camel": "lastReviewed", "lower": "lastreviewed", "upper": "LASTREVIEWED", "mixed": "LastReviewed"}
        pages = {f"spell-{name}": [f"{key}: 2026-08-01"] for name, key in spellings.items()}
        _write_key_pages(pages)
        try:
            with tempfile.TemporaryDirectory() as tmp_dest:
                proc = _build_site(tmp_dest)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                for name in spellings:
                    with self.subTest(spelling=name):
                        self.assertEqual(_date_modified(tmp_dest, f"spell-{name}"), "2026-08-01")
        finally:
            _cleanup_fixture()

    def test_two_review_date_keys_in_both_listing_orders(self):
        """Verify lastReviewed wins over lastreviewed in the SEO output, in both listing orders."""
        pages = {
            "pair-camel-first": ["lastReviewed: 2026-02-10", "lastreviewed: 2026-03-10"],
            "pair-lower-first": ["lastreviewed: 2026-03-10", "lastReviewed: 2026-02-10"],
        }
        _write_key_pages(pages)
        try:
            with tempfile.TemporaryDirectory() as tmp_dest:
                proc = _build_site(tmp_dest)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                for slug in pages:
                    with self.subTest(page=slug):
                        self.assertEqual(_date_modified(tmp_dest, slug), "2026-02-10")
        finally:
            _cleanup_fixture()

    def test_impossible_review_date_under_winning_key_fails_build(self):
        """Verify an impossible lastReviewed date stops the Hugo build with the verified error."""
        _write_key_pages({"invalid-winner": ["lastReviewed: 2026-02-31", "lastreviewed: 2026-02-10"]})
        try:
            with tempfile.TemporaryDirectory() as tmp_dest:
                proc = _build_site(tmp_dest)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn(
                    "error calling dateFormat: unable to parse date: 2026-02-31",
                    proc.stdout + proc.stderr,
                )
        finally:
            _cleanup_fixture()

    def test_time_part_review_date_gives_the_calendar_date_in_dateModified(self):
        """Verify the SEO output emits the calendar date of a review date with a time part. This pins the current SEO partial; the watchdog and the lint reject the time part."""
        value = case_by_id("invalid-time-part-with-zone")["dates"][0]["value"]
        _write_key_pages({"time-part": [f"lastReviewed: {value}"]})
        try:
            with tempfile.TemporaryDirectory() as tmp_dest:
                proc = _build_site(tmp_dest)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(_date_modified(tmp_dest, "time-part"), value.split("T", 1)[0])
        finally:
            _cleanup_fixture()

    def test_jsonld_description_preserves_raw_characters(self):
        """Verify JSON-LD description is not double-encoded when description has quotes and ampersands."""
        raw_desc = 'Privacy & security "essentials" for 2026'
        FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
        (FIXTURE_DIR / "index.md").write_text(
            "---\n"
            "title: Test Escaping Sample\n"
            "date: 2025-01-01\n"
            f"description: '{raw_desc}'\n"
            "---\n"
            "# Test Escaping Sample\n",
            encoding="utf-8",
        )
        try:
            with tempfile.TemporaryDirectory() as tmp_dest:
                proc = _build_site(tmp_dest)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                rendered_file = pathlib.Path(tmp_dest) / "recommendations" / "_test_review_sample" / "index.html"
                content = rendered_file.read_text(encoding="utf-8")
                match = re.search(r'<script type=["\']?application/ld\+json["\']?>(.*?)</script>', content, re.DOTALL)
                self.assertIsNotNone(match)
                data = json.loads(match.group(1))
                articles = [item for item in data.get("@graph", []) if item.get("@type") == "Article"]
                self.assertEqual(len(articles), 1)
                self.assertEqual(articles[0]["description"], raw_desc)
        finally:
            _cleanup_fixture()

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
        _cleanup_fixture()
        for slug, (md_text, _) in cases.items():
            page_dir = KEYS_FIXTURE_DIR / slug
            page_dir.mkdir(parents=True, exist_ok=True)
            (page_dir / "index.md").write_text(md_text, encoding="utf-8")
        try:
            with tempfile.TemporaryDirectory() as tmp_dest:
                proc = _build_site(tmp_dest)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                for slug, (_, expected) in cases.items():
                    with self.subTest(case=slug):
                        rendered = (
                            pathlib.Path(tmp_dest) / "recommendations" / "_test_review_keys" / slug / "index.html"
                        ).read_text(encoding="utf-8")
                        meta_match = re.search(r'<meta\s+name=["\']?description["\']?\s+content=(?:"([^"]*)"|([^\s>]+))', rendered)
                        og_match = re.search(r'<meta\s+property=["\']?og:description["\']?\s+content=(?:"([^"]*)"|([^\s>]+))', rendered)
                        ld_match = re.search(r'<script type=["\']?application/ld\+json["\']?>(.*?)</script>', rendered, re.DOTALL)
                        self.assertIsNotNone(meta_match, f"Missing meta description in {slug}")
                        self.assertIsNotNone(og_match, f"Missing og:description in {slug}")
                        self.assertIsNotNone(ld_match, f"Missing JSON-LD in {slug}")

                        meta_desc = html.unescape(meta_match.group(1) if meta_match.group(1) is not None else meta_match.group(2))
                        og_desc = html.unescape(og_match.group(1) if og_match.group(1) is not None else og_match.group(2))
                        data = json.loads(ld_match.group(1))
                        articles = [item for item in data.get("@graph", []) if item.get("@type") == "Article"]
                        self.assertEqual(len(articles), 1)
                        ld_desc = articles[0]["description"]

                        self.assertEqual(meta_desc, og_desc)
                        self.assertEqual(ld_desc, meta_desc)
                        if expected is not None:
                            self.assertEqual(ld_desc, expected)
                        else:
                            self.assertTrue(len(ld_desc) > 0)
        finally:
            _cleanup_fixture()

    def test_og_image_prefers_logo_in_page_bundle(self):
        """Verify og:image prefers logo.* over alphabetically earlier bundle images and falls back to default."""
        # Minimal valid 1x1 transparent PNG
        tiny_png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00"
            b"\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        cases = {
            "with-logo": (["a-banner.png", "logo.png"], "logo.png"),
            "without-logo": (["a-banner.png", "z-second.png"], "a-banner.png"),
            "no-images": ([], "images/og-default.png"),
        }
        _cleanup_fixture()
        for slug, (files, _) in cases.items():
            page_dir = KEYS_FIXTURE_DIR / slug
            page_dir.mkdir(parents=True, exist_ok=True)
            (page_dir / "index.md").write_text(
                f"---\ntitle: OG Image {slug}\ndate: 2025-01-01\ndescription: OG test\n---\n# OG\n",
                encoding="utf-8",
            )
            for fname in files:
                (page_dir / fname).write_bytes(tiny_png)
        try:
            with tempfile.TemporaryDirectory() as tmp_dest:
                proc = _build_site(tmp_dest)
                self.assertEqual(proc.returncode, 0, proc.stderr)
                for slug, (_, expected_suffix) in cases.items():
                    with self.subTest(case=slug):
                        rendered = (
                            pathlib.Path(tmp_dest) / "recommendations" / "_test_review_keys" / slug / "index.html"
                        ).read_text(encoding="utf-8")
                        og_match = re.search(
                            r'<meta\s+property=["\']?og:image["\']?\s+content=(?:"([^"]*)"|([^\s>]+))',
                            rendered,
                        )
                        self.assertIsNotNone(og_match, f"Missing og:image in {slug}")
                        og_img = og_match.group(1) if og_match.group(1) is not None else og_match.group(2)
                        self.assertTrue(
                            og_img.endswith(expected_suffix),
                            f"Expected og:image to end with {expected_suffix!r}, got {og_img!r}",
                        )
        finally:
            _cleanup_fixture()


if __name__ == "__main__":
    unittest.main()

