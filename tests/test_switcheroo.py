"""Tests for switcheroos: the change in a pretend Steam, and the pages. No real file of Steam is opened."""

import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6 import QtGui, QtWidgets
except ImportError:
    raise unittest.SkipTest("the window needs PySide6")

import test_addgame  # noqa: E402
from pretend_steam import add_steam_game, localconfig as made_up  # noqa: E402
from shiroha import backend, japanese, launch, localconfig, shortcuts, steamchanges  # noqa: E402
from shiroha.linking import LinkError  # noqa: E402
from test_addgame import WINDOWS  # noqa: E402


class Stopped(BaseException):
    """The power went out."""


class Base(test_addgame.Pages):
    def setUp(self):
        super().setUp()
        root = self.steam.root
        self.there = add_steam_game(root, 100, "Eden*", "eden") / "english.exe"
        self.there.touch()
        add_steam_game(root, 200, "Other", "other")
        self.steam._close()
        self.data = made_up({100: None, 200: "-windowed"})
        self.steam.config.write_bytes(self.data)
        self.steam._open()
        self.leproc = self.base / "LE/LEProc.exe"
        self.leproc.parent.mkdir()
        self.leproc.touch()
        self.line = '"%s" %%command%%' % self.exe

    def open(self, **more):
        super().open(**more)
        self.work = self.window.backend
        self.changes = self.work.changes

    def options(self, app_id=100, data=None):
        return localconfig.options(data or self.steam.config.read_bytes(), app_id)

    def restart(self):
        self.changes.ask()
        self.changes.work()
        return self.changes.read()["message"]

    def choose(self, name):
        dialog = self.window.picker
        item, = [dialog.list.item(n) for n in range(dialog.list.count()) if dialog.list.item(n).text() == name]
        dialog.list.itemClicked.emit(item)
        self.settle()


