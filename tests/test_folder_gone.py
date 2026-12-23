"Tests for a synced folder that is not there, such as on a drive that isn’t connected."

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]

from shiroha import backend, syncthing  # noqa: E402
from test_syncthing import DECK, KEY, OWN, FakeSyncthing  # noqa: E402
from test_window import WindowCase  # noqa: E402

GONE = "The Shiroha-chan saves folder can’t be found"


class FolderGoneTest(WindowCase):
    def setUp(self):
        super().setUp()
        self.device.save("1.sav", b"one")
        self.assertEqual(self.device.run("link", "blue", "--folder", self.device.source, "--apply")[0], 0)
        self.fake = FakeSyncthing(self.base)
        self.addCleanup(self.fake.server.server_close)
        self.addCleanup(self.fake.server.shutdown)
        config = self.base / "syncthing.xml"
        config.write_text("<configuration><gui tls='false'><address>127.0.0.1:%d</address><apikey>%s</apikey></gui>"
                          "</configuration>" % (self.fake.server.server_port, KEY), encoding="utf-8")
        self.connect = lambda: syncthing.Client(config)
        patch = mock.patch.object(syncthing, "connect", side_effect=self.connect)
        patch.start()
        self.addCleanup(patch.stop)
        self.folder = {"id": syncthing.FOLDER_ID, "label": "Shiroha-chan saves", "path": str(self.device.vnsaves),
                       "maxConflicts": -1, "devices": [{"deviceID": OWN}],
                       "versioning": {"type": "staggered", "params": {"maxAge": "0"}}}
        self.fake.folders.append(self.folder)
        self.fake.replies["/rest/db/status?folder=" + syncthing.FOLDER_ID] = {
            "state": "error", "error": "folder path missing"}
        self.device.vnsaves.rename(self.base / "unplugged")

    def test_every_page_says_so(self):
        self.open()
        self.assertIn(GONE, self.text())
        self.press("Games", "Blue Novel, Saves folder not found")
        self.assertIn(GONE, self.text())
        self.assertNotIn("The saves are entrusted to Shiroha-chan", self.text())
        self.assertNotIn("Restore an older save", self.buttons())
        self.press("Devices")
        self.assertIn(GONE, self.text())
        self.assertNotIn("isn’t set up", self.text().split("Sending games")[0])
        self.assertNotIn("Set it up", self.buttons())

    def test_it_can_be_set_up_again_once_syncthing_does_not_have_it(self):
        self.fake.folders.remove(self.folder)
        self.open()
        self.press("Devices")
        self.assertIn(GONE, self.text())
        self.assertIn("Set it up", self.buttons())

    def test_nothing_is_made_in_its_place(self):
        work = backend.Backend(self.base, self.device.state, self.connect)
        for change in (work.setup(share=[DECK]), work.setup()):
            self.assertIn("can’t be found", " ".join(change.problems))
            with self.assertRaises(syncthing.SyncthingError):
                work.do(change)
        self.assertFalse(self.device.vnsaves.exists())
        self.assertTrue(work.overview().missing)
        self.assertNotIn("PATCH", [method for method, _ in self.fake.requests])

    def test_the_folder_goes_away_before_the_change(self):
        (self.base / "unplugged").rename(self.device.vnsaves)
        work = backend.Backend(self.base, self.device.state, self.connect)
        change = work.setup(share=[DECK])
        self.assertEqual(change.problems, [])
        self.device.vnsaves.rename(self.base / "unplugged")
        with self.assertRaises(syncthing.SyncthingError):
            work.do(change)
        self.assertFalse(self.device.vnsaves.exists())

    def test_the_transfer_folder(self):
        place = self.base / "transfer"
        self.fake.folders.append(dict(self.folder, id=syncthing.TRANSFER_ID, path=str(place)))
        work = backend.Backend(self.base, self.device.state, self.connect)
        change = work.setup_transfer(share=[DECK])
        self.assertIn("The transfer folder can’t be found", " ".join(change.problems))


if __name__ == "__main__":
    unittest.main()
