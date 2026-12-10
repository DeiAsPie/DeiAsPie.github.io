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


def test_built_pages_include_referrer_meta_tag():
    """Built HTML pages include the static strict-origin-when-cross-origin referrer policy."""
    site = hugo_site.copy_site()
    work = pathlib.Path(tempfile.mkdtemp())
    try:
        result, destination = hugo_site.build_site(site, work, "")
        assert result.returncode == 0, f"hugo failed: {result.stderr}"
        html = (destination / "index.html").read_text(encoding="utf-8")
        pattern = r'<meta\b[^>]*name=["\']?referrer["\']?[^>]*content=["\']?strict-origin-when-cross-origin["\']?'
        assert re.search(pattern, html) is not None, "Missing referrer meta tag in built index.html"
    finally:
        shutil.rmtree(site, ignore_errors=True)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
