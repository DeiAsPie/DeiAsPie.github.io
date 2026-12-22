"""Shared setup for the Hugo site tests: a copy of the site, a local feed server, and one Hugo build."""

import dataclasses
import http.server
import os
import pathlib
import shutil
import subprocess
import tempfile
import threading
import tomllib
import unittest
from collections.abc import Mapping, Sequence

ROOT = pathlib.Path(__file__).resolve().parents[1]
FEED_SETTING = "HUGO_ODYSEE_FEED_BASE"
LIVE_FEED_BASE = tomllib.loads((ROOT / "hugo.toml").read_text(encoding="utf-8"))["params"]["odysee"]["feedBase"]
HANDLE = "@DeiAsPie:1"


def feed_test_config(timeout=None, feed_base=None):
    # Hugo checks every remote URL against security.http.urls. The test config
    # allows only the local fixture server, so no test reaches Odysee.
    lines = []
    if timeout:
        lines.append(f"timeout = '{timeout}'")
    lines += [
        "[security.http]",
        "  methods = ['GET', 'HEAD']",
        r"  urls = ['^http://127\.0\.0\.1:\d+/.*$']",
        "[params.odysee]",
        f"  channels = ['{HANDLE}']",
    ]
    if feed_base:
        lines.append(f"  feedBase = '{feed_base}'")
    return "\n".join(lines) + "\n"


