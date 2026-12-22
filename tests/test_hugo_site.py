import pathlib
import re
import shutil
import tempfile
import unittest
from unittest import mock

import hugo_site


class TestCopySiteSkipsLocalToolState(unittest.TestCase):
    def test_local_tool_state_never_reaches_the_copy(self):
        root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        (root / "hugo.toml").write_text("title = 'x'\n", encoding="utf-8")
        (root / "layouts").mkdir()
        (root / "layouts" / "index.html").write_text("x", encoding="utf-8")
        (root / "content").mkdir()
        (root / "content" / "_index.md").write_text("---\n---\n", encoding="utf-8")
        (root / ".claude").mkdir()
        (root / ".claude" / "settings.local.json").write_text("{}", encoding="utf-8")
        (root / ".mcp.json").write_text("{}", encoding="utf-8")
        with mock.patch.object(hugo_site, "ROOT", root):
            site = hugo_site.copy_site()
        self.addCleanup(shutil.rmtree, site, True)
        self.assertTrue((site / "hugo.toml").is_file())
        self.assertTrue((site / "layouts" / "index.html").is_file())
        self.assertTrue((site / "content" / "_index.md").is_file())
        self.assertFalse((site / ".claude").exists())
        self.assertFalse((site / ".mcp.json").exists())

    def test_copy_site_copies_requested_content_dirs(self):
        site = hugo_site.copy_site(content_dirs=("tags",))
        self.addCleanup(shutil.rmtree, site, True)
        self.assertTrue((site / "content" / "tags" / "_content.gotmpl").is_file())
        self.assertFalse((site / "content" / "recommendations").exists())


