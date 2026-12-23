"""Tests for renaming the synced folder on the disk. Made-up folders and a made-up Syncthing only."""

import contextlib
import copy
import io
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import __main__ as cli  # noqa: E402
from shiroha import helper, history, linking, links, relocate, steam, syncthing  # noqa: E402
from shiroha.settings import Settings  # noqa: E402
from shiroha.syncthing import FOLDER_ID, LABEL, SyncthingError  # noqa: E402
from test_notes import Device, TempTest  # noqa: E402

GAME = "Blue Novel"


class PowerCut(BaseException):
    """No cleanup code may run after this."""


class Client:
    """Knows one other folder and the synced one. Like Syncthing, it needs the marker."""

    def __init__(self, base, path):
        self.folders = [{"id": "other", "path": str(base / "VNSaves2"), "paused": False, "devices": []},
                        {"id": FOLDER_ID, "label": LABEL, "path": str(path), "paused": False,
                         "maxConflicts": -1, "devices": [{"deviceID": "OWN"}]}]
        self.busy, self.gone, self.writes = False, False, []

    def call(self, path, method="GET", body=None):
        if self.gone:
            raise SyncthingError("Syncthing doesn’t answer.")
        if method == "PATCH":
            assert path == "/rest/config/folders/" + FOLDER_ID, path
            self.writes.append(body)
            self.folders[1] = dict(self.folders[1], **body)
            return None
        if path.startswith("/rest/db/scan?folder=" + FOLDER_ID):
            return None
        assert method == "GET", method
        ours = self.folders[1]
        works = os.path.isdir(os.path.join(ours["path"], ".stfolder"))
        return copy.deepcopy({
            "/rest/config/folders": self.folders,
            "/rest/config/devices": [{"deviceID": "OWN", "name": "pc"}],
            "/rest/system/status": {"myID": "OWN"},
            "/rest/system/connections": {"connections": {}},
            "/rest/db/status?folder=" + FOLDER_ID: {
                "state": "" if ours["paused"] else "error" if not works
                else "scanning" if self.busy else "idle",
                "error": "" if works or ours["paused"] else "folder marker missing"},
        }[path])


