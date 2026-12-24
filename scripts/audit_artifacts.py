#!/usr/bin/env python3
# Copyright (c) 2026 DeiAsPie
import contextlib
import json
import os
import pathlib
import re
import subprocess
import sys
from collections.abc import Callable, Iterator, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass

# Default configuration
CONTENT_DIR = "content/recommendations"
STATIC_DIR = "static/images"
SEARCH_DIRS = ("content", "layouts")
STATS_FILE = "hugo_stats.json"
CSS_FILE = "assets/css/main.css"
IMAGE_EXTS = frozenset({".avif", ".gif", ".jpg", ".jpeg", ".png", ".svg", ".webp"})

# Classes added by JS or Hugo internals that might not be in stats
WHITELIST = frozenset(
    {
        "dark",
        "ui-ready",
        "js-focused",
        "prose",
        "card",
        "is-active",
        "has-submenu",
        "visually-hidden",
    },
)

PathLike = str | os.PathLike[str]


@dataclass(frozen=True)
class AuditConfig:
    """Explicit paths and policy for an artifact audit run."""

    content_dir: PathLike = CONTENT_DIR
    static_dir: PathLike = STATIC_DIR
    search_dirs: Sequence[PathLike] = SEARCH_DIRS
    stats_file: PathLike = STATS_FILE
    css_file: PathLike = CSS_FILE
    image_exts: AbstractSet[str] = IMAGE_EXTS
    whitelist: AbstractSet[str] = WHITELIST


@dataclass(frozen=True)
class AuditResult:
    """Finding counts returned by an artifact audit run."""

    css_unused: int
    bundle_orphans: int
    static_orphans: int

    @property
    def total(self) -> int:
        return self.css_unused + self.bundle_orphans + self.static_orphans


def run_build(runner: Callable[..., object] | None = None) -> None:
    """Triggers a Hugo production build to refresh stats."""
    exec_run = runner or subprocess.run
    try:
        exec_run(["npm", "run", "build"], check=True, capture_output=True)
    except subprocess.CalledProcessError as e:
        if e.stdout:
            sys.stderr.write(e.stdout.decode(errors="replace"))
        if e.stderr:
            sys.stderr.write(e.stderr.decode(errors="replace"))
        sys.exit(1)


def _join(root: str, name: str) -> str:
    """Join like os.path.join, so a printed path keeps the spelling of the root."""
    separator = "" if not root or root.endswith(os.sep) else os.sep
    return f"{root}{separator}{name}"


def _extension(name: str) -> str:
    """The lower-case extension; a name made of leading dots and one word has none."""
    return pathlib.PurePath(name.lstrip(".")).suffix.lower()


def get_used_classes(stats_file: PathLike = STATS_FILE) -> set[str]:
    """Extracts used classes from hugo_stats.json."""
    stats_path = pathlib.Path(stats_file)
    if not stats_path.exists():
        # Without the stats file every class looks unused, which would report
        # the whole stylesheet as dead rather than admit the input is missing.
        sys.stderr.write(f"{stats_file} not found. Run 'npm run build' first.\n")
        sys.exit(2)

    with pathlib.Path(stats_path).open(encoding="utf-8") as f:
        data = json.load(f)

    return set(data.get("htmlElements", {}).get("classes", []))


def audit_css(
    used_classes: set[str],
    css_file: PathLike = CSS_FILE,
    whitelist: AbstractSet[str] = WHITELIST,
) -> int:
    """Checks custom CSS for unused classes."""
    css_path = pathlib.Path(css_file)
    if not css_path.exists():
        return 0

    content = pathlib.Path(css_path).read_text(encoding="utf-8")

    # Comments, url() targets, and quoted strings hold file extensions
    # (main.js, index.html) and content values that look like selectors.
    selectors = re.sub(r"/\*.*?\*/", " ", content, flags=re.DOTALL)
    # Value functions carry dotted paths — url(app.js), theme(colors.slate.500)
    # — that are not selectors. The selector functions are excluded because
    # :not(.foo) and :is(.a, .b) really do contain class names.
    selectors = re.sub(
        r"(?<![\w-])(?!(?:not|is|where|has)\()[a-zA-Z-]+\([^()]*\)",
        " ",
        selectors,
    )
    selectors = re.sub(r"\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'", " ", selectors)

    # A class name cannot start with a digit, which is what rules out decimal
    # fractions such as 1.125rem without needing a lookbehind. A lookbehind
    # here would also reject the second class of a chained `.card.active`.
    found_definitions = re.findall(
        r"\.(-?[_a-zA-Z][\w-]*)(?=[\s,{:.>+~\[)]|$)",
        selectors,
    )

    unused = [
        cls
        for cls in set(found_definitions)
        if cls not in used_classes and cls not in whitelist
    ]

    for cls in sorted(unused):
        sys.stdout.write(f"unused CSS class: {cls}\n")

    return len(unused)


