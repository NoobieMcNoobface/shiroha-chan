"""Tests for uninstalling a game that is not from Steam. Temporary folders only."""

import dataclasses
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import deleting, linking, links, steam, uninstalling  # noqa: E402
from shiroha.settings import write_json  # noqa: E402
from test_notes import Device, TempTest  # noqa: E402


class Stopped(BaseException):
    """The power went out."""


class UninstallTest(TempTest):
    def setUp(self):
        super().setUp()
        self.device = Device(self.base, "pc")
        self.folder = self.device.game.folder
        (self.folder / "blue.exe").write_bytes(b"exe")
        (self.folder / "data.pak").write_bytes(b"x" * 1000)
        self.device.save("1.sav", b"one")
        code, text = self.device.run("link", "blue", "--folder", self.device.source, "--apply")
        self.assertEqual(code, 0, text)
        self.journal = linking.Journal(self.device.state)
        self.backups = self.device.base / "VNSaves backups"
        self.changes = mock.Mock()
        self.changes.check_remove.return_value = False  # nothing waits for Steam yet
        self.never = uninstalling.protected([self.base / "Steam"], [self.device.vnsaves, self.device.state])

    def plan(self, game=None, **options):
        game = game or self.device.game
        return uninstalling.make_plan(game, self.device.games, self.journal, self.backups, self.never,
                                      user_folders={}, **options)

    def uninstall(self, plan, for_good=True, programs=()):
        return uninstalling.uninstall(plan, self.device.game, self.journal, self.changes, for_good,
                                      list(programs))

    def test_linked_game_and_its_folder(self):
        plan = self.plan()
        self.assertEqual((plan.problems, plan.folder), ([], self.folder))
        self.assertEqual(plan.sizes[self.folder], 3 + 1000 + 3)  # the backup of the saves, not the link
        self.assertTrue(plan.link)
        self.assertEqual([p.name for p in plan.saves], [Path(self.journal.active_links()[0]["backup"]).name])
        done = self.uninstall(plan)
        self.assertIn("The link to the saves was removed. The saves stay in the Shiroha-chan saves folder.", done)
        self.assertFalse(self.folder.exists())
        self.assertEqual((self.device.vnsaves / "Blue Novel/1.sav").read_bytes(), b"one")
        self.assertEqual(self.journal.active_links(), [])
        kept = list(plan.backup.rglob("1.sav"))
        self.assertEqual([p.read_bytes() for p in kept], [b"one"])
        self.changes.remove.assert_called_once_with(7)

    def test_keep_the_folder(self):
        plan = self.plan(folder=False)
        self.assertEqual((plan.folder, plan.saves), (None, []))
        done = self.uninstall(plan)
        self.assertIn("The saves were taken back from Shiroha-chan and are no longer synced."
                      " A copy of them is in the game’s own save folder again.", done)
        self.assertFalse(links.is_link(self.device.source))
        self.assertEqual((self.device.source / "1.sav").read_bytes(), b"one")
        self.assertTrue((self.folder / "data.pak").exists())
        self.changes.remove.assert_called_once_with(7)

    def test_not_while_it_runs(self):
        plan = self.plan()
        with mock.patch.object(linking, "running", return_value=["blue.exe"]):
            with self.assertRaisesRegex(linking.LinkError, "Close the game first"):
                self.uninstall(plan)
        self.assertTrue(links.points_to(self.device.source, self.device.vnsaves / "Blue Novel"))
        self.changes.remove.assert_not_called()

    def test_folders_that_are_never_deleted(self):
        game = self.device.game
        (self.folder / "sub").mkdir()
        for folder, expected in ((Path(self.folder.anchor), "whole drive"),
                                 (self.device.base, "holds more than this game"),
                                 (self.folder / "sub", "exe of the game isn’t in")):
            self.assertIn(expected, uninstalling.folder_problem(folder, game, [game], self.never))
        other = steam.Game(8, "Tool", False, self.folder / "tool", self.folder / "tool/tool.exe", "exe", None)
        self.assertIn("Tool also starts from this folder",
                      uninstalling.folder_problem(self.folder, game, [game, other], self.never))
        with mock.patch.object(self.device, "games", [game, other]):
            plan = self.plan()
        self.assertIsNone(plan.folder)
        self.assertIn("So the app doesn’t delete it.", plan.problems[0])
        with self.assertRaises(linking.LinkError):
            self.uninstall(plan)
        self.assertTrue(self.folder.exists())
        for place in (self.folder, self.folder.parent, self.folder / "Data/inner"):
            (place / uninstalling.SYNCED_MARK).mkdir(parents=True)
            self.assertIn("synced by Syncthing", uninstalling.folder_problem(self.folder, game, [game], self.never))
            (place / uninstalling.SYNCED_MARK).rmdir()
        from_steam = dataclasses.replace(game, from_steam=True)
        self.assertIn("Uninstall it in Steam", self.plan(from_steam).problems[0])

    def test_proton_prefix(self):
        compat = self.base / "Steam/steamapps/compatdata/7"
        (compat / "pfx/drive_c").mkdir(parents=True)
        (compat / "pfx/drive_c/x.dll").write_bytes(b"dll")
        game = dataclasses.replace(self.device.game, prefix=compat / "pfx")
        plan = self.plan(game)
        self.assertEqual(plan.prefix, compat)
        self.assertIsNone(self.plan(game, prefix=False).prefix)
        uninstalling.uninstall(plan, game, self.journal, self.changes, True, [])
        self.assertFalse(compat.exists())
        self.assertTrue(compat.parent.exists())

    def test_saves_beside_a_linked_folder(self):
        """Only a folder inside the save folder is linked. The other saves in it are nowhere else."""
        linking.undo(self.journal.active_links()[0], self.journal, self.device.game, [])
        shutil.rmtree(self.device.vnsaves / "Blue Novel")
        inner = self.device.source / "save"
        inner.mkdir()
        (inner / "1.sav").write_bytes(b"synced")
        (self.device.source / "global.sav").write_bytes(b"global")
        code, text = self.device.run("link", "blue", "--folder", inner, "--apply")
        self.assertEqual(code, 0, text)
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "big.bin").write_bytes(b"not a save")
        links.make_link(self.device.source / "other", elsewhere)
        plan = self.plan()
        self.assertIn(self.device.source, plan.saves)
        self.uninstall(plan)
        self.assertFalse(self.folder.exists())
        kept = {p.relative_to(plan.backup / "game").as_posix() for p in plan.backup.rglob("*") if p.is_file()}
        self.assertIn("savedata/global.sav", kept)
        self.assertFalse([name for name in kept if "big.bin" in name])  # no link is followed
        self.assertTrue((elsewhere / "big.bin").exists())
        self.assertEqual((self.device.vnsaves / "Blue Novel/1.sav").read_bytes(), b"synced")

    # ------------------------------------------------------------ what goes wrong halfway

    def everything(self):
        return sorted(str(p) for p in self.device.base.rglob("*") if self.device.state not in p.parents)

    def test_the_same_folder_through_a_link(self):
        """Another game in Steam starts from this folder, but its path there goes through a link."""
        alias = self.base / "alias"
        links.make_link(alias, self.folder.parent)
        other = dataclasses.replace(self.device.game, app_id=77, name="Other", folder=alias / self.folder.name,
                                    exe=alias / self.folder.name / "blue.exe")
        games = [self.device.game, other]
        self.assertIn("Other also starts", uninstalling.folder_problem(self.folder, self.device.game, games, []))
        self.assertIn("holds more than this game", uninstalling.folder_problem(
            self.folder, self.device.game, [self.device.game], [alias / self.folder.name / "inner"]))
        self.assertEqual(uninstalling.folder_problem(self.folder, self.device.game, [self.device.game], []), "")

    def test_a_change_that_waits_is_noticed_first(self):
        self.changes.check_remove.side_effect = linking.LinkError("Changes to this game are already waiting.")
        before = self.everything()
        with self.assertRaisesRegex(linking.LinkError, "already waiting"):
            self.uninstall(self.plan())
        self.assertEqual(self.everything(), before)
        self.assertTrue(self.journal.active_links())

    @unittest.skipUnless(sys.platform == "win32", "elsewhere an open file can be deleted")
    def test_an_open_file_stops_it_before_anything_changes(self):
        before = self.everything()
        for for_good in (True, False):
            with open(self.folder / "data.pak", "rb"), self.assertRaisesRegex(linking.LinkError, "in use"):
                self.uninstall(self.plan(), for_good)
            self.assertEqual(self.everything(), before)
            self.assertTrue(self.journal.active_links())
        self.changes.remove.assert_not_called()
        self.uninstall(self.plan())  # and then it works
        self.assertFalse(self.folder.exists())
        self.assertEqual(uninstalling.unfinished(self.device.state), [])

    def test_again_after_the_removal_waits_already(self):
        self.changes.check_remove.return_value = True
        self.uninstall(self.plan())
        self.changes.remove.assert_not_called()
        self.assertFalse(self.folder.exists())

    def test_the_rest_is_deleted_later(self):
        other = self.folder.parent / "Other"
        other.mkdir()
        for error in (Stopped, OSError("in use")):
            with self.subTest(error):
                if not self.folder.exists():
                    self.setUp()
                    other = self.folder.parent / "Other"
                    other.mkdir()
                plan = self.plan()
                real = deleting.delete

                def half(path, for_good=True):
                    (Path(path) / "data.pak").unlink()
                    raise error

                with mock.patch.object(deleting, "delete", half):
                    if error is Stopped:
                        with self.assertRaises(Stopped):
                            self.uninstall(plan)
                    else:
                        self.assertIn("deletes the rest by itself", " ".join(self.uninstall(plan)))
                self.assertIs(deleting.delete, real)
                self.assertFalse(self.folder.exists())  # no half of a game is left in its place
                rest, = uninstalling.unfinished(self.device.state)
                self.assertTrue((rest / "blue.exe").exists())
                uninstalling.finish(self.device.state)
                self.assertFalse(rest.exists())
                self.assertEqual(uninstalling.unfinished(self.device.state), [])
                self.assertEqual([p.name for p in self.folder.parent.iterdir()], ["Other"])

    def test_a_power_cut_during_the_first_look(self):
        real, before = os.rename, self.everything()

        def once(source, target):
            real(source, target)
            raise Stopped

        with mock.patch.object(uninstalling.os, "rename", once), self.assertRaises(Stopped):
            self.uninstall(self.plan())
        self.assertFalse(self.folder.exists())
        uninstalling.finish(self.device.state)
        self.assertEqual(self.everything(), before)  # it is back, and nothing was deleted
        self.assertTrue(links.points_to(self.device.source, self.device.vnsaves / "Blue Novel"))

    def test_a_taken_place_is_not_forgotten(self):
        aside = uninstalling._move_aside(self.folder, self.device.state, back=True)
        self.folder.mkdir()
        uninstalling.finish(self.device.state)
        self.assertTrue((aside / "blue.exe").exists())
        self.folder.rmdir()
        uninstalling.finish(self.device.state)
        self.assertTrue((self.folder / "blue.exe").exists())

    def test_only_its_own_folders_are_finished(self):
        place = self.device.state / uninstalling.PENDING
        write_json(place, [{"path": str(self.folder), "was": str(self.folder), "back": False}, "x", {"path": 5}])
        uninstalling.finish(self.device.state)
        self.assertTrue(self.folder.exists())
        self.assertEqual(uninstalling.unfinished(self.device.state), [])

    def test_recycle_bin(self):
        plan = self.plan()
        with mock.patch.object(deleting, "_recycle", side_effect=deleting._for_good) as recycle, \
                mock.patch.object(deleting, "_trash", side_effect=deleting._for_good) as trash:
            done = self.uninstall(plan, for_good=False)
        self.assertEqual(recycle.call_count + trash.call_count, 1)
        self.assertIn("The game’s folder is in the %s." % deleting.bin_name(), done)

    def test_power_cut_while_unlinking(self):
        plan = self.plan()

        def stop(name):
            if name == "unlinked":
                raise Stopped

        with mock.patch.object(linking, "checkpoint", side_effect=stop), self.assertRaises(Stopped):
            self.uninstall(plan)
        self.assertTrue(self.journal.unfinished())
        self.assertIn("The link was removed.", " ".join(map(str, linking.recover(self.journal))))
        self.assertEqual(self.journal.unfinished(), [])
        self.assertEqual(self.journal.active_links(), [])
        self.assertTrue(self.folder.exists())  # nothing was deleted
        self.changes.remove.assert_not_called()


if __name__ == "__main__":
    unittest.main()
