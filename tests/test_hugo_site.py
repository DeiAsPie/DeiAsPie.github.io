import pathlib
import re
import shutil
import tempfile
import unittest
from unittest import mock

import hugo_site


class TestSiteCopyContents(unittest.TestCase):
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
            site = self.enterContext(hugo_site.IsolatedSite())
        self.assertTrue((site.path / "hugo.toml").is_file())
        self.assertTrue((site.path / "layouts" / "index.html").is_file())
        self.assertTrue((site.path / "content" / "_index.md").is_file())
        self.assertFalse((site.path / ".claude").exists())
        self.assertFalse((site.path / ".mcp.json").exists())

    def test_public_names_are_the_one_interface_and_feed_helpers(self):
        public = {
            name
            for name, value in vars(hugo_site).items()
            if not name.startswith("_") and getattr(value, "__module__", None) == hugo_site.__name__
        }
        self.assertEqual(
            public,
            {"IsolatedSite", "Page", "BuildResult", "FeedSiteTestCase", "feed_test_config", "start_server", "stop_server"},
        )


class TestBuiltSiteOutput(unittest.TestCase):
    def _build_site_copy(self, pages=None):
        """Build an isolated site copy with the given fixture pages and return the build result."""
        result = self.enterContext(hugo_site.IsolatedSite(pages=pages)).build()
        self.assertEqual(result.returncode, 0, f"hugo failed: {result.stderr}")
        return result

    def test_built_pages_include_referrer_meta_tag(self):
        """Built HTML pages include the static strict-origin-when-cross-origin referrer policy."""
        html = self._build_site_copy().page("")
        pattern = r'<meta\b[^>]*name=["\']?referrer["\']?[^>]*content=["\']?strict-origin-when-cross-origin["\']?'
        self.assertRegex(html, pattern, "Missing referrer meta tag in built index.html")

    def test_built_pages_include_fingerprinted_stylesheet_and_deferred_ui_script(self):
        """Built HTML pages include fingerprinted SRI stylesheet and deferred UI script, without shallow partials."""
        partials_dir = hugo_site.ROOT / "layouts" / "partials"
        self.assertFalse((partials_dir / "style.html").exists(), "Shallow style.html partial must be deleted")
        self.assertFalse((partials_dir / "script.html").exists(), "Shallow script.html partial must be deleted")

        html = self._build_site_copy().page("")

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

        src_img = (
            hugo_site.ROOT
            / "content"
            / "recommendations"
            / "courses"
            / "advanced-algorithms"
            / "advancedAlgo.png"
        )
        page = hugo_site.Page('---\ntitle: "Sample Item"\nimage: "cover.png"\n---\n', files={"cover.png": src_img})
        html = self._build_site_copy({"sample-item": page}).page("sample-item")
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
        page = hugo_site.Page(PROBE_PAGE, files={"logo.png": hugo_site.TINY_PNG})
        with hugo_site.IsolatedSite(pages={"recommendations/_probe": page}) as site:
            result = site.build()
            self.assertEqual(result.returncode, 0, result.stderr)
            published = result.destination / "recommendations" / "_probe" / "logo.png"
            self.assertEqual(published.read_bytes(), hugo_site.TINY_PNG)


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
        made = []
        real_mkdtemp = tempfile.mkdtemp

        def recording_mkdtemp() -> str:
            made.append(real_mkdtemp())
            return made[-1]

        with mock.patch.object(hugo_site.tempfile, "mkdtemp", recording_mkdtemp):
            with self.assertRaises(FileNotFoundError):
                hugo_site.IsolatedSite(content=("recommendations/_no_such_page",))
        self.assertEqual(len(made), 1)
        self.assertFalse(pathlib.Path(made[0]).exists())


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


    def test_staged_page_replaces_the_old_bundle_files(self):
        with_logo = hugo_site.Page(PROBE_PAGE, files={"logo.png": hugo_site.TINY_PNG})
        with hugo_site.IsolatedSite(pages={"recommendations/_probe": with_logo}) as site:
            site.stage({"recommendations/_probe": PROBE_PAGE})
            result = site.build()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((result.destination / "recommendations" / "_probe" / "logo.png").exists())


if __name__ == "__main__":
    unittest.main()
