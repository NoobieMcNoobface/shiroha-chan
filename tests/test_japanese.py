"""Tests for starting games through Locale Emulator on Windows.

Mock folders and made-up programs only. The real Locale Emulator is never looked for or started.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from shiroha import japanese, launch, shortcuts  # noqa: E402
from shiroha.linking import LinkError  # noqa: E402

WINDOWS = sys.platform == "win32"
# The script that works today, as in the design document
OLD_SCRIPT = ("@echo off\r\npowershell -NoProfile -Command \"$d='%%~dp0'; & '%s' -run ($d+'%%~1');"
              " while($true){ break }\"")
OLD_PROFILE = """<?xml version="1.0" encoding="utf-8"?>
<LEConfig>
  <Profiles>
    <Profile Name="eden_pm_dl.exe.le.config" Guid="83f14560-8db4-4528-83dc-5c3f5240ef46" MainMenu="false">
      <Parameter></Parameter>
      <Location>ja-JP</Location>
      <Timezone>Tokyo Standard Time</Timezone>
      <RunAsAdmin>false</RunAsAdmin>
      <RedirectRegistry>true</RedirectRegistry>
      <IsAdvancedRedirection>false</IsAdvancedRedirection>
      <RunWithSuspend>false</RunWithSuspend>
    </Profile>
  </Profiles>
