"""Tests for shared notes and linking on the second device. Temporary folders only."""

import contextlib
import dataclasses
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from shiroha import __main__ as cli  # noqa: E402
from shiroha import attention, formats, linking, links, notes, selftest, steam, syncthing  # noqa: E402
from shiroha.gamelist import GameList  # noqa: E402
from shiroha.settings import Settings  # noqa: E402

PC = {"id": "aaa", "name": "pc"}


def note_entry(**changes):
    return dict({"title": "Blue Novel", "steam_id": None, "exe": "blue.exe", "place": "game folder",
                 "inside": "savedata", "saves_in": "Blue Novel", "linked": "x"}, **changes)


class Device:
    """One device with its own game folder, records and copy of VNSaves."""

    def __init__(self, base, name, title="Blue Novel", exe="blue.exe"):
        self.base = base / name
        folder = self.base / "games" / title
        folder.mkdir(parents=True)
        self.vnsaves = self.base / "VNSaves"
        (self.vnsaves / ".stfolder").mkdir(parents=True)
        self.source = folder / "savedata"
        self.state = self.base / "state"
        Settings(self.state).vnsaves = self.vnsaves
        self.game = steam.Game(7, title, False, folder, folder / exe, "exe", None)
        self.use(self.game)

    def use(self, *games):
        """Have these games in Steam, and on the list."""
        self.games = list(games)
        self.list().add(self.games, self.games)

    def list(self):
        return GameList(Settings(self.state), linking.Journal(self.state))

    def save(self, name, content):
        self.source.mkdir(exist_ok=True)
        (self.source / name).write_bytes(content)

    def seen(self):
        return {p.name: p.read_bytes() for p in Path(os.path.realpath(self.source)).iterdir()}

    def everything(self):
        return sorted(str(p) for p in self.base.rglob("*"))

    def run(self, *arguments, arriving="", taken=""):
        library = steam.Library(self.base, [self.base], self.games, [])
        output = io.StringIO()
        with mock.patch.object(steam, "scan", return_value=library), \
                mock.patch.object(syncthing, "arrival_problem", return_value=arriving), \
                mock.patch.object(syncthing, "folder_problem", return_value=taken), \
                mock.patch.object(cli, "_synced_folders", return_value=[]), \
                mock.patch.object(syncthing, "conflict_owners", side_effect=lambda connect, folder, found:
                                  ("pc", [("pc", "deck")] * len(found))), \
                contextlib.redirect_stdout(output):
            steam_folder = [] if arguments[0] == "conflicts" else ["--steam", str(self.base)]
            code = cli.main([*map(str, arguments), *steam_folder, "--state", str(self.state)])
        return code, output.getvalue()


def sync(one, other):
    """Copy new files from one VNSaves to the other, as Syncthing would."""
    shutil.copytree(one.vnsaves, other.vnsaves, dirs_exist_ok=True)


class TempTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(os.path.realpath(temp.name))


