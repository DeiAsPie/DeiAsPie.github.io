import pathlib
import re
import unittest
from collections.abc import Mapping, Sequence
from typing import override

from hugo_site import ROOT, BuildResult, IsolatedSite

# probe-case is spelled with different letter case on two articles: one tag.
# probe-pair is on one article until the second build adds a second.
ARTICLES = {
    "a": ["probe-solo", "probe-pair", "probe-triple", "Probe-Case"],
    "b": ["probe-triple", "probe-case"],
    "c": ["probe-triple"],
}
SECOND_PAIR_ARTICLE = {"d": ["probe-pair"]}


class HugoBuildError(RuntimeError):
    """A fixture build that must pass has failed."""

    def __init__(self, result: BuildResult) -> None:
        super().__init__(f"hugo failed ({result.returncode}): {result.stderr}")


def _build(site: IsolatedSite) -> pathlib.Path:
    """Build the isolated site and return the output folder."""
    result = site.build(extra_args=("--minify",))
    if result.returncode != 0:
        raise HugoBuildError(result)
    return result.destination


def _tag_articles(articles: Mapping[str, Sequence[str]]) -> dict[str, str]:
    """Fixture pages for the given {slug: tags} articles."""
    pages = {}
    for slug, tags in articles.items():
        tag_list = ", ".join(f'"{tag}"' for tag in tags)
        pages[f"recommendations/_test_tag_pages/{slug}"] = (
            f"---\ntitle: Tag Probe {slug}\ndate: 2025-01-01\n"
            f"description: Tag page fixture\ntags: [{tag_list}]\n---\nBody\n"
        )
    return pages


def _article_html(site: pathlib.Path, slug: str) -> str:
    path = site / "recommendations" / "_test_tag_pages" / slug / "index.html"
    return path.read_text(encoding="utf-8")


def _tag_link_count(html: str, tag: str) -> int:
    return len(re.findall(rf'<a [^>]*href="?/tags/{tag}/', html))


class TestTagPages(unittest.TestCase):
    @classmethod
    @override
    def setUpClass(cls) -> None:
        pages = _tag_articles(ARTICLES)
        site = cls.enterClassContext(IsolatedSite(pages=pages, content=("tags",)))
        cls.before = _build(site)
        site.stage(_tag_articles(SECOND_PAIR_ARTICLE))
        cls.after = _build(site)

    def test_live_recommendations_directory_is_untouched(self) -> None:
        """Isolated tag-page builds leave the live recommendations directory alone.

        They never create fixtures in it.
        """
        assert not (ROOT / "content" / "recommendations" / "_test_tag_pages").exists()

    def test_single_use_tag_has_no_page_and_is_a_plain_label(self) -> None:
        """A tag on one article has no page, no link, and no index entry."""
        assert not (self.before / "tags" / "probe-solo").exists()
        html = _article_html(self.before, "a")
        assert "#probe-solo" in html
        assert _tag_link_count(html, "probe-solo") == 0
        tags_index = (self.before / "tags" / "index.html").read_text(encoding="utf-8")
        assert "probe-solo" not in tags_index
        sitemap = (self.before / "sitemap.xml").read_text(encoding="utf-8")
        assert "/tags/probe-solo/" not in sitemap

    def test_second_article_turns_the_tag_into_a_page(self) -> None:
        """Once a second article has the tag, it is a link, a page, and indexed."""
        assert not (self.before / "tags" / "probe-pair").exists()
        assert (self.after / "tags" / "probe-pair" / "index.html").exists()
        for slug in ("a", "d"):
            with self.subTest(slug=slug):
                assert (
                    _tag_link_count(_article_html(self.after, slug), "probe-pair") == 1
                )
        tags_index = (self.after / "tags" / "index.html").read_text(encoding="utf-8")
        assert "/tags/probe-pair/" in tags_index
        sitemap = (self.after / "sitemap.xml").read_text(encoding="utf-8")
        assert "/tags/probe-pair/" in sitemap

    def test_tag_on_three_articles_is_unchanged(self) -> None:
        """The two-article rule does not touch a tag that already has a page."""
        assert (self.before / "tags" / "probe-triple" / "index.html").exists()
        for slug in ("a", "b", "c"):
            with self.subTest(slug=slug):
                assert (
                    _tag_link_count(_article_html(self.before, slug), "probe-triple")
                    == 1
                )

    def test_tag_counts_ignore_letter_case(self) -> None:
        """Probe-Case and probe-case are one tag, so both articles link to its page."""
        assert (self.before / "tags" / "probe-case" / "index.html").exists()
        for slug in ("a", "b"):
            with self.subTest(slug=slug):
                assert (
                    _tag_link_count(_article_html(self.before, slug), "probe-case") == 1
                )


class TestAllSingleUseTags(unittest.TestCase):
    @classmethod
    @override
    def setUpClass(cls) -> None:
        pages = _tag_articles({"a": ["solo-one"], "b": ["solo-two"]})
        site = cls.enterClassContext(IsolatedSite(pages=pages, content=("tags",)))
        cls.site = _build(site)

    def test_tags_index_renders_empty_state(self) -> None:
        """Every tag single-use: /tags/ still exists for the menu link and is empty."""
        assert not (self.site / "tags" / "solo-one").exists()
        tags_index = (self.site / "tags" / "index.html").read_text(encoding="utf-8")
        assert "No terms yet." in tags_index
        assert "/tags/solo-one/" not in tags_index


if __name__ == "__main__":
    unittest.main()
