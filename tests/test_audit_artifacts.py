import contextlib
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest
from typing import Never

import audit_artifacts
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestAuditCSS(unittest.TestCase):
    """Test audit_css function with fixture stats."""

    def test_no_findings_when_all_classes_used(self) -> None:
        """Returns 0 when every declared class appears in stats."""
        with tempfile.NamedTemporaryFile(
            encoding="utf-8",
            mode="w",
            suffix=".css",
            delete=False,
        ) as f:
            f.write(".my-class { } .other-class { }")
            css_path = f.name

        try:
            used = {"my-class", "other-class"}
            result = audit_artifacts.audit_css(used, css_file=css_path)
            assert result == 0
        finally:
            pathlib.Path(css_path).unlink()

    def test_reports_unused_class(self) -> None:
        """Reports and returns count when a declared class is unused."""
        with tempfile.NamedTemporaryFile(
            encoding="utf-8",
            mode="w",
            suffix=".css",
            delete=False,
        ) as f:
            f.write(".used-class { } .unused-class { }")
            css_path = f.name

        try:
            used = {"used-class"}
            result = audit_artifacts.audit_css(used, css_file=css_path)
            assert result == 1
        finally:
            pathlib.Path(css_path).unlink()

    def test_whitelist_prevents_report(self) -> None:
        """A whitelisted class is never reported."""
        with tempfile.NamedTemporaryFile(
            encoding="utf-8",
            mode="w",
            suffix=".css",
            delete=False,
        ) as f:
            f.write(".dark { } .used { }")
            css_path = f.name

        try:
            used = {"used"}
            result = audit_artifacts.audit_css(used, css_file=css_path)
            assert result == 0
        finally:
            pathlib.Path(css_path).unlink()

    def test_does_not_match_numeric_fragments(self) -> None:
        """Does not report numeric fragments like .125rem or .5vw as classes."""
        with tempfile.NamedTemporaryFile(
            encoding="utf-8",
            mode="w",
            suffix=".css",
            delete=False,
        ) as f:
            f.write(
                ".card { max-width: 1.125rem; padding: 0.5vw; margin: 2.5rem; } "
                ".orphan-class { color: red; }",
            )
            css_path = f.name

        try:
            used = {"card"}
            result = audit_artifacts.audit_css(used, css_file=css_path)
            assert result == 1
        finally:
            pathlib.Path(css_path).unlink()

    def test_strips_comments_and_quoted_strings(self) -> None:
        """
        Does not report class names from CSS comments, url(), or content declarations.
        """
        with tempfile.NamedTemporaryFile(
            encoding="utf-8",
            mode="w",
            suffix=".css",
            delete=False,
        ) as f:
            f.write(
                "/* Comment mentioning main.js and index.html */ "
                'a { background: url("/assets/app.js"); } '
                '.rule { content: ".foo"; } '
                ".orphan-class { color: red; }",
            )
            css_path = f.name

        try:
            result = audit_artifacts.audit_css(set(), css_file=css_path)
            assert result == 2
        finally:
            pathlib.Path(css_path).unlink()

    def test_reports_every_class_in_a_chained_selector(self) -> None:
        """Both classes of `.panel.active` are extracted, not just the first."""
        with tempfile.NamedTemporaryFile(
            encoding="utf-8",
            mode="w",
            suffix=".css",
            delete=False,
        ) as f:
            f.write(
                ".panel.active { color: red; } "
                ".parent > .child:hover { color: blue; } "
                "div { margin: 1.125rem; padding: 0.5vw; } "
                ".used-class { color: green; }",
            )
            css_path = f.name

        try:
            result = audit_artifacts.audit_css({"used-class"}, css_file=css_path)
            assert result == 4
        finally:
            pathlib.Path(css_path).unlink()

    def test_ignores_dotted_paths_inside_value_functions(self) -> None:
        """theme(colors.slate.500) and url(app.js) are values, not selectors."""
        with tempfile.NamedTemporaryFile(
            encoding="utf-8",
            mode="w",
            suffix=".css",
            delete=False,
        ) as f:
            f.write(
                "a { color: theme(colors.slate.500); background: url(app.js); } "
                ".real-class { color: red; }",
            )
            css_path = f.name

        try:
            result = audit_artifacts.audit_css(set(), css_file=css_path)
            assert result == 1
        finally:
            pathlib.Path(css_path).unlink()


