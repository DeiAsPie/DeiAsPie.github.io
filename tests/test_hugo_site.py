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


if __name__ == "__main__":
    unittest.main()
