"""Tests for tools/steam_check.py, with mock Steam folders and made-up programs only."""

import contextlib
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tools"))

import build  # noqa: E402
import steam_check  # noqa: E402
from shiroha import processes, shortcuts, steamclient  # noqa: E402

opened, recording = [], False


def audit(event, args):
    if recording and event == "open":
        opened.append((str(args[0]), args[1]))


sys.addaudithook(audit)


def contents(folder):
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in Path(folder).rglob("*") if p.is_file()}


class Client(steamclient.Client):
    """Tells a story, one part at each look at it. It may not be closed or started."""
    story = ()

    def __init__(self, root):
        super().__init__(root, False)
        self.looks = 0

    def is_open(self):
        self.looks += 1
        return self.looks not in (3, 4)

    def game_mode(self):
        return self.looks > 4

    def _run(self, command):
        raise AssertionError("Steam was touched")


class SteamCheckTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(os.path.realpath(temp.name)) / "someone"
        self.root, self.proc = self.home / ".local/share/Steam", self.home.parent / "proc"
        config = self.root / "userdata/123456/config"
        config.mkdir(parents=True)
        game = shortcuts.make("Blue Novel", "/games/blue.exe", 0x80000001, False)
        (config / "shortcuts.vdf").write_bytes(shortcuts.add(b"", game, False))
        for name in ("config/config.vdf", "userdata/123456/config/localconfig.vdf", "steam.sh",
                     "steamapps/libraryfolders.vdf"):
            (self.root / name).parent.mkdir(exist_ok=True)
            (self.root / name).write_text("" if name.startswith("steamapps") else "SECRET")
        self.programs = {}
        self.proc.mkdir()
        for patch in (mock.patch.object(steam_check, "PROC", self.proc),
                      mock.patch.object(steam_check.Path, "home", return_value=self.home),
                      mock.patch.object(os, "readlink", self.readlink),
                      mock.patch.object(processes, "list_programs", lambda: processes.Programs()),
                      mock.patch.object(steamclient, "_linux_numbers", return_value={10}),
                      mock.patch.object(steam_check.deck, "_run", return_value=(0, "active\n77"))):
            patch.start()
            self.addCleanup(patch.stop)

    def program(self, number, name, place):
        folder = self.proc / str(number)
        folder.mkdir()
        (folder / "comm").write_text(name + "\n")
        (folder / "cgroup").write_text("0::/user.slice/app.slice/steam-launcher.service\n")
        self.programs[str(number)] = place

    def readlink(self, path):
        place = self.programs.get(Path(path).parent.name)
        if place is None:
            raise PermissionError
        return str(place)

    def test_names_are_found_even_if_the_place_is_hidden(self):
        self.program(10, "steam", self.root / "ubuntu12_32/steam")
        self.program(11, "steamwebhelper", self.root / "ubuntu12_64/steamwebhelper")
        self.program(12, "gamescope-wl", None)
        (self.proc / "13").mkdir()  # ended just now
        (self.proc / "version").mkdir()
        named = steam_check.programs_named
        self.assertEqual(named("steam", self.root), "steam (ubuntu12_32/steam in Steam's folder)")
        self.assertEqual(named("gamescope", self.root),
                         "gamescope-wl (place can't be read: PermissionError)")
        self.assertEqual(named("other", self.root), "none")
        self.assertEqual(steam_check.steam_unit(self.root), "steam-launcher.service")

    def watch(self, client, seconds=2.5):
        with mock.patch.multiple(steam_check, QUICK=0.2, SLOW=0.5):
            with mock.patch.object(steam_check, "MINUTES", seconds / 60), \
                    mock.patch.object(steamclient, "Client", lambda root, windows: client), \
                    mock.patch.object(steam_check.watch, "__defaults__", (seconds / 60,)):
                steam_check.run_watch(self.root)
        return (self.home / "steam-check.txt").read_text("utf-8")

    def test_only_changes_are_noted_and_only_the_log_is_written(self):
        global recording
        self.program(10, "steam", self.root / "ubuntu12_32/steam")
        before, recording = contents(self.home), True
        try:
            text = self.watch(Client(self.root))
        finally:
            recording = False
        self.assertEqual([line.rpartition(" ")[2] for line in text.splitlines()
                          if "Steam is open:" in line], ["yes", "no", "yes"])
        self.assertEqual([line.rpartition(" ")[2] for line in text.splitlines()
                          if "Game Mode:" in line], ["no", "yes"])
        for part in ("1, with this many games added by hand: 1", "1 games in 1 library folders",
                     "Reason not to close Steam: none", "Helper: active 77", "The check is over."):
            self.assertIn(part, text)
        for secret in ("SECRET", "123456", "someone", "PROBLEM"):
            self.assertNotIn(secret, text)

        after = contents(self.home)
        after.pop(str(self.home / "steam-check.txt"))
        self.assertEqual(after, before)
        self.assertTrue(opened)
        for path, mode in opened:
            self.assertNotIn(os.path.basename(path), ("config.vdf", "localconfig.vdf"))
            if mode and set(str(mode)) & set("wax+"):
                self.assertEqual(os.path.basename(path), "steam-check.txt")

    def test_a_problem_does_not_end_the_check(self):
        client = Client(self.root)
        with mock.patch.object(client, "busy", side_effect=OSError(
                "no %s/userdata/123456/x" % self.home)):
            text = self.watch(client, 0.6)
        self.assertIn("Reason not to close Steam: PROBLEM: OSError: no ~/userdata/<account>/x", text)
        self.assertIn("The check is over.", text)

    def test_a_file_of_the_user_is_left_alone(self):
        mine = self.home / "steam-check.txt"
        mine.write_text("my notes")
        with self.assertRaises(SystemExit):
            steam_check.run_watch(self.root)
        self.assertEqual(mine.read_text(), "my notes")
        self.assertEqual(steam_check.show_text(), "Nothing was noted down yet.")

    def test_start(self):
        calls, output = [], io.StringIO()

        def run(arguments):
            calls.append([str(a) for a in arguments])
            if arguments[0] == "systemd-run":
                (self.home / "steam-check.txt").write_text(steam_check.TITLE + "\nHelper: active\n")
                return 0, ""
            return (0 if len(calls) > 1 else 3), ""

        with mock.patch.object(steam_check.deck, "_run", run), contextlib.redirect_stdout(output):
            steam_check.start("/home/someone/steam-check.pyz")
        self.assertIn("The check is running.", output.getvalue())
        self.assertEqual(calls[1][-2:], ["/home/someone/steam-check.pyz", "watch"])
        self.assertFalse([c for c in calls if any("shutdown" in word for word in c)])

    def test_packed(self):
        app = build.build_tool("steam-check", self.home.parent / "steam-check.pyz")
        surroundings = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home))
        for words, code, text in ((["show"], 0, "Nothing was noted down yet."), ([], 1, "start")):
            done = subprocess.run([sys.executable, "-B", str(app), *words], env=surroundings,
                                  cwd=self.home.parent, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=60)
            self.assertEqual(done.returncode, code)
            self.assertIn(text, done.stdout.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main()
