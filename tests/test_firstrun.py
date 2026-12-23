"""Tests for the first-run screen, on a device that has nothing yet. Against pretend Syncthings."""

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "tests"))
sys.path.insert(0, str(PROJECT / "tools"))

from test_window import QtGui, WindowCase, backend, syncthing  # noqa: E402
from pretend_syncthing import Network, PretendSyncthing  # noqa: E402
from shiroha import deck, firstrun, pairing, startup  # noqa: E402
from shiroha.linking import LinkError  # noqa: E402


class FirstRunTest(WindowCase):
    def setUp(self):
        super().setUp()
        self.settings = self.device.state / "settings.json"
        self.settings.unlink()
        self.list_path = backend.Backend(self.base, self.device.state).list.path
        self.listed = self.list_path.read_bytes()
        self.list_path.unlink()
        games, self.device.games = self.device.games, []
        self.games = games
        self.network = Network()
        self.here = PretendSyncthing("here", self.network)
        self.other = PretendSyncthing("Other PC", self.network)
        self.system, self.service = "win32", False
        for patch in (mock.patch.object(backend.Backend, "system", lambda _: self.system),
                      mock.patch.object(backend.Backend, "syncthing_in_game_mode", lambda _: self.service),
                      mock.patch.object(backend.Backend, "suggested_place", lambda _: self.base / "new/saves")):
            patch.start()
            self.addCleanup(patch.stop)
        self.runs()

    def runs(self, error=None):
        syncthing.connect.side_effect = error or (lambda: self.here)

    def text(self):
        return super().text().replace("<b>", "").replace("</b>", "")

    def follow(self):
        self.window.looked = 0
        self.window.follow()
        self.settle()

    def other_adds(self):
        pairing.add(self.other, pairing.plan(self.other, self.here.id))

    def other_shares(self):
        self.other.settings["folders"].append({
            "id": syncthing.FOLDER_ID, "label": syncthing.LABEL, "path": str(self.base / "elsewhere"),
            "devices": [{"deviceID": self.other.id}, {"deviceID": self.here.id}]})

    def test_from_nothing_to_the_end(self):
        self.runs(syncthing.NotInstalled("Not there."))
        self.open()
        self.assertIn("Set up Shiroha-chan", self.text())
        self.assertIn("syncthing-windows-setup.exe", self.text())
        self.assertNotIn("Game Mode", self.text())
        self.assertIn("2.  Your other device\nComes later.", self.text())
        with mock.patch.object(QtGui.QDesktopServices, "openUrl") as opened:
            self.press("Open the download page")
        self.assertEqual(opened.call_args[0][0].toString(), firstrun.WINDOWS_SYNCTHING)

        self.runs(syncthing.SyncthingError("Syncthing doesn’t answer. Is it running?"))
        self.follow()
        self.assertIn("Start it from the Start menu", self.text())

        self.runs()
        self.follow()
        self.assertIn("1.  Syncthing\nDone.", self.text())
        self.press("Add a device", "Back")
        self.assertIn("Set up Shiroha-chan", self.text())
        self.press("Add a device", "Choose", "The IDs are the same", "Later")
        self.assertIn("Added:", self.text())
        self.press("Choose what it gets", "Cancel")
        self.assertIn("Set up Shiroha-chan", self.text())
        self.press("Choose what it gets", "Continue", "Save the changes", "Got it")
        self.assertIn("2.  Your other device\nDone. New device (", self.text())
        self.assertIn("Pick the games", self.text())

        self.device.games = self.games
        self.follow()
        self.press("Pick games")
        self.window.picker.toggle(self.games[0].app_id)
        self.window.picker.confirm.click()
        end = time.monotonic() + 10
        while "on the list" not in self.text() and time.monotonic() < end:
            self.app.processEvents()
            self.settle()
        self.assertIn("Done. 1 game is on your list.", self.text())
        self.assertIn("Play as you always do", self.text())
        self.press("Finish")
        self.assertIn("I have no questions for you right now.", self.text())
        self.window.close()
        self.open()
        self.assertNotIn("Set up Shiroha-chan", self.text())

    def test_the_second_device(self):
        """The other one began, so here is only a request, and then an offer."""
        self.other_adds()
        self.open()
        self.assertIn("Other PC wants to connect to this device.", self.text())
        self.press("Look at it", "Add", "The IDs are the same", "Later")
        self.assertIn("Added: Other PC", self.text())
        self.other_shares()
        self.follow()
        self.assertIn("Other PC wants to sync its saves with this device.", self.text())
        self.press("Look at it", "Continue", "Save the changes", "Got it")
        self.assertIn("Done. Other PC can get the saves.", self.text())
        self.assertTrue(self.here.shares(syncthing.FOLDER_ID, self.other))

    def test_steps_can_be_left_out(self):
        self.open()
        self.press("Skip this for now", "Skip this for now")
        self.assertIn("2.  Your other device\nSkipped for now.", self.text())
        self.press("Finish")
        self.assertIn("The Shiroha-chan saves folder isn’t set up", self.text())
        self.assertTrue(backend.Settings(self.device.state).first_run_done)
        self.assertEqual(self.here.writes(), [])

    def test_finish_this_later(self):
        self.open()
        self.press("Finish this later")
        self.assertIn("The setup isn’t finished", self.text())
        self.assertFalse(self.settings.exists())
        self.press("Games", "Needs attention", "Continue the setup")
        self.assertIn("Set up Shiroha-chan", self.text())
        self.press("Finish this later", "Don’t show this again")
        self.assertIn("The Shiroha-chan saves folder isn’t set up", self.text())

    def test_deck(self):
        self.system = "linux"
        self.runs(syncthing.NotInstalled("Not there."))
        self.open()
        self.assertIn("search for SyncThingy", self.text())
        self.assertIn("2.  Syncing in Game Mode\nComes later.", self.text())
        with mock.patch.object(QtGui.QDesktopServices, "openUrl") as opened:
            self.press("Open it in Discover")
        self.assertEqual(opened.call_args[0][0].toString(), firstrun.DECK_SYNCTHING)
        self.runs()
        self.follow()
        self.assertIn("install as system service", self.text())
        self.service = True
        self.follow()
        self.assertIn("Done. Syncthing runs in Game Mode too.", self.text())
        self.assertIn("connect both to the same network", self.text())
        self.service = None  # it can't be told
        self.follow()
        self.assertNotIn("Game Mode", self.text())

    def test_preview_changes_nothing(self):
        self.open(preview=True)
        self.press("Skip this for now", "Skip this for now", "Finish")
        self.assertFalse(self.settings.exists())
        self.assertEqual(self.here.writes(), [])

    def test_a_device_in_use_never_sees_it(self):
        settings = backend.Settings(self.device.state)
        settings.vnsaves, self.device.games = self.device.vnsaves, self.games
        self.list_path.write_bytes(self.listed)
        self.other_adds()
        self.open()
        self.assertNotIn("Set up Shiroha-chan", self.text())
        self.assertIn("Other PC wants to connect to this device.", self.text())
        self.assertEqual(self.window.nav["attention"].text(), "Needs attention (1)")
        self.press("Look at it", "Add", "The IDs are the same", "Later")
        self.other_shares()
        self.window.look_for_news()
        self.settle()
        self.press("Needs attention (1)")
        self.assertIn("Other PC wants to sync its saves with this device.", self.text())
        self.press("Look at it")
        self.assertIn("Choose what Other PC gets", self.text())


class GameModeTest(unittest.TestCase):
    def test_service(self):
        for codes, answer in (((0, 1), True), ((1, 0), True), ((1, 1), False), ((127, 127), None)):
            with mock.patch.object(deck, "_run", side_effect=[(code, "") for code in codes]):
                self.assertIs(deck.syncthing_in_game_mode(), answer)


if __name__ == "__main__":
    unittest.main()
