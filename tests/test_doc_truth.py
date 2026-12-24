import pathlib
import re
import tomllib
import unittest
from typing import override

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestDocTruth(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.readme_text = (ROOT / "README.md").read_text(encoding="utf-8")
        self.hugo_toml_text = (ROOT / "hugo.toml").read_text(encoding="utf-8")
        self.responsive_image_text = (
            ROOT / "layouts" / "partials" / "responsive-image.html"
        ).read_text(encoding="utf-8")
        self.ci_workflow_text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8",
        )

    def test_goldmark_unsafe_parity(self) -> None:
        """Assert hugo.toml configures unsafe = false.

        README.md must document it accurately.
        """
        assert "unsafe = false" in self.hugo_toml_text, (
            "hugo.toml must configure unsafe = false for Goldmark renderer"
        )
        assert "unsafe = false" in self.readme_text, (
            "README.md must document Goldmark configured with unsafe = false"
        )
        assert "unsafe = true" not in self.readme_text, (
            "README.md must not state Goldmark is configured with unsafe = true"
        )

    def test_image_format_parity(self) -> None:
        """Assert responsive-image.html generates AVIF and WebP.

        README.md must document AVIF/WebP.
        """
        assert "image/avif" in self.responsive_image_text, (
            "layouts/partials/responsive-image.html must generate AVIF"
        )
        assert "image/webp" in self.responsive_image_text, (
            "layouts/partials/responsive-image.html must generate WebP"
        )
        assert "AVIF/WebP" in self.readme_text, (
            "README.md must document AVIF/WebP image generation"
        )

    def test_audit_ci_parity(self) -> None:
        """Assert README.md documents that scripts/run_audits.mjs runs in CI."""
        assert "scripts/run_audits.mjs" in self.ci_workflow_text, (
            ".github/workflows/ci.yml must execute scripts/run_audits.mjs"
        )
        heading = "### On every push and pull request (`.github/workflows/ci.yml`)"
        assert heading in self.readme_text, (
            f"README.md must contain heading '{heading}'"
        )
        ci_tail = self.readme_text.split(heading)[1]
        ci_section = re.split(r"(?m)^#{1,3}\s+", ci_tail)[0]
        assert "scripts/run_audits.mjs" in ci_section, (
            "README.md CI section must document audit execution "
            "via scripts/run_audits.mjs"
        )

    def test_readme_title_matches_site_title(self) -> None:
        """Assert the README H1 is the site title from hugo.toml."""
        site_title = tomllib.loads(self.hugo_toml_text)["title"]
        first_line = self.readme_text.splitlines()[0]
        assert first_line == f"# {site_title}", (
            "README.md H1 must equal the title in hugo.toml"
        )

    def test_removed_claims_stay_removed(self) -> None:
        """Assert README.md does not repeat claims the site does not meet."""
        removed_claims = [
            "Yet Another Educational Resource",
            "Dark mode is the default",
            "WCAG 2.2",
            "noindex",
            "report-only",
            "report-uri",
            "prefetch-nav",
            "`Article` (every page)",
        ]
        for claim in removed_claims:
            with self.subTest(claim=claim):
                assert claim not in self.readme_text

    def test_readme_has_no_known_gaps_heading(self) -> None:
        """Assert README.md does not replace deleted claims with a gaps list."""
        gap_heading = re.search(
            r"(?mi)^#{1,6}\s+.*(known gaps|limitations)",
            self.readme_text,
        )
        assert gap_heading is None, "README.md must not list known gaps"


if __name__ == "__main__":
    unittest.main()
