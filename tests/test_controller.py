"""Tests for using the app with a controller. No real controller is ever read."""

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
    raise unittest.SkipTest("the window needs PySide6")

from shiroha import artpages, controller, steamclient  # noqa: E402
from shiroha.controller import AXIS, EVENT, KEY  # noqa: E402
from test_notes import TempTest  # noqa: E402
from test_window import WindowCase  # noqa: E402

A, B, L1, R1 = 304, 305, 310, 311


def event(kind, code, value):
    return EVENT.pack(1, 2, kind, code, value)


class ReaderTest(unittest.TestCase):
    def setUp(self):
        self.done, self.speeds = [], []
        self.reader = controller.Reader(self.done.append, self.speeds.append)

    def send(self, *events):
        self.done.clear()
        self.reader.read(b"".join(event(*one) for one in events))
        return self.done

    def test_buttons(self):
        self.assertEqual(self.send((KEY, A, 1), (KEY, A, 0), (KEY, B, 1), (KEY, L1, 1), (KEY, R1, 1)),
                         ["press", "back", "before", "after"])
        self.assertEqual(self.send((KEY, A, 2), (KEY, 307, 1), (0, 0, 0)), [])  # repeats, and buttons without a use

    def test_directions(self):
        self.assertEqual(self.send((AXIS, 17, 1), (AXIS, 17, 0)), ["down", ""])
        self.assertEqual(self.send((AXIS, 16, -1), (AXIS, 16, 0)), ["left", ""])
        self.assertEqual(self.send((AXIS, 1, -9000), (AXIS, 1, -32768), (AXIS, 1, -21000), (AXIS, 1, -15000)), ["up"])
        self.assertEqual(self.send((AXIS, 1, -30000)), [])  # not let go in between, so not a second time
        self.assertEqual(self.send((AXIS, 1, 0), (AXIS, 0, 32767), (AXIS, 0, 0)), ["", "right", ""])

    def test_a_stick_at_an_angle_goes_one_way(self):
        self.assertEqual(self.send((AXIS, 1, 30000), (AXIS, 0, 25000), (AXIS, 0, 0), (AXIS, 1, 0)), ["down", ""])

    def test_scrolling(self):
        self.send((AXIS, 4, 32767), (AXIS, 4, 3000), (AXIS, 4, -32768))
        self.assertEqual(self.speeds, [1.0, 0.0, -1.0])

    def test_cut_off_in_the_middle(self):
        whole = event(KEY, A, 1) + event(KEY, B, 1)
        for number in range(len(whole)):
            self.reader.read(whole[number:number + 1])
        self.assertEqual(self.done, ["press", "back"])

    def test_gone_while_a_direction_is_held(self):
        self.send((AXIS, 17, 1))
        self.reader.let_go()
        self.assertEqual(self.done, ["down", ""])
        self.assertEqual(self.send((AXIS, 17, 1)), ["down"])


class FindTest(TempTest):
    def test_only_the_controllers_of_steam(self):
        for name, vendor, product in (("event3", "28de", "11ff"), ("event4", "28de", "1205"),
                                      ("event5", "045e", "028e"), ("event12", "28de", "11ff")):
            folder = self.base / "input" / name / "device/id"
            folder.mkdir(parents=True)
            (folder / "vendor").write_text(vendor + "\n")
            (folder / "product").write_text(product + "\n")
        (self.base / "input/event9").mkdir()
        self.assertEqual({path.name for path in controller.controllers(self.base / "input", Path("/dev/input"))},
                         {"event3", "event12"})
        self.assertEqual(controller.controllers(self.base / "nothing"), [])


class MoveTest(unittest.TestCase):
    def test_nearest(self):
        box = QtCore.QRect
        menu, first, second, right, low = places = [
            box(0, 0, 100, 50), box(200, 0, 300, 50), box(200, 100, 100, 50), box(400, 100, 100, 50),
            box(200, 900, 300, 50)]
        for now, way, wanted in (
                (first, "down", second), (first, "left", menu), (first, "right", None), (first, "up", None),
                (second, "right", right), (right, "left", second), (right, "up", first), (right, "down", low),
                (low, "left", menu), (low, "up", second), (second, "left", menu), (menu, "right", first)):
            with self.subTest(way=way, now=now):
                self.assertEqual(controller.nearest(now, [p for p in places if p is not now], way), wanted)


