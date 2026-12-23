"""Tests for links that follow a game which gets another name or exe. Temporary folders only."""

import dataclasses
import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import backend, helper, linking, links, notes, saves, steam, syncthing  # noqa: E402
from shiroha.settings import Settings, lock  # noqa: E402
from test_notes import Device, TempTest, sync  # noqa: E402

NEW = "青い小説"


class FollowTest(TempTest):
    def setUp(self):
        super().setUp()
        self.pc, self.deck = Device(self.base, "pc"), Device(self.base, "deck")
        self.pc.save("1.sav", b"pc")
        self.linked(self.pc.run("link", "blue", "--folder", self.pc.source, "--apply"))
        sync(self.pc, self.deck)
        self.lines = []
        for patch in (mock.patch.object(saves, "windows_user_folders", return_value={}),
                      mock.patch.object(syncthing, "connect", side_effect=syncthing.SyncthingError("Off.")),
                      mock.patch.object(syncthing, "scan")):
            patch.start()
            self.addCleanup(patch.stop)

    def linked(self, result):
        self.assertEqual(result[0], 0, result[1])

    def accept(self):
        self.deck.source.mkdir()
        self.linked(self.deck.run("accept", "blue", "--apply"))
        sync(self.deck, self.pc)

    def journal(self, device=None):
        return linking.Journal((device or self.pc).state)

    def entry(self, device=None):
        entry, = self.journal(device).active_links()
        return entry

    def forget(self, device=None):
        """Make the link look like one of an older version of the app."""
        entry = self.entry(device)
        entry["game"] = entry.get("linked_as", entry["game"])
        for key in ("app_id", "where", "linked_as"):
            entry.pop(key, None)
        self.journal(device).write(entry)

    def change(self, device=None, **values):
        device = device or self.pc
        device.games = [dataclasses.replace(device.games[0], **values), *device.games[1:]]
        return device.games[0]

    def scans(self, device):
        return mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
            device.base, [device.base], list(device.games), []))

    def helper(self, device=None, apply=True):
        device = device or self.pc
        patch = self.scans(device)
        patch.start()
        self.addCleanup(patch.stop)
        return helper.Helper(device.base, device.state, apply, self.lines.append,
                             mock.Mock(side_effect=syncthing.SyncthingError("Off.")))

    def play(self, tool, device=None):
        device, now = device or self.pc, time.time()
        program = str(device.games[0].exe)
        tool.tick({program: {7}}, now - 20)
        (device.source / "2.sav").write_bytes(b"new")
        tool.tick({program: {7}}, now - 10)
        tool.tick({}, now - helper.GRACE)
        tool.tick({}, now)

    def note(self, device):
        own = Settings(device.state).device()["id"]
        path = device.vnsaves / notes.NOTES_FOLDER / (own + ".json")
        return json.loads(path.read_text(encoding="utf-8"))["games"]

    def listed(self, device):
        return [(item.title, item.linked) for item in device.list().read(device.games) if item.on]

    def test_another_name(self):
        self.accept()
        for old_link in (False, True):  # also one that was made before links knew the ID
            with self.subTest(old_link):
                if old_link:
                    self.change(name="Blue Novel")
                    self.forget()
                    self.helper()
                self.change(name=NEW)
                target = self.entry()["target"]
                self.play(self.helper())
                self.assertIn(NEW + " was closed.", self.lines)
                self.assertNotIn("Looking for its saves", " ".join(self.lines))
                entry = self.entry()
                self.assertEqual((entry["game"], entry["linked_as"], entry["target"]),
                                 (NEW, "Blue Novel", target))  # the synced folder keeps its name
                self.assertTrue((Path(target) / "2.sav").is_file())
                self.assertEqual(self.listed(self.pc), [(NEW, True)])
                told, = self.note(self.pc)
                self.assertEqual((told["title"], told["name"], told["saves_in"]),
                                 ("Blue Novel", NEW, "Blue Novel"))
                sync(self.pc, self.deck)
                self.assertEqual(self.listed(self.deck), [("Blue Novel", True)])
        self.change(name="Third")
        self.helper()
        self.assertEqual((self.entry()["game"], self.entry()["linked_as"]), ("Third", "Blue Novel"))
        self.linked(self.pc.run("undo", "third", "--apply"))
        self.assertFalse(links.is_link(self.pc.source))
        self.assertEqual(self.pc.seen(), {"1.sav": b"pc", "2.sav": b"new"})

    def test_another_exe(self):
        self.accept()
        self.helper()
        where = self.entry()["where"]
        self.assertEqual(where, {"place": "game folder", "inside": "savedata"})
        for folder in (self.pc.game.folder, self.pc.base / "games" / "Patched"):
            folder.mkdir(exist_ok=True)
            self.change(folder=folder, exe=folder / "patched.exe")
            self.lines.clear()
            self.play(self.helper())
            self.assertIn("Blue Novel was closed.", self.lines)
            self.assertNotIn("Looking for its saves", " ".join(self.lines))
            told, = self.note(self.pc)
            self.assertEqual({key: told[key] for key in where}, where)
            self.assertEqual(self.listed(self.pc), [("Blue Novel", True)])

    def test_renamed_before_the_app_could_follow(self):
        self.forget()
        self.change(name=NEW)
        self.helper()
        self.assertEqual((self.entry()["game"], self.entry()["app_id"]), (NEW, 7))

    def test_not_clear_which_game_it_is(self):
        self.forget()
        before = self.entry()
        self.pc.games.append(dataclasses.replace(self.pc.game, app_id=8))
        self.helper()
        self.assertEqual(self.entry(), before)

    def test_the_other_device_links_it_later(self):
        self.change(name=NEW)
        self.play(self.helper())
        sync(self.pc, self.deck)
        for name in ("Blue Novel", NEW):  # the old name, or the one that it has now
            self.change(self.deck, name=name, exe=self.deck.game.folder / "other.exe")
            self.deck.list().path.unlink(missing_ok=True)
            offer, = notes.offers(self.deck.vnsaves, None, self.deck.games)
            self.assertEqual((offer.game, offer.how), (self.deck.games[0], "name"))
            self.assertEqual([title for title, _ in self.listed(self.deck)], [name])

    def test_renamed_here_before_it_is_linked(self):
        self.change(self.deck, name=NEW, exe=self.deck.game.folder / "other.exe")
        self.assertEqual(self.listed(self.deck), [(NEW, False)])  # and not twice
        self.linked(self.deck.run("accept", "blue", "--create", "--apply"))
        self.assertEqual(self.listed(self.deck), [(NEW, True)])

    def test_removing_a_renamed_game_reaches_the_others(self):
        self.linked(self.pc.run("undo", "blue", "--apply"))
        sync(self.pc, self.deck)
        self.change(name=NEW)
        item, = [item for item in self.pc.list().read(self.pc.games) if item.on]
        self.pc.list().remove(item)
        self.assertEqual([(e["title"], e["on"]) for e in self.pc.list().to_share()], [("Blue Novel", False)])

    def test_nothing_is_written_in_a_preview_or_while_something_changes(self):
        self.forget()
        before = self.entry()
        self.helper(apply=False)
        with lock("changes", self.pc.state):
            self.helper()
        self.assertEqual(self.entry(), before)

    def test_the_window_knows_the_new_name(self):
        self.change(name=NEW)
        with self.scans(self.pc):
            work = backend.Backend(self.pc.base, self.pc.state)
            row, = work.overview().rows
            self.assertEqual((row.name, row.state), (NEW, backend.LINKED))
            self.assertIn("1.sav", [name for name, *_ in work.files(NEW).synced])
            work.do(work.unlink(NEW))
        self.assertFalse(links.is_link(self.pc.source))


if __name__ == "__main__":
    unittest.main()
