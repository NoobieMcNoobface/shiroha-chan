"""Tests for two games with the same name, such as one from Steam and one added by hand. Temporary folders only."""

import dataclasses
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import backend, cloud, linking, saves, steam, syncthing  # noqa: E402
from test_notes import Device, TempTest, sync  # noqa: E402

NAME = "Blue Novel"


class SameNameTest(TempTest):
    """The game from Steam is linked on the PC and on the Deck. The PC also has one that was added by hand."""

    def setUp(self):
        super().setUp()
        self.devices = {name: Device(self.base, name) for name in ("pc", "deck")}
        self.pc, self.deck = self.devices["pc"], self.devices["deck"]
        for patch in (
            mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
                self.base, [self.base], self.pc.games, [])),
            mock.patch.object(cloud, "check", side_effect=lambda *a, **k: types.SimpleNamespace(
                uses=False, problem="", synced=(), rules=())),
            mock.patch.object(saves, "windows_user_folders", return_value={}),
            mock.patch.object(syncthing, "folder_problem", return_value=""),
            mock.patch.object(syncthing, "arrival_problem", return_value=""),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        for device in self.devices.values():
            device.game = dataclasses.replace(device.game, from_steam=True)
            device.use(device.game)
        self.pc.save("1.sav", b"from Steam")
        code, text = self.pc.run("link", "blue", "--folder", self.pc.source, "--apply")
        self.assertEqual(code, 0, text)
        sync(self.pc, self.deck)
        self.deck.source.mkdir()
        code, text = self.deck.run("accept", "blue", "--apply")
        self.assertEqual(code, 0, text)
        sync(self.deck, self.pc)

        folder = self.base / "second"
        self.source = folder / "savedata"
        self.source.mkdir(parents=True)
        (self.source / "1.sav").write_bytes(b"by hand")
        self.second = dataclasses.replace(self.pc.game, app_id=8, from_steam=False, folder=folder,
                                          exe=folder / "blue.exe")
        self.pc.use(self.pc.game, self.second)
        self.app = backend.Backend(self.base, self.pc.state, connect=mock.Mock(
            side_effect=syncthing.SyncthingError("Off.")))
        self.app.overview()

    def untouched(self):
        self.assertEqual((self.source / "1.sav").read_bytes(), b"by hand")
        self.assertEqual(self.pc.seen(), {"1.sav": b"from Steam"})
        self.assertEqual(len(self.app.journal.active_links()), 1)

    def test_the_second_game_does_not_get_the_saves_of_the_first(self):
        change = self.app.link(NAME, self.source)
        self.assertEqual(change.choice, "")
        self.assertIn("may belong to another game", " ".join(change.problems))
        with self.assertRaisesRegex(linking.LinkError, "offered any more"):
            self.app.accept(NAME, "synced", folder=self.source)
        self.untouched()

    def test_one_folder_is_never_linked_to_two_games(self):
        target = self.pc.vnsaves / NAME
        for keep in ("here", "synced"):
            with self.assertRaisesRegex(linking.LinkError, "already uses these entrusted saves"):
                linking.accept(self.second, self.source, target, self.app.journal, keep, programs=[])
        self.untouched()

    def test_after_the_first_link_is_gone(self):
        """Such as when the game was removed and added to Steam again in another folder."""
        self.app.do(self.app.unlink(NAME))
        linking.accept(self.second, self.source, self.pc.vnsaves / NAME, self.app.journal, "synced", programs=[])
        self.assertEqual((self.source / "1.sav").read_bytes(), b"from Steam")


if __name__ == "__main__":
    unittest.main()