class TestAuditLeafBundles(unittest.TestCase):
    """Test audit_leaf_bundles function with fixture content tree."""

    def test_reports_orphan_image(self) -> None:
        """Reports a bundle image not referenced in index.md."""
        with tempfile.TemporaryDirectory() as tmpdir:
            bundle_dir = pathlib.Path(tmpdir) / "bundle"
            bundle_dir.mkdir()
            (bundle_dir / "index.md").write_text("# Page\nNo images here.")
            (bundle_dir / "orphan.png").write_text("fake")

            result = audit_artifacts.audit_leaf_bundles(fix=False, content_dir=tmpdir)
            assert result == 1

    def test_skips_logo_files(self) -> None:
        """Does not report logo.* files."""
        with tempfile.TemporaryDirectory() as tmpdir:
            bundle_dir = pathlib.Path(tmpdir) / "bundle"
            bundle_dir.mkdir()
            (bundle_dir / "index.md").write_text("# Page")
            (bundle_dir / "logo.png").write_text("fake")

            result = audit_artifacts.audit_leaf_bundles(fix=False, content_dir=tmpdir)
            assert result == 0

    def test_skips_courses_subdirectory(self) -> None:
        """Does not report images in courses/ subdirectory."""
        with tempfile.TemporaryDirectory() as tmpdir:
            courses_dir = pathlib.Path(tmpdir) / "courses" / "bundle"
            courses_dir.mkdir(parents=True)
            (courses_dir / "index.md").write_text("# Course")
            (courses_dir / "orphan.png").write_text("fake")

            result = audit_artifacts.audit_leaf_bundles(fix=False, content_dir=tmpdir)
            assert result == 0

    def test_fix_mode_removes_and_reports(self) -> None:
        """With fix=True, removes orphan and reports it."""
        with tempfile.TemporaryDirectory() as tmpdir:
            bundle_dir = pathlib.Path(tmpdir) / "bundle"
            bundle_dir.mkdir()
            (bundle_dir / "index.md").write_text("# Page")
            orphan_path = bundle_dir / "orphan.png"
            orphan_path.write_text("fake")

            result = audit_artifacts.audit_leaf_bundles(fix=True, content_dir=tmpdir)
            assert result == 1
            assert not orphan_path.exists()


