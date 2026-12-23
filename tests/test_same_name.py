"""Tests for two entries in Steam that have the same name. A link belongs to only one of them."""

import dataclasses
import json
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import attention, backend, helper, linking, links, processes, saves, steam, syncthing  # noqa: E402
from shiroha import uninstalling  # noqa: E402
from test_helper import FakeClient  # noqa: E402
from test_notes import Device, TempTest  # noqa: E402


class SameNameTest(TempTest):
    def setUp(self):
        super().setUp()
        self.pc = Device(self.base, "pc")
        self.pc.save("1.sav", b"one")
        folder = self.base / "pc/games/Old copy"
        (folder / "savedata").mkdir(parents=True)
        (folder / "savedata/1.sav").write_bytes(b"old")
        for place in (folder, self.pc.game.folder):
            (place / "blue.exe").write_bytes(b"exe")
        self.other = steam.Game(99, "Blue Novel", False, folder, folder / "blue.exe", "exe", None)
        for patch in (
            mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
                self.base, [self.base], self.pc.games, [])),
            mock.patch.object(saves, "windows_user_folders", return_value={}),
            mock.patch.object(syncthing, "folder_problem", return_value=""),
            mock.patch.object(processes, "list_programs", return_value={}),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.client = FakeClient()
        code, text = self.pc.run("link", "blue", "--folder", self.pc.source, "--apply")
        self.assertEqual(code, 0, text)
        self.window().overview()  # writes down whose link it is
        self.pc.use(self.other, self.pc.game)  # the other one comes first everywhere

    def window(self):
        made = backend.Backend(self.base, self.pc.state, connect=lambda: self.client)
        made.library = steam.Library(self.base, [self.base], self.pc.games, [])
        return made

    def journal(self):
        journal = linking.Journal(self.pc.state)
        journal.know(self.pc.games)
        return journal

    def linked(self):
        return links.points_to(self.pc.source, self.pc.vnsaves / "Blue Novel")

    def test_the_record_knows_the_id(self):
        self.assertEqual([e["app_id"] for e in self.journal().active_links()], [7])

    def test_storage_shows_both(self):
        made = self.window()
        listed = [mock.Mock(on=True, game=game) for game in self.pc.games]
        with mock.patch.object(made.list, "read", return_value=listed):
            groups, _, _ = made.storage_page()
        found = {group.folder: group for group in groups}
        self.assertEqual(set(found), {self.other.folder, self.pc.game.folder})
        self.assertEqual(len({group.key for group in groups}), 2)
        self.assertEqual(len({group.label for group in groups}), 2)
        mine = found[self.pc.game.folder]
        self.assertTrue(mine.linked)
        self.assertEqual([item.kind for item in mine.items], ["backups"])  # the backup of its link
        self.assertFalse(found[self.other.folder].linked or found[self.other.folder].items)
        self.assertTrue(all(group.files for group in groups))

    def test_uninstalling_the_other_one_keeps_the_link(self):
        journal = self.journal()
        plan = uninstalling.make_plan(self.other, self.pc.games, journal, self.base / "backups",
                                      uninstalling.protected([self.base / "Steam"], [self.pc.vnsaves]),
                                      user_folders={})
        self.assertEqual((plan.link, plan.problems), (None, []))
        uninstalling.uninstall(plan, self.other, journal, mock.Mock(), True, [])
        self.assertTrue(self.linked())
        self.assertEqual(self.pc.seen(), {"1.sav": b"one"})

    def test_uninstalling_the_linked_one_finds_its_link(self):
        plan = uninstalling.make_plan(self.pc.game, self.pc.games, self.journal(), self.base / "backups",
                                      uninstalling.protected([self.base / "Steam"], [self.pc.vnsaves]),
                                      user_folders={})
        self.assertEqual(plan.link["app_id"], 7)

    def test_only_one_is_shown_as_linked(self):
        rows = {row.app_id: row.state for row in self.window().overview().rows}
        self.assertEqual(rows, {7: backend.LINKED, 99: backend.NOT_LINKED})

    def test_changes_go_to_the_linked_one(self):
        made = self.window()
        made.overview()
        with mock.patch.object(linking, "running", side_effect=lambda game, *a: ["x"] if game.app_id == 99 else []):
            self.assertEqual(made.unlink("Blue Novel").problems, [])
            made.do(made.unlink("Blue Novel"))
        self.assertFalse(links.is_link(self.pc.source))
        self.assertEqual(self.pc.seen(), {"1.sav": b"one"})

    def test_the_one_that_is_not_linked_can_get_its_own(self):
        made = self.window()
        made.overview()
        found, _ = made.save_folders("Blue Novel")
        self.assertEqual([option.key for option in found], [self.other.folder / "savedata"])

    def test_the_helper_tells_them_apart(self):
        lines = []
        tool = helper.Helper(self.base, self.pc.state, apply=True, report=lines.append, connect=lambda: self.client)
        tool.closed([self.other], time.time() - 60)
        self.assertFalse(any("Syncthing is syncing" in line for line in lines), lines)
        tool.refresh()
        self.assertEqual([i.game for i in attention.Store(self.pc.state).items()], ["Blue Novel"])
        lines.clear()
        tool.closed([self.pc.game], time.time() - 60)
        self.assertIn("  Syncthing is syncing.", lines)

    def test_a_game_that_was_added_to_steam_again(self):
        """It has a new ID then. The name is enough, because no other game has it."""
        self.pc.use(dataclasses.replace(self.pc.game, app_id=8))
        made = self.window()
        self.assertEqual([(r.app_id, r.state) for r in made.overview().rows], [(8, backend.LINKED)])
        self.assertEqual(made.unlink("Blue Novel").problems, [])

    def test_an_id_counts_more_than_a_name(self):
        gone, kept = dict(app_id=1, game="Blue Novel"), dict(app_id=99, game="Blue Novel")
        for entries in ([gone, kept], [kept, gone]):
            self.assertEqual(linking.links_by_game(entries, [self.other]), {99: kept})

    def forget_the_id(self):
        path, = (self.pc.state / "journal").glob("*.json")
        entry = json.loads(path.read_text(encoding="utf-8"))
        del entry["app_id"]
        path.write_text(json.dumps(entry), encoding="utf-8")

    def test_an_old_record_without_an_id_goes_by_the_folder(self):
        self.forget_the_id()
        entry, = self.journal().active_links()
        self.assertNotIn("app_id", entry)
        self.assertEqual(linking.game_of(entry, self.pc.games), self.pc.game)

    def test_an_old_record_without_an_id_is_not_guessed(self):
        """Both are in the same folder, like a switcheroo that is in Steam twice."""
        self.forget_the_id()
        self.pc.use(dataclasses.replace(self.other, folder=self.pc.game.folder), self.pc.game)
        with self.assertRaisesRegex(linking.LinkError, "2 games in Steam"):
            self.window().unlink("Blue Novel")
        self.assertTrue(self.linked())


if __name__ == "__main__":
    unittest.main()
