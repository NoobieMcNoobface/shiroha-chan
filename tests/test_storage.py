"""Tests for the Storage page and deleting. Temporary folders only."""

import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import backend, deleting, installing, links, packing, settings, steam, storage  # noqa: E402
from test_notes import Device, TempTest  # noqa: E402

DAY = 86400


class DeletingTest(TempTest):
    def test_links_are_never_followed(self):
        saves = self.base / "VNSaves/Blue Novel"
        saves.mkdir(parents=True)
        (saves / "1.sav").write_bytes(b"save")
        game = self.base / "games/Blue Novel"
        game.mkdir(parents=True)
        (game / "blue.exe").write_bytes(b"x" * 10)
        links.make_link(game / "savedata", saves)
        self.assertEqual(deleting.size(game), 10)
        deleting.delete(game)
        self.assertFalse(game.exists())
        self.assertEqual((saves / "1.sav").read_bytes(), b"save")

    def test_read_only_files(self):
        path = self.base / "folder/file"
        path.parent.mkdir()
        path.write_bytes(b"x")
        os.chmod(path, 0o444)
        deleting.delete(path.parent)
        self.assertFalse(path.parent.exists())

    def test_read_only_folders(self):
        top = self.base / "folder"
        (top / "inner").mkdir(parents=True)
        (top / "inner/file").write_bytes(b"x")
        if sys.platform == "win32":
            subprocess.run(["attrib", "+r", str(top / "inner")], check=True)
        else:
            os.chmod(top / "inner", 0o500)
        deleting.delete(top)
        self.assertFalse(top.exists())

    def test_trash_like_a_file_manager(self):
        home = self.base / "data"
        made = []
        for name in ("old saves", "old saves"):
            path = self.base / name
            path.mkdir()
            (path / "1.sav").write_bytes(b"x")
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(home)}):
                deleting._trash(path)
            self.assertFalse(path.exists())
            made.append(path)
        files = sorted(p.name for p in (home / "Trash/files").iterdir())
        self.assertEqual(files, ["old saves", "old saves.2"])
        note = (home / "Trash/info/old saves.2.trashinfo").read_text(encoding="utf-8")
        self.assertIn("Path=%s" % deleting.urllib.parse.quote(str(made[1])), note)
        self.assertRegex(note, r"DeletionDate=\d{4}-\d\d-\d\dT")

    def test_recycle_bin_or_trash(self):
        path = self.base / "file"
        path.write_bytes(b"x")
        with mock.patch.object(deleting, "_recycle") as recycle, mock.patch.object(deleting, "_trash") as trash:
            deleting.delete(path, for_good=False)
        self.assertEqual(recycle.call_count + trash.call_count, 1)
        self.assertTrue(path.exists())


