"""Tests for what the icon beside the clock knows about: everything on this device that waits for the user."""

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]

from shiroha import attention, backend, builds, helper, steam, syncthing, transfers  # noqa: E402
from test_notes import Device, TempTest  # noqa: E402


class NoticeTest(TempTest):
    def setUp(self):
        super().setUp()
        self.device, self.shown, self.problems = Device(self.base, "pc"), [], []
        patch = mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
            self.base, [self.base], self.device.games, list(self.problems)))
        patch.start()
        self.addCleanup(patch.stop)
        self.tool = helper.Helper(self.base, self.device.state, True, lambda text: None,
                                  mock.Mock(side_effect=syncthing.SyncthingError("Off.")),
                                  waiting=lambda items, playing: self.shown.append(items))

    def look(self, **answers):
        """Refresh while the methods of Backend give these answers. Returns what the icon gets."""
        patches = [mock.patch.object(backend.Backend, name, return_value=value) for name, value in answers.items()]
        for patch in patches:
            patch.start()
        try:
            self.tool.refresh()
        finally:
            for patch in patches:
                patch.stop()
        return [(item.game, item.text) for item in self.shown.pop()]

    def test_what_only_the_window_showed(self):
        item = lambda name, kind: attention.Item(name, "Look.", kind=kind)
        found = self.look(
            _installers=[{"name": "Green", "app_id": 5, "closed": True}, {"name": "Open", "app_id": 6,
"closed": False}],
            _interrupted=[item("Red", attention.RESUME)],
            _asked_here=[item("Asked", attention.RESEND), item("By itself", attention.SENDING)])
        self.assertEqual([game for game, _ in found], ["Green", "Red", "Asked"])

    def test_a_new_build(self):
        with mock.patch.object(builds, "offer", return_value=types.SimpleNamespace(device="deck", when=1, version="9.8.7")):
            self.assertEqual([game for game, _ in self.look()], ["New version of Shiroha-chan"])

    def test_games_that_arrived(self):
        made = lambda title, **more: transfers.Incoming("x/" + title, title, "deck", size=10, **more)
        found = self.look(incoming=[made("On its way", there=5), made("Here", there=10),
                                    made("Broken", there=0, problem="Its list is damaged.")])
        self.assertEqual([game for game, _ in found], ["Here", "Broken"])
        self.assertIn("From deck", found[0][1])
        self.assertIn("you can install it", found[0][1])
        self.assertEqual(found[1][1], "Its list is damaged.")

    def test_steams_list_only_if_it_lasts(self):
        self.problems.append("Could not read shortcuts.vdf: it is damaged")
        self.assertEqual(self.look(), [])  # Steam may just be writing it
        self.assertEqual(len(self.look()), 1)

    def test_a_problem_there_does_not_stop_the_helper(self):
        with mock.patch.object(backend.Backend, "needs_user", side_effect=ValueError("odd")):
            self.assertEqual(self.look(), [])


if __name__ == "__main__":
    unittest.main()
