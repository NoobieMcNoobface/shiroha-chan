"""Tests for uninstalling the app itself. Mock folders, a pretend Steam, and no real system commands."""

import contextlib
import io
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))
sys.path.insert(0, str(PROJECT / "tools"))

from pretend_steam import PretendSteam  # noqa: E402
from shiroha import __main__ as cli  # noqa: E402
from shiroha import (backend, deck, deleting, helper, links, removing, shortcuts, startup, steam, steamchanges,  # noqa: E402
                     syncthing, text)
from shiroha.linking import LinkError  # noqa: E402
from shiroha.settings import Settings, lock  # noqa: E402
from test_deck import DeckCase  # noqa: E402
from test_notes import Device, TempTest  # noqa: E402


def off():
    raise syncthing.SyncthingError("Off.")


class Linked(TempTest):
    """A device with a game whose saves are entrusted. Only helpers, no tests."""
    system = "win32"

    def setUp(self):
        super().setUp()
        self.device = Device(self.base, "pc")
        self.state, self.source = Path(self.device.state), Path(self.device.source)
        self.device.save("1.sav", b"original")
        code, text = self.device.run("link", "blue", "--folder", self.device.source, "--apply")
        self.assertEqual(code, 0, text)
        self.device.save("1.sav", b"played since")
        self.login = mock.Mock(return_value=startup.ON)
        self.disable = mock.Mock(side_effect=lambda **_: self.login.configure_mock(return_value=startup.OFF))
        for patch in (
            mock.patch.object(startup, "system", return_value=self.system),
            mock.patch.object(startup, "state", self.login),
            mock.patch.object(startup, "disable", self.disable),
            mock.patch.object(startup, "is_running", return_value=False),
            mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
                self.base, [self.base], self.device.games, [])),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def removal(self, root=True, **more):
        return removing.Removal(self.base if root else None, self.state, connect=off, **more)

    def files(self):
        return {p.relative_to(self.base): p.read_bytes() for p in self.base.rglob("*") if p.is_file() and p.suffix != ".lock"}