class StorageTest(TempTest):
    def setUp(self):
        super().setUp()
        self.device = Device(self.base, "pc")
        self.device.save("1.sav", b"original")
        code, text = self.device.run("link", "blue", "--folder", self.device.source, "--apply")
        self.assertEqual(code, 0, text)
        self.made = backend.Backend(self.base, self.device.state, mock.Mock())

    def items(self, kind=None):
        found, problem = self.made.storage()
        return [item for item in found if kind in (None, item.kind)], problem

    def old(self, path, days):
        when = time.time() - days * DAY
        os.utime(path, (when, when))

    def test_lists_what_the_app_keeps(self):
        versions = self.device.vnsaves / ".stversions/Blue Novel"
        versions.mkdir(parents=True)
        for stamp in ("20250101-100000", "20261219-100000"):
            (versions / ("1~%s.sav" % stamp)).write_bytes(b"old")
        steam_backups = self.device.state / "steam-backups"
        for stamp in ("20250101-100000-000001", "20261219-100000-000001"):
            (steam_backups / stamp).mkdir(parents=True)
            (steam_backups / stamp / "shortcuts.vdf").write_bytes(b"vdf")
        found, problem = self.items()
        self.assertEqual(problem, "")
        kinds = {kind: [i for i in found if i.kind == kind] for kind in storage.kinds()}
        self.assertEqual([i.title for i in kinds[storage.BACKUPS]], ["Blue Novel"])
        self.assertEqual(kinds[storage.BACKUPS][0].size, len(b"original"))
        self.assertEqual(len(kinds[storage.VERSIONS][0].parts), 2)
        self.assertEqual(len(kinds[storage.STEAM]), 2)

        # A backup that a change to Steam still needs is not listed.
        with mock.patch.object(self.made.changes, "read", return_value={
                "restore": "", "backup": "20261219-100000-000001"}):
            self.assertEqual(len(self.items(storage.STEAM)[0]), 1)

    def test_by_game_and_the_notes_apart(self):
        versions = self.device.vnsaves / ".stversions"
        for folder in ("Blue Novel", "Shiroha-chan notes"):
            (versions / folder).mkdir(parents=True)
            (versions / folder / "1~20261219-100000.json").write_bytes(b"old")
        found, _ = self.items()
        notes = [i for i in found if i.kind == storage.NOTES]
        self.assertEqual(len(notes), 1)
        self.assertNotIn("Shiroha-chan notes", [i.title for i in found if i.kind == storage.VERSIONS])
        games, others = self.made.storage_page()[:2]
        self.assertEqual([g.title for g in games], ["Blue Novel"])
        self.assertTrue(games[0].linked)
        self.assertEqual(sorted(i.kind for i in games[0].items), sorted([storage.BACKUPS, storage.VERSIONS]))
        self.assertEqual(others, notes)
        # Deleting all versions of one game leaves those of the notes alone.
        change = self.made.delete_plan(kind=storage.VERSIONS, group="Blue Novel")
        change.action()
        self.assertFalse((versions / "Blue Novel" / "1~20261219-100000.json").exists())
        self.assertTrue((versions / "Shiroha-chan notes" / "1~20261219-100000.json").exists())

    def test_names_of_only_signs(self):
        games = [steam.Game(number, name, False, self.base / name[:1].replace("?", "q"), None, "exe", None)
                 for number, name in ((1, "!!!"), (2, "???"))]
        item = storage.Item(storage.BACKUPS, "???", "", (), "", "???")
        groups, others = storage.group([item], games, [], {1: (5, ""), 2: (6, "")})
        self.assertEqual([(g.title, g.files, len(g.items)) for g in groups], [("???", 6, 1), ("!!!", 5, 0)])
        with mock.patch.object(self.made, "storage", return_value=([
                storage.Item(storage.BACKUPS, name, "", (storage.Part(self.base / "x", 1, 1.0),), "", name)
                for name in ("", "???", "!!!")], "")):
            self.assertEqual(len(self.made.delete_plan(kind=storage.BACKUPS, group="!!!").steps), 1)
            self.assertEqual(len(self.made.delete_plan(kind=storage.BACKUPS, group="").steps), 1)

    def test_delete_for_good_and_older_than(self):
        versions = self.device.vnsaves / ".stversions/Blue Novel"
        versions.mkdir(parents=True)
        (versions / "1~20200101-100000.sav").write_bytes(b"older")
        (versions / ("1~%s.sav" % time.strftime("%Y%m%d-%H%M%S"))).write_bytes(b"new")
        before = self.device.seen()
        change = self.made.delete_plan(kind=storage.VERSIONS, before=time.time() - 30 * DAY)
        self.assertEqual(change.problems, [])
        self.assertEqual(len(change.steps), 1)
        self.assertRegex(change.steps[0], "^Delete 1 old version of Blue Novel, ")
        moved = self.made.delete_plan(kind=storage.VERSIONS, for_good=False)
        self.assertRegex(moved.steps[0], "^Move 2 old versions of Blue Novel to the %s, " % deleting.bin_name())
        self.assertIn("can’t be undone", " ".join(change.notes))
        self.made.do(change)
        self.assertEqual([p.read_bytes() for p in versions.iterdir()], [b"new"])
        self.assertEqual(self.device.seen(), before)  # the saves themselves stay
        nothing = self.made.delete_plan(kind=storage.VERSIONS, before=time.time() - 30 * DAY)
        self.assertIn("Nothing of this kind is older than that.", nothing.problems)

    def test_last_backup_warning_and_the_bin(self):
        backup = self.items(storage.BACKUPS)[0][0]
        change = self.made.delete_plan([backup.key], for_good=False)
        self.assertRegex(change.steps[0], "^Move Blue Novel to the %s, " % deleting.bin_name())
        self.assertRegex(self.made.delete_plan([backup.key]).steps[0], "^Delete Blue Novel, ")
        self.assertIn("the last backup of all saves of Blue Novel", " ".join(change.notes))
        self.assertIn("put back from the", " ".join(change.notes))
        with mock.patch.object(deleting, "_recycle", side_effect=deleting._for_good), \
                mock.patch.object(deleting, "_trash", side_effect=deleting._for_good):
            self.assertIn("Moved 1 item", self.made.do(change))
        self.assertEqual(self.items(storage.BACKUPS)[0], [])
        self.assertEqual(self.device.seen(), {"1.sav": b"original"})

    def test_preview_deletes_nothing(self):
        self.made.preview = True
        backup = self.items(storage.BACKUPS)[0][0]
        with self.assertRaises(backend.linking.LinkError):
            self.made.do(self.made.delete_plan([backup.key]))
        self.assertTrue(backup.parts[0].path.exists())

    def test_nothing_while_a_change_is_unfinished(self):
        waiting = self.device.vnsaves.resolve().parent / backend.linking.WAITING_FOLDER
        (waiting / "left").mkdir(parents=True)
        self.assertEqual([i.title for i in self.items(storage.LEFTOVERS)[0]], ["left"])
        backup = self.items(storage.BACKUPS)[0][0]
        with mock.patch.object(self.made.journal, "unfinished", return_value=[{}]):
            found, problem = self.items()
            self.assertIn("interrupted", problem)
            self.assertEqual([i for i in found if i.kind == storage.LEFTOVERS], [])
            change = self.made.delete_plan([backup.key])
            self.assertIsNone(change.action)
        self.assertTrue(backup.parts[0].path.exists())

    def test_only_listed_paths_are_deleted(self):
        backup = self.items(storage.BACKUPS)[0][0]
        change = self.made.delete_plan([backup.key])
        with mock.patch.object(storage, "save_backups", return_value=[]):
            self.assertIn("Nothing was deleted", self.made.do(change))
        self.assertTrue(backup.parts[0].path.exists())

    def test_busy(self):
        backup = self.items(storage.BACKUPS)[0][0]
        change = self.made.delete_plan([backup.key])
        with settings.lock("transfer", self.device.state):
            with self.assertRaises(settings.BusyError):
                self.made.do(change)
        self.assertTrue(backup.parts[0].path.exists())

    def test_games_in_the_transfer_folder(self):
        transfer = self.device.base / "Shiroha-chan transfer"
        (transfer / ".stfolder").mkdir(parents=True)
        self.made.settings.transfer = transfer
        game = self.device.game.folder
        (game / "blue.exe").write_bytes(b"exe")
        plan = packing.make_plan("Blue Novel", game, game / "blue.exe", transfer, programs=[])
        package = packing.read(packing.pack(plan, transfer, self.made.settings.device()["id"],
                                            self.device.state))
        (transfer / "arriving-12345678").mkdir()
        found = self.items(storage.TRANSFER)[0]
        self.assertEqual(sorted(i.text for i in found), ["Incomplete, or still arriving.", "Sent from this device."])
        with mock.patch.object(installing.Records, "unfinished", return_value=[
                {"package": str(package.path)}]):
            self.assertEqual(len(self.items(storage.TRANSFER)[0]), 1)
        sent = next(i for i in found if i.title == "Blue Novel")
        change = self.made.delete_plan([sent.key])
        self.assertIn("deleted on every device", " ".join(change.notes))
        self.made.do(change)
        self.assertFalse(package.path.exists())
        self.assertTrue((game / "blue.exe").exists())


if __name__ == "__main__":
    unittest.main()