@unittest.skipUnless(WINDOWS, "this is how it works on Windows")
class SwitchTest(Base):
    # ------------------------------------------------------------ the pages

    def test_the_whole_way(self):
        self.open()
        self.press("More", "Stand-ins", "Set up a stand-in for a Steam game")
        self.assertEqual([p.name for p in self.window.picker.picks.values()], ["Eden*", "Other"])
        self.choose("Eden*")
        self.assertIn("It starts normally now", self.text())
        self.press("Choose the stand-in’s exe")
        self.assertIn("english.exe, In the game’s folder", self.buttons())
        self.press("Browse")  # the pretend file dialog chooses self.exe
        self.assertIn(self.line, self.text())
        self.press("Let the app set it up")
        for text in ("Launch Options: " + self.line, "Until now: none", "The backup stays on this device"):
            self.assertIn(text, self.text())
        self.press("Set it up")
        self.assertEqual(self.steam.config.read_bytes(), self.data)  # it only waits
        self.assertIn("Eden*, Don’t change it", self.buttons())
        self.press("Restart now")
        self.assertIn("Eden* now starts blue.exe.", self.text())
        self.assertEqual(self.options(), self.line)
        self.assertEqual(self.steam.config_memory, self.steam.config.read_bytes())  # Steam knows it
        self.assertEqual(self.steam.file.read_bytes(), self.old)

        self.press("Got it", "More", "Stand-ins", "Eden*, blue.exe")
        self.assertIn("Launch options in Steam\n" + self.line, self.text())
        self.press("Remove the stand-in for this game")
        self.assertIn("Launch Options: none\nUntil now: " + self.line, self.text())
        self.press("Remove the stand-in for this game", "Restart now")
        self.assertIn("Eden* starts normally again.", self.text())
        self.assertEqual(self.options(), "")
        self.press("Got it", "More", "Stand-ins")
        self.assertFalse([b for b in self.buttons() if b.startswith("Eden*")])

    def test_japanese_locale(self):
        self.open()
        self.work.settings.locale_emulator = str(self.leproc)
        self.press("More", "Stand-ins", "Set up a stand-in for a Steam game")
        self.choose("Eden*")
        self.press("Choose the stand-in’s exe", "Browse", "Japanese locale, No")
        line = '"%s" -run "%s" %%command%%' % (self.leproc, self.exe)
        self.assertIn(line, self.text())
        self.press("Let the app set it up")
        self.assertIn("These files are created beside the exe just before that: blue.exe.le.config.", self.text())
        self.press("Set it up", "Restart now")
        self.assertIn("Eden* now starts blue.exe with a Japanese locale.", self.text())
        self.assertEqual(self.options(), line)
        # No script and no steam_appid.txt here
        self.assertEqual(sorted(p.name for p in self.exe.parent.iterdir()), ["blue.exe", "blue.exe.le.config"])
        self.press("Got it", "More", "Stand-ins", "Eden*, blue.exe", "Japanese locale, Yes", "Let the app set it up",
                   "Set it up", "Restart now")
        self.assertEqual(self.options(), self.line)
        self.work.do(self.work.remove_switch(100, "Eden*"))
        self.restart()
        self.assertEqual(self.options(), "")  # what it was before the first change

    def test_through_the_script(self):
        self.open()
        self.work.settings.locale_emulator = str(self.leproc)
        self.press("More", "Stand-ins", "Set up a stand-in for a Steam game")
        self.choose("Eden*")
        self.press("Choose the stand-in’s exe", "Browse", "Start it through the script, No")
        self.assertIn("Japanese locale, Yes", self.buttons())  # the script always does that
        line = '"%s" blue.exe %%command%%' % self.exe.with_name("steam-launch.bat")
        self.assertIn(line, self.text())
        self.press("Show me the line")
        self.assertIn("Missing: steam-launch.bat, steam_appid.txt and blue.exe.le.config.", self.text())
        self.press("Back", "Let the app set it up")
        self.assertIn("steam-launch.bat, steam_appid.txt and blue.exe.le.config", self.text())
        self.press("Set it up", "Restart now")
        self.assertIn("Eden* now starts blue.exe with a Japanese locale.", self.text())
        self.assertEqual(self.options(), line)
        self.assertEqual(self.exe.with_name("steam-launch.bat").read_bytes(), japanese.script(self.leproc))
        self.assertTrue(self.exe.with_name("steam_appid.txt").is_dir())

        self.press("Got it", "More", "Stand-ins", "Eden*, blue.exe")
        self.assertIn("Start it through the script, Yes", self.buttons())
        self.press("Start it through the script, Yes")  # off again, but still with a Japanese locale
        self.assertIn("Japanese locale, Yes", self.buttons())
        self.press("Let the app set it up", "Set it up", "Restart now")
        self.assertEqual(self.options(), '"%s" -run "%s" %%command%%' % (self.leproc, self.exe))
        self.press("Got it", "More", "Stand-ins", "Eden*, blue.exe", "Start it through the script, No", "Japanese locale, Yes")
        self.assertIn("Start it through the script, No", self.buttons())  # without the locale, no script
        self.assertIn(self.line, self.text())

    def test_problems_with_the_script(self):
        self.open()
        odd = self.base / "It's here" / "blue.exe"
        odd.parent.mkdir()
        odd.touch()
        for exe, leproc, reason in ((odd, self.leproc, "has an apostrophe"), (self.exe, "", "wasn’t found")):
            change = self.work.set_switch(100, "Eden*", str(exe), str(leproc), True)
            self.assertIn(reason, change.problems[0])
        self.assertEqual(self.work.set_switch(100, "Eden*", str(odd), str(self.leproc)).problems, [])

    def test_one_through_a_script_that_works_without_the_app(self):
        line = '"%s" "it is.exe" %%command%%' % self.exe.with_name("steam-launch.bat")
        self.steam.config_memory = localconfig.change(self.data, 100, line, "")
        self.steam._close()
        self.open()
        self.assertEqual(Path(self.work.switch(100).exe), self.exe.with_name("it is.exe"))

    def test_options_that_are_there_already(self):
        self.open()
        self.press("More", "Stand-ins", "Set up a stand-in for a Steam game")
        self.choose("Other")
        self.assertIn("It already has launch options in Steam\n-windowed", self.text())
        self.press("Leave them", "Set up a stand-in for a Steam game")
        self.choose("Other")
        self.press("Replace them", "Browse")
        self.assertIn("This replaces: -windowed", self.text())
        self.press("Let the app set it up", "Set it up", "Restart now")
        self.assertEqual(self.options(200), self.line)
        self.press("Got it", "More", "Stand-ins", "Other, blue.exe", "Remove the stand-in for this game",
                   "Remove the stand-in for this game",
                   "Restart now")
        self.assertEqual(self.steam.config.read_bytes(), self.data)

    def test_one_that_works_without_the_app(self):
        self.steam.config_memory = localconfig.change(self.data, 100, self.line, "")
        self.steam._close()
        self.open()
        self.press("More", "Stand-ins", "Set up a stand-in for a Steam game")
        self.choose("Eden*")
        self.assertIn("It already starts blue.exe, without the help of the app.", self.text())
        self.assertEqual(self.changes.read()["games"], [])

    def test_show_me_the_line(self):
        self.open()
        self.work.settings.locale_emulator = str(self.leproc)
        self.press("More", "Stand-ins", "Set up a stand-in for a Steam game")
        self.choose("Eden*")
        self.press("Choose the stand-in’s exe", "Browse", "Japanese locale, No", "Show me the line")
        self.assertIn("Missing: blue.exe.le.config.", self.text())
        self.press("Create it")
        self.assertTrue(self.exe.with_name("blue.exe.le.config").is_file())
        self.assertNotIn("Missing:", self.text())
        self.assertEqual(self.window.area.widget().findChild(QtWidgets.QLineEdit).text(),
                         '"%s" -run "%s" %%command%%' % (self.leproc, self.exe))
        with mock.patch.object(QtGui.QGuiApplication, "clipboard") as clipboard:
            self.press("Copy it")
        clipboard().setText.assert_called_once()
        self.assertEqual((self.changes.read()["games"], self.steam.config.read_bytes()), ([], self.data))

    def test_an_odd_file(self):
        self.steam.config.write_bytes(b'"something" "else"')
        self.open()
        self.press("More", "Stand-ins", "Set up a stand-in for a Steam game")
        self.choose("Eden*")
        self.assertIn("isn’t as the app expects", self.text())
        self.press("Choose the stand-in’s exe", "Browse")
        by_app, = [b for name, b in self.buttons().items() if name == "Let the app set it up"]
        self.assertFalse(by_app.isEnabled())
        self.press("Show me the line")

    def test_preview(self):
        self.open(preview=True)
        change = self.work.set_switch(100, "Eden*", str(self.exe))
        with self.assertRaisesRegex(LinkError, "only a preview"):
            self.work.do(change)
        self.assertFalse(self.changes.path.exists())

    def test_the_file_is_only_opened_for_a_switcheroo(self):
        self.open()
        with mock.patch.object(steamchanges.localconfig, "_text", side_effect=AssertionError("opened")):
            self.press("More", "Stand-ins", "Back")
            self.changes.add(self.steam.account, shortcuts.make("New", self.exe, 0x90000001, True))
            self.assertEqual(self.restart(), "Added to Steam: New.")
        self.assertEqual(list(self.changes.backups_folder.glob("*/localconfig.vdf")), [])

    # ------------------------------------------------------------ the change itself

    def set_up(self, script=False):
        self.work.do(self.work.set_switch(100, "Eden*", str(self.exe), str(self.leproc), script))

    def test_together_with_a_new_game(self):
        self.open()
        self.set_up()
        self.changes.add(self.steam.account, shortcuts.make("New", self.exe, 0x90000001, True))
        self.assertEqual(self.changes.steps()[1:3], ["Back up Steam’s list of games",
                                                     "Back up Steam’s file with the launch options"])
        self.assertEqual(self.restart(), "Added to Steam: New. Eden* now starts blue.exe with a Japanese locale.")
        self.assertEqual((self.names(), self.steam.calls), (["Old One", "New"], ["close", "start"]))

    def test_interrupted_at_any_point(self):
        for point in ("closing", "closed", "backed up", "prepared", "list written", "written", "changed", "starting"):
            with self.subTest(point):
                self.steam._close()
                self.steam.config.write_bytes(self.data)
                self.steam._open()
                (self.state / "steam-changes.json").unlink(missing_ok=True)
                self.open()
                self.set_up()

                def stop(now):
                    if now == point:
                        raise Stopped(now)

                self.changes.ask()
                with mock.patch.object(steamchanges, "checkpoint", stop), self.assertRaises(Stopped):
                    self.changes.work()
                self.assertIn(self.steam.config.read_bytes(), (self.data, localconfig.change(
                    self.data, 100, '"%s" -run "%s" %%command%%' % (self.leproc, self.exe), "")))
                for _ in range(2):
                    self.changes.work()
                if point == "closing":  # Steam was still open, so it waits again
                    self.restart()
                self.assertIn(self.exe.name, self.options())
                self.assertEqual(self.changes.read()["switches"]["100"]["before"], "")
                self.assertEqual(self.changes.read()["games"], [])
                self.window.close()

    def test_steam_does_not_start(self):
        self.open()
        self.set_up()
        self.steam.bad_starts = 1
        self.assertIn("put Steam’s list of games back as it was", self.restart())
        self.assertEqual(self.steam.config.read_bytes(), self.data)
        self.assertEqual((len(self.changes.read()["games"]), self.changes.read()["switches"]), (1, {}))

    def test_changed_in_steam_in_the_meantime(self):
        self.open()
        self.set_up()
        self.steam.config_memory = localconfig.change(self.data, 100, "-mine", "")  # only written when it closes
        self.assertIn("were changed in Steam in the meantime", self.restart())
        self.assertEqual(self.options(), "-mine")
        self.assertTrue(self.changes.read()["games"][0]["held"])

    def test_steam_does_not_keep_it(self):
        self.open()
        self.set_up()
        start = self.steam.start

        def forget():
            self.steam.config.write_bytes(self.data)
            start()

        with mock.patch.object(self.steam, "start", forget):
            self.assertIn("Steam didn’t keep: Eden*.", self.restart())
        self.assertEqual(self.changes.read()["switches"], {})

    def test_only_three_backups(self):
        self.open()
        for number in range(5):
            exe = self.exe.with_name("%d.exe" % number)
            exe.touch()
            before = self.steam.config.read_bytes()
            self.work.do(self.work.set_switch(100, "Eden*", str(exe)))
            self.restart()
        kept = sorted(self.changes.backups_folder.glob("*/localconfig.vdf"))
        self.assertEqual((len(kept), kept[-1].read_bytes()), (3, before))
        self.assertEqual(len(self.changes.backups()), 5)  # Steam's lists all stay

    def test_the_same_again(self):
        self.open()
        self.work.do(self.work.set_switch(100, "Eden*", str(self.exe)))
        self.assertIsNone(self.work.set_switch(100, "Eden*", str(self.exe)))
        self.restart()
        self.assertIsNone(self.work.set_switch(100, "Eden*", str(self.exe)))
        self.assertIsInstance(self.work.switch(100), backend.Switch)