class RecordsTest(Linked):
    def test_saves_go_back_before_the_records_go(self):
        (self.state / "steam-backups/x").mkdir(parents=True)
        (self.state / "app").mkdir()
        made = self.removal()
        plan = made.plan()
        self.assertEqual((plan.problems, plan.warning, plan.entries), ([], "", ()))
        self.assertIn("take its saves back", plan.steps[0])
        self.assertIn("Delete the app’s settings and records", plan.steps[-1])
        made.carry_out(plan)
        self.assertFalse(links.is_link(self.source))
        self.assertEqual((self.source / "1.sav").read_bytes(), b"played since")
        self.disable.assert_called_once_with()
        text = made.delete()
        self.assertFalse(self.state.exists())
        self.assertEqual((self.source / "1.sav").read_bytes(), b"played since")
        self.assertEqual((self.device.vnsaves / "Blue Novel/1.sav").read_bytes(), b"played since")
        for told in ("was uninstalled", "Synced folder", "beside the save folder", "remove it in Syncthing first"):
            self.assertIn(told, text)
        self.assertNotIn("could not be deleted", text)

    def test_looking_changes_nothing(self):
        before = self.files()
        made = self.removal(preview=True)
        plan = made.plan()
        with self.assertRaisesRegex(LinkError, "preview"):
            made.carry_out(plan)
        self.assertEqual(self.files(), before)
        self.assertTrue(links.is_link(self.source))

    def test_the_records_can_stay(self):
        made = self.removal()
        plan = made.plan(records=False)
        self.assertNotIn("records in", " ".join(plan.steps))
        made.carry_out(plan, records=False)
        text = made.delete(records=False)
        self.assertFalse(links.is_link(self.source))
        self.assertTrue(Settings(self.state).left)
        self.assertIn("Settings and records: ", text)

    def test_backups_and_files_of_the_user_stay(self):
        for name in ("backups/old/1.sav", "my notes.txt"):
            (self.state / name).parent.mkdir(parents=True, exist_ok=True)
            (self.state / name).write_bytes(b"mine")
        made = self.removal()
        made.carry_out(made.plan())
        text = made.delete()
        self.assertEqual(sorted(p.name for p in self.state.iterdir()), ["backups", "my notes.txt"])
        self.assertEqual((self.state / "backups/old/1.sav").read_bytes(), b"mine")
        self.assertIn("Backups: ", text)
        self.assertIn("could not be deleted", text)

    def test_every_record_of_the_app_is_known(self):
        """What the app writes into its own folder has to be in one of the lists, or it would be left behind."""
        client = mock.Mock(**{"call.return_value": [{"id": syncthing.FOLDER_ID, "fsWatcherDelayS": 10}]})
        helper.Helper(self.base, self.state, True, str, lambda: client)._shorten_wait()
        self.assertTrue((self.state / "shortened.json").is_file())
        known = {*removing.RECORDS, *removing.PROGRAM}
        self.assertEqual([p.name for p in self.state.iterdir() if p.name not in known], [])
        self.assertNotIn(removing.BACKUPS, known)

    def test_a_synced_folder_inside_is_never_deleted(self):
        inside = self.state / "sent/games"
        inside.mkdir(parents=True)
        (inside / "a").write_bytes(b"mine")
        Settings(self.state).transfer = inside
        made = self.removal()
        made.carry_out(made.plan())
        self.assertIn("could not be deleted", made.delete())
        self.assertEqual((inside / "a").read_bytes(), b"mine")

    def test_a_link_in_the_folder_is_not_followed(self):
        links.make_link(self.state / "steam-art", self.device.vnsaves)
        made = self.removal()
        made.carry_out(made.plan())
        made.delete()
        self.assertFalse(self.state.exists())
        self.assertTrue((self.device.vnsaves / "Blue Novel/1.sav").is_file())

    def test_a_game_is_open(self):
        with mock.patch.object(backend.linking, "running", return_value=["blue.exe"]):
            made = self.removal()
            plan = made.plan()
            self.assertIn("blue.exe", " ".join(plan.problems))
            with self.assertRaisesRegex(LinkError, "blue.exe"):
                made.carry_out(plan)
        self.assertTrue(links.is_link(self.source))
        self.disable.assert_not_called()

    def test_something_changed_since(self):
        made = self.removal()
        plan = made.plan()
        with mock.patch.object(backend.linking, "running", return_value=["blue.exe"]), \
                self.assertRaisesRegex(LinkError, "has changed since"):
            made.carry_out(plan)
        self.assertTrue(links.is_link(self.source))

    def test_only_the_program(self):
        with mock.patch.object(backend.linking, "running", return_value=["blue.exe"]):
            made, before = self.removal(), self.files()
            plan = made.plan(everything=False)
            self.assertEqual(plan.problems, [])
            self.assertIn("Don’t delete that folder", plan.warning)
            made.carry_out(plan, everything=False)
            text = made.delete(everything=False)
        self.assertEqual(self.files(), before)
        self.assertTrue(links.is_link(self.source))
        self.disable.assert_called_once_with()
        self.assertIn("still use the saves", text)
        self.assertNotIn("in Syncthing first", text)

    def test_steam_is_gone(self):
        made = self.removal(root=False)
        self.assertIn("Steam wasn’t found", made.plan().problems[0])
        self.assertEqual(made.plan(everything=False).problems, [])
        self.removal().work.leave().action()
        made = self.removal(root=False)
        plan = made.plan()
        self.assertEqual(plan.problems, [])
        made.carry_out(plan)
        made.delete()
        self.assertFalse(self.state.exists())

    def test_what_is_not_finished_comes_first(self):
        (self.state / "installs").mkdir(exist_ok=True)
        (self.state / "installs/1.json").write_text('{"id": "1", "step": "copy", "title": "Red"}', "utf-8")
        self.assertIn("was interrupted", self.removal().plan().problems[0])
        (self.state / "installs/1.json").write_text("broken", "utf-8")
        self.assertIn("damaged", self.removal().plan().problems[0])
        (self.state / "installs/1.json").unlink()
        for record in ({"step": "writing"}, {"games": [{"app_id": 5, "name": "Red"}]}):
            (self.state / "steam-changes.json").write_text(json.dumps(record), "utf-8")
            self.assertIn("still waiting", self.removal().plan().problems[0])

    def test_not_while_the_app_works(self):
        made = self.removal()
        plan = made.plan()
        with lock("transfer", self.state), self.assertRaisesRegex(Exception, "sent or installed"):
            made.carry_out(plan)
        self.assertTrue(links.is_link(self.source))

    def test_a_running_app_that_does_not_quit(self):
        made = self.removal()
        plan = made.plan()
        with mock.patch.object(startup, "is_running", return_value=True), mock.patch.object(removing, "CLOSING", 0.3), \
                self.assertRaisesRegex(LinkError, "still open"):
            made.carry_out(plan)
        self.assertTrue(links.is_link(self.source))

    def test_the_setup_program_makes_no_new_folder_after_it(self):
        gone = self.base / "gone"
        self.assertEqual(cli.main(["login", "off", "--state", str(gone)]), 0)
        self.disable.assert_called_once_with(only_own=True)
        self.assertFalse(gone.exists())

    def test_a_file_that_can_not_be_deleted(self):
        made, real = self.removal(), deleting.delete

        def delete(path, *more):
            if path.name == "helper.log":
                raise PermissionError(13, "in use")
            real(path, *more)

        (self.state / "helper.log").write_text("x")
        made.carry_out(made.plan())
        with mock.patch.object(deleting, "delete", delete), mock.patch.object(time, "sleep"):
            self.assertRegex(made.delete(), "could not be deleted: .*helper.log")


