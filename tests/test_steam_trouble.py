"""Tests for changes to Steam that go wrong halfway. A pretend Steam in temporary folders only."""

import os
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_steamchanges as base  # noqa: E402
from pretend_steam import localconfig as pretend_config  # noqa: E402
from shiroha import localconfig, notes, processes, shortcuts, steam, steamchanges, steamclient  # noqa: E402
from test_notes import note_entry  # noqa: E402

OLD, NEW = 0x80000001, 0x90000001
LINE = '"D:\\x\\blue.exe" %command%'


class TroubleTest(base.SteamTest):
    def setUp(self):
        super().setUp()
        self.grid = self.steam.file.with_name("grid")
        self.grid.mkdir()
        self.cover = self.grid / ("%dp.png" % OLD)
        self.cover.write_bytes(b"cover")

    def restart(self):
        self.changes.ask()
        self.changes.work()

    def switch(self):
        """A switcheroo waits too, so that the second file changes."""
        self.steam.config.write_bytes(pretend_config({100: ""}))
        self.steam._open()
        self.config = self.steam.config.read_bytes()
        self.changes.let_switch(100, "Eden*", "D:\\x\\blue.exe")

    def in_use(self, *names):
        """Another program has these files of Steam open."""
        real, folder = os.replace, self.steam.file.parent

        def replace(source, target):
            if Path(target).name in names and Path(target).parent in (folder, self.grid):
                raise PermissionError(13, "in use")
            real(source, target)

        return mock.patch.object(steamchanges.os, "replace", replace)

    def stop_at(self, place):
        def stop(name):
            if name == place:
                raise base.Stopped

        with mock.patch.object(steamchanges, "checkpoint", stop), self.assertRaises(base.Stopped):
            self.changes.work()
        self.changes = self.make()

    def drafts(self):
        return [p.name for p in self.steam.file.parent.rglob("*.shiroha")]

    # ------------------------------------------------------------ one game has a problem

    @unittest.skipUnless(base.WINDOWS, "Locale Emulator is for Windows")
    def test_one_bad_game_does_not_stop_the_others(self):
        program = self.base / "LE" / "LEProc.exe"
        program.parent.mkdir()
        program.touch()
        for number, (name, through) in enumerate((("Good", ""), ("Bad", str(program))), NEW):
            exe = self.base / name / "game.exe"
            exe.parent.mkdir()
            exe.touch()
            self.changes.add(self.steam.account, shortcuts.make(name, exe, number, True, bool(through)),
                             leproc=through)
        program.unlink()
        self.restart()
        self.assertEqual(self.names(), ["Old One", "Old Two", "Good"])
        self.assertIn("Added to Steam: Good.", self.message)
        self.assertIn("Bad wasn’t added. Locale Emulator wasn’t found", self.message)
        self.assertEqual([(g["name"], g["held"]) for g in self.changes.read()["games"]], [("Bad", True)])
        self.steam.calls.clear()
        self.restart()  # alone, it is no reason to close Steam
        self.assertEqual(self.steam.calls, [])
        self.assertIn("Steam wasn’t closed", self.message)

    # ------------------------------------------------------------ a file is in use

    def test_second_file_in_use(self):
        self.wait_for()
        self.switch()
        with self.in_use("localconfig.vdf"):
            self.restart()
        self.assertEqual((self.steam.memory, self.steam.config.read_bytes()), (self.old, self.config))
        self.assertIn("Steam’s list of games wasn’t changed.", self.message)
        self.assertEqual(self.drafts(), [])
        self.assertTrue(self.steam.is_open())
        self.restart()
        self.assertEqual(self.names(), ["Old One", "Old Two", "New Game"])

    def test_pictures_come_back_if_the_list_is_in_use(self):
        self.changes.remove(OLD)
        with self.in_use("shortcuts.vdf"):
            self.restart()
        self.assertEqual((self.steam.file.read_bytes(), self.cover.read_bytes()), (self.old, b"cover"))
        self.assertIn("wasn’t changed", self.message)
        self.assertEqual(self.drafts(), [])

    def test_it_says_so_if_it_can_not_be_taken_back(self):
        self.changes.remove(OLD)
        with self.in_use("shortcuts.vdf", self.cover.name):
            self.restart()
        self.assertNotIn("wasn’t changed", self.message)
        self.assertIn("couldn’t undo it", self.message)
        self.restart()
        self.assertEqual(self.names(), ["Old Two"])

    # ------------------------------------------------------------ the power goes out

    def test_the_first_backup_counts_after_an_interruption(self):
        for place in ("backed up", "art backed up", "art", "list written", "written"):
            with self.subTest(place):
                self.setUp()
                self.changes.remove(OLD)
                self.wait_for()
                self.switch()
                self.changes.ask()
                self.stop_at(place)
                self.steam.bad_starts = 1
                self.changes.work()
                self.assertIn("put Steam’s list of games back as it was", self.message)
                self.assertEqual((self.steam.memory, self.steam.config.read_bytes(), self.cover.read_bytes()),
                                 (self.old, self.config, b"cover"))
                self.assertEqual(len(self.changes.backups()), 1)
                self.restart()
                self.assertEqual(self.names(), ["Old Two", "New Game"])
                self.assertEqual(localconfig.options(self.steam.config.read_bytes(), 100), LINE)
                self.assertFalse(self.cover.exists())

    def test_what_the_user_changed_in_between_is_kept(self):
        self.wait_for()
        self.changes.ask()
        self.stop_at("list written")
        both = shortcuts.add(self.steam.file.read_bytes(), base.shortcut("By Hand", 0x80000009), base.WINDOWS)
        self.steam.file.write_bytes(both)
        self.steam.bad_starts = 1
        self.changes.work()
        self.assertEqual(self.names(), ["Old One", "Old Two", "New Game", "By Hand"])

    # ------------------------------------------------------------ what is not a game

    def test_the_app_itself_in_steam_on_a_pc(self):
        for app in ("Shiroha-chan\\shiroha.pyz", "app\\shiroha-0123456789ab.pyz"):
            for in_target in (True, False):
                python, words = '"C:\\Apps\\python\\pythonw.exe"', '"C:\\Apps\\%s" tray --open' % app
                entry = shortcuts.Shortcut(NEW, "Shiroha-chan", python + " " + words if in_target else python,
                                           "C:\\Apps\\", "" if in_target else words)
                data = self.old[:-2] + shortcuts.encode(2, entry.values) + self.old[-2:]
                self.steam.file.write_bytes(data)
                library = steam.scan(self.steam.root, True)
                self.assertEqual([g.name for g in library.games], ["Old One", "Old Two"])
                running = processes.Programs()
                with mock.patch.object(steamclient.processes, "list_programs", return_value=running), \
                        mock.patch.object(steamclient, "_updating_marks", return_value=set()):
                    running.games = {NEW: set()}
                    self.assertEqual(steamclient.Client(self.steam.root, True).busy(), "")
                    running.games[OLD] = set()
                    self.assertEqual(steamclient.Client(self.steam.root, True).busy(), "Old One is running.")

    # ------------------------------------------------------------ names, and other kinds of Steam

    def test_names_of_only_signs(self):
        def add(data, name, number):
            return shortcuts.add(data, replace(base.shortcut("x%d" % number, number), name=name), base.WINDOWS)

        data = add(add(self.old, "!!!", NEW), "\u2606\u2606", NEW + 1)
        self.assertEqual(shortcuts.names(data)[2:], ["!!!", "\u2606\u2606"])
        with self.assertRaisesRegex(shortcuts.ShortcutError, "already a game called"):
            add(data, "! !!", NEW + 2)

    def test_other_devices_tell_names_of_signs_apart(self):
        game = steam.Game(NEW, "!!!", False, Path("/a"), Path("/a/a.exe"), "", None)
        self.assertIsNone(notes.match(note_entry(title="\u2606\u2606", exe="b.exe"), [game])[0])
        self.assertIs(notes.match(note_entry(title="!!!", exe="b.exe"), [game])[0], game)

    def test_a_flatpak_is_named(self):
        with mock.patch.object(steam.sys, "platform", "linux"):
            self.assertEqual(steam.not_found(self.base), "Steam wasn’t found.")
            (self.base / ".var/app/com.valvesoftware.Steam").mkdir(parents=True)
            self.assertIsNone(steam.find_steam(self.base))
            self.assertIn("Flatpak", steam.not_found(self.base))

    def test_a_steam_that_has_replaced_its_own_program_is_open(self):
        proc, root = self.base / "proc", Path("/home/user/Steam")
        (proc / "12").mkdir(parents=True)
        with mock.patch.object(steamclient.os, "readlink", return_value="/home/user/Steam/x/steam (deleted)"):
            self.assertEqual(steamclient._linux_numbers({"steam"}, root, proc), {12})


if __name__ == "__main__":
    unittest.main()
