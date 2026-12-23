"""Tests for the window on a device that stopped using the app."""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]

from shiroha import backend, links, startup  # noqa: E402
from test_notes import Device, sync  # noqa: E402
from test_window import WindowCase  # noqa: E402

OFF = "Shiroha-chan is turned off on this device"


class AppOffTest(WindowCase):
    def setUp(self):
        super().setUp()
        for name, value in (("state", mock.Mock(return_value=startup.OFF)), ("disable", mock.Mock())):
            patch = mock.patch.object(startup, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.device.save("1.sav", b"one")
        work = backend.Backend(self.base, self.device.state)
        work.overview()
        work.do(work.add_games([self.device.game.app_id]))
        work.do(work.leave())

    def test_says_so_and_turns_on_again(self):
        self.open()
        self.assertIn(OFF, self.text())
        self.assertNotIn("If something comes up, I’ll ask you here", self.text())
        self.press("Use it again", "Use it again", "Got it")
        self.assertNotIn(OFF, self.text())
        self.assertIn("If something comes up, I’ll ask you here", self.text())

    def test_no_link_until_then(self):
        self.open()
        self.press("Games", "Blue Novel, Not entrusted yet", "Entrust the saves to Shiroha-chan", "Use this folder")
        self.assertIn(backend.turned_off(), self.text())
        self.assertFalse(links.is_link(self.device.source))
        for apply in ((), ("--apply",)):
            code, text = self.device.run("link", "blue", "--folder", self.device.source, *apply)
            self.assertEqual(code, 1)
            self.assertIn(backend.turned_off(), text)
        self.assertFalse(links.is_link(self.device.source))

    def test_no_link_to_saves_from_another_device(self):
        other = Device(self.base, "deck")
        other.save("1.sav", b"other")
        other.run("link", "blue", "--folder", other.source, "--apply")
        sync(other, self.device)
        work = backend.Backend(self.base, self.device.state)
        work.overview()
        self.assertEqual(work.accept("Blue Novel").problems, [backend.turned_off()])
        code, text = self.device.run("accept", "blue", "--keep", "synced", "--apply")
        self.assertEqual(code, 1)
        self.assertIn(backend.turned_off(), text)
        self.assertFalse(links.is_link(self.device.source))


if __name__ == "__main__":
    unittest.main()