class DeckRemovalTest(DeckCase):
    """An installed app on the Deck, with its entry in a pretend Steam."""

    def setUp(self):
        super().setUp()
        for name in ("CLOSE_WAIT", "START_WAIT", "SETTLE", "STEADY", "LOOK"):
            patch = mock.patch.object(steamchanges, name, 0.01 if name in ("LOOK", "SETTLE", "STEADY") else 0.5)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(removing, "_windows_of", return_value=False)
        self.window_open = patch.start()
        self.addCleanup(patch.stop)
        self.old = shortcuts.add(shortcuts.EMPTY, shortcuts.Shortcut(0x80000001, "Blue Novel", '"/blue/blue.exe"', "/blue/", ""), False)
        self.steam = PretendSteam(self.base / "steam", games=self.old)
        self.install("--apply")
        entry = shortcuts.Shortcut(0x80000009, "Shiroha-chan", '"%s/app/shiroha-chan"' % self.state.as_posix(),
                                   self.state.as_posix() + "/app/", "window")
        self.steam.file.write_bytes(shortcuts.add(self.old, entry, False))
        self.steam._open()

    def removal(self, **more):
        return removing.Removal(self.steam.root, self.state, client=self.steam, connect=off, **more)

    def names(self):
        return shortcuts.names(self.steam.file.read_bytes())

    def left(self):
        return sorted(p.relative_to(self.home).as_posix() for p in self.home.rglob("*"))

    def test_everything_goes(self):
        self.assertTrue((self.home / "shiroha-chan-uninstall.desktop").is_file())
        made = self.removal()
        plan = made.plan()
        self.assertEqual((plan.problems, len(plan.entries), plan.restarts), ([], 1, True))
        self.assertIn("Steam closes and starts again", " ".join(plan.steps))
        made.carry_out(plan)
        self.assertEqual((self.names(), self.steam.calls), (["Blue Novel"], ["close", "start"]))
        self.assertFalse(self.system.enabled)
        # Its files are gone then, so it can't load a text or a module any more
        loaded = set(sys.modules)
        with mock.patch.object(text.pkgutil, "get_data", side_effect=AssertionError("too late")):
            told = made.delete()
            with contextlib.redirect_stdout(io.StringIO()):
                deck.tell(told)
        self.assertEqual(set(sys.modules), loaded)
        self.assertEqual(self.system.shown[-1], told)
        self.assertNotIn("Shiroha-chan in Steam", told)
        self.assertEqual(self.left(), [])

    def test_steam_is_closed(self):
        self.steam._close()
        made = self.removal()
        plan = made.plan()
        self.assertFalse(plan.restarts)
        made.carry_out(plan)
        self.assertEqual((self.names(), self.steam.calls), (["Blue Novel"], []))

    def test_steam_is_left_alone(self):
        before, made = self.steam.file.read_bytes(), self.removal()
        made.carry_out(made.plan(from_steam=False), from_steam=False)
        self.assertEqual((self.steam.file.read_bytes(), self.steam.calls), (before, []))
        self.assertIn("Shiroha-chan in Steam", made.delete())
        self.assertEqual(self.left(), [])

    def test_a_game_is_running(self):
        self.steam.busy_text = "Blue Novel is running."
        made = self.removal()
        with self.assertRaisesRegex(LinkError, "Blue Novel is running.*Nothing was removed"):
            made.carry_out(made.plan())
        self.assertTrue(self.system.enabled)
        self.assertEqual(self.steam.calls, [])

    def test_steam_does_not_close(self):
        self.steam.closes = False
        made = self.removal()
        with self.assertRaisesRegex(LinkError, "still in Steam.*untick"):
            made.carry_out(made.plan())
        self.assertEqual(self.names(), ["Blue Novel", "Shiroha-chan"])
        self.assertTrue((self.state / "app/shiroha-chan").is_file())
        plan = made.plan(from_steam=False)  # and it goes on without it
        self.assertEqual(plan.problems, [])
        made.carry_out(plan, from_steam=False)
        self.assertFalse(self.system.enabled)

    def test_entries_of_others_stay(self):
        other = shortcuts.Shortcut(0x8000000A, "My other copy", '"/another/shiroha-chan"', "/another/", "window")
        self.steam._close()
        self.steam.file.write_bytes(shortcuts.add(self.steam.file.read_bytes(), other, False))
        made = self.removal()
        self.assertEqual(len(made.plan().entries), 1)
        made.carry_out(made.plan())
        self.assertEqual(self.names(), ["Blue Novel", "My other copy"])
        self.assertIn(b"/another/", self.steam.file.read_bytes())

    def test_only_the_program_keeps_the_records(self):
        made = self.removal()
        made.carry_out(made.plan(everything=False), everything=False)
        made.delete(everything=False)
        self.assertFalse((self.state / "app").exists() or (self.state / "qt").exists())
        self.assertTrue(any((self.state / "steam-backups").iterdir()))
        self.assertEqual([p for p in self.home.iterdir() if p.is_file()], [])

    def test_a_window_is_open(self):
        self.window_open.return_value = True
        made = self.removal()
        with mock.patch.object(removing, "CLOSING", 3), self.assertRaisesRegex(LinkError, "still open"):
            made.carry_out(made.plan())
        self.assertTrue(self.system.enabled)

    def run_command(self, *words):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch.object(backend.steamchanges.steamclient, "Client",
                                                                   return_value=self.steam):
            code = cli.main(["uninstall", *words, "--steam", str(self.steam.root), "--state", str(self.state)])
        return code, output.getvalue()

    def test_command(self):
        before = self.left()
        code, text = self.run_command()
        self.assertEqual((code, self.left()), (0, before), text)
        self.assertIn("Remove the program", text)
        code, text = self.run_command("--apply")
        self.assertEqual((code, self.left()), (0, []), text)

    def test_the_settings_know_if_it_can_be_uninstalled(self):
        self.assertTrue(removing.available(self.state))
        self.assertFalse(removing.available(self.base / "elsewhere"))
        with self.assertRaisesRegex(LinkError, "Desktop Mode"):
            removing.start(self.state, game_mode=True)
        with mock.patch.object(removing.subprocess, "Popen") as started, \
                mock.patch.object(removing.shutil, "which", return_value="/usr/bin/systemd-run"):
            removing.start(self.state)
        words = started.call_args.args[0]
        self.assertEqual((words[0], words[-2:]), ("systemd-run", ["uninstall", "--ask"]))


