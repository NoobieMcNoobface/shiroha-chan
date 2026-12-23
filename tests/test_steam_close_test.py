"""Tests for tools/steam_close_test.py, with made-up programs only. No real Steam is touched."""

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
import steam_close_test as tool  # noqa: E402

OLD, NEW = {(10, 1): ("steam", "-silent")}, {(20, 9): ("steam", "no options")}
ASKING = {(15, 5): ("steam.sh", "-shutdown")}


class Clock:
    """Every look takes half a second."""
    now = 0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += 0.5


class FollowTest(unittest.TestCase):
    def follow(self, *looks):
        looks, lines, clock = list(looks), [], Clock()
        with mock.patch.object(tool, "look", lambda root: looks.pop(0) if len(looks) > 1 else looks[0]), \
                mock.patch.object(tool, "origin", lambda number: "from x"), \
                mock.patch.object(tool.time, "monotonic", clock.monotonic), \
                mock.patch.object(tool.time, "sleep", clock.sleep):
            return tool.follow(Path("x"), lines.append), lines

    def test_stays_closed(self):
        result, lines = self.follow(OLD, {**OLD, **ASKING}, OLD, {})
        self.assertEqual(result, "It closed after 1.0 seconds and stayed closed.")
        self.assertIn("started: steam.sh 15 (-shutdown) from x", lines[0])
        self.assertIn("ended:   steam 10 (-silent)", lines[-1])

    def test_started_again(self):
        result, _ = self.follow(OLD, OLD, {}, {}, {}, NEW)
        self.assertIn("started again. There were 1.50 seconds without", result)

    def test_started_again_without_a_gap(self):
        result, _ = self.follow(OLD, OLD, {**OLD, **NEW}, NEW)
        self.assertIn("There was no moment without any Steam.", result)

    def test_does_not_close(self):
        self.assertIn("did not close within 90", self.follow(OLD)[0])


class ProcessTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.proc, self.root, self.programs = Path(temp.name), Path("/home/someone/Steam"), {}
        for patch in (mock.patch.object(tool, "PROC", self.proc),
                      mock.patch.object(os, "readlink", self.readlink)):
            patch.start()
            self.addCleanup(patch.stop)
        self.add(1, "systemd", 0, "/usr/lib/systemd/systemd")
        self.add(5, "bash", 1, "/usr/bin/bash", "bash", "/home/someone/Steam/steam.sh", "-silent")
        self.add(6, "steam", 5, "/home/someone/Steam/steamrt64/steam", "steam", "-silent",
                 "-login", "someone", "secret")
        self.add(7, "steam", 1, "/opt/other/steam", "steam")
        self.add(8, "a (b) c", 1, "/usr/bin/x", "x")

    def add(self, number, name, parent, program, *words):
        folder = self.proc / str(number)
        folder.mkdir()
        (folder / "stat").write_text("%d (%s) S %d %s 900%d 0" % (
            number, name, parent, " ".join("0" * 17), number))
        (folder / "cmdline").write_bytes("\0".join(words).encode() + b"\0")
        (folder / "cgroup").write_text("0::/user.slice/app.slice/app-steam@autostart.service\n")
        self.programs[str(number)] = program

    def readlink(self, path):
        return self.programs[Path(path).parent.name]

    def test_look(self):
        self.assertEqual(tool.look(self.root), {(5, 9005): ("steam.sh", "-silent"),
                                                (6, 9006): ("steam", "-silent -login")})
        self.assertEqual(tool._stat(8), ("a (b) c", 1, 9008))
        self.assertEqual(tool.origin(6), "from bash < systemd, in app-steam@autostart.service")
        self.assertEqual(tool.origin(99), "from ?, in ?")


class StoryTest(unittest.TestCase):
    def run_test(self, *problems, results=("It closed.", "It closed.")):
        calls, lines = [], []
        client = mock.Mock(root=Path("x"))
        client._run.side_effect = lambda command: calls.append(command[-1])
        client.close.side_effect = lambda: calls.append("close")
        with mock.patch.object(tool, "ready", side_effect=problems), \
                mock.patch.object(tool, "describe"), mock.patch.object(tool, "logs"), \
                mock.patch.object(tool, "follow", side_effect=results):
            tool.test(client, lines.append)
        return calls, "\n".join(lines)

    def test_both_ways(self):
        self.assertEqual(self.run_test("", "")[0], ["-shutdown", "close"])

    def test_the_second_way_only_if_steam_is_open(self):
        self.assertEqual(self.run_test("", "Steam is not open.")[0], ["-shutdown"])

    def test_nothing_while_a_game_is_running(self):
        calls, text = self.run_test("Blue Novel is running.")
        self.assertEqual(calls, [])
        self.assertIn("not done. Blue Novel is running.", text)

    def test_names_are_hidden(self):
        with mock.patch.object(tool.Path, "home", return_value=Path("/home/someone")):
            self.assertEqual(tool.redact("/home/someone/x userdata/123/y 76561197960287930 [U:1:22202]"),
                             "/home/<user>/x userdata/<account>/y <account> <account>"
                             if os.name == "nt" else "~/x userdata/<account>/y <account> <account>")

    def test_preview_does_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            app = build.build_tool("steam-close-test", Path(temp) / "steam-close-test.pyz")
            done = subprocess.run([sys.executable, "-B", str(app)], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=60)
            self.assertEqual(done.returncode, 0)
            self.assertIn(b"Nothing was done.", done.stdout)


if __name__ == "__main__":
    unittest.main()
