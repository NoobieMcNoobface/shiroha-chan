"""Tests for the packed app."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "tools"))

import build  # noqa: E402


class BuildTest(unittest.TestCase):
    def test_exit_code_tells_whether_it_worked(self):
        with tempfile.TemporaryDirectory() as temp:
            app = build.build(Path(temp) / "app.pyz")
            for arguments, expected in ((["--help"], 0),
                                        (["games", "--steam", str(Path(temp) / "missing")], 1)):
                done = subprocess.run([sys.executable, "-B", str(app)] + arguments,
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                self.assertEqual(done.returncode, expected, done.stdout)


if __name__ == "__main__":
    unittest.main()