class WindowTest(WindowCase):
    def setUp(self):
        super().setUp()
        self.open()
        self.keyboard = mock.Mock()
        self.controls = controller.Controls(self.window, self.keyboard)
        self.front = self.window
        patch = mock.patch.object(controller.Controls, "window", side_effect=lambda: self.front)
        patch.start()
        self.addCleanup(patch.stop)

    def hold(self, *what):
        for one in what:
            self.controls.do(one)
            self.controls.do("")
            self.settle()
            self.settle()  # what it started

    def test_every_part_of_every_page_can_be_reached(self):
        for name in ("Needs attention", "Games", "Devices", "Storage", "Settings"):
            with self.subTest(name):
                self.press(name)
                wanted, seen = set(controller.parts_of(self.window)), set()
                waiting = [self.window.focusWidget() or next(iter(wanted))]
                while waiting:
                    now = waiting.pop()
                    if now in seen:
                        continue
                    seen.add(now)
                    for way in controller.KEYS:
                        now.setFocus()
                        controller.move(self.window, way)
                        waiting.append(self.window.focusWidget())
                self.assertEqual([part.text() for part in wanted - seen], [])

    def test_the_menu(self):
        self.window.nav["attention"].setFocus()
        self.hold("down")
        self.assertIs(self.window.focusWidget(), self.window.nav["games"])
        self.hold("press")
        self.assertEqual(self.window.place, "games")

    def test_back(self):
        self.press("Games", "Blue Novel, Not entrusted yet")
        self.assertIn("Back", self.buttons())
        self.hold("back")
        self.assertEqual(self.window.place, "games")
        self.hold("back")  # nothing to go back to
        self.assertEqual(self.window.place, "games")

    def test_nothing_happens_while_another_program_is_in_front(self):
        self.window.nav["games"].setFocus()
        self.front = None
        self.hold("press", "down", "back", "after")
        self.controls.set_speed(1.0)
        self.controls.roll()
        self.assertEqual(self.window.place, "attention")
        self.assertIs(self.window.focusWidget(), self.window.nav["games"])

    def test_a_held_direction_repeats(self):
        self.window.nav["attention"].setFocus()
        self.controls.do("down")
        self.assertTrue(self.controls.again.isActive())
        self.settle()
        self.controls.repeat()
        self.assertIs(self.window.focusWidget(), self.window.nav["devices"])
        self.controls.do("")
        self.assertFalse(self.controls.again.isActive())

    def test_before_and_after_go_round(self):
        parts, seen = controller.parts_of(self.window), []
        for _ in parts:
            self.hold("after")
            seen.append(self.window.focusWidget())
        self.assertEqual(set(seen), set(parts))
        self.hold("before")
        self.assertIs(self.window.focusWidget(), seen[-2])

    def test_scrolling(self):
        self.window.resize(900, 560)
        self.press("Settings")
        bar = self.window.area.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.controls.set_speed(1.0)
        self.assertTrue(self.controls.rolling.isActive())
        self.controls.roll()
        self.assertGreater(bar.value(), 0)
        self.controls.set_speed(0.0)
        self.assertFalse(self.controls.rolling.isActive())

    def test_what_is_chosen_can_be_seen(self):
        self.window.resize(900, 560)
        self.press("Settings")
        for _ in controller.parts_of(self.window):
            self.hold("after")
            part = self.window.focusWidget()
            if self.window.area.isAncestorOf(part):
                shown = self.window.area.viewport().rect()
                self.assertTrue(shown.contains(QtCore.QRect(
                    part.mapTo(self.window.area.viewport(), QtCore.QPoint(0, 0)), part.size()).center()))

    def test_dialogs_lists_and_fields(self):
        dialog = QtWidgets.QDialog(self.window)
        column = QtWidgets.QVBoxLayout(dialog)
        line, rows, below = QtWidgets.QLineEdit(), QtWidgets.QListWidget(), QtWidgets.QPushButton("OK")
        rows.addItems(["1", "2"])
        for part in (line, rows, below):
            column.addWidget(part)
        dialog.show()
        self.front, chosen = dialog, []
        rows.itemActivated.connect(lambda item: chosen.append(item.text()))
        line.setFocus()
        self.hold("press")
        self.keyboard.assert_called_once_with()
        self.hold("down")
        self.assertIs(dialog.focusWidget(), rows)
        rows.setCurrentRow(0)
        self.hold("down")
        self.assertEqual(rows.currentRow(), 1)
        self.hold("down")  # at its end, so on to what is under it
        self.assertIs(dialog.focusWidget(), below)
        self.hold("up")
        self.assertIs(dialog.focusWidget(), rows)
        self.hold("back")
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Rejected)

    def test_the_crop_tool_moves_its_frame(self):
        image = QtGui.QImage(600, 900, QtGui.QImage.Format_RGB32)
        view = artpages.CropView(image, 1.0, QtCore.QRectF(100, 100, 200, 200), 300)
        self.window.show_page("Crop", [view], still=True)
        view.setFocus()
        self.hold("right")
        self.assertGreater(view.area.x(), 100)
        self.assertIs(self.window.focusWidget(), view)
        self.hold("after")
        self.assertIsNot(self.window.focusWidget(), view)

    def test_a_choice_from_a_list(self):
        box = QtWidgets.QComboBox()
        box.addItems(["a", "b", "c"])
        self.window.show_page("Choose", [box])
        box.setFocus()
        self.hold("press")
        self.assertIsNotNone(QtWidgets.QApplication.activePopupWidget())
        self.hold("down", "press")
        self.assertIsNone(QtWidgets.QApplication.activePopupWidget())
        self.assertEqual(box.currentText(), "b")

    def test_a_controller_that_goes_away(self):
        sent = [event(AXIS, 17, 1), b""]
        reader, notice = controller.Reader(self.controls.do, self.controls.set_speed), mock.Mock()
        self.controls.open["x"] = (7, notice, reader)
        with mock.patch.object(os, "read", side_effect=lambda *_: sent.pop(0)), \
                mock.patch.object(os, "close") as close:
            self.controls.arrived("x")
            self.assertTrue(self.controls.again.isActive())
            self.controls.arrived("x")
        close.assert_called_once_with(7)
        self.assertEqual(self.controls.open, {})
        self.assertFalse(self.controls.again.isActive())

    def test_only_in_game_mode(self):
        client = mock.Mock(spec=steamclient.Client)
        with mock.patch.object(controller.Controls, "start") as start:
            for system, game_mode, wanted in (("win32", True, 0), ("linux", False, 0), ("linux", True, 1)):
                client.game_mode.return_value = game_mode
                with mock.patch.object(sys, "platform", system):
                    controller.use(self.window, client)
                self.assertEqual(start.call_count, wanted)

    def test_web_pages(self):
        client = self.window.backend.changes.client
        with mock.patch.object(QtGui.QDesktopServices, "openUrl") as browser, \
                mock.patch.object(client, "show", return_value=True) as shown:
            self.window.open_page("https://vndb.org/v1")
            shown.assert_not_called()
            self.assertEqual(browser.call_count, 1)
            self.assertEqual(self.window.about_pages(), [])
            self.window.game_mode = True
            self.window.open_page("https://example.com/ブルー?a=b c")
            address = shown.call_args.args[0]
            self.assertRegex(address, "^openurl/https://example.com/%E3[!-~]+$")
            self.assertEqual(browser.call_count, 1)
            self.assertIn("Desktop Mode", self.window.about_pages()[0].text())
            for odd in ("file:///etc/passwd", "steam://uninstall/1", "javascript:x"):
                shown.reset_mock()
                self.window.open_page(odd)
                shown.assert_not_called()
            shown.return_value = False  # Steam can't, so the usual way
            before = browser.call_count
            self.window.open_page("https://vndb.org/v1")
            self.assertEqual(browser.call_count, before + 1)


class SteamShowsTest(TempTest):
    def test_only_a_steam_that_is_open(self):
        client = steamclient.Client(self.base, windows=False)
        with mock.patch.object(client, "_run") as run, mock.patch.object(client, "is_open", return_value=False):
            self.assertFalse(client.show("open/keyboard"))
            run.assert_not_called()
            client.is_open.return_value = True
            self.assertTrue(client.show("open/keyboard"))
            command, = run.call_args.args
            self.assertEqual(command[1:], ["steam://open/keyboard"])
            self.assertEqual(Path(command[0]).parent, client.root)  # a mock folder never starts the real one
            run.side_effect = OSError()
            self.assertFalse(client.show("open/keyboard"))
        self.assertFalse(steamclient.Client(self.base, windows=True).show("open/keyboard"))


if __name__ == "__main__":
    unittest.main()
