import pathlib
import shutil
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
TEST_FILE = ROOT / "tests" / "test_run_audits.mjs"


class TestRunAuditsModule(unittest.TestCase):
    def test_node_audit_suite_passes(self):
        result = subprocess.run(
            [shutil.which("node"), "--test", str(TEST_FILE)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            result.returncode,
            0,
            f"node --test failed:\n{result.stdout}\n{result.stderr}",
        )


if __name__ == "__main__":
    unittest.main()