class TwoDevicesTest(TempTest):
    def setUp(self):
        super().setUp()
        self.pc, self.deck = Device(self.base, "pc"), Device(self.base, "deck")
        self.pc.save("1.sav", b"pc")
        code, text = self.pc.run("link", "blue", "--folder", self.pc.source, "--apply")
        self.assertEqual(code, 0, text)
        self.assertIn("1 linked game(s)", text)
        sync(self.pc, self.deck)

    def test_offer_and_accept(self):
        self.deck.source.mkdir()  # the game made it, but nothing was saved yet
        code, text = self.deck.run("offers")
        self.assertEqual(code, 0, text)
        self.assertIn("found by name", text)

        before = self.deck.everything()
        code, text = self.deck.run("accept", "blue")
        self.assertEqual(code, 0, text)
        self.assertIn("preview", text)
        self.assertEqual(before, self.deck.everything())

        code, text = self.deck.run("accept", "blue", "--apply")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.deck.seen(), {"1.sav": b"pc"})
        self.assertIn("already linked", self.deck.run("offers")[1])

        # Each device wrote only its own note, and the PC now sees the Deck's.
        sync(self.deck, self.pc)
        self.assertEqual(len(list((self.pc.vnsaves / notes.NOTES_FOLDER).iterdir())), 2)
        self.assertIn("already linked", self.pc.run("offers")[1])

        code, text = self.deck.run("undo", "blue", "--apply")
        self.assertEqual(code, 0, text)
        self.assertIn("0 linked game(s)", text)
        self.assertFalse(links.is_link(self.deck.source))

    def test_both_have_saves(self):
        self.deck.save("1.sav", b"deck")
        code, text = self.deck.run("accept", "blue", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("Both have saves", text)
        self.assertEqual(text.count("1 file, newest %s" % formats.full(time.time())[:6]), 2)  # both are shown with dates
        self.assertFalse(links.is_link(self.deck.source))

        code, text = self.deck.run("accept", "blue", "--keep", "here", "--apply")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.deck.seen(), {"1.sav": b"deck"})
        kept = list((self.deck.base / "VNSaves backups").glob("*/1.sav"))
        self.assertEqual([p.read_bytes() for p in kept], [b"pc"])

    def test_keep_synced(self):
        self.deck.save("1.sav", b"deck")
        self.assertEqual(self.deck.run("accept", "blue", "--keep", "synced", "--apply")[0], 0)
        self.assertEqual(self.deck.seen(), {"1.sav": b"pc"})
        kept = list(self.deck.game.folder.glob("savedata.backup-*/1.sav"))
        self.assertEqual([p.read_bytes() for p in kept], [b"deck"])

    def test_missing_folder_is_asked_about(self):
        code, text = self.deck.run("accept", "blue", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("--create", text)
        self.assertFalse(os.path.lexists(self.deck.source))
        self.assertEqual(self.deck.run("accept", "blue", "--create", "--apply")[0], 0)
        self.assertEqual(self.deck.seen(), {"1.sav": b"pc"})

    def test_saves_that_have_not_arrived(self):
        shutil.rmtree(self.deck.vnsaves / "Blue Novel")
        self.deck.save("1.sav", b"deck")
        code, text = self.deck.run("accept", "blue", "--keep", "synced", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("t arrived", text)
        self.assertEqual(self.deck.seen(), {"1.sav": b"deck"})

    def test_saves_that_are_still_arriving(self):
        self.deck.save("1.sav", b"deck")
        for choice in ("here", "synced"):
            code, text = self.deck.run("accept", "blue", "--keep", choice, "--apply",
                                       arriving="Still receiving.")
            self.assertEqual(code, 1)
            self.assertIn("PROBLEM: Still receiving.", text)
        self.assertEqual(self.deck.seen(), {"1.sav": b"deck"})
        self.assertFalse(links.is_link(self.deck.source))

    def test_folder_that_syncthing_uses_already(self):
        self.deck.save("1.sav", b"deck")
        before = self.deck.everything()
        code, text = self.deck.run("accept", "blue", "--keep", "here", "--apply", taken="Left alone.")
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM: Left alone.", text)
        shutil.rmtree(self.deck.vnsaves / "Blue Novel")
        code, text = self.deck.run("link", "blue", "--folder", self.deck.source, "--apply",
                                   taken="Left alone.")
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM: Left alone.", text)
        self.assertFalse(links.is_link(self.deck.source))
        self.assertEqual([p for p in self.deck.everything() if not p.endswith(".lock")],
                         [p for p in before if "VNSaves%sBlue Novel" % os.sep not in p])

    def test_other_title_needs_a_choice(self):
        deck = Device(self.base, "deck2", "青い小説", "novel.exe")
        deck.source.mkdir()
        sync(self.pc, deck)
        code, text = deck.run("accept", "blue", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("--game", text)
        self.assertEqual(deck.run("accept", "blue", "--game", "青い", "--apply")[0], 0)
        self.assertEqual(deck.seen(), {"1.sav": b"pc"})

    def test_folder_name_finds_a_game_with_a_japanese_title(self):
        pc, deck = Device(self.base, "pc2"), Device(self.base, "deck2")
        for device in (pc, deck):  # the folder is still called "Blue Novel"
            device.games = [dataclasses.replace(device.game, name="青い小説", exe=None)]
        pc.save("1.sav", b"pc")
        code, text = pc.run("link", "blue", "--folder", pc.source, "--apply")
        self.assertEqual(code, 0, text)
        sync(pc, deck)
        deck.source.mkdir()
        for arguments in (("accept", "blue"), ("accept", "blue", "--apply"), ("undo", "blue"),
                          ("undo", "blue", "--apply")):
            code, text = deck.run(*arguments)
            self.assertEqual(code, 0, text)
        self.assertEqual(deck.seen(), {"1.sav": b"pc"})
        self.assertFalse(links.is_link(deck.source))

    def test_preview_of_offers_creates_no_id(self):
        self.deck.run("offers")
        self.assertIsNone(Settings(self.deck.state).device_id)


class MatchTest(unittest.TestCase):
    def game(self, name, exe="blue.exe", from_steam=False, app_id=1):
        folder = Path("games") / name
        return steam.Game(app_id, name, from_steam, folder, folder / exe, "exe", None)

    def test_order(self):
        steam_game = self.game("Other title", from_steam=True, app_id=50)
        self.assertIs(notes.match(note_entry(steam_id=50), [steam_game])[0], steam_game)
        self.assertIsNone(notes.match(note_entry(steam_id=51), [steam_game])[0])

        named, other = self.game("BLUE  novel", "x.exe"), self.game("Red", "blue.exe")
        self.assertEqual(notes.match(note_entry(), [other, named]), (named, "name"))
        self.assertEqual(notes.match(note_entry(), [other]), (other, "exe name"))

    def test_no_guessing(self):
        twice = [self.game("Blue Novel"), self.game("blue novel")]
        self.assertIsNone(notes.match(note_entry(), twice)[0])
        same_exe = [self.game("A"), self.game("B")]
        self.assertIsNone(notes.match(note_entry(), same_exe)[0])
        # A shared engine says nothing about which game it is.
        for exe in ("SiglusEngine.exe", "BGI.exe"):
            self.assertIsNone(notes.match(note_entry(exe=exe), [self.game("A", exe)])[0])
        # The other device has two games with this exe.
        entry = note_entry()
        self.assertIsNone(notes.match(entry, [self.game("A")], [entry, note_entry(title="C")])[0])


class NoteFileTest(TempTest):
    def test_place_is_translated_between_devices(self):
        documents = self.base / "pc/Documents"
        source = documents / "Maker/Blue"
        source.mkdir(parents=True)
        folder = self.base / "pc/game"
        folder.mkdir()
        game = steam.Game(1, "Blue", False, folder, folder / "b.exe", "exe", None)
        where = notes.describe_place(game, source, True, {"Documents": documents})
        self.assertEqual(where, {"place": "Documents", "inside": "Maker/Blue"})

        prefix = self.base / "deck/pfx"
        inside = prefix / "drive_c/users/steamuser/Documents"
        (inside / "MAKER").mkdir(parents=True)
        deck_game = steam.Game(2, "Blue", False, folder, folder / "b.exe", "exe", prefix)
        self.assertEqual(os.path.normcase(notes.local_folder(where, deck_game, windows=False)),
                         os.path.normcase(inside / "Maker" / "Blue"))
        missing = dict(where, place="Saved Games")
        self.assertIsNone(notes.local_folder(missing, deck_game, windows=False))

    def test_notes_cannot_lead_outside(self):
        bad = [note_entry(saves_in=name) for name in ("../x", "..", "a/b", "a\\b", ".stversions",
                                                      "", "C:", "shiroha-chan NOTES", 5)]
        bad += [note_entry(inside=name) for name in ("../x", "/etc", "a/../../b", "a\\..\\b", "",
                                                     "C:/x", "a//b", ".")]
        folder = self.base / notes.NOTES_FOLDER
        folder.mkdir()
        value = {"format": 1, "device": PC, "written": 1, "games": bad + [note_entry(), "text"]}
        (folder / "other.json").write_text(json.dumps(value), encoding="utf-8")
        self.assertEqual(notes.read_others(self.base, "own")[0]["games"], [note_entry()])

    def test_damaged_and_foreign_files(self):
        folder = self.base / notes.NOTES_FOLDER
        folder.mkdir()
        good = json.dumps({"format": 1, "device": PC, "written": 1, "games": []})
        for name, text in (("a", "{"), ("b", "[]"), ("c", '{"format": 99}'), ("own", good),
                           ("d.sync-conflict-20261219-120000-ABCDEFG", good)):
            (folder / (name + ".json")).write_text(text, encoding="utf-8")
        self.assertEqual(notes.read_others(self.base, "own"), [])
        self.assertEqual(notes.read_others(self.base / "nowhere", "own"), [])

    def test_one_odd_note_does_not_stop_the_others(self):
        folder = self.base / notes.NOTES_FOLDER
        folder.mkdir()
        (folder / "good.json").write_text(json.dumps(
            {"format": 1, "device": PC, "written": 1, "games": [note_entry()]}), encoding="utf-8")
        for number, device in enumerate(("text", 5, None, ["name"])):
            (folder / ("odd%d.json" % number)).write_text(json.dumps(
                {"format": 1, "device": device, "written": 1, "games": []}), encoding="utf-8")
        (folder / "deep.json").write_text("[" * 200000, encoding="utf-8")
        self.assertEqual([note["id"] for note in notes.read_others(self.base, "own")], ["good"])
        for wrong in ({"exe": 5}, {"exe": ["a"]}, {"steam_id": "7"}, {"steam_id": -1}, {"steam_id": True}):
            self.assertFalse(notes._safe(dict(note_entry(), **wrong)), wrong)
        self.assertTrue(notes._safe(dict(note_entry(), exe=None, steam_id=None)))
        self.assertTrue(notes._safe(dict(note_entry(), steam_id=70, old_folder="abc")))

    def test_newer_notes_are_noticed(self):
        folder = self.base / notes.NOTES_FOLDER
        folder.mkdir()
        for name, note in (("a", {"format": 2, "device": {"name": "Steam Deck"}}), ("b", {"format": 1, "device": PC}),
                           ("c", {"format": 3, "device": 5}), ("d", {"format": "x"}), ("e", []), ("own",
                            {"format": 2})):
            (folder / (name + ".json")).write_text(json.dumps(note), encoding="utf-8")
        self.assertEqual(notes.newer(self.base, "own"), ["", "Steam Deck"])
        items = attention.newer(self.base, "own")
        self.assertEqual({item.kind for item in items}, {attention.NEWER})
        self.assertIn("Steam Deck", items[1].text)

    def test_note_holds_no_paths(self):
        device = Device(self.base, "pc")
        device.save("1.sav", b"x")
        linking.link(device.game, device.source, device.vnsaves, linking.Journal(device.state), [])
        note = notes.make_note(PC, linking.Journal(device.state).active_links(), device.games)
        text = notes.publish(device.vnsaves, note).read_text(encoding="utf-8")
        self.assertEqual(len(note["games"]), 1)
        self.assertNotIn(self.base.name, text)


class SelfTest(TempTest):
    def test_all_scenarios_and_cleanup(self):
        lines = []
        selftest.run(self.base, lines.append)
        self.assertEqual(len(lines), len(selftest.SCENARIOS) + 2)
        self.assertEqual(list(self.base.iterdir()), [])

    def test_it_notices_lost_saves(self):
        def lose(m):
            shutil.rmtree(m.source)

        broken = (("broken", selftest.LOCAL, None, None, lose, selftest.LOCAL),)
        with mock.patch.object(selftest, "SCENARIOS", broken), self.assertRaises(AssertionError):
            selftest.run(self.base, lambda line: None)
        self.assertEqual(list(self.base.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