def start_server(handler):
    """Serve handler on a free local port in a background thread."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def stop_server(server):
    server.shutdown()
    server.server_close()


# The only parts of the repo that a Hugo build reads. Local tool state
# (.claude, .mcp.json) is not in this list, so it never reaches a test site.
# NOTE: add a new Hugo input folder (for example data or i18n) to SITE_PARTS.
SITE_PARTS = ("hugo.toml", "archetypes", "assets", "layouts", "static")


def _copy_entry(source, dest):
    """Copy a file or directory tree from source to dest."""
    if source.is_dir():
        shutil.copytree(source, dest)
    elif source.is_file():
        shutil.copy(source, dest)


def _fill_site(site, content_dirs=()):
    """Fill site with the site parts of ROOT, one empty content page, and any requested content dirs."""
    site.mkdir(parents=True, exist_ok=True)
    for name in SITE_PARTS:
        _copy_entry(ROOT / name, site / name)
    (site / "content").mkdir()
    shutil.copy(ROOT / "content" / "_index.md", site / "content" / "_index.md")
    for name in content_dirs:
        _copy_entry(ROOT / "content" / name, site / "content" / name)


def copy_site(content_dirs=()):
    """A copy of the site parts of ROOT with one empty content page and any requested content dirs."""
    site = pathlib.Path(tempfile.mkdtemp())
    try:
        _fill_site(site, content_dirs)
    except BaseException:
        shutil.rmtree(site, ignore_errors=True)
        raise
    return site


def stage_article(site, relative_dir, content):
    """Write an index.md fixture under site/content/<relative_dir>/index.md."""
    article_dir = site / "content" / relative_dir
    article_dir.mkdir(parents=True, exist_ok=True)
    (article_dir / "index.md").write_text(content, encoding="utf-8")


def copy_fast_checks_site():
    """Copy the site plus package.json, scripts, and a node_modules link for fast-checks runs."""
    site = copy_site()
    try:
        shutil.copy(ROOT / "package.json", site / "package.json")
        shutil.copytree(ROOT / "scripts", site / "scripts")
        node_modules = ROOT / "node_modules"
        if node_modules.exists():
            (site / "node_modules").symlink_to(node_modules)
    except BaseException:
        shutil.rmtree(site, ignore_errors=True)
        raise
    return site


def build_site(site, work, config_text="", env_extra=None, extra_args=(), cache_dir=None):
    """Build site into work/public with a test config. Returns (CompletedProcess, destination)."""
    config = work / "feed-test.toml"
    config.write_text(config_text, encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key != FEED_SETTING}
    env["HUGO_CACHEDIR"] = str(cache_dir or work / "cache")
    env.update(env_extra or {})
    destination = work / "public"
    result = subprocess.run(
        [
            "hugo", "-s", str(site), "-d", str(destination),
            "--config", f"{site / 'hugo.toml'},{config}",
            *extra_args,
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return result, destination


@dataclasses.dataclass(frozen=True)
class Page:
    """A fixture page: the text of its index.md and the extra files of its bundle.

    files maps a file name to its bytes, or to the path of a file to copy.
    """

    text: str
    files: Mapping[str, bytes | pathlib.Path] = dataclasses.field(default_factory=dict)


@dataclasses.dataclass(frozen=True)
class BuildResult:
    """Outcome of one build of an isolated site."""

    returncode: int
    stdout: str
    stderr: str
    destination: pathlib.Path

    def page(self, site_path: str) -> str:
        """Text of the rendered page at site_path. The empty path is the homepage."""
        return (self.destination / site_path.strip("/") / "index.html").read_text(encoding="utf-8")


class IsolatedSite:
    """An isolated copy of the site for build tests. The real content and output folders are never touched.

    pages maps a site path (for example "recommendations/sample") to the text of its index.md, or to a Page.
    content names real content to include, relative to the content folder (for example "tags").
    tooling adds the package manifest, the scripts and a node_modules link, for runs of the fast checks runner.
    Use as a context manager, or call close() when done.
    """

    def __init__(
        self,
        pages: Mapping[str, str | Page] | None = None,
        content: Sequence[str] = (),
        tooling: bool = False,
    ) -> None:
        self.root = pathlib.Path(tempfile.mkdtemp())
        self.path = self.root / "site"
        self._builds = 0
        try:
            _fill_site(self.path)
            for name in content:
                source = ROOT / "content" / name
                if not source.exists():
                    raise FileNotFoundError(f"no real content at {source}")
                target = self.path / "content" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                _copy_entry(source, target)
            if tooling:
                shutil.copy(ROOT / "package.json", self.path / "package.json")
                shutil.copytree(ROOT / "scripts", self.path / "scripts")
                if (ROOT / "node_modules").exists():
                    (self.path / "node_modules").symlink_to(ROOT / "node_modules")
            self.stage(pages or {})
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        self.close()

    def close(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def stage(self, pages: Mapping[str, str | Page]) -> None:
        """Write each fixture page into the site copy. A page at the same site path is replaced."""
        for site_path, entry in pages.items():
            page = Page(entry) if isinstance(entry, str) else entry
            relative_dir = site_path.strip("/")
            stage_article(self.path, relative_dir, page.text)
            for name, source in page.files.items():
                target = self.path / "content" / relative_dir / name
                if isinstance(source, bytes):
                    target.write_bytes(source)
                else:
                    shutil.copy(source, target)

    def build(
        self,
        config_text: str = "",
        env_extra: Mapping[str, str] | None = None,
        extra_args: Sequence[str] = (),
        shared_cache: bool = False,
    ) -> BuildResult:
        """Build the site copy into a new output folder. Returns a BuildResult, also for a failed build.

        Each build has a new Hugo cache. Builds with shared_cache use one cache for this site.
        """
        self._builds += 1
        work = self.root / f"work-{self._builds}"
        work.mkdir()
        cache_dir = self.root / "shared-cache" if shared_cache else None
        result, destination = build_site(self.path, work, config_text, env_extra, extra_args, cache_dir)
        return BuildResult(result.returncode, result.stdout, result.stderr, destination)


class FeedSiteTestCase(unittest.TestCase):
    """Base class: one local feed server and one site copy for all tests of a class.

    A subclass sets handler to the request handler class of the server.
    """

    handler = None

    @classmethod
    def setUpClass(cls):
        cls.server = start_server(cls.handler)
        cls.addClassCleanup(stop_server, cls.server)
        cls.feed_base = f"http://127.0.0.1:{cls.server.server_address[1]}/rss/%s"
        cls.site = cls.enterClassContext(IsolatedSite())

    def build_in_new_work_dir(self, config_text, env_extra=None, site=None):
        """Build the site copy (or site, when given) with a new output folder and a new cache. Returns (BuildResult, destination)."""
        result = (self.site if site is None else site).build(config_text, env_extra)
        return result, result.destination
