"""Tests for the script that shows which games Steam says are running. Made-up data only."""

import contextlib
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import running_check  # noqa: E402


class Registry(types.ModuleType):
    """Has no function that could change anything."""
    HKEY_CURRENT_USER = "user"

    def __init__(self, apps):
        super().__init__("winreg")
        self.apps = apps

    @contextlib.contextmanager
    def OpenKey(self, key, name):
        if self.apps is None:
            raise FileNotFoundError(2, "not there")
        yield self.apps if key == "user" else key[name]

    def QueryInfoKey(self, key):
        return len(key), 0, 0

    def EnumKey(self, key, number):
        return list(key)[number]

    def QueryValueEx(self, key, name):
        if name not in key:
            raise FileNotFoundError(2, "not there")
        return key[name], 4


class RunningCheckTest(unittest.TestCase):
    def test_windows(self):
        apps = {"100": {"Running": 1}, "200": {"Running": 0}, "300": {"Installed": 1}}
        with mock.patch.dict(sys.modules, winreg=Registry(apps)):
            self.assertEqual(running_check.on_windows(), {"100"})

    def test_deck(self):
        with tempfile.TemporaryDirectory() as proc:
            for number, words in (("10", ["reaper", "SteamLaunch", "AppId=100", "--", "bash", "x"]),
                                  ("11", ["grep", "AppId=200"]), ("12", []), ("self", ["x"])):
                (Path(proc) / number).mkdir()
                (Path(proc) / number / "cmdline").write_bytes("\0".join(words).encode() + b"\0")
            (Path(proc) / "13").mkdir()  # ended just now
            self.assertEqual(running_check.on_the_deck(proc), {"100"})

    def show(self, *looks):
        said = io.StringIO()
        name = "on_windows" if sys.platform == "win32" else "on_the_deck"
        with mock.patch.object(running_check, name, side_effect=looks), \
                mock.patch.object(running_check.time, "sleep"), contextlib.redirect_stdout(said):
            running_check.main()
        return said.getvalue().splitlines()[1:]

    def test_only_changes_are_shown(self):
        lines = self.show(set(), set(), {"100"}, {"100"}, set(), KeyboardInterrupt)
        self.assertEqual([line.rpartition(": ")[2] for line in lines],
                         ["nothing", "100", "nothing", "Stopped. Nothing was changed."])

    def test_no_marks(self):
        self.assertIn("not found", self.show(FileNotFoundError(2, "not there"))[0])


if __name__ == "__main__":
    unittest.main()