class RelocateTest(TempTest):
    def setUp(self):
        super().setUp()
        for target, value in (("shiroha.relocate.WAIT_SECONDS", 0),
                              ("shiroha.processes.list_programs", lambda: {}),
                              ("shiroha.syncthing.connect", lambda *_: self.client)):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.make("pc")

    def make(self, name):
        """One linked game with a change that left a backup, and one that was linked and undone."""
        self.pc = Device(self.base, name)
        self.journal, self.settings = linking.Journal(self.pc.state), Settings(self.pc.state)
        self.old, self.new = self.pc.vnsaves, self.pc.vnsaves.with_name(LABEL)
        self.pc.save("1.sav", b"first")
        entry = linking.link(self.pc.game, self.pc.source, self.old, self.journal, programs=[])
        linking.replace_saves("restore", entry, lambda folder: (folder / "1.sav").write_bytes(b"now"),
                              self.journal, self.pc.game, programs=[])
        second = steam.Game(8, "Red Story", False, self.pc.base / "games/Red Story", None, "exe", None)
        (second.folder / "save").mkdir(parents=True)
        (second.folder / "save/a.sav").write_bytes(b"red")
        undone = linking.link(second, second.folder / "save", self.old, self.journal, programs=[])
        linking.undo(undone, self.journal)
        (self.old.parent / "VNSaves2").mkdir()  # only starts with the same letters
        self.client = Client(self.pc.base, self.old)
        self.records = len(self.journal.entries())

    def run_it(self, *arguments):
        library, output = steam.Library(self.base, [self.base], self.pc.games, []), io.StringIO()
        with mock.patch.object(steam, "scan", return_value=library), contextlib.redirect_stdout(output):
            code = cli.main([*arguments, "--steam", str(self.base), "--state", str(self.pc.state)]
                            if arguments[0] == "rename-folder" else
                            [*arguments, "--state", str(self.pc.state)])
        return code, output.getvalue()

    def check(self, place):
        """Everything knows this place, and only this one."""
        other = self.old if place == self.new else self.new
        self.assertTrue(place.is_dir() and not other.exists())
        self.assertFalse((other.parent / (other.name + " backups")).exists())
        self.assertEqual(self.settings.vnsaves, place)
        ours = self.client.folders[1]
        self.assertEqual((ours["path"], ours["paused"], ours["maxConflicts"]), (str(place), False, -1))
        self.assertEqual(self.client.folders[0]["path"], str(self.pc.base / "VNSaves2"))
        self.assertTrue(links.points_to(self.pc.source, place / GAME))
        self.assertEqual(self.pc.seen(), {"1.sav": b"now"})
        self.assertEqual((place / "Red Story/a.sav").read_bytes(), b"red")
        entry, = self.journal.active_links()
        self.assertEqual(entry["target"], str(place / GAME))
        self.assertTrue(Path(entry["backup"]).is_dir())  # the one in the game's folder
        kept = [e["backup"] for e in self.journal.entries() if e["kind"] == "restore"]
        self.assertEqual(Path(kept[0]).parent, place.parent / (place.name + " backups"))
        self.assertEqual((Path(kept[0]) / "1.sav").read_bytes(), b"first")
        self.assertEqual(self.journal.unfinished(), [])
        own = [e for e in self.journal.entries() if e["kind"] == relocate.KIND]
        self.assertEqual({(e["source"], e["target"]) for e in own} - {(str(self.old), str(self.new))},
                         set())
        self.assertEqual(len(self.journal.entries()) - len(own), self.records)

    def test_preview_then_rename(self):
        before = self.pc.everything()
        code, text = self.run_it("rename-folder")
        self.assertEqual(code, 0, text)
        self.assertIn("preview", text)
        self.assertIn("Point your game’s link", text)
        self.assertEqual((self.pc.everything(), self.client.writes), (before, []))
        code, text = self.run_it("rename-folder", "--apply")
        self.assertEqual(code, 0, text)
        self.check(self.new)
        self.client.writes.clear()
        code, text = self.run_it("rename-folder", "--apply")
        self.assertIn("nothing to do", text)
        self.assertEqual((code, self.client.writes), (0, []))
        # Later changes work in the new place.
        entry, = self.journal.active_links()
        linking.undo(entry, self.journal)
        self.assertEqual((self.pc.source / "1.sav").read_bytes(), b"now")

    def cut_at(self, number):
        """Stop at this checkpoint. Returns its name, or None if there are not that many."""
        names = []

        def cut(name):
            names.append(name)
            if len(names) == number:
                raise PowerCut

        with mock.patch.object(linking, "checkpoint", cut), \
                mock.patch.object(relocate, "checkpoint", cut):
            try:
                relocate.apply(self.client, self.settings, self.journal, self.pc.games)
            except PowerCut:
                return names[-1]
        return None

    def test_power_cuts(self):
        seen = []
        for number in range(1, 40):
            self.make("pc%d" % number)
            name = self.cut_at(number)
            if name is None:
                break
            seen.append(name)
            with self.subTest(name):
                renamed = self.new.is_dir()
                if self.journal.unfinished():
                    with self.assertRaisesRegex(linking.LinkError, "didn’t finish"):
                        linking.undo(self.journal.active_links()[0], self.journal)
                    self.client.gone = True  # the first try to repair it is too early
                    self.assertEqual(self.run_it("recover", "--apply")[0], 1)
                    self.client.gone = False
                    self.assertEqual(self.run_it("recover", "--apply")[0], 0)
                self.check(self.new if renamed else self.old)
        for name in ("paused", "renamed", "backups renamed", "link removed", "link made",
                     "record changed", "settings changed", "place changed", "started"):
            self.assertIn(name, seen)

    def test_helper_finishes_it(self):
        self.assertEqual(self.cut_at(5), "backups renamed")
        library, said = steam.Library(self.base, [self.base], self.pc.games, []), []
        with mock.patch.object(steam, "scan", return_value=library):
            made = helper.Helper(self.base, self.pc.state, apply=True, report=said.append,
                                 connect=lambda: self.client)
            self.client.gone = True
            made.refresh()
            self.assertTrue(self.journal.unfinished())
            self.client.gone = False
            made.refresh()
        self.check(self.new)

    def test_folder_in_use(self):
        with mock.patch.object(os, "rename", side_effect=PermissionError), \
                self.assertRaisesRegex(linking.LinkError, "a program is using it.*keeps its old name"):
            relocate.apply(self.client, self.settings, self.journal, self.pc.games)
        self.check(self.old)

    def refused(self, expected, **options):
        before = self.pc.everything()
        with self.assertRaisesRegex(linking.LinkError, expected):
            relocate.apply(self.client, self.settings, self.journal, self.pc.games, **options)
        self.assertEqual((self.pc.everything(), self.client.writes), (before, []))

    def test_refused(self):
        self.refused("Still open", programs={str(self.pc.game.folder / "blue.exe"): {1}})
        self.client.busy = True
        self.refused("still busy")
        self.client.busy = False
        self.client.folders[1]["paused"] = True
        self.refused("paused")
        self.client.folders[1].update(paused=False, path=str(self.base / "elsewhere"))
        self.refused("doesn’t use this folder")
        self.client.folders[1]["path"] = str(self.old)
        self.new.mkdir()
        self.refused("already something")
        self.new.rmdir()
        links.remove_link(self.pc.source)
        self.refused("no longer the link")

    def test_other_names_stay(self):
        self.settings.vnsaves = self.base / "My saves"
        self.assertEqual(relocate.make_plan(self.client, self.settings, self.journal).steps, [])

    def test_older_saves_are_still_found(self):
        relocate.apply(self.client, self.settings, self.journal, self.pc.games)
        entry, = self.journal.active_links()
        self.assertTrue(history.moments(Path(entry["target"])))


if __name__ == "__main__":
    unittest.main()
