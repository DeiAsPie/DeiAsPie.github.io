import pathlib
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


if __name__ == "__main__":
    unittest.main()