class TestBuiltSiteOutput(unittest.TestCase):
    def _build_site_copy(self, prepare=None):
        """Copy the site, optionally customize it, build with Hugo, and return the output path."""
        site = hugo_site.copy_site()
        self.addCleanup(shutil.rmtree, site, True)
        work = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        if prepare is not None:
            prepare(site)
        result, destination = hugo_site.build_site(site, work, "")
        self.assertEqual(result.returncode, 0, f"hugo failed: {result.stderr}")
        return destination

    def test_built_pages_include_referrer_meta_tag(self):
        """Built HTML pages include the static strict-origin-when-cross-origin referrer policy."""
        destination = self._build_site_copy()
        html = (destination / "index.html").read_text(encoding="utf-8")
        pattern = r'<meta\b[^>]*name=["\']?referrer["\']?[^>]*content=["\']?strict-origin-when-cross-origin["\']?'
        self.assertRegex(html, pattern, "Missing referrer meta tag in built index.html")

    def test_built_pages_include_fingerprinted_stylesheet_and_deferred_ui_script(self):
        """Built HTML pages include fingerprinted SRI stylesheet and deferred UI script, without shallow partials."""
        partials_dir = hugo_site.ROOT / "layouts" / "partials"
        self.assertFalse((partials_dir / "style.html").exists(), "Shallow style.html partial must be deleted")
        self.assertFalse((partials_dir / "script.html").exists(), "Shallow script.html partial must be deleted")

        destination = self._build_site_copy()
        html = (destination / "index.html").read_text(encoding="utf-8")

        head_match = re.search(r"<head\b[^>]*>(.*?)</head>", html, re.DOTALL)
        self.assertIsNotNone(head_match, "Expected <head> element in built index.html")
        head_html = head_match.group(1)
        style_pattern = (
            r'<link\b[^>]*rel=["\']?stylesheet["\']?'
            r'[^>]*href=["\']?/gen/tailwind(?:\.min)?\.[a-f0-9]+\.css["\']?'
            r'[^>]*integrity=["\']?sha256-[^"\'\s>]+["\']?'
        )
        self.assertRegex(head_html, style_pattern, "Missing fingerprinted SRI stylesheet <link> in <head>")

        body_match = re.search(r"<body\b[^>]*>(.*?)</body>", html, re.DOTALL)
        self.assertIsNotNone(body_match, "Expected <body> element in built index.html")
        body_html = body_match.group(1)
        script_pattern = (
            r'<script\b[^>]*\bdefer\b'
            r'[^>]*\bsrc=["\']?/js/init-ui(?:\.min)?\.[a-f0-9]+\.js["\']?'
            r'[^>]*\bintegrity=["\']?sha256-[^"\'\s>]+["\']?'
        )
        self.assertRegex(body_html, script_pattern, "Missing deferred fingerprinted SRI init-ui.js <script> in <body>")

    def test_responsive_picture_includes_avif_before_webp(self):
        """Built raster <picture> elements emit an image/avif <source> before image/webp and <img>."""

        def add_sample_bundle(site):
            bundle = site / "content" / "sample-item"
            bundle.mkdir(parents=True, exist_ok=True)
            (bundle / "index.md").write_text(
                '---\ntitle: "Sample Item"\nimage: "cover.png"\n---\n',
                encoding="utf-8",
            )
            src_img = (
                hugo_site.ROOT
                / "content"
                / "recommendations"
                / "courses"
                / "advanced-algorithms"
                / "advancedAlgo.png"
            )
            shutil.copy(src_img, bundle / "cover.png")

        destination = self._build_site_copy(prepare=add_sample_bundle)
        html = (destination / "sample-item" / "index.html").read_text(encoding="utf-8")
        picture_match = re.search(r"<picture>.*?</picture>", html, re.DOTALL)
        self.assertIsNotNone(picture_match, "Expected <picture> element in rendered HTML")
        picture = picture_match.group(0)

        avif_match = re.search(r'<source\b[^>]*type=["\']?image/avif["\']?', picture)
        webp_match = re.search(r'<source\b[^>]*type=["\']?image/webp["\']?', picture)
        img_match = re.search(r"<img\b", picture)

        self.assertIsNotNone(avif_match, f"Missing image/avif <source> in: {picture}")
        self.assertIsNotNone(webp_match, f"Missing image/webp <source> in: {picture}")
        self.assertIsNotNone(img_match, f"Missing fallback <img> in: {picture}")
        self.assertLess(avif_match.start(), webp_match.start(), f"Expected avif < webp in: {picture}")
        self.assertLess(webp_match.start(), img_match.start(), f"Expected webp < img in: {picture}")


PROBE_PAGE = "---\ntitle: Probe Page\ndate: 2025-01-01\ndescription: Probe fixture\n---\nProbe body text\n"
IMPOSSIBLE_DATE_PAGE = (
    "---\ntitle: Bad Date\ndate: 2025-01-01\nlastReviewed: 2026-02-31\ndescription: Probe fixture\n---\nBody\n"
)
# Minimal valid 1x1 transparent PNG
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00"
    b"\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