class TestAuditStaticImages(unittest.TestCase):
    """Test audit_static_images function with fixture static tree."""

    def _run_against_fixture(
        self,
        image_name: str,
        referenced_in: str | None = None,
    ) -> int:
        with tempfile.TemporaryDirectory() as tmpdir:
            static_dir = pathlib.Path(tmpdir) / "static" / "images"
            static_dir.mkdir(parents=True)
            (static_dir / image_name).write_text("fake")

            content_dir = pathlib.Path(tmpdir) / "content"
            content_dir.mkdir()
            layouts_dir = pathlib.Path(tmpdir) / "layouts"
            layouts_dir.mkdir()

            if referenced_in == "content":
                (content_dir / "page.md").write_text(f"![alt](/images/{image_name})")
            elif referenced_in == "layouts":
                (layouts_dir / "page.html").write_text(
                    f'<img src="/images/{image_name}">',
                )

            return audit_artifacts.audit_static_images(
                static_dir=static_dir,
                search_dirs=(content_dir, layouts_dir),
            )

    def test_reports_unreferenced_image(self) -> None:
        """Reports an image in static/images referenced by neither tree."""
        assert self._run_against_fixture("orphan.png") == 1

    def test_does_not_report_image_referenced_in_content(self) -> None:
        """An image referenced from content/ is not an orphan."""
        assert self._run_against_fixture("used.png", referenced_in="content") == 0

    def test_does_not_report_image_referenced_in_layouts(self) -> None:
        """An image referenced from layouts/ is not an orphan."""
        assert self._run_against_fixture("used.png", referenced_in="layouts") == 0

    def test_single_pass_handles_multiple_images_and_binary_files(self) -> None:
        """Scans search trees with mixed text and binary files for multiple images."""
        with tempfile.TemporaryDirectory() as tmpdir:
            static_dir = pathlib.Path(tmpdir) / "static" / "images"
            static_dir.mkdir(parents=True)
            (static_dir / "in-content.png").write_text("fake")
            (static_dir / "in-layout.svg").write_text("fake")
            (static_dir / "orphan-one.jpg").write_text("fake")
            (static_dir / "orphan-two.webp").write_text("fake")

            content_dir = pathlib.Path(tmpdir) / "content"
            content_dir.mkdir()
            (content_dir / "page.md").write_text("![a](/images/in-content.png)")
            (content_dir / "blob.bin").write_bytes(b"\xff\xfe\x00\x01")

            layouts_dir = pathlib.Path(tmpdir) / "layouts"
            layouts_dir.mkdir()
            (layouts_dir / "base.html").write_text('<img src="/images/in-layout.svg">')

            count = audit_artifacts.audit_static_images(
                static_dir=static_dir,
                search_dirs=(content_dir, layouts_dir),
            )
            assert count == 2


class TestRunBuild(unittest.TestCase):
    """Test run_build function error handling."""

    def test_run_build_failure_exits_with_an_error_code(self) -> None:
        """run_build exits 1 when runner raises CalledProcessError."""

        def failing_runner(*args: list[str], **kwargs: bool) -> Never:
            err = subprocess.CalledProcessError(
                returncode=1,
                cmd=["npm", "run", "build"],
            )
            err.stdout = b"Build stdout message"
            err.stderr = b"Build stderr message"
            raise err

        with pytest.raises(SystemExit) as cm:
            audit_artifacts.run_build(runner=failing_runner)

        assert cm.value.code == 1

    def test_run_build_writes_output_to_stderr(self) -> None:
        """run_build writes stdout/stderr to sys.stderr on error."""
        original_stderr = sys.stderr

        def failing_runner(*args: list[str], **kwargs: bool) -> Never:
            err = subprocess.CalledProcessError(
                returncode=1,
                cmd=["npm", "run", "build"],
            )
            err.stdout = b"Build error output"
            err.stderr = b"Build error details"
            raise err

        try:
            sys.stderr = io.StringIO()
            with contextlib.suppress(SystemExit):
                audit_artifacts.run_build(runner=failing_runner)

            output = sys.stderr.getvalue()
            assert "Build error output" in output
            assert "Build error details" in output
        finally:
            sys.stderr = original_stderr


class TestGetUsedClasses(unittest.TestCase):
    """Test get_used_classes function error handling."""

    def test_get_used_classes_missing_stats_file_exits_2(self) -> None:
        """get_used_classes exits 2 when stats_file does not exist."""
        with pytest.raises(SystemExit) as cm:
            audit_artifacts.get_used_classes("/nonexistent/path/hugo_stats.json")

        assert cm.value.code == 2