class ProcessTest(TempTest):
    def test_uninstaller_of_the_setup_program(self):
        python = self.base / "shiroha-files/python/pythonw.exe"
        with mock.patch.object(sys, "executable", str(python)):
            self.assertIsNone(removing.uninstaller())
            for name in ("unins000.exe", "unins000.dat", "unins001.exe", "unins001.dat", "unins002.exe"):
                (self.base / name).write_bytes(b"")
            self.assertEqual(removing.uninstaller().name, "unins001.exe")

    def test_windows_of_the_installed_app(self):
        folder = Path("/home/someone/.local/share/shiroha-chan/app")
        for number, words in (("71", ("/usr/bin/python3", "%s/shiroha-1.pyz" % folder.as_posix(), "uninstall")),
                              ("72", ("/usr/bin/python3", "/elsewhere/shiroha-1.pyz", "window")), ("self", ())):
            (self.base / number).mkdir()
            (self.base / number / "cmdline").write_bytes(b"\0".join(map(str.encode, words)))
        self.assertFalse(removing._windows_of(folder, self.base))
        (self.base / "73").mkdir()
        (self.base / "73/cmdline").write_bytes(("python3\0%s/shiroha-1.pyz\0window\0" % folder.as_posix()).encode())
        self.assertTrue(removing._windows_of(folder, self.base))