class TestIsolatedSite(unittest.TestCase):
    def test_one_call_builds_staged_page_in_isolated_copy(self):
        with hugo_site.IsolatedSite(pages={"recommendations/_probe": PROBE_PAGE}) as site:
            result = site.build()
            self.assertEqual(result.returncode, 0, result.stderr)
            rendered = result.destination / "recommendations" / "_probe" / "index.html"
            self.assertIn("Probe body text", rendered.read_text(encoding="utf-8"))
            self.assertNotIn(hugo_site.ROOT, result.destination.parents)
        self.assertFalse((hugo_site.ROOT / "content" / "recommendations" / "_probe").exists())


    def test_bundle_files_of_staged_page_reach_output(self):
        page = hugo_site.Page(PROBE_PAGE, files={"logo.png": TINY_PNG})
        with hugo_site.IsolatedSite(pages={"recommendations/_probe": page}) as site:
            result = site.build()
            self.assertEqual(result.returncode, 0, result.stderr)
            published = result.destination / "recommendations" / "_probe" / "logo.png"
            self.assertEqual(published.read_bytes(), TINY_PNG)


    def test_real_content_is_included_only_on_request(self):
        with hugo_site.IsolatedSite() as bare:
            result = bare.build()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((result.destination / "recommendations" / "bitwarden").exists())
        with hugo_site.IsolatedSite(content=("recommendations/bitwarden",)) as site:
            result = site.build()
            self.assertEqual(result.returncode, 0, result.stderr)
            rendered = result.destination / "recommendations" / "bitwarden" / "index.html"
            self.assertIn("Bitwarden", rendered.read_text(encoding="utf-8"))

    def test_missing_real_content_is_an_error_and_leaves_no_folder(self):
        before = set(pathlib.Path(tempfile.gettempdir()).iterdir())
        with self.assertRaises(FileNotFoundError):
            hugo_site.IsolatedSite(content=("recommendations/_no_such_page",))
        self.assertEqual(set(pathlib.Path(tempfile.gettempdir()).iterdir()), before)


    def test_temporary_folders_are_removed_after_success_failure_and_build_error(self):
        with hugo_site.IsolatedSite(pages={"recommendations/_probe": PROBE_PAGE}) as passed:
            result = passed.build()
            self.assertTrue(result.destination.is_dir())
        self.assertFalse(passed.root.exists())
        self.assertFalse(result.destination.exists())

        with self.assertRaises(ZeroDivisionError):
            with hugo_site.IsolatedSite() as failed:
                failed.build()
                1 / 0
        self.assertFalse(failed.root.exists())

        with hugo_site.IsolatedSite(pages={"recommendations/_bad": IMPOSSIBLE_DATE_PAGE}) as broken:
            self.assertNotEqual(broken.build().returncode, 0)
        self.assertFalse(broken.root.exists())


    def test_rendered_page_is_read_by_site_path(self):
        with hugo_site.IsolatedSite(pages={"recommendations/_probe": PROBE_PAGE}) as site:
            result = site.build()
            self.assertIn("Probe body text", result.page("recommendations/_probe"))
            self.assertEqual(result.page("/recommendations/_probe/"), result.page("recommendations/_probe"))
            self.assertIn("Latest privacy tools", result.page(""))
            self.assertNotIn("Latest privacy tools", result.page("recommendations/_probe"))


    def test_second_build_on_same_copy_shows_changed_pages(self):
        with hugo_site.IsolatedSite(pages={"recommendations/_probe": PROBE_PAGE}) as site:
            first = site.build()
            site.stage({
                "recommendations/_probe": PROBE_PAGE.replace("Probe body text", "Changed body text"),
                "recommendations/_second": PROBE_PAGE,
            })
            second = site.build()
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertIn("Changed body text", second.page("recommendations/_probe"))
            self.assertIn("Probe body text", second.page("recommendations/_second"))
            self.assertIn("Probe body text", first.page("recommendations/_probe"))
            self.assertFalse((first.destination / "recommendations" / "_second").exists())

    def test_failed_build_returns_exit_code_and_error_text(self):
        with hugo_site.IsolatedSite(pages={"recommendations/_bad": IMPOSSIBLE_DATE_PAGE}) as site:
            result = site.build()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unable to parse date: 2026-02-31", result.stdout + result.stderr)


    def test_tooling_copy_holds_the_scripts_and_the_package_manifest(self):
        with hugo_site.IsolatedSite() as plain:
            self.assertFalse((plain.path / "scripts").exists())
            self.assertFalse((plain.path / "package.json").exists())
        with hugo_site.IsolatedSite(tooling=True) as site:
            self.assertTrue((site.path / "scripts" / "run_fast_checks.js").is_file())
            self.assertTrue((site.path / "package.json").is_file())
            self.assertEqual((site.path / "node_modules").exists(), (hugo_site.ROOT / "node_modules").exists())


if __name__ == "__main__":
    unittest.main()
