import os
import pathlib
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SETUP = ROOT / "scripts" / "browser_setup.mjs"

RUN_SETUP = (
    f'import("{SETUP.as_uri()}")'
    ".then((m) => m.setUpChromium())"
    ".catch((err) => { console.error(err.message); process.exit(3); })"
)


class TestFailedChromiumInstall(unittest.TestCase):
    def test_failed_install_stops_the_run_and_names_the_cause(self):
        # A fake npx that fails stands in for the installer. Chromium is missing
        # because the browser folder is empty, so no real install runs.
        work = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, work, True)
        fake_bin = work / "bin"
        fake_bin.mkdir()
        fake_npx = fake_bin / "npx"
        fake_npx.write_text("#!/bin/sh\nexit 7\n", encoding="utf-8")
        fake_npx.chmod(fake_npx.stat().st_mode | stat.S_IXUSR)
        env = {key: value for key, value in os.environ.items() if key != "CHROME_PATH"}
        env["PATH"] = f"{fake_bin}{os.pathsep}{env['PATH']}"
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(work / "browsers")
        result = subprocess.run(
            [shutil.which("node"), "--input-type=module", "--eval", RUN_SETUP],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("Chromium install failed", result.stderr)
        self.assertIn("exit 7", result.stderr)


if __name__ == "__main__":
    unittest.main()
