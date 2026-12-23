"""Tests for the tray icon. Mock folders only, and no real notices."""

import json
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:
    raise unittest.SkipTest("the tray icon needs PySide6")

from shiroha import helper, processes, saves, startup, steam, syncthing, text, tray  # noqa: E402
from shiroha.attention import Item  # noqa: E402
from shiroha.settings import lock  # noqa: E402
from test_notes import Device, TempTest  # noqa: E402
from test_startup import FakeRegistry  # noqa: E402


class TrayTest(TempTest):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        super().setUp()
        self.device = Device(self.base, "pc")
        self.registry = FakeRegistry()
        for patch in (
            mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
                self.base, [self.base], self.device.games, [])),
            mock.patch.object(saves, "windows_user_folders", return_value={}),
            mock.patch.object(syncthing, "connect", side_effect=syncthing.SyncthingError("Off.")),
            mock.patch.object(startup, "_registry", self.registry),
            mock.patch.object(startup, "supported", return_value=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def tray(self, preview=False):
        made = tray.Tray(self.base, self.device.state, preview)
        made.icon.showMessage = self.notice = mock.Mock()
        self.addCleanup(lambda: made.window and made.window.close())
        self.addCleanup(made.server.close)
        return made

    def wait(self, condition):
        end = time.monotonic() + 20
        while not condition():
            self.assertLess(time.monotonic(), end, "it never happened")
            self.app.processEvents(QtCore.QEventLoop.AllEvents, 20)
            time.sleep(0.01)

    def said(self):
        return [call.args[:2] for call in self.notice.call_args_list]

    def test_one_notice_for_something_new(self):
        one, two = Item("Blue", "Look.", asked="1"), Item("Red", "Look.", "deck")
        made = self.tray()
        made.show_waiting([one], True)
        self.assertEqual(self.said(), [])  # a game is open
        self.assertIn("Needs attention (1)", made.icon.toolTip())
        for _ in range(3):
            made.show_waiting([one], False)
        self.assertEqual(self.said(), [("Blue", "Look.")])
        made.show_waiting([one, two], False)
        self.assertEqual(self.said()[1:], [("Red", "On deck: Look.")])

        made = self.tray()  # after the next login
        made.show_waiting([one, two], False)
        self.assertEqual(self.said(), [])
        made.show_waiting([], False)
        self.assertEqual(made.icon.toolTip(), "Shiroha-chan")
        made.show_waiting([one, two], False)
        self.assertEqual(self.said(), [("2 things need your attention", "Blue, Red")])

    def test_answered_questions_do_not_count(self):
        item = Item("Red", "Look.", "deck", options=(("link", "Link"),), owner="x")
        made = self.tray()
        made.store.answer(item, "link")
        made.show_waiting([item], False)
        self.assertEqual(self.said(), [])
        self.assertEqual(made.icon.toolTip(), "Shiroha-chan")

    def test_with_the_real_helper(self):
        """Play, and the question arrives as a notice."""
        self.device.save("1.sav", b"one")
        program, looks = str(self.device.game.folder / "blue.exe"), []

        def programs():
            looks.append(1)
            if len(looks) > 3:
                return {}
            self.device.save("1.sav", b"look %d" % len(looks))
            return {program: {7}}

        with mock.patch.object(processes, "list_programs", side_effect=programs), \
                mock.patch.object(processes, "wait_for_exit", side_effect=lambda *a: time.sleep(0.02)), \
                mock.patch.object(helper, "GRACE", 0.05), mock.patch.object(helper, "INTERVAL", 0.1):
            made = self.tray()
            made.start()
            self.wait(lambda: self.notice.called)
            self.assertEqual(self.said()[0][0], "Blue Novel")
            self.assertIn("Do you want to entrust them to Shiroha-chan?", self.said()[0][1])
            self.assertEqual(made.line.text(), "Running in the background")
            self.assertIn("was closed", (self.device.state / "helper.log").read_text("utf-8"))
            made.quit()  # and the helper can't change anything any more
            with self.assertRaises(tray.BusyError), lock("changes", self.device.state):
                pass
            made._hold.__exit__(None, None, None)
            # Stop the thread, because the test goes on after quitting.
            stopped = threading.Event()
            processes.list_programs.side_effect = lambda: stopped.set() or sys.exit()
            self.wait(stopped.is_set)

    def test_preview_writes_nothing(self):
        made = self.tray(preview=True)
        before = self.device.everything()
        made.show_waiting([Item("Blue", "Look.")], False)
        with mock.patch("builtins.print"):
            made.log("text")
        self.assertEqual(len(self.said()), 1)
        self.assertEqual(self.device.everything(), before)

    def test_the_menu_follows_the_language(self):
        made = self.tray()
        self.addCleanup(text.use, text.ENGLISH)
        before = [action.text() for action in made.menu.actions()]
        text.use("ja")
        made.menu.aboutToShow.emit()
        after = [action.text() for action in made.menu.actions()]
        for number in (0, 1, 3):  # 2 is a line
            self.assertNotEqual(before[number], after[number])

    def test_helper_starts_again_after_a_problem(self):
        tries = []

        def run(tool):
            tries.append(1)
            if len(tries) == 1:
                raise ValueError("broken")
            if len(tries) == 2:
                raise tray.BusyError("The app is already running in the background.")
            sys.exit()  # ends only the thread

        texts = []
        with mock.patch.object(helper.Helper, "run", run), mock.patch.object(tray, "RETRY", 0.01):
            made = self.tray()
            made.said.connect(lambda status: texts.append(status()))
            made.start()
            self.wait(lambda: len(tries) == 3 and len(texts) >= 5)
        self.assertIn("The app had a problem in the background. It starts again in a minute.", texts)
        self.assertIn("The app is already running in the background.", texts)
        self.assertIn("ValueError: broken", (self.device.state / "helper.log").read_text("utf-8"))

    def test_starting_it_twice_opens_the_window(self):
        self.assertFalse(tray.show_running(self.device.state))
        with mock.patch.object(tray.Tray, "_watch"):
            made = self.tray()
            made.start()
        answer = []
        threading.Thread(target=lambda: answer.append(tray.show_running(self.device.state))).start()
        self.wait(lambda: answer and made.window and made.window.isVisible())
        self.assertEqual(answer, [True])
        first = made.window
        made.open()
        self.assertIs(made.window, first)
        self.wait(lambda: not first.busy)
        first.close()
        made.open()
        self.assertIsNot(made.window, first)

    def test_quit_waits_for_a_change(self):
        made, free = self.tray(), []

        def change():
            with lock("changes", self.device.state):
                started.set()
                time.sleep(0.4)
                free.append(True)

        started = threading.Event()
        threading.Thread(target=change).start()
        started.wait(10)
        made.quit()
        self.assertEqual(free, [True])
        made._hold.__exit__(None, None, None)

    def test_start_at_login_is_the_users_choice(self):
        made = self.tray()
        made.open()
        page = made.window

        def press(name):
            self.wait(lambda: not page.busy and not page.tasks)
            found = {b.text(): b for b in page.area.widget().findChildren(QtWidgets.QPushButton)}
            found.update({b.text(): b for b in page.nav.values()})
            found[name].click()
            self.wait(lambda: not page.busy and not page.tasks)

        press("Settings")
        press("Turn on")
        self.assertEqual(self.registry.value, "")  # not before it is confirmed
        press("Start when you log in")
        self.assertIn("tray", self.registry.value)
        self.assertEqual(len(list((self.device.state / "app").iterdir())), 1)
        press("Settings")
        press("Turn off")
        press("Don’t start when you log in")
        self.assertEqual(self.registry.value, "")

    def test_noticed_file_is_damaged(self):
        for content in ("{", "5", json.dumps([1])):
            (self.device.state / "noticed.json").write_text(content, encoding="utf-8")
            self.assertEqual(self.tray()._noticed, set())


if __name__ == "__main__":
    unittest.main()
