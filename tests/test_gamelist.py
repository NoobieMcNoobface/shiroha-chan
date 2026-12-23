"""Tests for the game list that all devices share. Temporary folders only."""

import dataclasses
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import attention, gamelist, links, linking, notes  # noqa: E402
from shiroha.settings import Settings  # noqa: E402
from test_notes import Device, TempTest, note_entry, sync  # noqa: E402


class GameListTest(TempTest):
    def setUp(self):
        super().setUp()
        self.pc, self.deck = Device(self.base, "pc"), Device(self.base, "deck")
        self.empty(self.deck)

    def empty(self, device):
        device.list().path.unlink()

    def publish(self, device, *others):
        attention.publish(Settings(device.state), linking.Journal(device.state),
                          attention.Store(device.state), device.games)
        for other in others:
            sync(device, other)

    def names(self, device):
        """The list as this device shows it: {title: it is in Steam here}."""
        return {item.title: bool(item.game) for item in device.list().read(device.games) if item.on}

    def remove(self, device):
        device.list().remove(next(i for i in device.list().read(device.games) if i.on))

    def test_added_on_one_device_means_on_all(self):
        self.assertEqual(self.names(self.deck), {})
        self.publish(self.pc, self.deck)
        self.assertEqual(self.names(self.deck), {"Blue Novel": True})
        self.assertEqual([g.name for g in self.deck.list().here(self.deck.games)], ["Blue Novel"])
        self.assertEqual(self.deck.list().own(), [])  # each device only tells its own changes

        self.deck.games = []  # it is not installed there
        self.assertEqual(self.names(self.deck), {"Blue Novel": False})
        self.assertEqual(self.deck.list().here(self.deck.games), [])

    def test_asked_for_from_a_device_that_has_it(self):
        """In Steam on the PC, but not linked there: the Deck can still ask the PC for it."""
        self.assertEqual(linking.Journal(self.pc.state).active_links(), [])
        self.publish(self.pc, self.deck)
        self.deck.games = []
        item, = [i for i in self.deck.list().read(self.deck.games) if i.on]
        self.assertEqual(item.elsewhere, [])  # nothing links it, so it can still be removed
        self.assertEqual(list(item.holders.values()), [Settings(self.pc.state).device_id])
        self.pc.games = []  # gone from the PC's Steam
        self.publish(self.pc, self.deck)
        item, = [i for i in self.deck.list().read(self.deck.games) if i.on]
        self.assertEqual(item.holders, {})

    def test_removed_and_added_again(self):
        self.publish(self.pc, self.deck)
        self.remove(self.deck)
        self.assertEqual(self.names(self.deck), {})
        self.publish(self.deck, self.pc)
        self.assertEqual(self.names(self.pc), {})
        self.pc.use(self.pc.game)
        self.assertEqual(self.names(self.pc), {"Blue Novel": True})
        self.publish(self.pc, self.deck)
        self.assertEqual(self.names(self.deck), {"Blue Novel": True})

    def test_two_titles_with_one_exe_can_be_removed(self):
        """Two titles from another device start the same exe, and this device has a game with it."""
        for title in ("Black Novel", "Black Novel test"):
            self.deck.list()._write([({"title": title, "steam_id": None, "exe": "Black.exe"}, None, True, 0)])
        self.publish(self.deck, self.pc)
        folder = self.pc.game.folder.parent / "Schwarz"
        self.pc.games = [self.pc.game, dataclasses.replace(
            self.pc.game, name="Schwarz", folder=folder, exe=folder / "Black.exe", app_id=8)]
        self.assertEqual(self.names(self.pc), {"Blue Novel": True, "Black Novel": False,
                                               "Black Novel test": False})
        for title in ("Black Novel", "Black Novel test"):
            self.pc.list().remove(next(i for i in self.pc.list().read(self.pc.games) if i.title == title))
            self.assertNotIn(title, self.names(self.pc))
        self.assertEqual(self.names(self.pc), {"Blue Novel": True})
        self.publish(self.pc, self.deck)
        self.assertEqual(self.names(self.deck), {"Blue Novel": True})

    def test_wrong_clock(self):
        with mock.patch.object(gamelist.time, "time", return_value=5e9):
            self.remove(self.pc)
        self.publish(self.pc, self.deck)
        self.deck.use(self.deck.game)  # the newer change, although its clock is far behind
        self.publish(self.deck, self.pc)
        self.assertEqual(self.names(self.pc), {"Blue Novel": True})

    def test_adding_twice_writes_once(self):
        before = self.pc.list().path.read_bytes()
        with mock.patch.object(gamelist.time, "time", return_value=5e9):
            self.pc.use(self.pc.game)
        self.assertEqual(self.pc.list().path.read_bytes(), before)

    def link(self, device):
        device.save("1.sav", b"one")
        linking.link(device.game, device.source, device.vnsaves, linking.Journal(device.state), [])

    def test_linked_games_are_on_the_list(self):
        """Games that were linked before there was a list, also with an older app on one device."""
        self.empty(self.pc)
        self.link(self.pc)
        self.assertEqual(self.names(self.pc), {"Blue Novel": True})
        self.publish(self.pc, self.deck)
        path = next((self.deck.vnsaves / notes.NOTES_FOLDER).glob("*.json"))
        note = json.loads(path.read_text(encoding="utf-8"))
        del note["list"]
        path.write_text(json.dumps(note), encoding="utf-8")
        self.assertEqual(self.names(self.deck), {"Blue Novel": True})

    def test_removing_never_hides_a_linked_game(self):
        self.link(self.pc)
        self.publish(self.pc, self.deck)
        self.remove(self.deck)
        self.publish(self.deck, self.pc)
        self.assertEqual(self.names(self.pc), {"Blue Novel": True})
        self.assertTrue(links.is_link(self.pc.source))
        self.publish(self.pc, self.deck)
        self.assertEqual(self.names(self.deck), {})  # and it does not come back by itself

    def test_offers_only_for_games_on_the_list(self):
        self.link(self.pc)
        self.publish(self.pc, self.deck)

        def waiting():
            settings, journal = Settings(self.deck.state), linking.Journal(self.deck.state)
            return attention.shared(
                attention.Store(self.deck.state), journal,
                notes.offers(self.deck.vnsaves, settings.device_id, self.deck.games), settings,
                self.deck.list().here(self.deck.games))

        self.assertEqual([item.kind for item in waiting()], [attention.OFFER])  # without adding it there
        self.remove(self.deck)
        self.assertEqual(waiting(), [])

    def test_same_game_under_another_name(self):
        deck = Device(self.base, "deck2", "Blue Novel (Deck)", "blue.exe")
        self.publish(self.pc, deck)
        self.assertEqual(self.names(deck), {"Blue Novel (Deck)": True})  # found by its exe, not twice
        self.remove(deck)
        self.publish(deck, self.pc)
        self.assertEqual(self.names(self.pc), {})

    def test_linked_under_a_title_that_cannot_be_matched(self):
        deck = Device(self.base, "deck2", "青い小説", "novel.exe")
        self.link(self.pc)
        self.publish(self.pc, deck)
        self.assertEqual(self.names(deck), {"青い小説": True, "Blue Novel": False})
        self.assertEqual(deck.run("accept", "blue", "--game", "青い", "--create", "--apply")[0], 0)
        self.assertEqual(self.names(deck), {"青い小説": True})
        sync(deck, self.pc)
        self.assertEqual(self.names(self.pc), {"Blue Novel": True})

    def test_steam_games_are_found_by_their_number(self):
        game = dataclasses.replace(self.pc.game, from_steam=True, app_id=100)
        self.empty(self.pc)
        self.pc.use(game)
        self.publish(self.pc, self.deck)
        self.assertEqual(self.names(self.deck), {"Blue Novel": False})  # the shortcut there is another
        self.deck.games = [self.deck.game, dataclasses.replace(game, name="青い小説")]
        self.assertEqual(self.names(self.deck), {"青い小説": True})

    def test_stays_on_the_list_after_undo(self):
        self.empty(self.pc)
        self.pc.save("1.sav", b"one")
        self.assertEqual(self.pc.run("link", "blue", "--folder", self.pc.source, "--apply")[0], 0)
        self.assertEqual(self.pc.run("undo", "blue", "--apply")[0], 0)
        self.assertEqual(self.names(self.pc), {"Blue Novel": True})

    def test_strange_lists(self):
        good = {"title": "Green", "steam_id": None, "exe": "g.exe", "on": True, "at": 5}
        bad = ["text", 5, None, dict(good, title="\x1b[2J"), dict(good, title=""), dict(good, title=5),
               dict(good, steam_id="5"), dict(good, steam_id=True), dict(good, steam_id=-1),
               dict(good, exe=5), dict(good, on="yes"), dict(good, at="5"), dict(good, at=0),
               dict(good, at=1 << 60), dict(good, at=True), {"title": "x"}]
        folder = self.pc.vnsaves / notes.NOTES_FOLDER
        folder.mkdir()
        note = {"format": 1, "device": {"name": "x"}, "games": []}
        for values, expected in ((bad + [good], [good]), ("text", []), ({"a": 1}, []), (None, [])):
            (folder / "x.json").write_text(json.dumps(dict(note, list=values)), encoding="utf-8")
            self.assertEqual(notes.read_others(self.pc.vnsaves, "own")[0]["list"], expected)
        for content in ("{", "5", "{}", json.dumps(bad)):
            self.pc.list().path.write_text(content, encoding="utf-8")
            self.assertEqual(self.names(self.pc), {})
        self.assertFalse(notes.is_listed(note_entry()))

    def test_paths_and_numbers_stay_here(self):
        self.publish(self.pc)
        text = next((self.pc.vnsaves / notes.NOTES_FOLDER).glob("*.json")).read_text(encoding="utf-8")
        self.assertNotIn("app_id", text)
        self.assertNotIn(self.base.name, text)


if __name__ == "__main__":
    unittest.main()
