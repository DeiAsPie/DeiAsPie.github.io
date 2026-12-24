import pathlib
import re
import shutil
import tempfile
import unittest
from collections.abc import Mapping
from unittest import mock

import hugo_site
import pytest


class TestSiteCopyContents(unittest.TestCase):
    def test_local_tool_state_never_reaches_the_copy(self) -> None:
        root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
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
        assert (site.path / "hugo.toml").is_file()
        assert (site.path / "layouts" / "index.html").is_file()
        assert (site.path / "content" / "_index.md").is_file()
        assert not (site.path / ".claude").exists()
        assert not (site.path / ".mcp.json").exists()

    def test_public_names_are_the_one_interface_and_feed_helpers(self) -> None:
        public = {
            name
            for name, value in vars(hugo_site).items()
            if not name.startswith("_")
            and getattr(value, "__module__", None) == hugo_site.__name__
        }
        assert public == {
            "IsolatedSite",
            "Page",
            "BuildResult",
            "FeedSiteTestCase",
            "feed_test_config",
            "start_server",
            "stop_server",
        }


class TestBuiltSiteOutput(unittest.TestCase):
    def _build_site_copy(
        self,
        pages: Mapping[str, str | hugo_site.Page] | None = None,
    ) -> hugo_site.BuildResult:
        """Build an isolated site copy with the given pages; return the result."""
        result = self.enterContext(hugo_site.IsolatedSite(pages=pages)).build()
        assert result.returncode == 0, f"hugo failed: {result.stderr}"
        return result

    def test_built_pages_include_referrer_meta_tag(self) -> None:
        """Built HTML pages include the static referrer policy.

        The policy is strict-origin-when-cross-origin.
        """
        html = self._build_site_copy().page("")
        pattern = (
            r'<meta\b[^>]*name=["\']?referrer["\']?'
            r'[^>]*content=["\']?strict-origin-when-cross-origin["\']?'
        )
        assert re.search(pattern, html), "Missing referrer meta tag in built index.html"

    def test_built_pages_include_fingerprinted_stylesheet_and_deferred_ui_script(
        self,
    ) -> None:
        """Built HTML pages include fingerprinted SRI assets.

        The stylesheet and the deferred UI script have SRI, without shallow partials.
        """
        partials_dir = hugo_site.ROOT / "layouts" / "partials"
        assert not (partials_dir / "style.html").exists(), (
            "Shallow style.html partial must be deleted"
        )
        assert not (partials_dir / "script.html").exists(), (
            "Shallow script.html partial must be deleted"
        )

        html = self._build_site_copy().page("")

        head_match = re.search(r"<head\b[^>]*>(.*?)</head>", html, re.DOTALL)
        assert head_match is not None, "Expected <head> element in built index.html"
        head_html = head_match.group(1)
        style_pattern = (
            r'<link\b[^>]*rel=["\']?stylesheet["\']?'
            r'[^>]*href=["\']?/gen/tailwind(?:\.min)?\.[a-f0-9]+\.css["\']?'
            r'[^>]*integrity=["\']?sha256-[^"\'\s>]+["\']?'
        )
        assert re.search(style_pattern, head_html), (
            "Missing fingerprinted SRI stylesheet <link> in <head>"
        )

        body_match = re.search(r"<body\b[^>]*>(.*?)</body>", html, re.DOTALL)
        assert body_match is not None, "Expected <body> element in built index.html"
        body_html = body_match.group(1)
        script_pattern = (
            r"<script\b[^>]*\bdefer\b"
            r'[^>]*\bsrc=["\']?/js/init-ui(?:\.min)?\.[a-f0-9]+\.js["\']?'
            r'[^>]*\bintegrity=["\']?sha256-[^"\'\s>]+["\']?'
        )
        assert re.search(script_pattern, body_html), (
            "Missing deferred fingerprinted SRI init-ui.js <script> in <body>"
        )

    def test_responsive_picture_includes_avif_before_webp(self) -> None:
        """Built raster <picture> elements put AVIF first.

        The image/avif <source> comes before image/webp and <img>.
        """

        src_img = (
            hugo_site.ROOT
            / "content"
            / "recommendations"
            / "courses"
            / "advanced-algorithms"
            / "advancedAlgo.png"
        )
        page = hugo_site.Page(
            '---\ntitle: "Sample Item"\nimage: "cover.png"\n---\n',
            files={"cover.png": src_img},
        )
        html = self._build_site_copy({"sample-item": page}).page("sample-item")
        picture_match = re.search(r"<picture>.*?</picture>", html, re.DOTALL)
        assert picture_match is not None, "Expected <picture> element in rendered HTML"
        picture = picture_match.group(0)

        avif_match = re.search(r'<source\b[^>]*type=["\']?image/avif["\']?', picture)
        webp_match = re.search(r'<source\b[^>]*type=["\']?image/webp["\']?', picture)
        img_match = re.search(r"<img\b", picture)

        assert avif_match is not None, f"Missing image/avif <source> in: {picture}"
        assert webp_match is not None, f"Missing image/webp <source> in: {picture}"
        assert img_match is not None, f"Missing fallback <img> in: {picture}"
        assert avif_match.start() < webp_match.start(), (
            f"Expected avif < webp in: {picture}"
        )
        assert webp_match.start() < img_match.start(), (
            f"Expected webp < img in: {picture}"
        )


PROBE_PAGE = (
    "---\ntitle: Probe Page\ndate: 2025-01-01\n"
    "description: Probe fixture\n---\nProbe body text\n"
)
IMPOSSIBLE_DATE_PAGE = (
    "---\ntitle: Bad Date\ndate: 2025-01-01\nlastReviewed: 2026-02-31\n"
    "description: Probe fixture\n---\nBody\n"
)


