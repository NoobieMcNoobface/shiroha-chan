"""Tests for switching to the new name of the synced folder. A made-up Syncthing only."""

import contextlib
import copy
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import __main__ as cli  # noqa: E402
from shiroha import rename, syncthing  # noqa: E402
from shiroha.syncthing import FOLDER_ID, LABEL, OLD_ID, SyncthingError  # noqa: E402
from test_notes import TempTest  # noqa: E402

OWN, DECK = "OWN-ID", "DECK-ID"


class PowerCut(BaseException):
    """No cleanup code may run after this."""


class Client:
    def __init__(self, base):
        self.path = base / "VNSaves"
        (self.path / ".stfolder").mkdir(parents=True)
        (self.path / "Game").mkdir()
        (self.path / "Game/1.sav").write_bytes(b"save")
        self.folders = [
            {"id": "other", "label": "Other", "path": str(base / "other"), "devices": []},
            {"id": OLD_ID, "label": "VNSaves", "path": str(self.path), "paused": False,
             "maxConflicts": -1, "versioning": {"type": "staggered", "params": {"maxAge": "0"}},
             "devices": [{"deviceID": OWN}, {"deviceID": DECK}]}]
        self.state = {"state": "idle", "needTotalItems": 0, "pullErrors": 0}
        self.there = {"needItems": 0, "needDeletes": 0, "remoteState": "valid"}
        self.connected, self.deaf, self.writes = True, False, []

    def call(self, path, method="GET", body=None):
        if method == "GET":
            return copy.deepcopy({
                "/rest/config/folders": self.folders,
                "/rest/config/devices": [{"deviceID": OWN, "name": "PC"},
                                         {"deviceID": DECK, "name": "Deck"}],
                "/rest/system/status": {"myID": OWN},
                "/rest/system/connections": {"connections": {DECK: {"connected": self.connected}}},
                "/rest/db/status?folder=" + OLD_ID: self.state,
                "/rest/db/completion?folder=%s&device=%s" % (OLD_ID, DECK): self.there,
            }[path])
        self.writes.append((method, path))
        if method == "POST" and not self.deaf:
            assert path == "/rest/config/folders"
            self.folders.append(body)
        elif method == "DELETE":
            assert path == "/rest/config/folders/" + OLD_ID
            self.folders = [f for f in self.folders if f["id"] != OLD_ID]
            (self.path / ".stfolder").rmdir()
        elif method == "PATCH":
            assert path == "/rest/config/folders/" + FOLDER_ID
            self.folders = [dict(f, **body) if f["id"] == FOLDER_ID else f for f in self.folders]


class RenameTest(TempTest):
    def setUp(self):
        super().setUp()
        self.client = Client(self.base)
        self.before = copy.deepcopy(self.client.folders)

    def run_it(self, *arguments):
        output = io.StringIO()
        with mock.patch.object(syncthing, "connect", return_value=self.client), \
                contextlib.redirect_stdout(output):
            code = cli.main(["rename-folder", "--state", str(self.base / "state"), *arguments])
        return code, output.getvalue()

    def check_switched(self):
        other, old = self.before
        self.assertEqual(self.client.folders, [other, dict(old, id=FOLDER_ID, label=LABEL)])
        self.assertTrue((self.client.path / ".stfolder").is_dir())
        self.assertEqual((self.client.path / "Game/1.sav").read_bytes(), b"save")

    def test_preview_then_switch(self):
        code, text = self.run_it()
        self.assertEqual(code, 0, text)
        self.assertIn("preview", text)
        self.assertEqual((self.client.writes, self.client.folders), ([], self.before))
        code, text = self.run_it("--apply")
        self.assertEqual(code, 0, text)
        self.check_switched()
        self.client.writes.clear()
        code, text = self.run_it("--apply")
        self.assertEqual((code, self.client.writes), (0, []), text)
        self.assertIn("nothing to do", text)

    def test_interrupted(self):
        for stop in ("added", "removed", "resumed"):
            with self.subTest(stop):
                self.client = Client(self.base / stop)
                self.before = copy.deepcopy(self.client.folders)

                def cut(name):
                    if name == stop:
                        raise PowerCut

                with mock.patch.object(rename, "checkpoint", cut), self.assertRaises(PowerCut):
                    self.run_it("--apply")
                self.client.connected = False  # finishing does not depend on the other device
                code, text = self.run_it("--apply")
                self.assertEqual(code, 0, text)
                self.check_switched()

    def refused(self, expected):
        code, text = self.run_it("--apply")
        self.assertEqual(code, 1, text)
        self.assertIn(expected, text)
        self.assertEqual(self.client.writes, [])

    def test_not_ready(self):
        self.client.connected = False
        self.refused("Deck isn’t connected")
        self.client.connected = True
        self.client.there["needItems"] = 2
        self.refused("Deck still has to get 2 changes")
        self.client.there["remoteState"] = "notSharing"  # it was switched first
        self.assertEqual(self.run_it()[0], 0)
        self.client.state["state"] = "syncing"
        self.refused("still busy")
        self.client.folders[1]["paused"] = True
        self.refused("paused")
        self.client.folders = self.client.folders[:1]
        self.refused("isn’t set up")

    def test_two_places(self):
        self.client.folders.append({"id": FOLDER_ID, "path": str(self.base / "elsewhere")})
        self.refused("in different places")

    def test_new_name_is_not_taken_over(self):
        self.client.deaf = True
        with self.assertRaisesRegex(SyncthingError, "the old one stays"):
            rename.apply(self.client, rename.make_plan(self.client))
        self.assertEqual(self.client.folders, self.before)

    def test_both_names_work(self):
        self.assertEqual(syncthing.known_devices(self.client)[1]["id"], OLD_ID)
        self.assertEqual([name for _, name in syncthing.other_folders(self.client)], ["Other"])
        self.client.folders = self.client.folders[:1]
        self.assertIsNone(syncthing.known_devices(self.client)[1])


if __name__ == "__main__":
    unittest.main()
