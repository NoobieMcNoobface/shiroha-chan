"""Tests for the pages that edit a game which is in Steam already. A pretend Steam only."""

import os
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
from shiroha import artpages, backend, launch, linking, notes, shortcuts, steam  # noqa: E402
from shiroha.settings import IGNORE, LINK  # noqa: E402
from test_addgame import BLUE, WINDOWS, answer  # noqa: E402


def png(width, height, color):
    image = QtGui.QImage(width, height, QtGui.QImage.Format_RGB32)
    image.fill(QtGui.QColor(color))
    return artpages.Art(image, None, "", image).png


class EditPageTest(test_addgame.Pages):
    ID = 0x90000001

    def setUp(self):
        super().setUp()
        made = shortcuts.make("Blue Novel", self.exe, self.ID, WINDOWS)
        self.steam.memory = shortcuts.add(self.old, made, WINDOWS)
        self.steam._close()
        self.steam._open()
        self.grid = self.steam.file.with_name("grid")
        self.grid.mkdir()
        self.cover = self.grid / ("%dp.jpg" % self.ID)
        self.cover.write_bytes(png(600, 900, "navy"))

    def open(self, sync=True, mine=True, **more):
        """sync: it is on the list. mine: the app has put it into Steam"""
        work = backend.Backend(self.steam.root, self.state, client=self.steam)
        games = steam.scan(self.steam.root).games
        game, = [g for g in games if g.app_id == self.ID]
        if sync:
            work.list.add([game], games)
        work.settings.choose(game, LINK if sync else IGNORE)
        if mine:
            work.changes._write(work.changes.read(), mine=[self.ID])
        super().open(**more)
        self.work = self.window.backend
        return game

    def push(self, name):
        """Press a button by the name that a screen reader says."""
        found, = [b for b in self.window.area.widget().findChildren(QtWidgets.QPushButton)
                  if b.accessibleName() == name]
        found.click()
        self.settle()

    def entry(self):
        return shortcuts.find(self.steam.file.read_bytes(), self.ID)

    def test_a_game_without_synced_saves(self):
        self.open(sync=False)
        self.assertNotIn("Old One", " ".join(self.buttons()))  # the app did not add that one
        self.press("Blue Novel, In Steam, saves not entrusted")
        self.assertIn("This game isn’t on your list, so its saves aren’t synced", self.text())
        self.press("Edit in Steam", "Back", "Add it to your list")
        self.assertIn("Blue Novel, Not entrusted yet", self.buttons())
        self.assertEqual([e["title"] for e in self.work.list.to_share()], ["Blue Novel"])

    def test_a_game_that_someone_else_added(self):
        self.open(sync=False, mine=False)
        self.assertEqual(self.window.overview.rows, ())

    def test_name(self):
        self.open()
        self.press("Blue Novel, Not entrusted yet", "Edit in Steam", "Name, Blue Novel")
        self.assertEqual(self.line().text(), "Blue Novel")
        with answer(BLUE):
            self.press("Search VNDB", "Aoi Shousetsu, 2019")
        self.assertIn("The app shows you the change before", self.text())
        self.press("青い小説, Japanese title")
        self.assertIn("Name: 青い小説\nUntil now: Blue Novel", self.text())
        self.assertEqual(self.work.changes.read()["games"], [])  # nothing is noted down yet
        self.press("Change it")
        self.assertIn("Waiting for a restart of Steam", self.text())
        self.press("Later", "Blue Novel, Not entrusted yet", "Edit in Steam")
        self.assertIn("Your changes wait for a restart of Steam", self.text())
        self.press("Look at them", "Restart now")
        self.assertIn("Blue Novel is now called 青い小説.", self.text())
        self.assertEqual(self.names(), ["Old One", "青い小説"])
        self.press("Got it")
        self.assertIn("青い小説, Not entrusted yet", self.buttons())  # and not twice
        self.assertEqual(len(self.window.overview.rows), 1)
        self.assertEqual(self.work.settings.choice(
            next(g for g in self.work.library.games if g.app_id == self.ID)), LINK)

    def test_typed_name(self):
        self.open()
        self.press("Blue Novel, Not entrusted yet", "Edit in Steam", "Name, Blue Novel", "Use this title as it is")
        self.assertIn("Name, Blue Novel", self.buttons())  # the same name changes nothing
        self.press("Name, Blue Novel")
        self.line().setText("old one")
        self.press("Use this title as it is")
        self.assertIn("There is already a game called Old One in Steam.", self.text())
        self.press("Got it", "Name, Blue Novel")

    def test_sort_name(self):
        self.open()
        before = self.steam.file.read_bytes()
        self.press("Blue Novel, Not entrusted yet", "Edit in Steam", "Sort name, None", "Continue")
        self.assertIn("Sort name, None", self.buttons())  # the same one changes nothing
        self.press("Sort name, None")
        self.line().setText(" Novel 1 ")
        self.press("Continue")
        self.assertIn("Sort name: Novel 1\nUntil now: none\nSteam still shows it as Blue Novel.", self.text())
        self.press("Change it", "Later", "Blue Novel, Not entrusted yet", "Edit in Steam", "Sort name, Novel 1")
        self.assertEqual(self.work.changes.sort_name(self.ID), "Novel 1")  # also while it waits
        self.assertEqual(self.steam.file.read_bytes(), before)
        self.press("Back", "Look at them", "Restart now")
        self.assertIn("Blue Novel is now sorted by Novel 1.", self.text())
        self.assertEqual((self.entry().sort_as, self.names()), ("Novel 1", ["Old One", "Blue Novel"]))
        self.press("Got it", "Blue Novel, Not entrusted yet", "Edit in Steam", "Sort name, Novel 1")
        self.line().clear()
        self.press("Continue", "Change it", "Restart now")
        self.assertIn("Blue Novel is now sorted by its name.", self.text())
        self.assertEqual(self.steam.file.read_bytes(), before)

    def test_sort_name_and_name_together(self):
        self.open()
        self.press("Blue Novel, Not entrusted yet", "Edit in Steam", "Sort name, None")
        self.line().setText("Novel 1")
        self.press("Continue", "Change it", "Later", "Blue Novel, Not entrusted yet", "Edit in Steam",
                   "Name, Blue Novel")
        self.line().setText("Red Novel")
        self.press("Use this title as it is", "Change it", "Restart now")
        self.assertEqual((self.entry().name, self.entry().sort_as), ("Red Novel", "Novel 1"))

    def test_a_steam_that_does_not_keep_the_sort_name(self):
        self.open()
        self.press("Blue Novel, Not entrusted yet", "Edit in Steam", "Sort name, None")
        self.line().setText("Novel 1")
        self.press("Continue", "Change it")
        start = self.steam.start

        def forget():
            data = self.steam.file.read_bytes()
            self.steam.file.write_bytes(data.replace(b"\1sortas\0Novel 1\0", b"\1sortas\0\0"))
            start()

        with mock.patch.object(self.steam, "start", forget):
            self.press("Restart now")
        self.assertIn("Steam didn’t keep: Blue Novel.", self.text())

    def test_exe(self):
        self.open()
        patched, tool = self.exe.with_name("patched.exe"), self.exe.parent / "tools/config.exe"
        tool.parent.mkdir()
        for path in (patched, tool):
            path.touch()
        self.press("Blue Novel, Not entrusted yet", "Edit in Steam", "Exe, blue.exe")
        self.assertIn("It starts with blue.exe now.", self.text())
        rows = [b for b in self.buttons() if ".exe" in b]
        self.assertEqual(rows, ["patched.exe, In the game’s folder", "config.exe, In the folder tools"])
        self.press(rows[0])
        self.assertIn("Launch Options: none", self.text())
        self.press("Change it", "Restart now")
        self.assertIn("Blue Novel now starts with patched.exe.", self.text())
        self.assertEqual(Path(self.entry().exe.strip('"')), patched)
        self.press("Got it", "Blue Novel, Not entrusted yet", "Edit in Steam", "Exe, patched.exe", "Browse",
                   "Change it",
                   "Blue Novel, Don’t change it")
        self.assertIn("The game stays in Steam as it is now", self.text())
        self.press("Don’t change it")
        self.assertEqual(self.work.changes.read()["games"], [])

    def test_exe_of_a_linked_game(self):
        game = self.open()
        source, target = self.exe.parent / "savedata", self.base / "synced/Blue Novel"
        source.mkdir()
        (source / "1.sav").write_bytes(b"mine")
        (target.parent / ".stfolder").mkdir(parents=True)
        linking.link(game, source, target.parent, self.work.journal, programs={})
        self.work.settings.vnsaves = target.parent
        link, = self.work.journal.active_links()
        del link["app_id"]  # it was made by an older version, and no helper has run since
        self.work.journal.write(link)
        other = self.base / "Elsewhere/new.exe"
        other.parent.mkdir()
        other.touch()
        self.press("Games")
        self.window.reload(self.window.show_games)
        self.settle()
        with mock.patch.object(QtWidgets.QFileDialog, "getOpenFileName",
                               side_effect=lambda *a: (other.as_posix(), "")):
            self.press("Blue Novel, Entrusted to Shiroha-chan", "Edit in Steam", "Exe, blue.exe", "Browse")
        self.assertIn("Its saves stay entrusted to Shiroha-chan.", self.text())
        self.assertIn("The new exe is in another folder.", self.text())
        self.press("Change it", "Restart now", "Got it", "Blue Novel, Entrusted to Shiroha-chan")
        self.assertIn("1.sav", self.text())
        self.press("Edit in Steam", "Name, Blue Novel")
        self.line().setText("青い小説")
        self.press("Use this title as it is")
        self.assertIn("The folder with its entrusted saves keeps its name.", self.text())
        self.press("Change it", "Restart now", "Got it", "青い小説, Entrusted to Shiroha-chan")
        self.assertIn("1.sav", self.text())
        told, = notes.entries_in(target.parent, self.work.journal)
        self.assertEqual((told["game"], Path(told["target"])), ("青い小説", target.resolve()))

    def test_pictures(self):
        self.open()
        self.press("Blue Novel, Not entrusted yet", "Edit in Steam", "Pictures")
        self.assertIn("In Steam now, 600 × 900", self.text())
        self.press("Continue")
        self.assertIn("Edit Blue Novel", self.text())  # nothing was changed
        new = self.base / "banner.png"
        new.write_bytes(png(920, 430, "teal"))
        with mock.patch.object(QtWidgets.QFileDialog, "getOpenFileName",
                               side_effect=lambda *a: (str(new), "")):
            self.press("Pictures")
            self.push("Cover: Remove")
            self.push("Wide cover: Find one")
            self.press("Browse", "Choose a file", "Continue")
        self.assertIn("New pictures: wide cover\nRemoved: cover", self.text())
        self.assertTrue(self.cover.exists())
        self.press("Change it", "Restart now")
        self.assertIn("The pictures of Blue Novel were changed.", self.text())
        self.assertEqual([p.name for p in self.grid.iterdir()], ["%d.png" % self.ID])

    def test_picture_that_cannot_be_shown_stays(self):
        self.cover.write_bytes(b"not a picture")
        self.open()
        self.press("Blue Novel, Not entrusted yet", "Edit in Steam", "Pictures")
        self.assertIn("It stays, unless you choose something else.", self.text())
        self.press("Continue")
        self.assertEqual(self.work.changes.read()["games"], [])

    def test_preview(self):
        self.open(preview=True)
        self.press("Blue Novel, Not entrusted yet", "Edit in Steam", "Name, Blue Novel")
        self.line().setText("Other")
        self.press("Use this title as it is")
        self.assertFalse(self.buttons()["Change it (not in preview)"].isEnabled())
        self.assertEqual(self.names(), ["Old One", "Blue Novel"])

    # ------------------------------------------------------------ Japanese locale

    def with_locale_emulator(self):
        self.leproc = self.base / "LE/LEProc.exe"
        self.leproc.parent.mkdir()
        self.leproc.touch()
        return mock.patch.object(QtWidgets.QFileDialog, "getOpenFileName",
                                 return_value=(self.leproc.as_posix(), ""))

    def test_older_graphics_on_the_deck(self):
        if WINDOWS:  # the mock folders have Windows paths
            for module in (launch, shortcuts):
                patch = mock.patch.object(module, "posixpath", module.ntpath)
                patch.start()
                self.addCleanup(patch.stop)
        self.open(windows=False)
        self.press("Blue Novel, Not entrusted yet", "Edit in Steam", "Older graphics mode, No")
        self.assertIn("Blue Novel starts without the older graphics mode now", self.text())
        self.press("Turn on older graphics mode")
        for text in ("Older graphics mode: yes", "Launch Options: PROTON_USE_WINED3D=1 %command%"):
            self.assertIn(text, self.text())
        self.press("Change it", "Later", "Blue Novel, Not entrusted yet", "Edit in Steam", "Japanese locale, No",
                   "Start it with a Japanese locale",
                   "Change it", "Restart now")
        self.assertIn("Blue Novel now starts with a Japanese locale. Blue Novel now starts with the older"
                      " graphics mode.", self.text())
        self.assertEqual(self.entry().options, "LANG=ja_JP.UTF-8 PROTON_USE_WINED3D=1 %command%")
        self.press("Got it", "Blue Novel, Not entrusted yet", "Edit in Steam", "Older graphics mode, Yes",
                   "Turn off older graphics mode")
        self.assertIn("Older graphics mode: no", self.text())
        self.press("Change it", "Restart now")
        self.assertEqual(self.entry().options, shortcuts.JAPANESE)
        self.press("Got it", "Blue Novel, Not entrusted yet", "Edit in Steam", "Older graphics mode, No",
                   "Turn on older graphics mode",
                   "Change it", "Later", "Blue Novel, Not entrusted yet", "Edit in Steam", "Older graphics mode, Yes",
                   "Turn off older graphics mode", "Change it")
        self.assertFalse(self.work.changes.read()["games"])  # taken back, so nothing waits

    @unittest.skipUnless(WINDOWS, "Locale Emulator is for Windows")
    def test_locale_on_the_pc(self):
        before = self.steam.file.read_bytes()
        self.open()
        self.press("Blue Novel, Not entrusted yet", "Edit in Steam", "Japanese locale, No")
        self.assertIn("starts without a Japanese locale now", self.text())
        self.press("Start it with a Japanese locale")
        with self.with_locale_emulator():
            self.press("Browse")
        for text in ("Japanese locale: yes, with ", "steam-launch.bat", "Launch Options: blue.exe",
                     "created beside the exe", "blue.exe.le.config"):
            self.assertIn(text, self.text())
        self.press("Change it")
        self.assertEqual([p.name for p in self.exe.parent.iterdir()], ["blue.exe"])  # it only waits
        self.press("Later", "Blue Novel, Not entrusted yet", "Edit in Steam")
        self.assertIn("Japanese locale, Yes", self.buttons())
        self.assertIn("Exe, blue.exe", self.buttons())
        self.press("Name, Blue Novel")  # another change does not lose it
        self.line().setText("Red Novel")
        self.press("Use this title as it is", "Change it", "Restart now")
        self.assertIn("Blue Novel is now called Red Novel. Red Novel now starts with a Japanese locale.",
                      self.text())
        self.assertEqual(sorted(p.name for p in self.exe.parent.iterdir()), [
            "blue.exe", "blue.exe.le.config", "steam-launch.bat", "steam_appid.txt"])
        entry = self.entry()
        self.assertEqual((Path(entry.exe.strip('"')), entry.options, entry.app_id), (
            self.exe.with_name("steam-launch.bat"), "blue.exe", self.ID))
        game, = [g for g in steam.scan(self.steam.root).games if g.app_id == self.ID]
        self.assertEqual((game.exe, game.folder), (self.exe, self.exe.parent))

        # Another exe goes on using Locale Emulator, even with the same script.
        patched = self.exe.with_name("patched.exe")
        patched.touch()
        self.press("Got it", "Red Novel, Not entrusted yet", "Edit in Steam", "Exe, blue.exe",
                   "patched.exe, In the game’s folder")
        self.assertIn("Launch Options: patched.exe", self.text())
        self.assertIn("beside the exe just before Steam’s list changes: patched.exe.le.config.", self.text())
        self.press("Change it", "Restart now")
        self.assertIn("Red Novel now starts with patched.exe.", self.text())
        self.assertEqual(self.entry().options, "patched.exe")
        self.assertTrue(self.exe.with_name("patched.exe.le.config").is_file())

        # Back to how it was
        self.press("Got it", "Red Novel, Not entrusted yet", "Edit in Steam", "Exe, patched.exe",
                   "blue.exe, In the game’s folder",
                   "Change it", "Later", "Red Novel, Not entrusted yet", "Edit in Steam", "Japanese locale, Yes")
        self.press("Start it without a Japanese locale")
        self.assertIn("Japanese locale: no", self.text())
        self.assertIn("Launch Options: none", self.text())
        self.press("Change it", "Later", "Red Novel, Not entrusted yet", "Edit in Steam", "Name, Red Novel")
        self.line().setText("Blue Novel")
        self.press("Use this title as it is", "Change it", "Restart now")
        self.assertIn("now starts with blue.exe. Blue Novel now starts without a Japanese locale.", self.text())
        self.assertEqual(self.steam.file.read_bytes(), before)
        self.assertTrue(self.exe.with_name("steam-launch.bat").is_file())  # nothing is deleted

    @unittest.skipUnless(WINDOWS, "Locale Emulator is for Windows")
    def test_locale_problems_on_the_pc(self):
        self.open()
        with self.with_locale_emulator():
            pass
        change = self.work.edit_game(self.ID, japanese_locale=True)
        self.assertIn("Locale Emulator wasn’t found", change.problems[0])
        self.exe.with_name("steam-launch.bat").write_bytes(b"something else")
        change = self.work.edit_game(self.ID, japanese_locale=True, leproc=str(self.leproc))
        self.assertIn("another steam-launch.bat", change.problems[0])
        self.assertIsNone(self.work.edit_game(self.ID, japanese_locale=False))  # it has none
        self.assertEqual(self.work.changes.read()["games"], [])

    @unittest.skipUnless(WINDOWS, "Locale Emulator is for Windows")
    def test_waiting_locale_is_taken_back(self):
        self.open()
        with self.with_locale_emulator():
            pass
        self.work.do(self.work.edit_game(self.ID, japanese_locale=True, leproc=str(self.leproc)))
        self.assertEqual(len(self.work.changes.read()["games"]), 1)
        self.work.do(self.work.edit_game(self.ID, japanese_locale=False))
        self.assertEqual(self.work.changes.read()["games"], [])

    @unittest.skipUnless(WINDOWS, "Locale Emulator is for Windows")
    def test_a_steam_that_does_not_keep_the_locale(self):
        self.open()
        with self.with_locale_emulator():
            pass
        before, start = self.steam.file.read_bytes(), self.steam.start
        self.work.do(self.work.edit_game(self.ID, japanese_locale=True, leproc=str(self.leproc)))

        def forget():
            self.steam.file.write_bytes(before)
            start()

        with mock.patch.object(self.steam, "start", forget):
            self.work.changes.ask()
            self.work.changes.work()
        self.assertIn("Steam didn’t keep: Blue Novel.", self.work.changes.read()["message"])

    def test_special_start(self):
        data = shortcuts.add(self.old, shortcuts.Shortcut(
            self.ID, "Blue Novel", '"D:\\tools\\steam-launch.bat"' if WINDOWS else '"/tools/launch.sh"', "",
            '"%s"' % self.exe), WINDOWS)
        self.steam.memory = data
        self.steam._close()
        self.steam._open()
        self.open()
        self.press("Blue Novel, Not entrusted yet", "Edit in Steam")
        self.assertIn("can’t change the exe of such a game yet", self.text())
        self.assertFalse([b for b in self.buttons() if b.startswith("Exe")])


if __name__ == "__main__":
    unittest.main()