try:
    from PySide6 import QtCore, QtWidgets
    from shiroha import removing_window, tray, widgets
except ImportError:
    QtWidgets = None


@unittest.skipUnless(QtWidgets, "the window needs PySide6")
class WindowTest(Linked):
    def setUp(self):
        super().setUp()
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.app.setQuitOnLastWindowClosed(False)

    def open(self, **more):
        made = removing_window.Uninstall(self.removal(**more))
        made.show()
        self.addCleanup(made.deleteLater)
        self.settle(made)
        return made

    def settle(self, made):
        end = time.monotonic() + 20
        while made.tasks:
            self.assertLess(time.monotonic(), end)
            self.app.processEvents(QtCore.QEventLoop.AllEvents, 20)

    def press(self, made, text):
        next(b for b in made.page.findChildren(QtWidgets.QPushButton) if b.text() == text).click()
        self.settle(made)

    def words(self, made):
        return " ".join(one.text().replace("\u200b", "") for one in made.page.findChildren(QtWidgets.QLabel))

    def test_uninstall(self):
        made = self.open()
        self.assertIn("take its saves back", self.words(made))
        self.press(made, "Uninstall")
        self.assertEqual(made.chosen, (True, True))
        self.assertFalse(made.isVisible())
        self.assertFalse(links.is_link(self.source))

    def test_cancel(self):
        made, before = self.open(), self.files()
        self.press(made, "Cancel")
        self.assertEqual((made.chosen, made.isVisible(), self.files()), (None, False, before))

    def test_untick_the_records(self):
        made = self.open()
        made.page.findChild(widgets.Tick).click()
        self.settle(made)
        self.assertNotIn("Delete the app’s settings", self.words(made))
        self.press(made, "Uninstall")
        self.assertEqual(made.chosen, (True, False))

    def test_preview(self):
        made = self.open(preview=True)
        main = next(b for b in made.page.findChildren(QtWidgets.QPushButton) if b.objectName() == "main")
        self.assertFalse(main.isEnabled())

    def test_only_the_program_after_a_problem(self):
        with mock.patch.object(backend.linking, "running", return_value=["blue.exe"]):
            made = self.open()
            self.assertIn("blue.exe", self.words(made))
            self.press(made, "Remove only the program…")
            self.assertIn("Don’t delete that folder", self.words(made))
            self.press(made, "Uninstall")
        self.assertEqual(made.chosen, (False, True))
        self.assertTrue(links.is_link(self.source))

    def test_the_running_app_quits_when_it_is_asked(self):
        with mock.patch.object(steam, "find_steam", return_value=None):
            app = tray.Tray(self.base, self.state)
            app.quit, app.open = mock.Mock(), mock.Mock()
            app.server.listen(tray._address(self.state))
            self.addCleanup(lambda: app.server.close())
            for ask, wanted in ((tray.ask_to_quit, app.quit), (tray.show_running, app.open)):
                answer = []
                thread = threading.Thread(target=lambda: answer.append(ask(self.state)))
                thread.start()
                time.sleep(0.1)  # the app is busy with something else
                end = time.monotonic() + 10
                while not wanted.called and time.monotonic() < end:
                    self.app.processEvents(QtCore.QEventLoop.AllEvents, 20)
                thread.join()
                self.assertEqual((answer, wanted.call_count), ([True], 1))
        self.assertEqual((app.quit.call_count, app.open.call_count), (1, 1))


if __name__ == "__main__":
    unittest.main()
