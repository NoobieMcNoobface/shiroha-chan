"""Tests for games that Steam starts from another folder than their own. Temporary folders only."""

import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import (attention, backend, helper, linking, links, notes, processes, saves,  # noqa: E402
                     steam, syncthing)
from test_notes import Device, TempTest, sync  # noqa: E402


class ElsewhereTest(TempTest):
    """On the Deck the game is inside Steam's folder for it. On the PC it is somewhere else."""

    def setUp(self):
        super().setUp()
        self.pc, self.deck = Device(self.base, "pc"), Device(self.base, "deck")
        self.real = self.base / "Some Library/Blue Novel/GAME1"
        self.program = self.real / "blue_dl.exe"
        self.saves = self.real / "save"
        self.saves.mkdir(parents=True)
        self.program.write_bytes(b"program")
        self.open_now = {}
        for patch in (mock.patch.object(saves, "windows_user_folders", return_value={}),
                      mock.patch.object(syncthing, "arrival_problem", return_value=""),
                      mock.patch.object(syncthing, "folder_problem", return_value=""),
                      mock.patch.object(syncthing, "connect",
                                        side_effect=syncthing.SyncthingError("Off.")),
                      mock.patch.object(processes, "list_programs", side_effect=lambda: self.open_now)):
            patch.start()
            self.addCleanup(patch.stop)

    def window(self, device):
        made = backend.Backend(self.base, device.state)
        made.library = steam.Library(self.base, [self.base], device.games, [])
        return made

    def deck_first(self):
        inside = self.deck.game.folder / "GAME1/save"
        inside.mkdir(parents=True)
        (inside / "1.sav").write_bytes(b"deck")
        made = self.window(self.deck)
        made.do(made.link("Blue Novel", inside))
        sync(self.deck, self.pc)
        return self.window(self.pc)

    def seen(self):
        return {p.name: p.read_bytes() for p in self.saves.iterdir()}

    def test_another_folder(self):
        pc = self.deck_first()
        first = pc.accept("Blue Novel")
        self.assertEqual((first.choice, first.browse), ("create", True))
        before = self.pc.everything()
        # The save folder, the folder of the program, and the one around it all mean the same.
        for picked in (self.saves, self.real, self.real.parent):
            change = pc.accept("Blue Novel", folder=picked)
            self.assertEqual((change.choice, change.problems, change.folder), ("", [], self.saves))
        self.assertIn("Create a link at %s" % self.saves, " ".join(change.steps).replace(
            "~", str(Path.home())))
        self.assertEqual(self.pc.everything(), before)
        pc.do(change)
        self.assertTrue(links.is_link(self.saves))
        self.assertEqual(self.seen(), {"1.sav": b"deck"})
        self.assertFalse((self.pc.game.folder / "GAME1").exists())

    def test_both_have_saves(self):
        pc = self.deck_first()
        (self.saves / "1.sav").write_bytes(b"pc")
        self.assertEqual(pc.accept("Blue Novel", folder=self.real).choice, "keep")
        self.assertEqual(pc.link("Blue Novel", self.saves).choice, "keep")  # through Games
        pc.do(pc.accept("Blue Novel", "synced", folder=self.saves))
        self.assertEqual(self.seen(), {"1.sav": b"deck"})
        backup, = self.real.glob("save.backup-*")
        self.assertEqual((backup / "1.sav").read_bytes(), b"pc")

    def test_no_save_folder_yet(self):
        pc = self.deck_first()
        self.saves.rmdir()
        change = pc.accept("Blue Novel", folder=self.real.parent)
        self.assertEqual((change.choice, change.folder), ("create", self.saves))
        pc.do(pc.accept("Blue Novel", create=True, folder=change.folder))
        self.assertEqual(self.seen(), {"1.sav": b"deck"})

    def test_a_folder_with_a_program_is_never_linked(self):
        self.deck_first()
        target = self.pc.vnsaves / "Blue Novel"
        for source in (self.real, self.real.parent):
            plan = linking.make_accept_plan(self.pc.game, source, target, "synced", programs=[])
            self.assertIn("blue_dl.exe", " ".join(plan.problems))
            plan = linking.make_plan(self.pc.game, source, self.base / "other", programs=[])
            self.assertIn("There is a program in this folder", " ".join(plan.problems))

    def test_open_game_is_noticed(self):
        pc = self.deck_first()
        self.open_now = {str(self.program): {5}}
        self.assertIn("Still open: blue_dl.exe", pc.accept("Blue Novel", folder=self.saves).problems[0])
        self.open_now = {}
        change = pc.accept("Blue Novel", folder=self.saves)
        self.open_now = {str(self.program): {5}}
        with self.assertRaisesRegex(linking.LinkError, "Still open"):
            pc.do(change)
        self.assertFalse(links.is_link(self.saves))
        self.open_now = {}
        pc.do(change)
        entry, = pc.journal.active_links()
        self.assertEqual(linking.change_problems(entry, self.pc.game), [])
        self.open_now = {str(self.program): {5}}
        self.assertIn("Still open", linking.change_problems(entry, self.pc.game)[0])
        with self.assertRaisesRegex(linking.LinkError, "Still open"):
            linking.undo(entry, pc.journal, self.pc.game)

    def test_where_a_game_may_run_from(self):
        own = self.pc.game.folder
        (own / "blue.exe").write_bytes(b"x")
        self.assertEqual(linking.program_folders(own, self.saves), [own, self.real])
        self.assertEqual(linking.program_folders(own, self.saves / "user"), [own, self.real])
        self.assertEqual(linking.program_folders(own, own / "save"), [own])
        self.program.unlink()
        self.assertEqual(linking.program_folders(own, self.saves), [own])
        home = self.base / "home"
        (home / "Documents").mkdir(parents=True)
        (home / "setup.exe").write_bytes(b"x")  # says nothing about the game
        (home / "Documents/setup.exe").write_bytes(b"x")
        (home / "AppData/Local").mkdir(parents=True)
        (home / "AppData/Local/setup.exe").write_bytes(b"x")
        with mock.patch.object(Path, "home", return_value=home):
            for place in ("Documents/save", "Documents/Blue/save", "AppData/Local/Blue/save"):
                self.assertEqual(linking.program_folders(own, home / place), [own])
        # A folder full of games is too far away to say anything about one of them.
        (self.real.parent.parent / "setup.exe").write_bytes(b"x")
        self.assertEqual(linking.program_folders(own, self.saves), [own])

    def test_helper_syncs_when_it_closes(self):
        pc = self.deck_first()
        pc.do(pc.accept("Blue Novel", folder=self.saves))
        said = []
        with mock.patch.object(steam, "scan", return_value=pc.library):
            tool = helper.Helper(self.base, self.pc.state, apply=True, report=said.append)
            with mock.patch.object(tool, "sync") as synced:
                now = 1000
                for programs in ({str(self.program): {5}}, {}, {}):
                    tool.tick(programs, now)
                    now += helper.INTERVAL
        self.assertIn("Blue Novel was closed.", said)
        synced.assert_called_with("Blue Novel")

    def steam_says(self, *app_ids, numbers=()):
        """The program runs from a folder that says nothing about the game."""
        self.open_now = processes.Programs()
        self.open_now[str(self.base / "Somewhere/blue_dl.exe")] = {5}
        self.open_now.games = {app_id: set(numbers) for app_id in app_ids}

    def saves_in_documents(self):
        """The saves are not beside the program, so only Steam knows that the game is open."""
        place = self.base / "Documents/Blue"
        place.mkdir(parents=True)
        (place / "1.sav").write_bytes(b"pc")
        return place

    def test_steam_says_that_it_is_open(self):
        place, pc = self.saves_in_documents(), self.window(self.pc)
        self.steam_says(self.pc.game.app_id)
        change = pc.link("Blue Novel", place)
        self.assertIn("Still open: the game, in Steam", change.problems[0])
        self.steam_says(12345)  # another game
        change = pc.link("Blue Novel", place)
        self.assertEqual(change.problems, [])
        self.steam_says(self.pc.game.app_id)  # started while the page was open
        with self.assertRaisesRegex(linking.LinkError, "Still open"):
            pc.do(change)
        self.assertFalse(links.is_link(place))
        self.steam_says()
        pc.do(change)
        self.assertTrue(links.is_link(place))

        entry, = pc.journal.active_links()
        self.steam_says(self.pc.game.app_id)
        self.assertIn("Still open", linking.change_problems(entry, self.pc.game)[0])
        with self.assertRaisesRegex(linking.LinkError, "Still open"):
            linking.replace_saves("restore", entry, lambda folder: self.fail("too late"),
                                  pc.journal, self.pc.game)
        with self.assertRaisesRegex(linking.LinkError, "Still open"):
            linking.undo(entry, pc.journal, self.pc.game)
        self.assertEqual((place / "1.sav").read_bytes(), b"pc")

    def test_helper_hears_from_steam_that_it_closed(self):
        place, pc = self.saves_in_documents(), self.window(self.pc)
        pc.do(pc.link("Blue Novel", place))
        said = []
        with mock.patch.object(steam, "scan", return_value=pc.library):
            tool = helper.Helper(self.base, self.pc.state, apply=True, report=said.append)
            with mock.patch.object(tool, "sync") as synced:
                now = 1000
                for open_games in ([self.pc.game.app_id], [self.pc.game.app_id], [], []):
                    self.steam_says(*open_games, numbers=[5] if open_games else [])
                    tool.tick(self.open_now, now)
                    self.assertEqual(tool.watcher.numbers, {5} if open_games else set())
                    self.assertEqual("Blue Novel was closed." in said, now == 1030)
                    now += helper.INTERVAL
        synced.assert_called_with("Blue Novel")

    def test_the_other_way_round(self):
        (self.saves / "1.sav").write_bytes(b"pc")
        pc = self.window(self.pc)
        pc.do(pc.link("Blue Novel", self.saves))
        sync(self.pc, self.deck)
        note, = notes.read_others(self.deck.vnsaves, "x")
        self.assertEqual((note["games"][0]["place"], note["games"][0]["inside"]),
                         (notes.ELSEWHERE, "save"))
        self.assertNotIn("Some Library", str(note))
        deck = self.window(self.deck)

        def waiting():
            return attention.shared(deck.store, deck.journal, deck._offers(), deck.settings,
                                    self.deck.games)

        item, = waiting()
        self.assertIn("Choose the save folder in the app on", item.text)
        self.assertEqual([option for option, _ in item.options], [attention.DONT_ASK])
        self.assertEqual(deck.accept("Blue Novel").choice, "where")
        folder = self.deck.game.folder / "GAME1"
        folder.mkdir()
        (folder / "blue_dl.exe").write_bytes(b"program")
        change = deck.accept("Blue Novel", folder=folder)
        self.assertEqual((change.choice, change.folder), ("create", folder / "save"))
        deck.do(deck.accept("Blue Novel", create=True, folder=change.folder))
        self.assertEqual((folder / "save/1.sav").read_bytes(), b"pc")
        self.assertEqual(waiting(), [])

        # A third device gets the place from the Deck, which knows more.
        sync(self.deck, self.pc)
        third = Device(self.base, "third")
        sync(self.pc, third)
        offer, = self.window(third)._offers()
        self.assertEqual(offer.source, third.game.folder / "GAME1/save")


if __name__ == "__main__":
    unittest.main()