def bash_program():
    """Return a bash to try the lines with. On Windows that is the one of Git, never the one of WSL."""
    if not WINDOWS:
        return shutil.which("bash")
    git = shutil.which("git")
    return next((str(up / "bin/bash.exe") for up in Path(git).parents if (up / "bin/bash.exe").is_file()), None) \
        if git else None


class DeckTest(Base):
    """The Deck. On Windows, the mock folders have Windows paths, so only those are allowed there too."""

    def setUp(self):
        super().setUp()
        if WINDOWS:
            for module in (launch, shortcuts):
                patch = mock.patch.object(module, "posixpath", module.ntpath)
                patch.start()
                self.addCleanup(patch.stop)
        self.path = self.exe.as_posix()
        self.swap = "bash -c 'exec \"${@/*.exe/%s}\"' -- %%command%%" % self.path

    def open(self, **more):
        super().open(windows=False, **more)

    def given(self, options):
        self.steam.config_memory = localconfig.change(self.data, 100, options, "")
        self.steam._close()
        self.steam._open()

    def test_the_whole_way(self):
        self.open()
        self.press("More", "Stand-ins", "Set up a stand-in for a Steam game")
        self.choose("Eden*")
        self.press("Choose the stand-in’s exe", "Browse")
        self.assertIn("Its launch options\n" + self.swap, self.text())
        self.assertNotIn("Locale Emulator", self.text())
        self.assertFalse([b for b in self.buttons() if "script" in b])
        self.press("Japanese locale, No", "Older graphics mode, No")
        line = "PROTON_USE_WINED3D=1 HOST_LC_ALL=ja_JP.UTF-8 LANG=ja_JP.UTF-8 " + self.swap
        self.assertIn("Its launch options\n" + line, self.text())
        self.press("Show me the line")
        self.assertEqual(self.line_shown(), line)
        self.assertNotIn("missing", self.text())
        self.press("Back", "Let the app set it up", "Set it up")
        self.assertEqual(self.steam.config.read_bytes(), self.data)  # it only waits
        self.press("Restart now")
        self.assertIn("Eden* now starts blue.exe with a Japanese locale.", self.text())
        self.assertEqual(self.options(), line)
        self.assertEqual([p.name for p in self.exe.parent.iterdir()], ["blue.exe"])  # nothing beside it

        self.press("Got it", "More", "Stand-ins", "Eden*, blue.exe")
        self.assertIn("Older graphics mode, Yes", self.buttons())
        self.press("Japanese locale, Yes")
        self.assertIn("Its launch options\nPROTON_USE_WINED3D=1 " + self.swap, self.text())
        self.press("Older graphics mode, Yes", "Let the app set it up", "Set it up", "Restart now")
        self.assertEqual(self.options(), self.swap)
        self.press("Got it", "More", "Stand-ins", "Eden*, blue.exe", "Remove the stand-in for this game",
                   "Remove the stand-in for this game",
                   "Restart now")
        self.assertEqual(self.options(), "")

    def line_shown(self):
        return self.window.area.widget().findChild(QtWidgets.QLineEdit).text()

    def test_one_that_works_without_the_app(self):
        old = "FOO=\"a b\" PROTON_USE_WINED3D=1 HOST_LC_ALL=ja_JP.UTF-8 LANG=ja_JP.UTF-8 " + self.swap.replace(
            "blue.exe", "old one.exe")
        self.given(old)
        self.open()
        self.press("More", "Stand-ins", "Set up a stand-in for a Steam game")
        self.choose("Eden*")
        self.assertIn("It already starts old one.exe, without the help of the app.", self.text())
        self.press("Replace them", "Browse")
        for text in ("Japanese locale, Yes", "Older graphics mode, Yes"):  # as they were
            self.assertIn(text, self.buttons())
        self.press("Let the app set it up", "Set it up", "Restart now")
        self.assertEqual(self.options(), old.replace("old one.exe", "blue.exe"))
        self.press("Got it", "More", "Stand-ins", "Eden*, blue.exe", "Remove the stand-in for this game",
                   "Remove the stand-in for this game",
                   "Restart now")
        self.assertEqual(self.options(), old)

    def test_a_path_that_breaks_the_line(self):
        self.open()
        for name in ("It's here", "A & B", "A}B", "A$B"):
            odd = self.base / name / "blue.exe"
            odd.parent.mkdir()
            odd.touch()
            with self.assertRaisesRegex(LinkError, "breaks the launch options on the Deck"):
                self.work.set_switch(100, "Eden*", odd.as_posix())
        self.assertFalse(self.changes.read()["games"])

    def test_several_accounts(self):
        self.open()
        with mock.patch.object(steamchanges, "accounts", return_value=["1", "2"]), \
                mock.patch.object(self.steam, "active_account", return_value=""):
            self.press("More", "Stand-ins", "Set up a stand-in for a Steam game")
            self.choose("Eden*")
            self.assertIn("Several Steam accounts were used on this device", self.text())
            self.press("Choose the stand-in’s exe", "Browse", "Show me the line")
            self.assertEqual(self.line_shown(), self.swap)


