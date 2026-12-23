"""Tests for starting at login. The real list of startup programs is never touched."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import __main__ as cli  # noqa: E402
from shiroha import links, startup  # noqa: E402
from shiroha.linking import LinkError  # noqa: E402
from test_notes import TempTest  # noqa: E402


class FakeRegistry:
    def __init__(self):
        self.value, self.broken = "", False

    def __call__(self, method, value=""):
        if method == "SetStringValue" and not self.broken:
            self.value = value
        elif method == "DeleteValue":
            self.value = ""
        return self.value


class StartupTest(TempTest):
    def setUp(self):
        super().setUp()
        self.registry = FakeRegistry()
        patch = mock.patch.object(startup, "_registry", self.registry)
        patch.start()
        self.addCleanup(patch.stop)

    def test_on_and_off(self):
        self.assertEqual(startup.state(self.base), startup.OFF)
        startup.disable()
        startup.enable(self.base)
        self.assertEqual(startup.state(self.base), startup.ON)
        app = next((self.base / "app").iterdir())
        self.assertTrue(self.registry.value.endswith('"%s" tray' % app))

        with mock.patch.object(startup, "modules", return_value={"shiroha/x.py": b"newer"}):
            self.assertEqual(startup.state(self.base), startup.OLD)
            startup.enable(self.base)
            self.assertEqual(startup.state(self.base), startup.ON)
        self.assertTrue(app.is_file())  # it may still be running
        startup.disable()
        self.assertEqual(startup.state(self.base), startup.OFF)

    def test_old_builds_are_removed(self):
        (self.base / "app").mkdir()
        other = self.base / "app/shiroha-notes.txt"
        other.write_text("mine")
        for number in range(5):
            with mock.patch.object(startup, "modules", return_value={"shiroha/x.py": b"%d" % number}):
                startup.enable(self.base)
                apps = sorted((self.base / "app").glob("*.pyz"), key=lambda path: path.stat().st_mtime_ns)
                self.assertEqual(startup.state(self.base), startup.ON)
                os.utime(startup._app(self.base, startup.modules()), (1000 + number,) * 2)
        self.assertEqual(len(apps), 3)  # this one, and two that may still be running
        self.assertTrue(other.exists())

    def test_the_setup_keeps_what_was_chosen_in_the_app(self):
        text = (PROJECT / "tools/setup.iss").read_text("utf-8")
        self.assertIn("\nUsePreviousTasks=no\n", text)
        self.assertIn("'%s'" % startup._KEY, text)
        self.assertIn("'%s'" % startup._NAME, text)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_the_setup_program_leaves_another_copy_alone(self):
        def run(when):
            return cli.main(["login", when, "--state", str(self.base)])

        self.assertEqual(run("on"), 0)
        self.assertEqual(startup.state(self.base), startup.ON)
        self.registry.value = self.registry.value.upper()  # Windows doesn't care about the case
        self.assertEqual(run("off"), 0)
        self.assertEqual(self.registry.value, "")
        self.assertEqual(run("off"), 0)
        self.registry.value = other = r'"D:\another\pythonw.exe" "D:\app\shiroha.pyz" tray'
        self.assertEqual(run("off"), 0)
        self.assertEqual(self.registry.value, other)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_the_setup_program_sees_that_it_runs(self):
        import ctypes
        name = "Shiroha-chan-test-%d" % id(self)
        with mock.patch.object(startup, "RUNNING", name):
            self.assertFalse(ctypes.windll.kernel32.OpenMutexW(0x100000, False, name))
            startup.mark_running()
            found = ctypes.windll.kernel32.OpenMutexW(0x100000, False, name)
        self.assertTrue(found)
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(found))
        self.assertIn('#define Mutex "%s"\n' % startup.RUNNING, (PROJECT / "tools/setup.iss").read_text("utf-8"))

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_a_restriction_on_links_is_noticed(self):
        self.assertFalse(startup.refuses_links())
        (self.base / "saves").mkdir()
        links.make_link(self.base / "link", self.base / "saves")
        code = "import ctypes, os, subprocess, sys; sys.path.insert(0, sys.argv[1]); from shiroha import startup; " \
               "flags = ctypes.c_uint32(1); " \
               "done = ctypes.windll.kernel32.SetProcessMitigationPolicy(16, ctypes.byref(flags), 4); " \
               "again = [sys.executable, '-B', '-c', 'import sys; sys.path.insert(0, sys.argv[1]); " \
               "from shiroha import startup; print(startup.refuses_links())', sys.argv[1]]; " \
               "print(done, startup.refuses_links(), os.path.isdir(sys.argv[2]), flush=True); subprocess.run(again)"
        done = subprocess.run([sys.executable, "-B", "-c", code, str(PROJECT), str(self.base / "link")],
                              stdout=subprocess.PIPE, text=True, timeout=60).stdout.split()
        if done[:1] == ["0"]:
            self.skipTest("this version of Windows does not have it")
        self.assertEqual(done, ["1", "True", "False", "True"])  # a program that it starts has it too

    def test_the_setup_does_not_pass_it_on(self):
        self.assertIn("\nRedirectionGuard=no\n", (PROJECT / "tools/setup.iss").read_text("utf-8"))

    def test_the_window_does_not_open_with_it(self):
        with mock.patch.object(startup, "refuses_links", return_value=True), \
                mock.patch("shiroha.tray.run") as run, \
                mock.patch("shiroha.chooser.say_problem") as said:
            self.assertEqual(cli.main(["tray", "--state", str(self.base)]), 1)
        self.assertFalse(run.called)
        self.assertIn("Start menu", said.call_args[0][1])

    def test_refused_by_windows(self):
        self.registry.broken = True
        with self.assertRaises(LinkError):
            startup.enable(self.base)

    def test_the_copy_is_a_whole_app(self):
        startup.enable(self.base)
        app = next((self.base / "app").iterdir())
        done = subprocess.run([sys.executable, "-B", str(app), "--help"], stdout=subprocess.PIPE)
        self.assertEqual(done.returncode, 0)
        # The copy knows that it is the same build.
        code = "import sys; sys.path.insert(0, sys.argv[1]); from shiroha import startup; " \
               "print(startup._app('x', startup.modules()).name)"
        done = subprocess.run([sys.executable, "-B", "-c", code, str(app)], stdout=subprocess.PIPE,
                              cwd=self.base)
        self.assertEqual(done.stdout.decode().strip(), app.name)


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class RegistryTest(unittest.TestCase):
    def test_reading(self):
        """Reads one harmless text that every Windows user has."""
        self.assertIn("Temp", startup._registry("GetStringValue", key="Environment", name="TEMP"))
        self.assertEqual(startup._registry("GetStringValue", key="Environment", name="no such"), "")


if __name__ == "__main__":
    unittest.main()
