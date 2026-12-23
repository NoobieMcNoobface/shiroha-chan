"""Tests that looking at everything asks a Syncthing that is off only once, and writes nothing. Temporary folders only."""

import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import attention, backend, steam, syncthing  # noqa: E402
from test_notes import Device, TempTest  # noqa: E402

OFF = "Syncthing doesn’t answer. Is it running?"


class Client:
    def __init__(self):
        self.calls, self.code = 0, None

    def call(self, path, method="GET", body=None):
        self.calls += 1
        raise syncthing.SyncthingError(OFF, self.code)


class OverviewTest(TempTest):
    def setUp(self):
        super().setUp()
        self.device, self.client = Device(self.base, "pc"), Client()
        patch = mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
            self.base, [self.base], self.device.games, []))
        patch.start()
        self.addCleanup(patch.stop)
        self.made = backend.Backend(self.base, self.device.state, connect=lambda: self.client)
        self.transfer = self.base / "transfer"
        self.transfer.mkdir()
        self.made.settings.transfer = self.transfer
        (self.device.state / attention.TROUBLE_FILE).write_text("{}", encoding="utf-8")

    def test_only_one_question(self):
        self.assertTrue(self.made.overview().trouble)
        self.assertEqual(self.client.calls, 1)
        self.assertTrue(self.made.overview().trouble)  # the next look asks again
        self.assertEqual(self.client.calls, 2)

    def test_an_answer_with_an_error_is_not_silence(self):
        self.client.code = 500
        self.made.overview()
        self.assertGreater(self.client.calls, 1)

    def test_looking_for_a_game_makes_up_no_id(self):
        self.assertIsNone(self.made.settings.device_id)
        self.made.preview = True
        self.made.library = steam.scan(self.base)
        self.assertEqual(self.made.asked_for_game("name-green novel"), (None, "", None))
        self.assertIsNone(self.made.settings.device_id)


if __name__ == "__main__":
    unittest.main()