class DeckLineTest(unittest.TestCase):
    EDEN = "/home/someone/.local/share/Steam/steamapps/common/eden/eden Plus Mosaic/eden_pm_dl.exe"

    def test_like_the_working_examples(self):
        swap = "bash -c 'exec \"${@/*.exe/%s}\"' -- %%command%%" % self.EDEN
        language = "HOST_LC_ALL=ja_JP.UTF-8 LANG=ja_JP.UTF-8 "
        self.assertEqual(launch.swapped_by_bash(self.EDEN, japanese=True), language + swap)
        both = launch.swapped_by_bash(self.EDEN, japanese=True, older=True)
        self.assertEqual(both, "PROTON_USE_WINED3D=1 " + language + swap)
        self.assertEqual(launch.settings(both), ([], True, True))
        self.assertEqual(launch.resolve("", "", both, False).exe, self.EDEN)

    def test_settings_are_kept(self):
        def after(options, **more):
            return launch.swapped_by_bash("/a/b.exe", options, **more).partition("bash -c")[0]

        self.assertEqual(after("PROTON_LOG=1 WINEDLLOVERRIDES='a=n,b' %command% -windowed"),
                         "PROTON_LOG=1 WINEDLLOVERRIDES='a=n,b' ")
        self.assertEqual(after("LANG=ja_JP.UTF-8 A=1 %command%"), "A=1 ")
        self.assertEqual(after("LC_ALL=en_US.UTF-8 A=1 %command%"), "LC_ALL=en_US.UTF-8 A=1 ")
        self.assertEqual(after("LC_ALL=en_US.UTF-8 A=1 %command%", japanese=True),
                         "A=1 HOST_LC_ALL=ja_JP.UTF-8 LANG=ja_JP.UTF-8 ")
        self.assertEqual(after("PROTON_USE_WINED3D=0 %command%", older=True), "PROTON_USE_WINED3D=1 ")
        for options in ("-windowed", "A=1", "A=1; rm %command%", "gamemoderun %command%", ""):
            self.assertEqual(after(options), "")

    def test_wrong_paths(self):
        for wrong in ("game.exe", "/a/b.sh", "/a/%command%.exe", "/a/b\n.exe", *(
                "/a/%s/b.exe" % character for character in "'\"`$\\&}")):
            with self.assertRaises(LinkError):
                launch.swapped_by_bash(wrong)

    @unittest.skipUnless(bash_program(), "needs bash")
    def test_bash_starts_the_other_exe(self):
        command = "sh -c 'printf \"%s\\n\" \"$LANG\" \"$KEPT\" \"$@\"' x run '/games/Old Game/Old.exe' -w"
        for path in (self.EDEN, "/a/\u65e5\u672c (\u8a9e) [1]/#1 ~;%! *?{|<>=+,.exe files/n.exe"):
            line = launch.swapped_by_bash(path, "KEPT='a b' %command%", japanese=True)
            done = subprocess.run([bash_program(), "-c", line.replace("%command%", command)], timeout=30,
                                  capture_output=True)
            self.assertEqual(done.stdout.decode("utf-8").splitlines(), ["ja_JP.UTF-8", "a b", "run", path, "-w"],
                             done.stderr)


if __name__ == "__main__":
    unittest.main()
