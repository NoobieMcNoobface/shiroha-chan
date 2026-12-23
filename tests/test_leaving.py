"""Tests for stopping to use the app on a device, and for games sent as asked. Temporary folders only.

Starting at login is always replaced here, so a test never changes the real one.
"""

import dataclasses
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import attention, backend, links, notes, packing, startup, steam, syncthing  # noqa: E402
from test_notes import Device, TempTest, sync  # noqa: E402


class LeavingTest(TempTest):
    def setUp(self):
        super().setUp()
        self.device = Device(self.base, "pc")
        self.device.save("1.sav", b"original")
        code, text = self.device.run("link", "blue", "--folder", self.device.source, "--apply")
        self.assertEqual(code, 0, text)
        self.made = backend.Backend(self.base, self.device.state, mock.Mock(
            side_effect=syncthing.SyncthingError("Off.")))
        self.made.library = steam.Library(self.base, [self.base], self.device.games, [])
        self.disable = mock.Mock()
        for name, value in (("state", mock.Mock(return_value=startup.ON)), ("disable", self.disable)):
            patch = mock.patch.object(backend.startup, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def own_note(self):
        path = Path(self.device.vnsaves) / notes.NOTES_FOLDER / (self.made.settings.device_id + ".json")
        return json.loads(path.read_text(encoding="utf-8"))

    def test_leave_and_come_back(self):
        self.assertTrue(links.is_link(self.device.source))
        change = self.made.leave()
        self.assertEqual(change.problems, [])
        self.assertTrue(any(step.startswith("Blue Novel: take its saves back") for step in change.steps))
        self.assertIn("Syncthing isn’t changed", " ".join(change.notes))
        text = change.action()
        self.assertIn("Blue Novel", text)
        self.assertFalse(links.is_link(self.device.source))  # its own folder again, with its saves
        self.assertEqual((self.device.source / "1.sav").read_bytes(), b"original")
        self.assertTrue(self.made.settings.left)
        self.disable.assert_called_once_with()
        self.assertTrue(self.own_note()["left"])
        self.assertEqual(self.own_note()["games"], [])
        self.made.come_back().action()
        self.assertFalse(self.made.settings.left)

    def test_not_while_a_game_is_open(self):
        with mock.patch.object(backend.linking, "change_problems", return_value=["Close the game first."]):
            change = self.made.leave()
        self.assertIn("Close the game first.", change.problems)
        self.assertIsNone(change.action)

    def second(self):
        """Link another game, as the helper does."""
        folder = self.base / "pc/games/Red Novel"
        (folder / "savedata").mkdir(parents=True)
        (folder / "savedata/1.sav").write_bytes(b"red")
        self.device.use(self.device.game, steam.Game(8, "Red Novel", False, folder, folder / "red.exe", "exe", None))
        code, text = self.device.run("link", "red", "--folder", folder / "savedata", "--apply")
        self.assertEqual(code, 0, text)
        return folder / "savedata"

    def scan(self):
        library = steam.Library(self.base, [self.base], self.device.games, [])
        return mock.patch.object(steam, "scan", return_value=library)

    def test_a_game_that_was_linked_meanwhile(self):
        change = self.made.leave()
        source = self.second()
        with self.scan(), self.assertRaisesRegex(backend.linking.LinkError, "changed"):
            self.made.do(change)
        self.assertTrue(links.is_link(source) and links.is_link(self.device.source))
        self.assertFalse(self.made.settings.left)
        self.disable.assert_not_called()
        self.made.library = None
        with self.scan():
            self.made.do(self.made.leave())
        self.assertFalse(links.is_link(source) or links.is_link(self.device.source))
        self.assertTrue(self.made.settings.left)

    def test_it_asks_the_other_devices_nothing_any_more(self):
        other = Device(self.base, "deck")
        sync(self.device, other)
        self.made.do(self.made.leave())  # its saves are offered to it again now, by the Deck
        other.source.mkdir()
        self.assertEqual(other.run("accept", "blue", "--apply")[0], 0)
        sync(other, self.device)
        self.made.do(self.made.ignore("Blue Novel"))
        self.made.do(self.made.ignore("Blue Novel", False))
        self.assertEqual(self.own_note()["attention"], [])

    def test_no_game_is_asked_for_from_a_device_that_left(self):
        other = Device(self.base, "deck")
        other.use()
        sync(self.device, other)
        item, = [i for i in other.list().read([]) if i.on]
        self.assertEqual(len(item.holders), 1)
        self.made.do(self.made.leave())
        sync(self.device, other)
        item, = [i for i in other.list().read([]) if i.on]
        self.assertEqual(item.holders, {})

    def test_stopped_halfway(self):
        source, undo = self.second(), backend.linking.undo
        self.made.library = None

        def fail(entry, *more):
            if entry["game"] == "Red Novel":
                raise backend.linking.LinkError("The game is still open: red.exe")
            return undo(entry, *more)

        with self.scan(), mock.patch.object(backend.linking, "undo", fail), \
                self.assertRaisesRegex(backend.linking.LinkError, "red.exe.*own folders again: Blue Novel.*Red Novel"):
            self.made.do(self.made.leave())
        self.assertFalse(links.is_link(self.device.source))
        self.assertTrue(links.is_link(source))
        self.assertFalse(self.made.settings.left)
        self.assertEqual([g["title"] for g in self.own_note()["games"]], ["Red Novel"])

    def test_looks_for_the_exe_of_a_switcheroo(self):
        played = dataclasses.replace(self.device.game, folder=self.base / "other", exe=self.base / "other/x.exe")
        with mock.patch.object(backend.cloudsaves, "played", return_value=played), \
                mock.patch.object(backend.linking, "running", side_effect=lambda game, *more:
                                  ["x.exe"] if game is played else []):
            self.assertIn("x.exe", " ".join(self.made.leave().problems))
            (self.device.vnsaves / "Blue Novel/1.sync-conflict-20261219-120000-ABCDEFG.sav").write_bytes(b"other")
            for command in (("undo", "blue"), ("resolve", "blue", "--keep", "current")):
                code, text = self.device.run(*command)
                self.assertEqual(code, 1)
                self.assertIn("x.exe", text)

    def test_other_devices_see_it(self):
        other = Device(self.base, "deck")
        note = dict(notes.make_note({"id": "a" * 12, "name": "steamdeck", "syncthing": "DECK"}, [], [],
                                    left=True))
        self.assertTrue(note["left"])
        notes.publish(other.vnsaves, note)
        found, = notes.read_others(other.vnsaves, "b" * 12)
        self.assertTrue(found["left"])


class SentAsAskedTest(TempTest):
    def test_shown_until_installed_there(self):
        device = Device(self.base, "pc")
        made = backend.Backend(self.base, device.state, mock.Mock())
        transfer = self.base / "Shiroha-chan transfer"
        (transfer / ".stfolder").mkdir(parents=True)
        made.settings.transfer = transfer
        own = made.settings.device()["id"]
        game = self.base / "game"
        game.mkdir()
        (game / "novel.exe").write_bytes(b"exe")
        plan = packing.make_plan("Green Novel", game, game / "novel.exe", transfer, programs=[])
        sent = packing.pack(plan, transfer, own, device.state, purpose={
            "mode": packing.GET, "install": "r" * 12, "request": "r" * 12, "device": "d" * 12})
        item, = made._sent_as_asked()
        self.assertEqual((item.game, item.kind), ("Green Novel", attention.ON_ITS_WAY))
        packing.pack(plan, transfer, own, device.state)  # one that was simply sent is not shown here
        self.assertEqual(len(made._sent_as_asked()), 1)
        backend.installing._remove_package(sent)  # installed there, so Syncthing removes it here too
        self.assertEqual(made._sent_as_asked(), [])


if __name__ == "__main__":
    unittest.main()
