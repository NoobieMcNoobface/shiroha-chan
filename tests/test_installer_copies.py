"""Tests for installers that came from another device: they stay after the game is installed, until the
user deletes them. A pretend Steam and temporary folders only."""

import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6 import QtWidgets
except ImportError:
    raise unittest.SkipTest("the window needs PySide6")

import test_addgame  # noqa: E402
from shiroha import backend, deleting, installing, packing, shortcuts, steam, storage, uninstalling  # noqa: E402
from test_addgame import WINDOWS  # noqa: E402


class InstallerTest(test_addgame.Pages):
    """self.exe is the installed game, in another folder than its installer."""

    def setUp(self):
        super().setUp()
        self.exe.write_bytes(b"g" * 300)
        self.source = self.base / "PC/Blue Setup"
        (self.source / "data/empty").mkdir(parents=True)
        (self.source / "setup.exe").write_bytes(b"s" * 5000)
        (self.source / "data/one.bin").write_bytes(b"d" * 700)
        transfer = self.base / "Shiroha-chan transfer"
        (transfer / ".stfolder").mkdir(parents=True)
        plan = packing.make_plan("Blue Novel", self.source, self.source / "setup.exe", transfer,
                                 installer=True, programs=[])
        package = packing.read(packing.pack(plan, transfer, "0123456789ab", self.base / "PC/state"))
        self.work = backend.Backend(self.steam.root, self.state, client=self.steam)
        self.changes = self.work.changes
        (self.base / "Library").mkdir()
        plan = installing.make_plan(package, self.base / "Library", self.changes, transfer)
        self.assertEqual(plan.problems, [])
        self.record = installing.install(plan, self.changes, self.state)
        self.number, self.copy = self.record["app_id"], Path(self.record["target"])
        self.restart()

    def restart(self):
        self.changes.ask()
        self.changes.work()
        self.work.library = self.changes.scan()

    def installed(self):
        """The installer has run, and the user chose the exe of the game."""
        with mock.patch.object(shortcuts, "remove", side_effect=AssertionError):
            self.changes.installer_closed(self.number, True)
            self.changes.choose_exe(self.number, self.exe)
            self.restart()
        game, = [g for g in self.work.library.games if g.app_id == self.number]
        self.assertEqual(game.exe, self.exe)

    def items(self):
        return [item for item in self.work.storage()[0] if item.kind == storage.INSTALLERS]

    def test_uninstall_deletes_it_too(self):
        self.installed()
        item, = self.items()
        self.assertEqual((item.title, item.size, item.blocked), ("Blue Novel", 5700, ""))
        change = self.work.uninstall(self.number)
        self.assertEqual(change.problems, [])
        self.assertIn("Delete its installer: ", change.steps[-1])
        self.assertIn("This frees 6 KB.", " ".join(change.notes))
        text = self.work.do(change)
        self.assertIn("Its installer was deleted.", text)
        self.assertFalse(self.copy.exists() or self.exe.parent.exists())
        self.assertTrue((self.source / "setup.exe").exists())  # the original
        self.assertEqual(self.items(), [])
        self.assertIsNone(self.work.from_other(self.number))  # nothing left to verify

    def test_left_behind_by_an_earlier_uninstall(self):
        self.installed()
        self.work.do(self.work.uninstall(self.number, installer=False))
        self.restart()
        self.assertFalse(any(g.app_id == self.number for g in self.work.library.games))
        self.assertTrue((self.copy / "setup.exe").exists())
        groups = self.work.storage_page()[0]
        group, = [g for g in groups if g.title == "Blue Novel"]
        item, = group.items
        self.assertEqual((group.size, item.kind), (5700, storage.INSTALLERS))
        change = self.work.delete_plan([item.key])
        self.assertIn("Delete the installer of Blue Novel, ", change.steps[0])
        self.assertIn("The original on the other device stays", " ".join(change.notes))
        self.assertIn("Deleted 1 item.", self.work.do(change))
        self.assertFalse(self.copy.exists())
        self.assertTrue(self.copy.parent.exists())

    def test_everything_else_in_its_folder_stays(self):
        self.installed()
        (self.copy / "save.dat").write_bytes(b"mine")
        (self.copy / "data/one.bin").write_bytes(b"changed since")
        other = self.base / "Elsewhere"
        other.mkdir()
        (other / "setup.exe").write_bytes(b"s" * 5000)
        item, = self.items()
        self.assertEqual(item.size, 5000)
        self.assertIn("Other files in that folder stay", item.text)
        self.work.do(self.work.delete_plan([item.key]))
        self.assertEqual(sorted(p.relative_to(self.copy).as_posix() for p in self.copy.rglob("*")),
                         ["data", "data/one.bin", "save.dat"])
        self.assertEqual(self.items(), [])
        self.assertTrue((other / "setup.exe").exists())

    def test_not_while_steam_starts_from_it(self):
        item, = self.items()  # it was not run yet
        self.assertIn("Blue Novel still starts from this folder in Steam", item.blocked)
        for change in (self.work.delete_plan([item.key]), self.work.delete_plan(kind=storage.INSTALLERS)):
            self.assertIn("still starts from this folder", change.problems[0])
            self.assertIsNone(change.action)
        change = self.work.uninstall(self.number, folder=False)  # but it can go together with its game
        self.assertEqual(change.problems, [])
        self.assertIn("Delete its installer", change.steps[-1])

        self.installed()
        change = self.work.delete_plan([self.items()[0].key])
        with mock.patch.object(uninstalling, "synced", return_value=self.copy):
            self.assertIn("synced by Syncthing", self.items()[0].blocked)
            self.assertIn("Nothing was deleted", self.work.do(change))  # looked at again at the end
        with mock.patch.object(steam, "scan", return_value=steam.Library(self.steam.root, problems=[
                "Could not read shortcuts.vdf: x"])):
            self.assertIn("can’t read Steam’s list", self.items()[0].blocked)
        data = shortcuts.add(self.steam.memory, shortcuts.make("Tool", self.copy / "setup.exe", 0x80000077, WINDOWS),
                             WINDOWS)
        self.steam.memory = data
        self.steam._close()
        self.assertIn("Tool still starts from this folder", self.items()[0].blocked)
        plan = self.work.uninstall_choices(self.number)[1]
        self.assertIsNone(plan.installer)
        self.assertIn("Tool still starts", plan.installer_why)

    def test_the_installer_is_the_game(self):
        self.changes.keep_installer(self.number)
        self.work.library = self.changes.scan()
        plan = self.work.uninstall_choices(self.number)[1]
        self.assertEqual((plan.folder, plan.installer, plan.installer_why), (self.copy, None, ""))

    def test_into_the_bin(self):
        self.installed()
        with mock.patch.object(deleting, "_recycle", side_effect=deleting._for_good) as recycle, \
                mock.patch.object(deleting, "_trash", side_effect=deleting._for_good) as trash:
            text = self.work.do(self.work.uninstall(self.number, for_good=False))
        self.assertEqual(recycle.call_count + trash.call_count, 2)  # each folder as a whole
        self.assertIn("Its installer is in the %s." % deleting.bin_name(), text)

    def test_one_that_is_gone_or_replaced(self):
        self.installed()
        shutil.rmtree(self.copy)
        self.assertEqual(self.items(), [])
        self.assertNotIn("installer", " ".join(self.work.uninstall(self.number).steps))
        self.copy.mkdir()  # a newer game in the same folder is no installer
        (self.copy / "setup.exe").write_bytes(b"s" * 5000)
        self.assertEqual(len(self.items()), 1)
        installing.Records(self.state).write(dict(self.record, id="99999999-1", installer=False))
        self.assertEqual(self.items(), [])

    def test_the_pages(self):
        self.installed()
        self.open()
        self.press("Storage")
        self.assertIn("Installer: 6 KB", self.text())
        self.press("Delete…: Blue Novel")
        self.assertIn("Installer: 6 KB", self.text())
        self.press("Delete all…")
        self.assertIn("Delete the installer of Blue Novel", self.text())
        self.press("Cancel")
        moved = self.window.backend.delete_plan(kind=storage.INSTALLERS, for_good=False)
        self.assertRegex(moved.steps[0], "^Move the installer of Blue Novel to the ")
        self.press("Uninstall…")
        ticks = {tick.text(): tick for tick in self.window.findChildren(QtWidgets.QCheckBox)}
        self.assertTrue(ticks["Delete its installer"].isChecked())
        ticks["Delete its installer"].setChecked(False)
        self.press("Continue")
        self.assertNotIn("installer", self.text())
        self.press("Cancel", "Uninstall or remove", "Continue", "Uninstall")
        self.assertIn("Its installer was deleted.", self.text())
        self.assertFalse(self.copy.exists())


if __name__ == "__main__":
    unittest.main()
