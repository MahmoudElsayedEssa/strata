import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class CliTest(unittest.TestCase):
    def test_version_prints_name_and_version(self):
        done = subprocess.run([sys.executable, "-m", "strata", "--version"], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertRegex(done.stdout.strip(), r"^strata \d+\.\d+\.\d+$")


if __name__ == "__main__":
    unittest.main()
