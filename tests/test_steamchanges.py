"""Tests for changing Steam's list of games. A pretend Steam in temporary folders only."""

import contextlib
import io
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))
sys.path.insert(0, str(PROJECT / "tools"))

import try_restart  # noqa: E402
from pretend_steam import PretendSteam  # noqa: E402
from shiroha import deck, helper, installed, processes, shortcuts, steam, steamchanges, steamclient  # noqa: E402
from shiroha.linking import LinkError  # noqa: E402
from shiroha.settings import IGNORE, LINK, Settings, lock, write_json  # noqa: E402
from shiroha.shortcuts import ShortcutError  # noqa: E402
from test_running_check import Registry  # noqa: E402

WINDOWS = sys.platform == "win32"
PLACE = "D:\\Games\\%s\\game.exe" if WINDOWS else "/games/%s/game.exe"
CHECKPOINTS = ("closing", "closed", "backed up", "prepared", "list written", "written", "changed", "starting")


def backend_error():
    return steamchanges.LinkError


class Stopped(BaseException):
    """The power went out."""


def shortcut(name, app_id):
    return shortcuts.make(name, PLACE % name, app_id, WINDOWS)


class SteamTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(os.path.realpath(temp.name))
        self.state = self.base / "state"
        old = b""
        for number, name in enumerate(("Old One", "Old Two"), 0x80000001):
            old = shortcuts.add(old, shortcut(name, number), WINDOWS)
        self.old = old
        self.steam = PretendSteam(self.base / "Steam", games=old)
        self.steam._open()
        self.changes = self.make()
        for name, value in (("CLOSE_WAIT", 0.05), ("START_WAIT", 0.1), ("STEADY", 0), ("SETTLE", 0.01),
                            ("LOOK", 0.001)):
            patch = mock.patch.object(steamchanges, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def make(self):
        return steamchanges.SteamChanges(self.steam.root, self.state, self.steam)

    def wait_for(self, name="New Game", app_id=0x90000001):
        self.changes.add(self.steam.account, shortcut(name, app_id))

    def names(self):
        return shortcuts.names(self.steam.file.read_bytes())

    @property
    def message(self):
        return self.changes.read()["message"]


class RestartTest(SteamTest):
    def test_restart_now(self):
        self.wait_for()
        self.assertFalse(self.changes.has_work())  # nothing happens until the user asks
        self.changes.ask()
        self.changes.work()
        self.assertEqual(self.steam.calls, ["close", "start"])
        self.assertEqual(shortcuts.names(self.steam.memory), ["Old One", "Old Two", "New Game"])
        self.assertTrue(self.steam.file.read_bytes().startswith(self.old[:-2]))
        self.assertEqual(self.message, "Added to Steam: New Game.")
        record = self.changes.read()
        self.assertEqual((record["games"], record["new"], record["step"]), ([], [0x90000001], ""))
        self.assertEqual([b["data"] for b in self.changes.backups()], [self.old])

    def test_what_steam_writes_while_closing_is_kept(self):
        self.wait_for()
        self.steam.memory = shortcuts.add(self.old, shortcut("By Hand", 0x80000009), WINDOWS)
        self.changes.ask()
        self.changes.work()
        self.assertEqual(self.names(), ["Old One", "Old Two", "By Hand", "New Game"])

    def test_several_games_need_one_restart(self):
        self.wait_for()
        self.wait_for("Second", 0x90000002)
        self.changes.ask()
        self.changes.work()
        self.assertEqual(self.steam.calls, ["close", "start"])
        self.assertEqual(self.names()[2:], ["New Game", "Second"])

    def test_later(self):
        self.wait_for()
        self.changes.work()
        self.assertEqual((self.steam.calls, self.names()), ([], ["Old One", "Old Two"]))
        self.steam._close()  # the user closes it
        self.assertTrue(self.changes.has_work())
        self.changes.work()
        self.assertEqual(self.names()[2:], ["New Game"])
        self.assertEqual(self.steam.calls, [])  # and it stays closed
        self.assertEqual(len(self.changes.backups()), 1)

    def test_steam_is_closed_already(self):
        self.steam._close()
        self.wait_for()
        self.changes.ask()
        self.changes.work()
        self.assertEqual((self.names()[2:], self.steam.calls), (["New Game"], []))

    def test_first_game_of_an_account(self):
        self.steam._close()
        self.steam.file.unlink()
        self.wait_for()
        self.changes.work()
        self.assertEqual(self.names(), ["New Game"])

    def test_not_while_steam_is_busy(self):
        self.wait_for()
        self.steam.busy_text = "A game is running."
        self.changes.ask()
        self.changes.work()
        self.assertEqual((self.steam.calls, self.names()), ([], ["Old One", "Old Two"]))
        self.assertIn("A game is running. So Steam wasn’t closed.", self.message)
        self.assertFalse(self.changes.has_work())  # it does not try again by itself
        self.assertEqual(len(self.changes.read()["games"]), 1)

    def test_steam_does_not_close(self):
        self.wait_for()
        self.steam.closes = False
        self.changes.ask()
        self.changes.work()
        self.assertEqual((self.steam.calls, self.names()), (["close"], ["Old One", "Old Two"]))
        self.assertIn("Steam didn’t close. Nothing was changed.", self.message)
        self.assertEqual(self.changes.backups(), [])

    def test_damaged_list_is_found_before_steam_is_closed(self):
        self.wait_for()
        self.steam.file.write_bytes(b"\0shortcuts\0broken")
        self.changes.ask()
        self.changes.work()
        self.assertEqual(self.steam.calls, [])
        self.assertIn("nothing was changed", self.message)
        self.assertEqual(self.steam.file.read_bytes(), b"\0shortcuts\0broken")
        self.steam.memory = None
        self.assertFalse(self.changes.has_work())  # held, or it would go on forever

    def test_steam_does_not_start_after_the_change(self):
        self.wait_for()
        self.steam.bad_starts = 1
        self.changes.ask()
        self.changes.work()
        self.assertEqual(self.steam.calls, ["close", "start", "start"])
        self.assertEqual(self.steam.memory, self.old)
        self.assertIn("put Steam’s list of games back as it was. Then it started.", self.message)
        record = self.changes.read()
        self.assertEqual(([g["held"] for g in record["games"]], record["new"]), ([True], []))
        self.steam._close()
        self.assertFalse(self.changes.has_work())
        self.changes.ask()  # the user wants to try again
        self.changes.work()
        self.assertEqual(self.names()[2:], ["New Game"])

    def test_steam_does_not_start_at_all(self):
        self.wait_for()
        self.steam.bad_starts = 9
        self.changes.ask()
        self.changes.work()
        self.assertEqual(self.steam.file.read_bytes(), self.old)
        self.assertIn("Please start it yourself.", self.message)
        self.assertFalse(self.changes.has_work())

    def test_game_mode_holds_steam_while_it_changes_the_list(self):
        seen = []
        self.wait_for()
        self.changes.ask()
        with mock.patch.object(steamchanges, "checkpoint",
                               lambda name: seen.append((name, self.steam.held))):
            self.changes.work()
        self.assertEqual({name for name, held in seen if held}, set(CHECKPOINTS) | {"art"})
        self.assertFalse(self.steam.held)
        self.setUp()
        self.wait_for()
        self.steam.refuses = "Steam has only just started."
        self.changes.ask()
        self.changes.work()
        self.assertEqual((self.steam.calls, self.names()), ([], ["Old One", "Old Two"]))
        self.assertIn("Steam has only just started. So Steam wasn’t closed.", self.message)

    def test_game_mode_releases_steam_whatever_happens(self):
        for name, value in (("closes", False), ("bad_starts", 2)):
            with self.subTest(name):
                self.setUp()
                self.wait_for()
                setattr(self.steam, name, value)
                self.changes.ask()
                self.changes.work()
                self.assertFalse(self.steam.held)

    def test_game_mode_starts_steam_by_itself(self):
        self.wait_for()
        self.steam.by_itself = 8  # looks
        self.changes.ask()
        self.changes.work()
        self.assertEqual(shortcuts.names(self.steam.memory)[2:], ["New Game"])
        self.assertEqual(self.steam.calls.count("close"), 1)

    def test_steam_is_back_too_soon(self):
        """Wherever Steam comes back, no game gets lost or is there twice."""
        for looks in range(1, 8):
            with self.subTest(looks):
                self.setUp()
                self.wait_for()
                self.steam.by_itself = looks
                self.changes.ask()
                self.changes.work()
                self.assertEqual(self.steam.calls.count("close"), 1)
                if looks == 1:  # back before the change, so the app does not start another one
                    self.assertEqual(self.steam.calls, ["close"])
                self.steam._close()
                self.steam.by_itself = None
                self.changes.work()
                self.assertEqual(self.names(), ["Old One", "Old Two", "New Game"])
                self.assertEqual(self.changes.read()["new"], [0x90000001])

    def test_a_part_of_steam_comes_up_again_for_a_moment(self):
        """Seen on a Deck with Remote Play: the app took it for an open Steam, and gave up."""
        self.wait_for()
        self.steam.flicker = [False, False, True, True, False, True]
        self.changes.ask()
        with mock.patch.object(steamchanges, "STEADY", 0.03), \
                mock.patch.object(steamchanges, "CLOSE_WAIT", 5):
            self.changes.work()
        self.assertEqual(self.steam.flicker, [])
        self.assertEqual(self.steam.calls, ["close", "start"])
        self.assertEqual(self.message, "Added to Steam: New Game.")

    def test_asked_again(self):
        self.ask_twice(["close", "close", "start"], windows=False)
        self.setUp()
        self.ask_twice(["close"], windows=True)  # there it is not needed
        self.setUp()
        self.steam.gaming = True  # there the system has started a new one
        self.ask_twice(["close"], windows=False)
        self.setUp()
        self.steam.close = lambda close=self.steam.close: (close(), setattr(
            self.steam, "busy_text", "A game is running."))
        self.ask_twice(["close"], windows=False)

    def ask_twice(self, calls, windows):
        self.wait_for()
        self.steam.deaf = 1
        self.changes.ask()
        closes = self.changes._closes

        def as_if():
            with mock.patch.object(self.changes, "windows", windows):
                return closes()

        with mock.patch.object(self.changes, "_closes", as_if), \
                mock.patch.object(steamchanges, "AGAIN", 0.01):
            self.changes.work()
        self.assertEqual(self.steam.calls, calls)

    def test_steam_loses_the_game(self):
        self.wait_for()
        start = self.steam.start

        def forgetful():
            start()
            self.steam.file.write_bytes(self.old)

        self.steam.start = forgetful
        self.changes.ask()
        self.changes.work()
        self.assertIn("Steam didn’t keep: New Game.", self.message)
        self.assertEqual(self.changes.read()["new"], [])
        self.assertTrue(self.changes.read()["games"][0]["held"])


class WaitingTest(SteamTest):
    def test_problems_are_said_at_once(self):
        with self.assertRaises(ShortcutError):
            self.wait_for("Old One")
        self.wait_for()
        with self.assertRaises(ShortcutError):  # also if the other one still waits
            self.wait_for("New Game", 0x90000002)
        for account in ("", "77", "..", "0"):
            with self.assertRaises(LinkError):
                self.changes.add(account, shortcut("Other", 0x90000003))
        self.assertEqual(len(self.changes.read()["games"]), 1)

    def test_added_by_hand_in_the_meantime(self):
        self.wait_for()
        self.wait_for("Second", 0x90000002)
        self.steam.memory = shortcuts.add(self.old, shortcut("New Game", 0x80000009), WINDOWS)
        self.changes.ask()
        self.changes.work()
        self.assertEqual(self.names(), ["Old One", "Old Two", "New Game", "Second"])
        self.assertIn("Added to Steam: Second. New Game wasn’t added. This exe is already",
                      self.message)
        self.assertEqual(len(self.changes.read()["games"]), 1)
        self.changes.drop(0x90000001)
        self.assertEqual(self.changes.read()["games"], [])

    def test_damaged_record(self):
        self.wait_for()
        self.changes.path.write_text("{", encoding="utf-8")
        for action in (self.changes.has_work, self.changes.work, self.changes.ask, self.wait_for):
            with self.assertRaises(LinkError):
                action()

    def test_accounts(self):
        (self.steam.root / "userdata/0/config").mkdir(parents=True)
        (self.steam.root / "userdata/anonymous/config").mkdir(parents=True)
        self.assertEqual(steamchanges.accounts(self.steam.root), ["1001"])


class InstallerTest(SteamTest):
    """A game starts with its installer first, and with its own exe later."""
    ID = 0x90000001

    def setUp(self):
        super().setUp()
        self.changes.add(self.steam.account, shortcut("New Game", self.ID), installer=True)
        self.prefix = self.steam.root / "steamapps/compatdata" / str(self.ID) / "pfx"
        self.exe = str(self.prefix / "drive_c/Game/blue.exe")

    def restart(self):
        self.changes.ask()
        self.changes.work()

    def waiting(self):
        return [entry["name"] for entry in self.changes.installers(steam.scan(self.steam.root).games)]

    def new_exe(self):
        return [str(g.exe) for g in steam.scan(self.steam.root).games if g.app_id == self.ID]

    def folder(self):
        return next(g.folder for g in self.changes.scan().games if g.app_id == self.ID)

    def test_the_whole_way(self):
        self.assertEqual(self.waiting(), [])  # it is not in Steam yet
        self.restart()
        self.assertEqual(self.message, "Added to Steam: New Game.")
        self.assertEqual((self.waiting(), self.changes.read()["new"]), (["New Game"], []))
        self.assertIsNone(self.folder())  # so nothing looks for saves there

        self.changes.installer_closed(self.ID)
        self.assertTrue(self.changes.read()["installers"][0]["closed"])
        before = self.steam.file.read_bytes()
        self.changes.choose_exe(self.ID, self.exe)
        self.assertEqual((self.waiting(), self.steam.file.read_bytes()), ([], before))
        self.assertIsNone(self.folder())
        self.assertIn("Let New Game start with blue.exe", self.changes.steps())
        self.restart()
        self.assertEqual(self.message, "New Game now starts with blue.exe.")
        self.assertEqual((self.new_exe(), self.names()), ([self.exe], ["Old One", "Old Two", "New Game"]))
        record = self.changes.read()
        self.assertEqual((record["new"], record["installers"], record["games"]), ([self.ID], [], []))
        self.assertEqual(self.folder(), Path(self.exe).parent)
        self.assertEqual(self.changes.backups()[0]["data"], before)

    def test_interrupted_at_any_point(self):
        for place in CHECKPOINTS:
            with self.subTest(place):
                self.setUp()
                self.restart()
                self.changes.choose_exe(self.ID, self.exe)
                self.changes.ask()
                with mock.patch.object(steamchanges, "checkpoint", side_effect=lambda name: self.stop(
                        name == place)), self.assertRaises(Stopped):
                    self.changes.work()
                self.changes = self.make()
                for _ in range(3):
                    self.changes.work()
                if self.changes.read()["games"]:  # it waits until Steam is closed
                    self.steam._close()
                    self.changes.ask()
                    self.changes.work()
                self.assertEqual((self.new_exe(), self.changes.read()["installers"]), ([self.exe], []))
                self.assertEqual(len(self.names()), 3)

    @staticmethod
    def stop(now):
        if now:
            raise Stopped

    def test_steam_does_not_come_back(self):
        self.restart()
        before = self.steam.file.read_bytes()
        self.changes.choose_exe(self.ID, self.exe)
        self.steam.bad_starts = 1
        self.restart()
        self.assertEqual(self.steam.file.read_bytes(), before)
        self.assertEqual(len(self.changes.read()["installers"]), 1)
        self.restart()  # the user tries it again
        self.assertEqual(self.new_exe(), [self.exe])

    def test_keep_the_installer(self):
        self.restart()
        before = self.steam.file.read_bytes()
        self.changes.keep_installer(self.ID)
        record = self.changes.read()
        self.assertEqual((record["new"], record["installers"], self.waiting()), ([self.ID], [], []))
        self.assertIsNotNone(self.folder())
        self.assertEqual(self.steam.file.read_bytes(), before)

    def test_another_choice_and_none(self):
        self.restart()
        self.changes.choose_exe(self.ID, self.exe)
        self.changes.choose_exe(self.ID, self.exe.replace("blue", "red"))
        self.assertEqual([g["exe"].count("red.exe") for g in self.changes.read()["games"]], [1])
        self.changes.drop(self.ID)
        self.assertEqual(self.waiting(), ["New Game"])  # it is asked again

    def test_changed_by_hand_in_steam(self):
        self.restart()
        self.changes.choose_exe(self.ID, self.exe)
        made = shortcuts.make("New Game", PLACE % "Hand", self.ID, WINDOWS)
        by_hand = shortcuts.change(self.steam.memory, made, shortcut("New Game", self.ID).exe, WINDOWS)
        self.steam.memory = by_hand
        self.restart()
        self.assertIn("New Game wasn’t changed. Its exe was already changed in Steam", self.message)
        self.assertEqual((self.steam.file.read_bytes(), self.waiting()), (by_hand, []))
        self.assertIsNotNone(self.folder())

    def test_together_with_a_new_game(self):
        self.restart()
        self.changes.choose_exe(self.ID, self.exe)
        self.wait_for("Second", 0x90000002)
        with self.assertRaisesRegex(ShortcutError, "already in Steam"):
            self.changes.add(self.steam.account, shortcuts.make("Third", self.exe, 0x90000003, WINDOWS))
        self.restart()
        self.assertEqual(self.message, "Added to Steam: Second. New Game now starts with blue.exe.")
        self.assertEqual(sorted(self.changes.read()["new"]), [self.ID, 0x90000002])

    def test_the_helper_notices_that_it_was_closed(self):
        self.restart()
        lines = []
        tool = helper.Helper(self.steam.root, self.state, True, lines.append, client=self.steam)
        programs = processes.Programs()
        programs.games = {self.ID: {7}}
        tool.tick(programs, 1000)
        self.assertEqual(tool.watcher.numbers, {7})  # so it wakes up at once when that ends
        self.assertFalse(self.changes.read()["installers"][0]["closed"])
        with lock("changes", self.state):
            tool.tick(processes.Programs(), 1010)  # something else is being changed right now
        tool.tick(processes.Programs(), 1020)
        self.assertTrue(self.changes.read()["installers"][0]["closed"])
        self.assertEqual(sum("An installer was closed" in line for line in lines), 1)
        self.assertEqual(tool.store.items(), [])  # and it did not look for saves

        self.changes.choose_exe(self.ID, self.exe)
        self.changes.ask()
        tool.refresh()
        game, = tool.list.here(tool.library.games)
        self.assertEqual((str(game.exe), Settings(self.state).choice(game)), (self.exe, LINK))
        self.assertEqual(tool.watcher.installers, set())

    def test_programs_in_the_prefix(self):
        drive = self.prefix / "drive_c"
        for place, size in (("windows/notepad.exe", 9), ("Program Files/Internet Explorer/iexplore.exe", 9),
                            ("Program Files (x86)/Steam/steam.exe", 9), ("Game/unins000.exe", 50), ("Game/Blue.EXE",
                             5), ("Game/tool.exe", 2),
                            ("Game/readme.txt", 9), ("Game/a/b/deep.exe", 99),
                            ("users/steamuser/AppData/Local/Temp/x/setup.exe", 9)):
            (drive / place).parent.mkdir(parents=True, exist_ok=True)
            (drive / place).write_bytes(b"x" * size)
        self.assertEqual([(exe.name, place) for exe, place in installed.programs(self.prefix)], [
            ("Blue.EXE", "C:\\Game"), ("tool.exe", "C:\\Game"), ("deep.exe", "C:\\Game\\a\\b"),
            ("unins000.exe", "C:\\Game")])
        self.assertEqual(installed.programs(None), [])
        self.assertEqual(installed.programs(self.base / "nothing"), [])


class EditTest(SteamTest):
    """A game that is in Steam already gets another name, exe or pictures."""
    ID = 0x80000001

    def setUp(self):
        super().setUp()
        self.grid = self.steam.file.with_name("grid")
        self.grid.mkdir()
        for name in ("%dp.jpg" % self.ID, "%d_logo.png" % self.ID, "%dp.png" % (self.ID + 1)):
            (self.grid / name).write_bytes(b"old " + name.encode())
        self.before = self.pictures()
        self.exe = PLACE % "Old One" if WINDOWS else "/games/Old One/game.exe"
        self.patched = self.exe.replace("game.exe", "patched.exe")

    def pictures(self, folder=None):
        return {p.name: p.read_bytes() for p in (folder or self.grid).iterdir()}

    def entry(self, data=None):
        return shortcuts.find(data or self.steam.file.read_bytes(), self.ID)

    def restart(self):
        self.changes.ask()
        self.changes.work()

    def edit_all(self):
        self.changes.edit(self.ID, name="青い小説")
        self.changes.edit(self.ID, exe=self.patched)
        self.changes.edit(self.ID, art=[("cover", b"new cover"), ("logo", None), ("banner", b"wide")])

    def check_all(self):
        now = self.entry()
        self.assertEqual((now.name, now.exe), ("青い小説", '"%s"' % self.patched))
        self.assertEqual(self.pictures(), {
            "%dp.png" % self.ID: b"new cover", "%d.png" % self.ID: b"wide",
            "%dp.png" % (self.ID + 1): self.before["%dp.png" % (self.ID + 1)]})
        self.assertEqual(self.names()[1:], ["Old Two"])

    def test_the_whole_way(self):
        self.edit_all()
        self.assertEqual((self.steam.file.read_bytes(), self.pictures()), (self.old, self.before))
        self.assertEqual(self.changes.steps()[2:], [
            "Rename Old One to 青い小説", "Let 青い小説 start with patched.exe",
            "Change the pictures of 青い小説"])
        self.assertEqual(self.changes.art(self.ID), {"cover": b"new cover", "banner": b"wide"})
        with mock.patch.object(steamchanges, "_contents", return_value=None):
            problems = self.changes._plan_art([{"app_id": self.ID, "name": "Blue", "art": ["banner"]}], self.base)[1]
        self.assertEqual(problems, ["The wide cover of Blue is missing."])
        self.restart()
        self.check_all()
        self.assertEqual(self.message, "Old One is now called 青い小説. 青い小説 now starts with patched.exe."
                                       " The pictures of 青い小説 were changed.")
        record = self.changes.read()  # it is not a new game, so nobody's answer about its saves changes
        self.assertEqual((record["new"], record["games"], record["mine"]), ([], [], []))
        self.assertEqual(self.changes.mine(), set())
        backup = self.changes.backups()[0]
        self.assertEqual(backup["data"], self.old)
        kept = self.pictures(self.changes.backups_folder / backup["id"] / "grid")
        self.assertEqual(kept, {k: v for k, v in self.before.items() if str(self.ID) in k})
        self.assertEqual(list(self.changes.art_folder.iterdir()), [])

    def test_interrupted_at_any_point(self):
        for place in (*CHECKPOINTS, "art backed up", "art"):
            with self.subTest(place):
                self.setUp()
                self.edit_all()
                self.changes.ask()
                with mock.patch.object(steamchanges, "checkpoint", side_effect=lambda name:
                                       InstallerTest.stop(name == place)), self.assertRaises(Stopped):
                    self.changes.work()
                self.changes = self.make()
                for _ in range(3):
                    self.changes.work()
                if self.changes.read()["games"]:
                    self.steam._close()
                    self.changes.work()
                self.check_all()
                self.assertFalse(self.changes.read()["games"])

    def test_steam_does_not_come_back(self):
        self.edit_all()
        self.steam.bad_starts = 1
        self.restart()
        self.assertEqual((self.steam.memory, self.pictures()), (self.old, self.before))
        self.restart()  # the user tries it again
        self.check_all()

    def test_remove(self):
        self.changes.art_folder.joinpath(str(self.ID)).mkdir(parents=True)  # the app had added it
        self.changes.remove(self.ID)
        self.assertEqual(self.steam.file.read_bytes(), self.old)  # nothing until the restart
        self.assertEqual(self.changes.steps()[2:], ["Remove from Steam: Old One"])
        with self.assertRaisesRegex(backend_error(), "removed from Steam when it restarts"):
            self.changes.edit(self.ID, name="Other")
        with self.assertRaisesRegex(backend_error(), "already waiting"):
            self.changes.remove(self.ID)
        self.restart()
        self.assertEqual(self.names(), ["Old Two"])
        self.assertIsNone(self.entry())
        self.assertEqual(self.message, "Removed from Steam: Old One.")
        self.assertEqual(self.pictures(), {"%dp.png" % (self.ID + 1): self.before["%dp.png" % (self.ID + 1)]})
        record = self.changes.read()
        self.assertEqual((record["new"], record["games"], record["mine"]), ([], [], []))
        self.assertNotIn(self.ID, self.changes.mine())
        self.assertEqual(self.changes.backups()[0]["data"], self.old)

    def test_remove_interrupted_at_any_point(self):
        for place in (*CHECKPOINTS, "art backed up", "art"):
            with self.subTest(place):
                self.setUp()
                self.changes.remove(self.ID)
                self.changes.ask()
                with mock.patch.object(steamchanges, "checkpoint", side_effect=lambda name:
                                       InstallerTest.stop(name == place)), self.assertRaises(Stopped):
                    self.changes.work()
                self.changes = self.make()
                for _ in range(3):
                    self.changes.work()
                if self.changes.read()["games"]:
                    self.steam._close()
                    self.changes.work()
                self.assertEqual(self.names(), ["Old Two"])
                self.assertFalse(self.changes.read()["games"])

    def test_remove_and_steam_does_not_come_back(self):
        self.changes.remove(self.ID)
        self.steam.bad_starts = 1
        self.restart()
        self.assertEqual((self.steam.memory, self.pictures()), (self.old, self.before))
        self.restart()  # the user tries it again
        self.assertEqual(self.names(), ["Old Two"])

    def test_can_it_be_removed(self):
        self.assertFalse(self.changes.check_remove(self.ID))
        self.assertEqual(self.changes.read()["games"], [])  # it only looks
        self.changes.remove(self.ID)
        self.assertTrue(self.changes.check_remove(self.ID))  # it waits already
        self.changes.drop(self.ID)
        self.changes.edit(self.ID, name="Other")
        with self.assertRaisesRegex(backend_error(), "already waiting"):
            self.changes.check_remove(self.ID)

    def test_keep_it_after_all(self):
        self.changes.remove(self.ID)
        self.changes.drop(self.ID)
        self.restart()
        self.assertEqual((self.steam.file.read_bytes(), self.pictures()), (self.old, self.before))

    def test_only_pictures(self):
        self.changes.edit(self.ID, art=[("cover", b"new")])
        self.restart()
        self.assertEqual(self.steam.file.read_bytes(), self.old)
        self.assertEqual(self.pictures()["%dp.png" % self.ID], b"new")
        self.assertNotIn("%dp.jpg" % self.ID, self.pictures())
        self.assertEqual(self.message, "The pictures of Old One were changed.")

    def test_back_to_what_it_was(self):
        self.edit_all()
        self.changes.edit(self.ID, name="Old One", exe=self.exe)
        self.assertEqual(self.changes.steps()[2:], ["Change the pictures of Old One"])
        self.changes.drop(self.ID)
        self.assertEqual((self.changes.read()["games"], list(self.changes.art_folder.iterdir())), ([], []))
        self.changes.edit(self.ID, name=" Old One ")
        self.assertEqual(self.changes.read()["games"], [])

    def test_refused(self):
        for wrong, reason in (({"name": "old two"}, "already a game called"), ({"name": " "}, "needs a name"),
                              ({"exe": PLACE % "Old Two"}, "already in Steam, as Old Two")):
            with self.subTest(wrong), self.assertRaisesRegex(LinkError, reason):
                self.changes.edit(self.ID, **wrong)
        with self.assertRaisesRegex(LinkError, "isn’t in Steam any more"):
            self.changes.edit(0x80000009, name="x")
        self.assertEqual(self.changes.read()["games"], [])

    def test_changed_by_hand_in_the_meantime(self):
        self.changes.edit(self.ID, exe=self.patched)
        hand = shortcuts.find(self.old, self.ID)
        self.steam.memory = shortcuts.change(self.old, steamchanges.replace(hand, name="By Hand"), hand.exe,
                                             WINDOWS, hand.name)
        self.steam._close()
        self.steam._open()
        self.changes.edit(self.ID, art=[("cover", b"new")])  # the new name is not taken back by this
        self.restart()
        self.assertEqual((self.entry().name, self.entry().exe), ("By Hand", '"%s"' % self.patched))

        self.changes.edit(self.ID, name="Mine")
        self.steam.memory = shortcuts.change(self.steam.memory, steamchanges.replace(
            self.entry(), name="Again"), self.entry().exe, WINDOWS, "By Hand")
        self.restart()
        self.assertIn("Its name was already changed in Steam", self.message)
        self.assertEqual(self.entry().name, "Again")

    def test_games_that_the_app_has_added(self):
        self.changes.add(self.steam.account, shortcut("New Game", 0x90000001), [("cover", b"first")])
        self.assertEqual(self.changes.mine(), set())  # it only waits
        self.restart()
        self.assertEqual(self.changes.mine(), {0x90000001})
        write_json(self.changes.path, dict(self.changes.read(), mine=[]))  # from an older version
        self.assertEqual(self.changes.mine(), {0x90000001})
        self.changes.edit(0x90000001, art=[("cover", b"second")])
        self.restart()
        self.assertEqual(self.changes.art(0x90000001), {"cover": b"second"})
        self.assertEqual((self.changes.art_folder / str(0x90000001) / "cover.png").read_bytes(), b"second")

    def test_not_while_it_starts_with_its_installer(self):
        self.changes.add(self.steam.account, shortcut("New Game", 0x90000001), installer=True)
        self.restart()
        with self.assertRaisesRegex(LinkError, "still starts with its installer"):
            self.changes.edit(0x90000001, name="Other")


class RestoreTest(SteamTest):
    def setUp(self):
        super().setUp()
        self.wait_for()
        self.changes.ask()
        self.changes.work()
        self.changes.adopted()
        self.steam.calls.clear()
        self.backup = self.changes.backups()[0]["id"]

    def test_restore(self):
        self.assertEqual(self.changes.lost_by_restoring(self.backup), ["New Game"])
        with_game = self.steam.file.read_bytes()
        self.changes.ask(restore=self.backup)
        self.changes.work()
        self.assertEqual(self.steam.calls, ["close", "start"])
        self.assertEqual((self.steam.memory, self.steam.file.read_bytes()), (self.old, self.old))
        self.assertIn("is back as it was on", self.message)
        self.assertEqual(self.changes.backups()[0]["data"], with_game)  # so it can be undone too

    def test_not_now(self):
        self.steam.busy_text = "A game is running."
        self.changes.ask(restore=self.backup)
        self.changes.work()
        self.assertEqual(self.names()[2:], ["New Game"])
        self.assertIn("Try it again later.", self.message)
        self.assertFalse(self.changes.has_work())

    def test_damaged_backup(self):
        (self.changes.backups_folder / self.backup / "shortcuts.vdf").write_bytes(b"x")
        self.assertEqual(self.changes.backups(), [])
        for wrong in (self.backup, "..", "20200101-000000-000000"):
            with self.assertRaises(LinkError):
                self.changes.ask(restore=wrong)
        self.assertFalse(self.changes.has_work())


class InterruptedTest(SteamTest):
    def stop_at(self, place):
        def stop(name):
            if name == place:
                raise Stopped

        with mock.patch.object(steamchanges, "checkpoint", stop), self.assertRaises(Stopped):
            self.changes.work()
        self.changes = self.make()  # the app starts again

    def check(self, old):
        names = shortcuts.names(self.steam.file.read_bytes())
        self.assertEqual(names.count("New Game"), 1)
        self.assertTrue(self.steam.file.read_bytes().startswith(old[:-2]))
        self.assertEqual(self.changes.read()["new"], [0x90000001])
        self.assertFalse(self.changes.read()["step"])
        self.assertLessEqual(self.steam.calls.count("close"), 1)

    def test_repaired_at_once(self):
        for place in CHECKPOINTS:
            with self.subTest(place):
                self.setUp()
                self.wait_for()
                self.changes.ask()
                self.stop_at(place)
                self.assertTrue(self.changes.has_work())
                self.changes.work()
                if place == "closing":  # Steam was never closed, and is not closed now
                    self.assertEqual((self.steam.calls, self.names()), ([], ["Old One", "Old Two"]))
                    continue
                self.check(self.old)
                self.assertTrue(self.steam.is_open())

    def test_steam_is_not_held_for_ever(self):
        self.wait_for()
        self.changes.ask()
        self.stop_at("written")
        self.steam.held = True  # the power went out, so nobody released it
        self.changes.work()
        self.assertFalse(self.steam.held)

    def test_steam_was_opened_before_the_repair(self):
        for place in CHECKPOINTS[1:]:
            with self.subTest(place):
                self.setUp()
                self.wait_for()
                self.changes.ask()
                self.stop_at(place)
                self.steam._open()
                self.changes.work()
                self.steam._close()
                self.changes.work()
                self.check(self.old)

    def test_after_a_long_time_steam_is_not_started(self):
        self.wait_for()
        self.changes.ask()
        self.stop_at("written")
        write_json(self.changes.path, dict(self.changes.read(), at=time.time() - 9999))
        self.changes.work()
        self.check(self.old)
        self.assertFalse(self.steam.is_open())

    def test_while_the_backup_is_put_back(self):
        self.wait_for()
        self.steam.bad_starts = 1
        self.changes.ask()
        self.stop_at("put back")
        self.changes.work()
        self.assertEqual(self.steam.memory, self.old)
        self.assertEqual(self.changes.read()["new"], [])


class HelperTest(SteamTest):
    def helper(self, apply=True):
        self.lines = []
        return helper.Helper(self.steam.root, self.state, apply, self.lines.append,
                             client=self.steam)

    def test_new_game_joins_the_list_and_is_linked_without_asking(self):
        tool = self.helper()
        tool.refresh()
        self.assertFalse(tool.has_news())
        self.wait_for()
        self.assertFalse(tool.has_news())
        self.changes.ask()
        self.assertTrue(tool.has_news())
        tool.refresh()
        self.assertIn("  Added to Steam: New Game.", self.lines)
        game, = tool.list.here(tool.library.games)
        self.assertEqual((game.name, Settings(self.state).choice(game)), ("New Game", LINK))
        self.assertFalse(tool.has_news())

    def test_saves_that_should_not_sync(self):
        self.changes.add(self.steam.account, shortcut("Only In Steam", 0x90000002), sync=False)
        self.wait_for()
        self.changes.ask()
        self.changes.work()  # interrupted before the app noted it down
        tool = self.helper()
        tool.refresh()
        self.assertEqual(self.names(), ["Old One", "Old Two", "Only In Steam", "New Game"])
        self.assertEqual([g.name for g in tool.list.here(tool.library.games)], ["New Game"])
        chosen = {g.name: Settings(self.state).choice(g) for g in tool.library.games}
        self.assertEqual((chosen["New Game"], chosen["Only In Steam"]), (LINK, IGNORE))
        record = self.changes.read()
        self.assertEqual((record["new"], record["no_sync"]), ([], []))

    def test_the_answer_survives_a_failed_try(self):
        self.changes.add(self.steam.account, shortcut("Only In Steam", 0x90000002), sync=False)
        self.steam.memory = shortcuts.add(self.old, shortcut("Only In Steam", 0x80000009), WINDOWS)
        self.changes.ask()
        self.changes.work()
        game, = self.changes.read()["games"]
        self.assertEqual((game["sync"], game["held"]), (False, True))

    def test_steam_that_does_not_close(self):
        """Seen on a Deck: the window went away, but Steam went on. Then the user closed it."""
        tool = self.helper()
        tool.tick({}, 1000)
        self.wait_for()
        self.changes.ask()
        with mock.patch.object(self.steam, "close"):
            tool.tick({}, 1010)
        self.assertIn("Close Steam yourself with “Exit” in its menu", self.message)
        self.assertEqual((self.names(), self.steam.calls), (["Old One", "Old Two"], []))
        tool.tick({}, 1075)  # the wait was long
        self.assertNotIn("The device was asleep.", self.lines)
        self.steam.close()
        tool.tick({}, 1080)
        self.assertEqual(self.names(), ["Old One", "Old Two", "New Game"])
        self.assertEqual(self.steam.calls, ["close"])  # the app does not start it either
        self.assertEqual([g.name for g in tool.list.here(tool.library.games)], ["New Game"])
        tool.tick({}, 1085)
        tool.tick({}, 2000)
        self.assertIn("The device was asleep.", self.lines)

    def test_interrupted_before_it_joined_the_list(self):
        self.wait_for()
        self.changes.ask()
        self.changes.work()
        tool = self.helper()
        self.assertTrue(tool.has_news())
        tool.refresh()
        self.assertEqual([g.name for g in tool.list.here(tool.library.games)], ["New Game"])
        self.assertEqual(self.steam.calls, ["close", "start"])

    def test_preview(self):
        self.wait_for()
        self.changes.ask()
        before = self.changes.path.read_bytes()
        tool = self.helper(apply=False)
        tool.refresh()
        self.assertFalse(tool.has_news())
        self.assertIn("Would change Steam's list of games: Close Steam > Back up Steam’s list of games"
                      " > Add to Steam: New Game > Start Steam again.", self.lines)
        self.assertEqual((self.steam.calls, self.changes.path.read_bytes()), ([], before))

    def test_waits_for_another_change(self):
        self.wait_for()
        self.changes.ask()
        tool = self.helper()
        with lock("changes", self.state):
            tool.refresh()
        self.assertEqual(self.steam.calls, [])
        self.assertFalse(tool._steam_waits())
        tool._steam_at = 0
        tool.refresh()
        self.assertEqual(self.steam.calls, ["close", "start"])


class ClientTest(SteamTest):
    """The part for the real Steam, with made-up processes, and without starting anything."""

    def setUp(self):
        super().setUp()
        self.started, self.runtime = [], self.base / "runtime"
        self.runtime.mkdir()
        for patch in (mock.patch.object(subprocess, "Popen", lambda command, **more:
                                        self.started.append((command, more))),
                      mock.patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.runtime))):
            patch.start()
            self.addCleanup(patch.stop)

    def client(self, windows, programs=(), games=()):
        found = processes.Programs()
        found.games = {number: set() for number in games}
        for name, value in (("_windows_programs", lambda: [(5, str(p)) for p in programs]),
                            ("list_programs", lambda: found)):
            patch = mock.patch.object(processes, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        return steamclient.Client(self.steam.root, windows)

    def test_only_the_steam_in_this_folder_counts(self):
        root = Path(self.steam.root)
        self.assertTrue(self.client(True, [root / "steam.exe"]).is_open())
        self.assertFalse(self.client(True, [self.base / "Other/steam.exe", root / "bin/steam.exe",
                                            root / "steamwebhelper.exe"]).is_open())

    def test_only_a_program_of_the_mock_folder_is_started(self):
        with mock.patch.object(steamclient.Client, "game_mode", return_value=False), \
                mock.patch.object(steamclient.shutil, "which", return_value=None), \
                mock.patch.object(subprocess, "Popen", subprocess.Popen):
            windows = self.client(True)
            windows.close()
            windows.start()
            self.client(False).start()
            program = str(self.steam.root / "steam.exe")
            self.assertEqual([c for c, _ in self.started], [
                [program, "-shutdown"], [program], [str(self.steam.root / "steam.sh")]])

    def test_both_steams_of_a_deck_are_asked_to_end(self):
        """Seen on a Deck: after -shutdown the outer Steam started the inner one again."""
        with mock.patch.object(steamclient.Client, "game_mode", return_value=False), \
                mock.patch.object(steamclient, "_linux_numbers", return_value={9, 6}) as find, \
                mock.patch.object(os, "kill", side_effect=[ProcessLookupError, None]) as kill:
            self.client(False).close()
        find.assert_called_once_with({"steam"}, self.client(False).root)
        self.assertEqual(kill.mock_calls, [mock.call(6, signal.SIGTERM), mock.call(9, signal.SIGTERM)])
        self.assertEqual(self.started, [])

    def test_a_deck_starts_steam_like_its_icon(self):
        """Seen on a Deck: after steam.sh without -pipewire Remote Play said "Capture Failed"."""
        before = ["systemd-run", "--user", "--collect", "--quiet", "--unit=app-steam@ID.service",
                  "--property=PartOf=graphical-session.target"]
        root, names = self.client(False).root, set()
        for real, program in ((root, "/usr/bin/steam"),
                              (self.base / "Real", str(root / "steam.sh"))):  # this is a mock one
            self.started.clear()
            with mock.patch.object(steamclient.Client, "game_mode", return_value=False), \
                    mock.patch.object(steamclient.steam, "find_steam", return_value=real), \
                    mock.patch.object(steamclient.shutil, "which", lambda name: "/usr/bin/" + name):
                self.client(False).start()
            command = self.started[0][0]
            names.add(command[4])
            self.assertEqual([re.sub("@[0-9a-f]{32}[.]", "@ID.", w) for w in command],
                             [*before, program])
        self.assertEqual(len(names), 2)  # a new one each time, or the second start would fail

    def test_game_mode_does_not_start_steam(self):
        with mock.patch.object(steamclient, "_linux_numbers", return_value={7}), \
                mock.patch.object(steamclient, "_linux_names", return_value={"steam", "gamescope-wl"}):
            client = self.client(False)
            self.assertTrue(client.game_mode())
            self.assertTrue(client.is_open())
            hold = self.runtime / steamclient.HOLD
            hold.touch()
            with mock.patch.object(deck, "_run", return_value=(0, "")) as run:
                client.start()
        self.assertFalse(hold.exists())  # the system may start it now
        self.assertEqual(run.mock_calls, [mock.call(
            ["systemctl", "--user", "start", "--no-block", "steam-launcher.service"])])
        self.assertEqual(self.started, [])

    def hold(self, real=True, **values):
        """Get ready in Game Mode. Returns what hold() says, and what systemctl was asked to do."""
        asked, client = [], self.client(False)
        values = dict({"ActiveState": "active", "UpheldBy": "gamescope-session.target",
                       "ActiveEnterTimestampMonotonic": "1000000"}, **values)

        def run(words):
            asked.append(words[2])
            if words[2] != "show":
                return 0, ""
            drop_in = self.runtime / "systemd/user/steam-launcher.service.d/shiroha-chan.conf"
            loaded = "daemon-reload" in asked and values.get("loads", True) and drop_in.is_file()
            return 0, "\n".join("%s=%s" % (name, values.get(name, steamclient.HOLD if loaded else ""))
                                for name in words[-1].partition("=")[2].split(","))

        with mock.patch.object(steamclient.Client, "game_mode", return_value=True), \
                mock.patch.object(steamclient.steam, "find_steam",
                                  return_value=client.root if real else self.base), \
                mock.patch.object(steamclient.time, "monotonic", return_value=500), \
                mock.patch.object(deck, "_run", run):
            return client.hold(), asked

    def test_the_system_waits_in_game_mode(self):
        hold = self.runtime / steamclient.HOLD
        self.assertEqual(self.hold(), ("", ["show", "daemon-reload", "show"]))
        self.assertTrue(hold.exists())
        text = (self.runtime / "systemd/user/steam-launcher.service.d/shiroha-chan.conf").read_text()
        self.assertIn('\nExecStartPre=-/usr/bin/timeout 20 /bin/sh -c "while [ -e'
                      ' %t/shiroha-chan-holds-steam ]; do sleep 0.1; done"\n', text)
        self.client(False).release()
        self.assertFalse(hold.exists())
        self.client(False).release()  # nothing to do

    def test_not_ready_in_game_mode(self):
        for values, text in (({"ActiveState": "inactive"}, "can’t be restarted"),
                             ({"UpheldBy": ""}, "can’t be restarted"),  # it would stay closed
                             ({"real": False}, "can’t be restarted"),
                             ({"loads": False}, "can’t be restarted"),
                             ({"ActiveEnterTimestampMonotonic": "450000000"}, "only just started")):
            with self.subTest(values):
                self.assertIn(text, self.hold(**values)[0])
                self.assertFalse((self.runtime / steamclient.HOLD).exists())
        with mock.patch.object(steamclient.Client, "game_mode", return_value=False):
            self.assertEqual(self.client(False).hold(), "")  # nothing to do in Desktop Mode

    def test_game_mode_closes_the_inner_steam_first(self):
        """The system kills what is left as soon as the outer one has ended."""
        running, ended = {5, 9}, []

        def kill(number, how):
            ended.append((number, set(running)))
            running.discard(number)

        with mock.patch.object(steamclient.Client, "game_mode", return_value=True), \
                mock.patch.object(steamclient, "_linux_numbers", lambda names, inside: set(running)), \
                mock.patch.object(steamclient, "_inside_others", return_value={5}), \
                mock.patch.object(os, "kill", kill):
            self.client(False).close()
            self.assertEqual(ended, [(5, {5, 9}), (9, {9})])
            running.update({5, 9})
            ended.clear()
            with mock.patch.object(os, "kill", lambda number, how: ended.append(number)), \
                    mock.patch.object(steamclient, "INNER_WAIT", 0.05):
                self.client(False).close()
            self.assertEqual(ended, [5])  # it did not close, so the outer one is left alone

    def test_inside_others(self):
        proc = self.base / "tree"
        for number, name, above in ((1, "systemd", 0), (5, "steam", 4), (4, "sh (x) y", 1),
                                    (8, "bash", 5), (9, "steam", 8), (12, "steam", 99)):
            (proc / str(number)).mkdir(parents=True)
            (proc / str(number) / "stat").write_text("%d (%s) S %d 0 0" % (number, name, above))
        self.assertEqual(steamclient._inside_others({5, 9, 12, 77}, proc), {9})

    def test_busy(self):
        none = mock.patch.object(steamclient, "_updating_marks", return_value=set())
        with none:
            self.assertEqual(self.client(True).busy(), "")
            self.assertEqual(self.client(True, games=[0x80000001]).busy(), "Old One is running.")
            self.assertEqual(self.client(True, games=[12]).busy(), "A game is running.")
            place = self.steam.root / "steamapps/downloading/400/data"
            place.mkdir(parents=True)
            (place / "part").write_bytes(b"x")
            self.assertEqual(self.client(True).busy(), "Steam is downloading something.")
            os.utime(place / "part", (1, 1))  # a paused one
            self.assertEqual(self.client(True).busy(), "")

    def test_updating_marks(self):
        apps = {"100": {"Updating": 1}, "200": {"Updating": 0}, "300": {}, "x": {"Updating": 1}}
        with mock.patch.dict(sys.modules, winreg=Registry(apps)):
            self.assertEqual(steamclient._updating_marks(), {100})
        with mock.patch.dict(sys.modules, winreg=Registry(None)):
            self.assertEqual(steamclient._updating_marks(), set())

    def test_processes_of_the_deck(self):
        links = {"5": "/home/user/Steam/steamrt64/steam", "6": "/home/user/Steam/x/steamwebhelper",
                 "8": "/opt/other/steam", "self": "/usr/bin/python"}
        proc = self.base / "proc"
        for name in list(links) + ["9"]:
            (proc / name).mkdir(parents=True)

        def readlink(path):
            if Path(path).parent.name not in links:
                raise PermissionError
            return links[Path(path).parent.name]

        with mock.patch.object(steamclient.os, "readlink", readlink):
            find = steamclient._linux_numbers
            self.assertEqual(find({"steam"}, Path("/home/user/Steam"), proc), {5})
            # SteamOS hides the place of gamescope, because it has special rights. Seen on a Deck
            (proc / "9/comm").write_text("gamescope-wl\n")
            self.assertEqual(find({"gamescope-wl"}, Path("/"), proc), set())
            self.assertEqual(steamclient._linux_names(proc), {"gamescope-wl"})


class ToolTest(unittest.TestCase):
    def test_every_story_ends_well(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = try_restart.main([])
        self.assertEqual(code, 0, output.getvalue())
        self.assertEqual(output.getvalue().count("are unchanged: yes"), 6)


if __name__ == "__main__":
    unittest.main()