def audit_leaf_bundles(
    *,
    fix: bool = False,
    content_dir: PathLike = CONTENT_DIR,
    image_exts: AbstractSet[str] = IMAGE_EXTS,
) -> int:
    """Checks Leaf Bundles for unreferenced images."""
    content_root = str(content_dir)
    if not pathlib.Path(content_root).is_dir():
        # os.walk on a missing directory yields nothing, which would report a
        # clean tree rather than admit it never looked at one.
        sys.stderr.write(f"{content_dir} not found.\n")
        sys.exit(2)

    total_orphans = 0

    for root, _dirs, files in os.walk(content_root):
        if "index.md" in files:
            index_path = _join(root, "index.md")
            content = pathlib.Path(index_path).read_text(encoding="utf-8")

            bundle_images = [f for f in files if _extension(f) in image_exts]

            for img in bundle_images:
                # Is it a standard 'logo.*' used by the responsive-image partial?
                if img.startswith("logo."):
                    continue

                # Check for other images used in the bundle (e.g. course images)
                # Courses often use the filename directly in frontmatter or layout
                if not re.search(re.escape(img), content):
                    # Special check: some bundles use the folder name as the image
                    # filename (legacy), or a layout pulls the image in
                    # automatically, as the courses layout does.
                    if "courses" in root:
                        continue

                    img_path = _join(root, img)
                    total_orphans += 1
                    if fix:
                        pathlib.Path(img_path).unlink()
                        sys.stdout.write(f"removed orphan image: {img_path}\n")
                    else:
                        sys.stdout.write(f"orphan bundle image: {img_path}\n")

    return total_orphans


def _iter_files(search_dirs: Sequence[PathLike]) -> Iterator[str]:
    """Yields file paths under existing search directories."""
    for search_dir in search_dirs:
        search_root = str(search_dir)
        if not pathlib.Path(search_root).is_dir():
            continue
        for root, _dirs, files in os.walk(search_root):
            for filename in files:
                yield _join(root, filename)


def audit_static_images(
    static_dir: PathLike = STATIC_DIR,
    search_dirs: Sequence[PathLike] = SEARCH_DIRS,
    image_exts: AbstractSet[str] = IMAGE_EXTS,
) -> int:
    """Checks static images for project-wide reachability in a single pass."""
    static_root = str(static_dir)
    if not pathlib.Path(static_root).is_dir():
        return 0

    static_images = [
        entry.name
        for entry in pathlib.Path(static_root).iterdir()
        if _extension(entry.name) in image_exts
    ]
    if not static_images:
        return 0

    remaining = set(static_images)
    for file_path in _iter_files(search_dirs):
        with contextlib.suppress(OSError):
            text = pathlib.Path(file_path).read_text(encoding="utf-8", errors="replace")
            remaining -= {img for img in remaining if img in text}
        if not remaining:
            break

    orphans = sorted(_join(static_root, img) for img in remaining)
    for path in orphans:
        sys.stdout.write(f"orphan static image: {path}\n")

    return len(orphans)


def run_audit(
    config: AuditConfig | None = None,
    *,
    fix: bool = False,
    build_runner: Callable[[], None] | None = None,
) -> AuditResult:
    """Runs the build and all artifact audits against the given configuration."""
    cfg = config or AuditConfig()
    build = build_runner or run_build

    build()
    used = get_used_classes(cfg.stats_file)
    css_count = audit_css(used, css_file=cfg.css_file, whitelist=cfg.whitelist)
    bundle_count = audit_leaf_bundles(
        fix=fix,
        content_dir=cfg.content_dir,
        image_exts=cfg.image_exts,
    )
    static_count = audit_static_images(
        static_dir=cfg.static_dir,
        search_dirs=cfg.search_dirs,
        image_exts=cfg.image_exts,
    )
    return AuditResult(
        css_unused=css_count,
        bundle_orphans=bundle_count,
        static_orphans=static_count,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    config: AuditConfig | None = None,
    build_runner: Callable[[], None] | None = None,
) -> int:
    """CLI entry point for artifact auditing."""
    args = sys.argv[1:] if argv is None else argv
    fix_mode = "--fix" in args
    result = run_audit(config=config, fix=fix_mode, build_runner=build_runner)
    return 1 if result.total > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