class TestIsolatedSite(unittest.TestCase):
    def test_one_call_builds_staged_page_in_isolated_copy(self) -> None:
        with hugo_site.IsolatedSite(
            pages={"recommendations/_probe": PROBE_PAGE},
        ) as site:
            result = site.build()
            assert result.returncode == 0, result.stderr
            rendered = result.destination / "recommendations" / "_probe" / "index.html"
            assert "Probe body text" in rendered.read_text(encoding="utf-8")
            assert hugo_site.ROOT not in result.destination.parents
        assert not (hugo_site.ROOT / "content" / "recommendations" / "_probe").exists()

    def test_bundle_files_of_staged_page_reach_output(self) -> None:
        page = hugo_site.Page(PROBE_PAGE, files={"logo.png": hugo_site.TINY_PNG})
        with hugo_site.IsolatedSite(pages={"recommendations/_probe": page}) as site:
            result = site.build()
            assert result.returncode == 0, result.stderr
            published = result.destination / "recommendations" / "_probe" / "logo.png"
            assert published.read_bytes() == hugo_site.TINY_PNG

    def test_real_content_is_included_only_on_request(self) -> None:
        with hugo_site.IsolatedSite() as bare:
            result = bare.build()
            assert result.returncode == 0, result.stderr
            assert not (result.destination / "recommendations" / "bitwarden").exists()
        with hugo_site.IsolatedSite(content=("recommendations/bitwarden",)) as site:
            result = site.build()
            assert result.returncode == 0, result.stderr
            rendered = (
                result.destination / "recommendations" / "bitwarden" / "index.html"
            )
            assert "Bitwarden" in rendered.read_text(encoding="utf-8")

    def test_missing_real_content_is_an_error_and_leaves_no_folder(self) -> None:
        made: list[str] = []
        real_mkdtemp = tempfile.mkdtemp

        def recording_mkdtemp() -> str:
            made.append(real_mkdtemp())
            return made[-1]

        with (
            mock.patch.object(hugo_site.tempfile, "mkdtemp", recording_mkdtemp),
            pytest.raises(FileNotFoundError),
        ):
            hugo_site.IsolatedSite(content=("recommendations/_no_such_page",))
        assert len(made) == 1
        assert not pathlib.Path(made[0]).exists()

    def test_temporary_folders_are_removed_after_success_failure_and_build_error(
        self,
    ) -> None:
        with hugo_site.IsolatedSite(
            pages={"recommendations/_probe": PROBE_PAGE},
        ) as passed:
            result = passed.build()
            assert result.destination.is_dir()
        assert not passed.root.exists()
        assert not result.destination.exists()

        failed = hugo_site.IsolatedSite()
        with pytest.raises(ZeroDivisionError), failed:
            raise ZeroDivisionError
        assert not failed.root.exists()

        with hugo_site.IsolatedSite(
            pages={"recommendations/_bad": IMPOSSIBLE_DATE_PAGE},
        ) as broken:
            assert broken.build().returncode != 0
        assert not broken.root.exists()

    def test_rendered_page_is_read_by_site_path(self) -> None:
        with hugo_site.IsolatedSite(
            pages={"recommendations/_probe": PROBE_PAGE},
        ) as site:
            result = site.build()
            assert "Probe body text" in result.page("recommendations/_probe")
            assert result.page("/recommendations/_probe/") == result.page(
                "recommendations/_probe",
            )
            assert "Latest privacy tools" in result.page("")
            assert "Latest privacy tools" not in result.page("recommendations/_probe")

    def test_second_build_on_same_copy_shows_changed_pages(self) -> None:
        with hugo_site.IsolatedSite(
            pages={"recommendations/_probe": PROBE_PAGE},
        ) as site:
            first = site.build()
            site.stage(
                {
                    "recommendations/_probe": PROBE_PAGE.replace(
                        "Probe body text",
                        "Changed body text",
                    ),
                    "recommendations/_second": PROBE_PAGE,
                },
            )
            second = site.build()
            assert second.returncode == 0, second.stderr
            assert "Changed body text" in second.page("recommendations/_probe")
            assert "Probe body text" in second.page("recommendations/_second")
            assert "Probe body text" in first.page("recommendations/_probe")
            assert not (first.destination / "recommendations" / "_second").exists()

    def test_failed_build_returns_exit_code_and_error_text(self) -> None:
        with hugo_site.IsolatedSite(
            pages={"recommendations/_bad": IMPOSSIBLE_DATE_PAGE},
        ) as site:
            result = site.build()
        assert result.returncode != 0
        assert "unable to parse date: 2026-02-31" in result.stdout + result.stderr

    def test_tooling_copy_holds_the_scripts_and_the_package_manifest(self) -> None:
        with hugo_site.IsolatedSite() as plain:
            assert not (plain.path / "scripts").exists()
            assert not (plain.path / "package.json").exists()
        with hugo_site.IsolatedSite(tooling=True) as site:
            assert (site.path / "scripts" / "run_fast_checks.js").is_file()
            assert (site.path / "package.json").is_file()
            assert (site.path / "node_modules").exists() == (
                hugo_site.ROOT / "node_modules"
            ).exists()

    def test_staged_page_replaces_the_old_bundle_files(self) -> None:
        with_logo = hugo_site.Page(PROBE_PAGE, files={"logo.png": hugo_site.TINY_PNG})
        with hugo_site.IsolatedSite(
            pages={"recommendations/_probe": with_logo},
        ) as site:
            site.stage({"recommendations/_probe": PROBE_PAGE})
            result = site.build()
            assert result.returncode == 0, result.stderr
            assert not (
                result.destination / "recommendations" / "_probe" / "logo.png"
            ).exists()


if __name__ == "__main__":
    unittest.main()