</LEConfig>"""


class Folders(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(os.path.realpath(folder.name))
        self.program = self.base / "Locale Emulator/LEProc.exe"
        self.program.parent.mkdir()
        self.program.touch()
        self.exe = self.game("Blue Novel", "blue.exe")

    def game(self, folder, name):
        exe = self.base / folder / name
        exe.parent.mkdir(exist_ok=True)
        exe.touch()
        return exe

    def there(self):
        return sorted(place.name for place in self.exe.parent.iterdir())


class FormTest(unittest.TestCase):
    def test_same_form_as_the_working_examples(self):
        for folder, exe in (("D:\\Games\\Da Capo I", "DCPCDL.exe"),
                            ("D:\\Games\\紅血の紋章", "シュヴァルツェスマーケンA.exe")):
            made = shortcuts.make("x", folder + "\\" + exe, 0x80000001, True, True)
            self.assertEqual((made.exe, made.start_in, made.options), (
                '"%s\\steam-launch.bat"' % folder, folder + "\\", exe))
            found = launch.resolve(made.exe, made.start_in, made.options)
            self.assertEqual((found.exe, found.folder, found.how), (folder + "\\" + exe, folder, "script"))

    def test_odd_names_get_quotes(self):
        for name in ("Blue Novel.exe", "a&b.exe", "it's.exe", "a(1).exe"):
            made = shortcuts.make("x", "D:\\Games\\" + name, 0x80000001, True, True)
            self.assertEqual(made.options, '"%s"' % name)
            self.assertEqual(launch.resolve(made.exe, made.start_in, made.options).exe, "D:\\Games\\" + name)

    def test_profile_is_like_the_one_of_locale_emulator(self):
        made = japanese.profile("eden_pm_dl.exe", "83f14560-8db4-4528-83dc-5c3f5240ef46")
        self.assertEqual(made, b"\xef\xbb\xbf" + OLD_PROFILE.replace("\n", "\r\n").encode())
        one, two = (ET.fromstring(japanese.profile("a&'b<青\".exe")).find("Profiles/Profile") for _ in "ab")
        self.assertEqual(one.get("Name"), "a&'b<青\".exe.le.config")
        self.assertNotEqual(one.get("Guid"), two.get("Guid"))

    def test_script(self):
        made = japanese.script("C:\\LocaleEmulator\\LEProc.exe")
        # The one that works today, byte for byte. Don't change it: Steam's counting depends on it.
        self.assertEqual((len(made), hashlib.sha256(made).hexdigest()), (549,
                         "0a007e9b13d80cb9a7e76239e0ed6511d64bd921954b123993f0bbad68ba1fa4"))
        made = japanese.script("C:\\100% 青\\LEProc.exe").decode("utf-8")
        self.assertTrue(made.startswith("@echo off\r\nchcp 65001 >nul\r\n"))
        self.assertIn("C:\\100%% 青\\LEProc.exe", made)


class FindTest(Folders):
    @unittest.skipUnless(WINDOWS, "these are paths of Windows")
    def test_in_scripts(self):
        old, new = self.base / "Old/steam-launch.bat", self.base / "New/steam-launch.bat"
        for place in old, new:
            place.parent.mkdir()
        old.write_bytes((OLD_SCRIPT % "C:\\nowhere at all\\LEProc.exe").encode())
        new.write_bytes(japanese.script(self.program))
        targets = ['"D:\\Games\\a.exe"', '"%s"' % (self.base / "gone.bat"), '"%s"' % old, ""]
        self.assertEqual(japanese.in_scripts(targets), "")
        self.assertEqual(japanese.in_scripts(targets + ['"%s"' % new]), str(self.program))
        self.assertEqual(japanese.in_scripts(['"%s" -run "D:\\a.exe"' % self.program]), str(self.program))

    @unittest.skipUnless(WINDOWS, "only Windows has a registry")
    def test_in_registry(self):
        import winreg
        beside = self.program.with_name("LEContextMenuHandler.DLL")
        with mock.patch.object(winreg, "OpenKey"), \
                mock.patch.object(winreg, "QueryValueEx", return_value=(beside.as_uri(), 1)):
            self.assertEqual(japanese.in_registry(), str(self.program))
            self.program.unlink()
            self.assertEqual(japanese.in_registry(), "")
        with mock.patch.object(winreg, "OpenKey", side_effect=FileNotFoundError):
            self.assertEqual(japanese.in_registry(), "")


@unittest.skipUnless(WINDOWS, "Locale Emulator is for Windows")
class PrepareTest(Folders):
    NEW = ["blue.exe", "blue.exe.le.config", "steam-launch.bat", "steam_appid.txt"]

    def test_creates_what_is_missing(self):
        self.assertEqual(len(japanese.plan(self.exe, self.program)), 3)
        self.assertEqual(self.there(), ["blue.exe"])  # planning changes nothing
        japanese.prepare(self.exe, self.program)
        self.assertEqual(self.there(), self.NEW)
        self.assertEqual(list((self.exe.parent / "steam_appid.txt").iterdir()), [])
        before = (self.exe.parent / "blue.exe.le.config").read_bytes()
        japanese.prepare(self.exe, self.program)  # again, as after an interruption
        self.assertEqual((self.exe.parent / "blue.exe.le.config").read_bytes(), before)
        self.assertEqual(self.there(), self.NEW)

    def test_keeps_what_works_already(self):
        folder = self.exe.parent
        script = (OLD_SCRIPT % self.program).encode()
        (folder / "steam-launch.bat").write_bytes(script)
        (folder / "blue.exe.le.config").write_bytes(b"made by hand")
        (folder / "steam_appid.txt").mkdir()
        self.assertEqual(japanese.plan(self.exe, self.program), [])
        japanese.prepare(self.exe, self.program)
        self.assertEqual((folder / "steam-launch.bat").read_bytes(), script)
        self.assertEqual((folder / "blue.exe.le.config").read_bytes(), b"made by hand")

    def test_never_replaces_anything_else(self):
        for name, contents, reason in (
                ("steam-launch.bat", b"@echo off\r\nstart other.exe %~1", "another steam-launch.bat"),
                ("steam-launch.bat", (OLD_SCRIPT % "C:\\gone\\LEProc.exe").encode(), "another steam-launch"),
                ("steam_appid.txt", b"12345", "a file called steam_appid.txt")):
            with self.subTest(name):
                place = self.exe.with_name(name)
                place.write_bytes(contents)
                with self.assertRaisesRegex(LinkError, reason):
                    japanese.prepare(self.exe, self.program)
                self.assertEqual((self.there(), place.read_bytes()), (["blue.exe", name], contents))
                place.unlink()
        with self.assertRaisesRegex(LinkError, "wasn’t found"):
            japanese.plan(self.exe, self.program.with_name("gone.exe"))

    def test_an_apostrophe_is_refused(self):
        for folder, name in (("Blue's Novel", "blue.exe"), ("Blue Novel", "it\u2019s.exe")):
            exe = self.game(folder, name)
            with self.assertRaisesRegex(LinkError, "path of the game has an apostrophe"):
                japanese.prepare(exe, self.program)
            self.assertFalse(exe.with_name("steam-launch.bat").exists())
        program = self.game("It's here", "LEProc.exe")
        with self.assertRaisesRegex(LinkError, "path of Locale Emulator has an apostrophe"):
            japanese.plan(self.exe, program)

    def test_an_error_leaves_no_half_files(self):
        with mock.patch.object(japanese.os, "fsync", side_effect=OSError(28, "No space left")), \
                self.assertRaisesRegex(LinkError, "couldn’t be created: No space left"):
            japanese.prepare(self.exe, self.program)
        self.assertEqual(self.there(), ["blue.exe"])
        with mock.patch.object(japanese.tempfile, "TemporaryFile", side_effect=PermissionError), \
                self.assertRaisesRegex(LinkError, "Program Files"):
            japanese.check_writable(self.exe)


COMPILER = Path(os.environ.get("WINDIR", "C:\\Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
# Like the real one: it wants a profile, starts the game and closes at once.
PRETEND_LEPROC = """using System; using System.IO; using System.Diagnostics;
class P { static void Main(string[] a) {
    File.AppendAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "log.txt"), string.Join("|", a) + "\\n");
    if (a.Length != 2 || a[0] != "-run" || !File.Exists(a[1] + ".le.config")) return;
    var start = new ProcessStartInfo(a[1]); start.UseShellExecute = false;
    start.WorkingDirectory = Path.GetDirectoryName(a[1]); Process.Start(start); } }"""
PRETEND_GAME = """using System; using System.IO; using System.Threading;
class P { static void Main(string[] a) {
    File.AppendAllText("played.txt", "started\\n"); Thread.Sleep(a.Length > 0 ? 60000 : 4000);
    File.AppendAllText("played.txt", "closed\\n"); } }"""


@unittest.skipUnless(WINDOWS and COMPILER.is_file(), "needs the C# compiler of Windows")
class RunTest(Folders):
    """Really runs the script, with a made-up Locale Emulator and a made-up game."""

    def compile(self, source, exe):
        code = self.base / "code.cs"
        code.write_text(source, encoding="utf-8")
        subprocess.run([str(COMPILER), "/nologo", "/target:winexe", "/out:%s" % (self.base / "made.exe"),
                        str(code)], check=True, stdout=subprocess.PIPE)
        shutil.copy(self.base / "made.exe", exe)

    def run_like_steam(self, exe):
        """Start it the way Steam does, and return how long the script was open."""
        made = shortcuts.make("x", exe, 0x80000001, True, True)
        started = time.monotonic()
        subprocess.run("%s %s" % (made.exe, made.options), cwd=made.start_in, timeout=50, check=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        return time.monotonic() - started

    def test_a_switcheroo_gets_nothing_from_steam(self):
        """Steam gives the new game the path of the original exe. The script leaves that out."""
        self.compile(PRETEND_LEPROC, self.program)
        exe = self.game("New & Game", "new game.exe")
        self.compile(PRETEND_GAME, exe)  # with anything given to it, it would stay open for a minute
        japanese.prepare(exe, self.program)
        original = self.game("Steam (x86) games", "Old Game.exe")
        started = time.monotonic()
        subprocess.run(japanese.swapped(exe).replace("%command%", '"%s" -x' % original), cwd=original.parent,
                       timeout=50, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertGreater(time.monotonic() - started, 4)  # open while the game is running
        self.assertEqual((self.program.parent / "log.txt").read_text(encoding="utf-8"), "-run|%s\n" % exe)
        self.assertEqual((exe.parent / "played.txt").read_text().split(), ["started", "closed"])

    def test_odd_names_and_a_leftover_copy(self):
        self.program = self.base / "In 100% 青 & (x)" / "LEProc.exe"
        self.program.parent.mkdir()
        self.compile(PRETEND_LEPROC, self.program)
        exe = self.game("Blue 100% 青い小説 & (more)", "In 50% & 青い ! ^ (1).exe")
        self.compile(PRETEND_GAME, exe)
        japanese.prepare(exe, self.program)
        old = subprocess.Popen([str(exe), "long"], cwd=exe.parent)
        try:
            while not (exe.parent / "played.txt").exists():
                time.sleep(0.05)
            took = self.run_like_steam(exe)
            self.assertIsNotNone(old.poll(), "the leftover copy wasn’t closed")
        finally:
            old.kill()
            old.wait()
        self.assertEqual((self.program.parent / "log.txt").read_text(encoding="utf-8"), "-run|%s\n" % exe)
        self.assertEqual((exe.parent / "played.txt").read_text().split(), ["started", "started", "closed"])
        self.assertGreater(took, 4)  # it stayed open while the game was running


if __name__ == "__main__":
    unittest.main()