class TestAuditSeam(unittest.TestCase):
    """Test artifact audit through explicit AuditConfig and build_runner seam."""

    def _make_fixture(
        self,
        tmpdir: str,
    ) -> tuple[pathlib.Path, audit_artifacts.AuditConfig]:
        root = pathlib.Path(tmpdir)
        content_dir = root / "content" / "recommendations"
        content_dir.mkdir(parents=True)
        static_dir = root / "static" / "images"
        static_dir.mkdir(parents=True)
        layouts_dir = root / "layouts"
        layouts_dir.mkdir()
        css_file = root / "main.css"
        css_file.write_text("")
        stats_file = root / "hugo_stats.json"
        stats_file.write_text(json.dumps({"htmlElements": {"classes": []}}))

        config = audit_artifacts.AuditConfig(
            content_dir=content_dir,
            static_dir=static_dir,
            search_dirs=(root / "content", layouts_dir),
            stats_file=stats_file,
            css_file=css_file,
        )
        return root, config

    def test_main_returns_zero_with_stub_build_runner_when_clean(self) -> None:
        """main returns 0 when all audits are clean and invokes build_runner once."""
        with tempfile.TemporaryDirectory() as tmpdir:
            _, config = self._make_fixture(tmpdir)
            calls = []

            code = audit_artifacts.main(
                [],
                config=config,
                build_runner=lambda: calls.append("built"),
            )
            assert code == 0
            assert calls == ["built"]

    def test_main_returns_one_when_findings_exist(self) -> None:
        """main returns 1 when any audit reports a finding."""
        with tempfile.TemporaryDirectory() as tmpdir:
            root, config = self._make_fixture(tmpdir)
            bundle = root / "content" / "recommendations" / "app"
            bundle.mkdir()
            (bundle / "index.md").write_text("# App")
            (bundle / "unused.png").write_text("fake")

            code = audit_artifacts.main([], config=config, build_runner=lambda: None)
            assert code == 1

    def test_main_fix_removes_orphan_bundle_image(self) -> None:
        """main --fix deletes orphan bundle images."""
        with tempfile.TemporaryDirectory() as tmpdir:
            root, config = self._make_fixture(tmpdir)
            bundle = root / "content" / "recommendations" / "app"
            bundle.mkdir()
            (bundle / "index.md").write_text("# App")
            orphan = bundle / "unused.png"
            orphan.write_text("fake")

            code = audit_artifacts.main(
                ["--fix"],
                config=config,
                build_runner=lambda: None,
            )
            assert code == 1
            assert not orphan.exists()

    def test_main_reports_and_fixes_avif_and_gif_orphans(self) -> None:
        """
        Orphan .avif and .gif images are reported in static/bundle and removed in
        bundles with --fix.
        """
        with tempfile.TemporaryDirectory() as tmpdir:
            root, config = self._make_fixture(tmpdir)
            bundle = root / "content" / "recommendations" / "app"
            bundle.mkdir()
            (bundle / "index.md").write_text("# App")
            orphan_avif = bundle / "unused.avif"
            orphan_gif = bundle / "unused.gif"
            orphan_avif.write_text("fake")
            orphan_gif.write_text("fake")

            static_avif = root / "static" / "images" / "banner.avif"
            static_gif = root / "static" / "images" / "anim.gif"
            static_avif.write_text("fake")
            static_gif.write_text("fake")

            result = audit_artifacts.run_audit(
                config=config,
                fix=False,
                build_runner=lambda: None,
            )
            assert result.bundle_orphans == 2
            assert result.static_orphans == 2

            code = audit_artifacts.main(
                ["--fix"],
                config=config,
                build_runner=lambda: None,
            )
            assert code == 1
            assert not orphan_avif.exists()
            assert not orphan_gif.exists()
            assert static_avif.exists()
            assert static_gif.exists()

    def test_main_exits_2_when_stats_file_missing(self) -> None:
        """main exits 2 when stats_file does not exist."""
        with tempfile.TemporaryDirectory() as tmpdir:
            root, config = self._make_fixture(tmpdir)
            (root / "hugo_stats.json").unlink()

            with pytest.raises(SystemExit) as cm:
                audit_artifacts.main([], config=config, build_runner=lambda: None)
            assert cm.value.code == 2

    def test_main_exits_2_when_content_dir_missing(self) -> None:
        """main exits 2 when content_dir does not exist."""
        with tempfile.TemporaryDirectory() as tmpdir:
            root, config = self._make_fixture(tmpdir)
            (root / "content" / "recommendations").rmdir()

            with pytest.raises(SystemExit) as cm:
                audit_artifacts.main([], config=config, build_runner=lambda: None)
            assert cm.value.code == 2


if __name__ == "__main__":
    unittest.main()
