"""Tests for a shortcuts.vdf that can't be read: the app then can't tell which games are here."""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]

from shiroha import linking, steam  # noqa: E402
from test_window import WindowCase  # noqa: E402

PROBLEM = "Could not read shortcuts.vdf: it is damaged"
CANT = "The app can’t read Steam’s list of games"


class UnreadableListTest(WindowCase):
    def setUp(self):
        super().setUp()
        self.device.save("1.sav", b"one")
        self.open()
        self.press("Games", "Blue Novel, Not entrusted yet", "Entrust the saves to Shiroha-chan", "Use this folder",
                   "Entrust the saves to Shiroha-chan")
        patch = mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
            self.base, [self.base], [], [PROBLEM]))
        patch.start()
        self.addCleanup(patch.stop)
        self.window.reload(self.window.show_attention)
        self.settle()

    def test_says_why_games_are_missing(self):
        self.assertIn(CANT, self.text())
        self.assertIn(PROBLEM, self.text())
        self.assertEqual(self.window.nav["attention"].text(), "Needs attention (1)")
        self.press("Games")
        self.assertIn(CANT, self.text())
        self.press("Blue Novel, Can’t check right now")
        self.assertIn("can’t tell if this game is", self.text())
        self.assertNotIn("which all your devices share", self.text())
        self.assertNotIn("Uninstall or remove", self.buttons())
        self.assertNotIn("Put it into Steam here", self.buttons())

    def test_the_game_stays_on_the_list(self):
        key = self.window.overview.rows[0].key
        with self.assertRaisesRegex(linking.LinkError, "can’t read Steam’s list"):
            self.window.backend.remove_game(key)

    def test_look_again(self):
        with mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
                self.base, [self.base], self.device.games, [])):
            self.press("Look again")
            self.assertIn("I have no questions for you right now.", self.text())


if __name__ == "__main__":
    unittest.main()
