"""Tests for putting a new game into Steam: VNDB's answers, the steps, and the pages.

Mock folders, a pretend Steam and made-up answers only. Nothing is sent anywhere.
"""

import contextlib
import io
import json
import os
import sys
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))
sys.path.insert(0, str(PROJECT / "tools"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6 import QtWidgets
except ImportError:
    raise unittest.SkipTest("the window needs PySide6")

import test_window  # noqa: E402
from pretend_steam import PretendSteam  # noqa: E402
from shiroha import (addgame, backend, helper, japanese, pictures, shortcuts, steam, steamchanges, syncthing, vdf,
                     vndb,  # noqa: E402
                     window)
from shiroha.linking import LinkError  # noqa: E402
from shiroha.settings import IGNORE, LINK, lock  # noqa: E402
from test_notes import TempTest  # noqa: E402

WINDOWS = sys.platform == "win32"
BLUE = {"id": "v123", "title": "Aoi Shousetsu", "olang": "ja", "released": "2019-04-26", "titles": [
    {"lang": "en", "title": "Blue Novel", "latin": None, "official": True, "main": False},
    {"lang": "ja", "title": "青い小説", "latin": "Aoi Shousetsu", "official": True, "main": True},
    {"lang": "de", "title": "Blauer Roman", "latin": None, "official": False, "main": False}]}


def answer(*results):
    return mock.patch.object(vndb, "_ask", return_value=json.dumps({"results": results}).encode())


class VndbTest(unittest.TestCase):
    def test_titles(self):
        with answer(BLUE) as asked:
            novel, = vndb.search("  blue   novel ")
        self.assertEqual(asked.call_args[0][1]["filters"], ["search", "=", "blue novel"])
        self.assertEqual((novel.year, novel.page), ("2019", "https://vndb.org/v123"))
        self.assertEqual([(t.kind, t.text, t.japanese) for t in novel.titles], [
            ("japanese", "青い小説", True), ("romanized", "Aoi Shousetsu", True),
            ("english", "Blue Novel", False)])

    def test_odd_results_are_left_out(self):
        with answer({"id": "../x", "title": "a"}, {"id": "v1"}, {"id": "v2", "title": "a\nb"},
                    {"id": "v3", "title": "Good", "titles": [None, {"main": True, "title": 5}]}):
            found = vndb.search("x")
        self.assertEqual([(n.number, [t.text for t in n.titles]) for n in found], [("v3", ["Good"])])

    def test_sort_name(self):
        with answer(BLUE, dict(BLUE, id="v2", titles=BLUE["titles"][1:]), dict(BLUE, id="v3", titles=[])):
            full, romanized, bare = vndb.search("x")
        self.assertEqual(full.sort_name("青い小説"), "Blue Novel")
        self.assertEqual(romanized.sort_name("青い小説"), "Aoi Shousetsu")
        self.assertEqual(bare.sort_name("青い小説"), "Aoi Shousetsu")
        for name in ("Blue Novel", "Aoi Shousetsu"):  # Steam can sort by these
            self.assertEqual(full.sort_name(name), "")

    def test_problems_are_said_plainly(self):
        def error(code):
            return urllib.error.HTTPError("", code, "", {}, io.BytesIO())

        for problem, text in ((error(429), "too busy"), (error(500), "error 500"),
                              (urllib.error.URLError("x"), "reached"), (TimeoutError(), "reached")):
            with mock.patch.object(vndb, "_ask", side_effect=problem), \
                    self.assertRaisesRegex(LinkError, text):
                vndb.search("x")
        for wrong in (b"<html>", b"[]", b"{}", b'{"results": [5]}'):
            with mock.patch.object(vndb, "_ask", return_value=wrong), \
                    self.assertRaisesRegex(LinkError, "couldn’t be read"):
                vndb.search("x")
        with answer() as asked:
            self.assertEqual(vndb.search("  "), [])
        asked.assert_not_called()

    def test_words_for_a_folder(self):
        for folders, words in ((["bin", "Blue_Novel [DL版]", "Games"], "Blue Novel"),
                               (["青い小説（通常版）"], "青い小説"), (["game", ""], "")):
            self.assertEqual(vndb.words_for(folders), words)


class Pages(TempTest):
    """Uses the buttons of the window."""
    settle, buttons = test_window.WindowTest.settle, test_window.WindowTest.buttons
    press, text = test_window.WindowTest.press, test_window.WindowTest.text

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        super().setUp()
        self.state = self.base / "state"
        self.exe = self.base / "Games/Blue Novel/blue.exe"
        self.exe.parent.mkdir(parents=True)
        self.exe.touch()
        old = shortcuts.make("Old One", "D:\\Old\\old.exe" if WINDOWS else "/old/old.exe", 0x80000001,
                             WINDOWS)
        self.old = shortcuts.add(b"", old, WINDOWS)
        self.steam = PretendSteam(self.base / "Steam", games=self.old)
        self.steam._open()
        for patch in (
            mock.patch.object(syncthing, "connect", side_effect=syncthing.SyncthingError("Off.")),
            mock.patch.object(japanese, "in_registry", return_value=""),  # never the real one
            mock.patch.object(window, "NEWS", 20),
            mock.patch.object(vndb, "_ask", side_effect=lambda kind, body: b'{"results": []}'),
            mock.patch.object(pictures, "_read", side_effect=AssertionError("nothing may be sent")),
            mock.patch.multiple(steamchanges, CLOSE_WAIT=1, START_WAIT=1, SETTLE=0.01, STEADY=0, LOOK=0.001),
            mock.patch.object(QtWidgets.QFileDialog, "getOpenFileName",
                              side_effect=lambda *a: (self.exe.as_posix(), "")),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def open(self, preview=False, windows=WINDOWS):
        work = backend.Backend(self.steam.root, self.state, client=self.steam)
        work.changes.windows = windows
        self.window = made = window.Window(work, preview)
        self.addCleanup(made.close)
        made.show()
        self.settle()
        self.press("Games")
        return made

    def line(self):
        return self.window.area.widget().findChild(QtWidgets.QLineEdit)

    def sort_line(self):
        return next(line for line in self.window.area.widget().findChildren(QtWidgets.QLineEdit)
                    if line.accessibleName() == "Sort name")

    def names(self):
        return shortcuts.names(self.steam.file.read_bytes())


class PageTest(Pages):
    def add(self, title="青い小説, Japanese title", sync="Yes", kind="The game itself"):
        self.press("Put a new game into Steam")
        if not self.window.backend.changes.windows:
            self.assertIn("Is this the game or its installer?", self.text())
            self.press(kind)
        self.assertEqual(self.line().text(), "Blue Novel")
        with answer(BLUE):
            self.press("Search VNDB")
        self.press("Aoi Shousetsu, 2019", title, "Continue", "Continue")
        self.assertIn("Entrust this game’s saves to Shiroha-chan?", self.text())
        self.press(sync)
        self.assertIn("Empty places stay empty", self.text())
        self.press("Continue")

    def test_from_the_exe_to_steam(self):
        self.open()
        self.add()
        for text in ("Name: 青い小説", "Launch Options: none", "Start In: ",
                     "Entrust its saves: yes, once you have played it"):
            self.assertIn(text, self.text())
        self.assertFalse(self.window.backend.changes.path.exists())  # nothing is noted down yet
        self.press("Add it")
        self.assertIn("Waiting for a restart of Steam", self.text())
        self.assertEqual((self.names(), self.steam.calls), (["Old One"], []))

        self.press("Restart now")  # no helper is running, so the window does it
        self.assertIn("Added to Steam: 青い小説.", self.text())
        self.assertEqual((self.names(), self.steam.calls), (["Old One", "青い小説"], ["close", "start"]))
        self.press("Got it")
        self.assertIn("青い小説, Not entrusted yet", self.buttons())
        self.assertNotIn("Look at it", self.buttons())
        game, = [g for g in self.window.backend.library.games if g.name == "青い小説"]
        self.assertEqual(self.window.backend.settings.choice(game), LINK)
        self.assertEqual(game.exe, self.exe)

    def test_sort_name(self):
        self.open()
        self.press("Put a new game into Steam")
        with answer(BLUE):
            self.press("Search VNDB")
        self.press("Aoi Shousetsu, 2019", "Blue Novel, English title")
        self.assertEqual(self.sort_line().text(), "")
        self.press("Back")
        with answer(BLUE):
            self.press("Search VNDB")
        self.press("Aoi Shousetsu, 2019", "青い小説, Japanese title")
        self.assertEqual(self.sort_line().text(), "Blue Novel")  # suggested
        self.sort_line().setText("Blue 1")
        self.press("Continue", "Continue", "Yes", "Continue")
        self.assertIn("Name: 青い小説\nSort name: Blue 1\n", self.text())
        self.press("Back", "Back", "Back", "Back")
        self.assertEqual(self.sort_line().text(), "Blue 1")  # going back keeps it
        self.press("Continue", "Continue", "Yes", "Continue", "Add it", "Restart now")
        self.assertIn("Added to Steam: 青い小説.", self.text())
        self.assertEqual([entry["sortas"] for entry in vdf.parse_binary(
            self.steam.file.read_bytes())["shortcuts"].values()], ["", "Blue 1"])

    def test_game_mode(self):
        self.open()
        self.add()
        self.assertNotIn("In Game Mode", self.text())
        self.steam.gaming = True
        self.press("Add it")
        self.assertIn("In Game Mode the screen goes dark", self.text())
        self.press("Restart now")
        self.assertIn("The app isn’t running in the background.", self.text())  # this window would close with Steam
        self.assertEqual((self.names(), self.steam.calls), (["Old One"], []))

    def test_the_window_closes_with_steam_in_game_mode(self):
        self.open()
        self.add()
        self.press("Add it")
        self.window.backend.changes.ask()  # a helper is at work
        with mock.patch.object(backend.deck, "helper_runs", return_value=True), \
                mock.patch.object(window, "NEWS", 1):
            self.window.reload(addgame.AddGame(self.window).show_steam)
            self.settle()
            self.assertIn("Steam is being restarted", self.text())
            self.assertTrue(self.window.isVisible())
            self.steam.gaming = True
            self.steam._close()
            end = time.monotonic() + 5
            while self.window.isVisible() and time.monotonic() < end:
                self.settle()
        self.assertFalse(self.window.isVisible())

    def test_without_syncing_the_saves(self):
        self.open()
        self.add(sync="No")
        self.assertIn("Entrust its saves: no", self.text())
        self.press("Back", "Back", "Yes", "Continue")  # the answer can still be changed
        self.assertIn("Entrust its saves: yes", self.text())
        self.press("Back", "Back", "No", "Continue", "Add it", "Restart now", "Got it")
        self.assertEqual(self.names(), ["Old One", "青い小説"])
        self.assertIn("青い小説, In Steam, saves not entrusted", self.buttons())  # only on this device
        work = self.window.backend
        game, = [g for g in work.library.games if g.name == "青い小説"]
        self.assertEqual((work.list.to_share(), work.settings.choice(game)), ([], IGNORE))

        work.do(work.add_games([game.app_id]))  # it can still go on the list later
        self.assertEqual(([g.name for g in work.list.here(work.library.games)],
                          work.settings.choice(game)), (["青い小説"], None))

    def test_the_helper_does_it_if_it_runs(self):
        self.open()
        self.add()
        self.press("Add it")
        with lock("helper", self.state):
            self.press("Restart now")
            self.assertIn("This page goes on by itself", self.text())
            self.assertEqual(self.steam.calls, [])
            tool = helper.Helper(self.steam.root, self.state, True, lambda text: None, client=self.steam)
            tool.refresh()
            end = time.monotonic() + 10
            while "Added to Steam" not in self.text():
                self.assertLess(time.monotonic(), end)
                self.app.processEvents()
                self.settle()
        self.assertEqual(self.steam.calls, ["close", "start"])

    def test_later(self):
        self.open()
        self.add()
        self.press("Add it", "Later")
        self.assertIn("1 game waits for a restart of Steam.", self.text())
        self.press("Look at it", "青い小説, Don’t add it", "Don’t add it", "Games")
        self.assertNotIn("waits", self.text())
        self.assertEqual((self.names(), self.steam.calls), (["Old One"], []))

    # ------------------------------------------------------------ Locale Emulator

    def with_locale_emulator(self, preview=False):
        self.leproc = self.base / "LE" / "LEProc.exe"
        self.leproc.parent.mkdir()
        self.leproc.touch()
        self.open(preview)
        self.press("Put a new game into Steam")
        with answer(BLUE):
            self.press("Search VNDB")
        self.press("Aoi Shousetsu, 2019", "青い小説, Japanese title")

    def beside(self):
        return sorted(place.name for place in self.exe.parent.iterdir())

    @unittest.skipUnless(WINDOWS, "Locale Emulator is for Windows")
    def test_japanese_locale_on_the_pc(self):
        self.with_locale_emulator()
        self.press("Continue")
        self.assertTrue(self.buttons()["No"].isChecked())  # most games run without it
        self.assertIn("Locale Emulator is a free program", self.text())
        self.assertNotIn("other characters in its name", self.text())
        self.press("Yes")
        self.assertIn("Where is Locale Emulator?", self.text())
        with mock.patch.object(QtWidgets.QFileDialog, "getOpenFileName",
                               return_value=(self.leproc.as_posix(), "")):
            self.press("Browse")
        self.assertTrue(self.buttons()["Yes"].isChecked())
        self.press("Continue", "Yes", "Continue")
        for text in ("steam-launch.bat", "Launch Options: blue.exe", "Japanese locale: yes, with ",
                     "created beside the exe", "blue.exe.le.config"):
            self.assertIn(text, self.text())
        self.press("Add it")
        self.assertEqual((self.beside(), self.names()), (["blue.exe"], ["Old One"]))  # it only waits

        self.press("Restart now")
        self.assertIn("Added to Steam: 青い小説.", self.text())
        self.assertEqual(self.beside(), ["blue.exe", "blue.exe.le.config", "steam-launch.bat",
                                         "steam_appid.txt"])
        self.assertEqual(self.names(), ["Old One", "青い小説"])
        work = self.window.backend
        game, = [g for g in work.changes.scan().games if g.name == "青い小説"]
        self.assertEqual((game.exe, game.folder), (self.exe, self.exe.parent))
        self.assertEqual(work.locale_emulator(), str(self.leproc))  # remembered
        work.settings.locale_emulator = "C:\\gone\\LEProc.exe"
        self.assertEqual(work.locale_emulator(), str(self.leproc))  # found in the script of the game

    @unittest.skipUnless(WINDOWS, "Locale Emulator is for Windows")
    def test_preview_creates_nothing(self):
        self.with_locale_emulator(preview=True)
        with mock.patch.object(japanese, "in_registry", return_value=str(self.leproc)):
            self.press("Continue", "Yes")  # the installed one is found, so nothing is asked
        self.press("Continue", "Yes", "Continue")
        self.assertIn("Launch Options: blue.exe", self.text())
        change = self.window.backend.new_game(backend.NewGame(
            str(self.exe), "青い小説", self.steam.account, True, str(self.leproc)))
        with self.assertRaisesRegex(LinkError, "only a preview"):
            self.window.backend.do(change)
        self.assertEqual((self.beside(), self.names()), (["blue.exe"], ["Old One"]))
        self.assertEqual(self.window.backend.settings.locale_emulator, "")
        self.assertFalse(self.window.backend.changes.path.exists())

    @unittest.skipUnless(WINDOWS, "Locale Emulator is for Windows")
    def test_interrupted_while_the_files_are_created(self):
        self.with_locale_emulator()
        work, real = self.window.backend, japanese.uuid.uuid4
        work.do(work.new_game(backend.NewGame(
            str(self.exe), "青い小説", self.steam.account, True, str(self.leproc))))
        # Stopped at the profile, when the script is there already. The app looks at the files twice before that
        with mock.patch.object(japanese.uuid, "uuid4", side_effect=[*(real() for _ in range(4)), KeyboardInterrupt]), \
                self.assertRaises(KeyboardInterrupt):
            work.changes.ask()
            work.changes.work()
        self.assertEqual((self.beside(), self.names()), (
            ["blue.exe", "steam-launch.bat", "steam_appid.txt"], ["Old One"]))
        self.assertTrue(work.changes.has_work())
        work.changes.work()
        self.assertEqual((len(self.beside()), self.names()), (4, ["Old One", "青い小説"]))
        self.assertIsNotNone(self.steam.memory)

    @unittest.skipUnless(WINDOWS, "Locale Emulator is for Windows")
    def test_an_installer_with_a_japanese_locale(self):
        self.exe = self.exe.with_name("setup.exe")
        self.exe.touch()
        self.with_locale_emulator()
        work = self.window.backend
        work.do(work.new_game(backend.NewGame(
            str(self.exe), "青い小説", self.steam.account, True, str(self.leproc), installer=True)))
        work.changes.ask()
        work.changes.work()
        work.library = work.changes.scan()
        entry, = work._installers()  # it was seen as changed by someone else before
        self.assertEqual(Path(entry["program"]), self.exe)
        number = entry["app_id"]
        self.assertEqual(Path(work.installed(number).installer), self.exe)
        exe = self.exe.with_name("other") / "game.exe"
        exe.parent.mkdir()
        exe.touch()
        change = work.choose_exe(number, str(exe))
        self.assertEqual(change.problems, [])
        self.assertIn("Launch Options: game.exe", change.notes)
        work.do(change)
        self.assertIn("Let 青い小説 start with game.exe", work.changes.steps())
        work.changes.ask()
        work.changes.work()
        self.assertEqual(work.changes.read()["message"], "青い小説 now starts with game.exe.")
        self.assertEqual(sorted(p.name for p in exe.parent.iterdir()), [
            "game.exe", "game.exe.le.config", "steam-launch.bat", "steam_appid.txt"])
        game, = [g for g in work.changes.scan().games if g.name == "青い小説"]
        self.assertEqual(game.exe, exe)

    @unittest.skipUnless(WINDOWS, "Locale Emulator is for Windows")
    def test_a_file_in_the_way(self):
        self.with_locale_emulator()
        work = self.window.backend
        new = backend.NewGame(str(self.exe), "青い小説", self.steam.account, True, str(self.leproc))
        marker = self.exe.with_name("steam_appid.txt")
        marker.write_text("12345")
        self.assertIn("a file called steam_appid.txt", work.new_game(new).problems[0])
        marker.unlink()
        work.do(work.new_game(new))
        marker.write_text("12345")  # it came after the user confirmed
        work.do(work.restart_steam())
        self.assertIn("Steam wasn’t closed, and nothing was changed", work.changes.read()["message"])
        self.assertEqual((self.names(), marker.read_text()), (["Old One"], "12345"))
        self.assertNotIn("close", self.steam.calls)
        marker.unlink()
        work.do(work.restart_steam())
        self.assertEqual(self.names(), ["Old One", "青い小説"])

    def test_on_the_deck(self):
        if WINDOWS:  # the paths of the mock folders don't fit there, so only the pages are tried
            with mock.patch.object(shortcuts, "posixpath", shortcuts.ntpath):
                self.deck_pages()
        else:
            self.deck_pages()

    def deck_pages(self):
        self.open(windows=False)
        self.add()
        self.assertIn("Launch Options: LANG=ja_JP.UTF-8 %command%", self.text())
        self.assertIn("Properties > Compatibility > Force the use of", self.text())  # Proton
        self.assertNotIn("installer", self.text())
        self.press("Cancel")
        self.press("Put a new game into Steam", "The game itself")
        with answer(BLUE):
            self.press("Search VNDB")
        self.press("Aoi Shousetsu, 2019", "Blue Novel, English title")
        self.line().setText("My own name")
        self.press("Continue")
        self.assertNotIn("Locale Emulator", self.text())
        self.assertTrue(self.buttons()["No"].isChecked())
        self.press("Yes", "Back")
        self.assertEqual(self.line().text(), "My own name")
        self.press("Continue")
        self.assertTrue(self.buttons()["Yes"].isChecked())
        self.press("Continue", "Yes", "Continue")
        self.assertIn("Name: My own name", self.text())
        self.assertIn("LANG=ja_JP", self.text())
        self.assertNotIn("PROTON_USE_WINED3D", self.text())  # only for games that need it
        self.press("Cancel", "Put a new game into Steam", "The game itself")
        self.press("Use this title as it is", "Continue", "Older graphics mode, No")
        self.assertIn("Older graphics mode, Yes", self.buttons())
        self.press("Continue", "Yes", "Continue")
        self.assertIn("Launch Options: PROTON_USE_WINED3D=1 %command%", self.text())

    def test_without_vndb(self):
        self.open()
        self.press("Put a new game into Steam")
        with answer():
            self.press("Search VNDB")
        self.assertIn("VNDB found nothing", self.text())
        with mock.patch.object(vndb, "_ask", side_effect=OSError):
            self.press("Search VNDB")
            self.assertIn("VNDB can’t be reached", self.text())  # and the page is still there
            self.press("Use this title as it is", "Continue", "Continue", "Yes")
            self.assertIn("VNDB: VNDB can’t be reached", self.text())
        self.press("Continue")
        self.assertIn("Name: Blue Novel", self.text())
        self.assertIn("Pictures: none", self.text())

    def test_wrong_exes(self):
        self.open()
        steam_has_it = shortcuts.make("Same Game", self.exe, 0x80000002, WINDOWS)
        for name, reason in (("gone.exe", "doesn’t exist"), ("blue.exe", "already in Steam, as Same")):
            self.exe = self.exe.with_name(name)
            self.steam.file.write_bytes(shortcuts.add(self.old, steam_has_it, WINDOWS))
            self.press("Games", "Put a new game into Steam")
            self.assertIn(reason, self.text())
            self.press("Got it")
        self.exe = self.exe.with_name("Setup.exe")
        self.exe.touch()
        self.press("Games", "Put a new game into Steam")
        self.assertIn("Setup.exe looks like an installer. Run it in Windows first" if WINDOWS
                      else "Is this the game or its installer?", self.text())
        self.exe = self.exe.with_name("Config.exe")
        self.exe.touch()
        self.press("Games", "Put a new game into Steam", *([] if WINDOWS else ["The game itself"]))
        self.assertIn("Config.exe doesn’t look like the game itself", self.text())

    def test_an_installer_on_the_deck(self):
        with contextlib.ExitStack() as stack:
            if WINDOWS:  # like in test_on_the_deck
                real = steam.scan
                stack.enter_context(mock.patch.object(shortcuts, "posixpath", shortcuts.ntpath))
                stack.enter_context(mock.patch.object(shortcuts.launch, "posixpath", shortcuts.ntpath))
                stack.enter_context(mock.patch.object(
                    steam, "scan", lambda root, windows=None: real(root, False)))
            self.installer_pages()

    def installer_pages(self):
        self.exe = self.exe.with_name("Setup.exe")
        self.exe.touch()
        self.open(windows=False)
        self.add(kind="Its installer")
        self.assertIn("This is its installer. Start it from Steam", self.text())
        self.press("Add it", "Restart now")
        self.assertIn("Added to Steam: 青い小説.", self.text())
        self.assertIn("It starts with its installer.", self.text())
        changes = self.window.backend.changes
        entry, = changes.read()["installers"]
        row, = self.window.overview.rows  # not on the list yet
        self.assertEqual((row.state, row.app_id, bool(row.installer)), (backend.ADDED, 0, True))

        self.press("Got it")
        self.assertIn("1 game still starts with its installer.", self.text())
        self.press("Look at it", "Choose its exe")
        self.assertIn("The app found no installed program.", self.text())

        place = self.steam.root / "steamapps/compatdata" / str(entry["app_id"]) / "pfx/drive_c/Blue"
        place.mkdir(parents=True)
        (place / "blue.exe").touch()
        changes.installer_closed(entry["app_id"])
        self.window.reload(self.window.show_attention)
        self.settle()
        self.assertIn("Its installer was closed. Which exe starts the game?", self.text())
        self.press("Not installed yet", "Needs attention")
        self.assertEqual(self.window.overview.waiting, ())
        changes.installer_closed(entry["app_id"])
        self.window.reload(self.window.show_attention)
        self.settle()

        self.press("Choose its exe", "Keep the installer")
        self.assertIn("Choose this only if Setup.exe also starts the game", self.text())
        self.window.reload(self.window.show_attention)
        self.settle()
        self.press("Choose its exe", "blue.exe, C:\\Blue")
        self.assertIn("Target: ", self.text())
        self.assertIn("Launch Options: LANG=ja_JP.UTF-8 %command%", self.text())
        self.assertIn("name, pictures and Proton version stay as they are", self.text())
        self.assertEqual(len(self.steam.calls), 2)
        self.press("Use this exe")
        self.assertIn("青い小説, Don’t change it", self.buttons())
        self.press("Restart now")
        self.assertIn("青い小説 now starts with blue.exe.", self.text())
        self.press("Got it")
        self.assertIn("青い小説, Not entrusted yet", self.buttons())
        self.assertNotIn("Look at it", self.buttons())

    def test_name_that_is_taken(self):
        self.open()
        self.press("Put a new game into Steam", "Use this title as it is")
        self.line().setText("old one")
        self.press("Continue")
        self.assertIn("There is already a game called Old One in Steam.", self.text())

    def test_several_accounts(self):
        (self.steam.root / "userdata/2002/config").mkdir(parents=True)
        self.open()
        self.press("Put a new game into Steam", "Account 2002, 0 games added by hand",
                   "Use this title as it is", "Continue", "Continue", "Yes", "Continue", "Add it")
        self.assertEqual(self.window.backend.changes.read()["account"], "2002")
        with mock.patch.object(self.steam, "active_account", return_value="1001"):
            self.assertEqual(self.window.backend.start_adding(self.exe).accounts, (("1001", 1),))

    def test_game_of_another_device(self):
        self.game_of_another_device("Yes", "Not entrusted yet")

    def test_game_of_another_device_without_its_saves(self):
        self.game_of_another_device("No", "Not entrusted, as you asked")

    def game_of_another_device(self, answer, state):
        self.open()
        work = self.window.backend
        work.list.add([steam.Game(5, "青い小説", False, Path("x"), Path("x/other.exe"), "exe", None)], [])
        self.window.reload(self.window.show_games)
        self.settle()
        self.press("青い小説, Not on this device", "Put it into Steam here")
        self.assertEqual(self.line().text(), "青い小説")
        self.press("Continue", "Continue")
        self.assertIn("This answer is only for this device.", self.text())
        self.press(answer, "Continue", "Add it", "Restart now", "Got it")
        self.assertEqual([b for b in self.buttons() if b.startswith("青")], ["青い小説, " + state])
        self.assertEqual(len(work.list.to_share()), 1)  # it stays on the list of all devices

    def test_restore_an_older_list(self):
        self.open()
        self.add()
        self.press("Add it", "Restart now", "Restore an older Steam list", "Restore this")
        self.assertIn("so they’re removed from Steam: 青い小説.", self.text())
        self.press("Restart now")
        self.assertIn("is back as it was on", self.text())
        self.assertEqual(self.steam.memory, self.old)

    def test_a_request_that_nobody_followed(self):
        self.open()
        self.add()
        self.press("Add it")
        changes = self.window.backend.changes
        changes.ask()
        changes._write(changes.read(), at=time.time() - 9999)
        changes.work()
        self.assertEqual(self.steam.calls, [])
        self.assertIn("wasn’t restarted in time", changes.read()["message"])
        self.assertEqual(len(changes.read()["games"]), 1)

    def test_interrupted_without_a_helper(self):
        self.open()
        self.add()
        self.press("Add it")

        class PowerCut(BaseException):
            pass

        def cut(name):
            if name == "closed":
                raise PowerCut

        changes = self.window.backend.changes
        changes.ask()
        with mock.patch.object(steamchanges, "checkpoint", cut), self.assertRaises(PowerCut):
            changes.work()
        self.assertFalse(self.steam.is_open())
        self.window.reload(self.window.show_games)
        self.settle()
        self.assertIn("A change to Steam was interrupted.", self.text())
        self.press("Look at it", "Finish it")
        self.assertIn("Added to Steam: 青い小説.", self.text())
        self.assertEqual((self.names(), self.steam.calls), (["Old One", "青い小説"], ["close", "start"]))

    def test_enter_stays_on_the_page(self):
        self.open()
        self.press("Put a new game into Steam")
        with answer(BLUE):
            self.press("Search VNDB")
        self.press("Aoi Shousetsu, 2019")
        self.assertEqual(self.window.focusWidget(), self.buttons()["青い小説, Japanese title"])
        self.press("青い小説, Japanese title")
        self.assertEqual(self.window.focusWidget(), self.line())

    def test_preview(self):
        self.open(preview=True)
        self.add()
        self.assertFalse(self.buttons()["Add it (not in preview)"].isEnabled())
        self.window.carry_out(self.window.backend.restart_steam())
        self.settle()
        self.assertFalse(self.window.backend.changes.path.exists())
        self.assertEqual(self.steam.calls, [])

    def test_damaged_list(self):
        self.steam.file.write_bytes(b"\0shortcuts\0broken")
        self.open()
        self.press("Put a new game into Steam", "Use this title as it is", "Continue")
        self.assertIn("Steam’s list of games is damaged", self.text())


if __name__ == "__main__":
    unittest.main()
