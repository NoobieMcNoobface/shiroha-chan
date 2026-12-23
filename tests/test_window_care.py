"""Tests for what the window does at awkward moments: news under the finger, errors while closing, odd names."""

import dataclasses
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

from shiroha import backend, linking, picker, steam, text, transfers, tray, theme, window  # noqa: E402
from test_window import WindowCase  # noqa: E402

FAILED = "The older save could not be put back."


class NewsTest(WindowCase):
    """The list of games changes while the user looks at it."""

    def setUp(self):
        super().setUp()
        games = []
        for number in range(40):
            place = self.base / "games" / str(number)
            place.mkdir(parents=True)
            games.append(steam.Game(100 + number, "Novel %02d" % number, False, place, place / "x.exe", "exe", None))
        self.device.use(*games)
        self.open()
        self.press("Games")
        self.bar = self.window.area.verticalScrollBar()
        self.bar.setValue(1500)
        self.assertEqual(self.bar.value(), 1500)
        self.pressed = self.buttons()["Novel 20, Not entrusted yet"]
        self.device.games[0] = dataclasses.replace(games[0], name="Novel 00b")

    def news(self):
        self.window.look_for_news()
        self.settle()

    def wait(self, condition):
        end = time.monotonic() + 10
        while not condition():
            self.assertLess(time.monotonic(), end, "it never happened")
            self.app.processEvents(QtCore.QEventLoop.AllEvents, 20)

    def test_the_page_stays_where_it_is(self):
        self.pressed.setFocus()
        self.news()
        self.assertIn("Novel 00b, Not entrusted yet", self.buttons())
        self.wait(lambda: self.bar.value() == 1500)
        self.assertEqual(self.window.focusWidget().accessibleName(), "Novel 20, Not entrusted yet")

    def test_a_press_is_not_lost(self):
        with mock.patch.object(QtWidgets.QApplication, "mouseButtons", return_value=QtCore.Qt.LeftButton):
            self.news()
            self.assertIs(self.buttons()["Novel 20, Not entrusted yet"], self.pressed)
        self.wait(lambda: "Novel 00b, Not entrusted yet" in self.buttons())  # right after it


class CareTest(WindowCase):
    def failing(self, wait=0.4):
        def action():
            time.sleep(wait)
            raise linking.LinkError(FAILED)
        return backend.Change("Blue Novel", "Restore", ["Step"], action=action, alone=True)

    def test_an_error_while_closing_is_shown(self):
        self.open()
        self.window.carry_out(self.failing())
        self.assertFalse(self.window.close())
        self.settle()
        self.assertTrue(self.window.isVisible())
        self.assertIn(FAILED, self.text())
        self.assertTrue(self.window.close())  # the user has seen it

    def test_closing_during_a_change_that_works(self):
        self.open()
        done = []
        self.window.carry_out(backend.Change("Blue", "Go", ["Step"], alone=True, action=lambda: (
            time.sleep(0.3), done.append(1), "Done")[2]))
        self.assertTrue(self.window.close())
        self.assertEqual(done, [1])

    def test_closing_while_a_page_can_not_be_read(self):
        self.open()

        def read():
            time.sleep(0.2)
            raise linking.LinkError("Off.")
        self.window.work(read, lambda _: None)
        self.assertTrue(self.window.close())  # nothing was being changed

    def test_closing_after_a_failed_copy(self):
        self.open()

        def copy(progress):
            raise linking.LinkError("The drive is full.")
        self.window.run_copy("Sending", "Copying.", copy, lambda result: None)
        self.settle()
        self.assertIn("The drive is full.", self.text())
        self.assertIsNone(self.window.stop_copy)

    def test_stopped_is_not_done(self):
        self.open()
        for result, title in ((transfers.Stopped("x"), "Stopped"), ("All back.", "Done")):
            with mock.patch.object(self.window.backend, "put_back", return_value=result):
                self.window.put_back(self.base, "Blue Novel")
                self.settle()
            self.assertIn("\n%s\n" % title, self.text())

    def test_damaged_records_do_not_break_the_menu(self):
        with mock.patch.object(backend.Backend, "_overview", side_effect=linking.LinkError("Records are damaged.")):
            self.open()
            for name in ("Games", "Devices", "Storage", "Needs attention"):
                with mock.patch.object(sys, "excepthook") as hook:
                    self.press(name)
                hook.assert_not_called()
                self.assertIn("Records are damaged.", self.text())
        self.press("Games")  # they are fine again
        self.assertIn("Add games", self.buttons())

    def test_fits_on_the_screen(self):
        made = self.open()
        for width, height, full in ((1920, 1040, False), (1280, 680, True)):
            screen = mock.Mock()
            screen.availableGeometry.return_value = QtCore.QRect(0, 0, width, height)
            with mock.patch.object(made, "screen", return_value=screen), \
                    mock.patch.object(made, "show") as show, mock.patch.object(made, "showMaximized") as large:
                made.show_on_screen()
            self.assertEqual((large.called, show.called), (full, not full))

    def test_the_tray_opens_it_so_that_it_fits(self):
        made = tray.Tray(self.base, self.device.state, True)
        with mock.patch.object(window.Window, "show_on_screen", autospec=True) as shown:
            made.open()
        self.assertEqual(shown.call_count, 1)
        self.window = made.window
        self.settle()
        made.window.close()

    def test_quit_shows_the_error_first(self):
        made = tray.Tray(self.base, self.device.state, True)
        made.open()
        self.window = made.window
        self.addCleanup(made.window.close)
        self.settle()
        made.window.preview = made.window.backend.preview = False
        made.window.carry_out(self.failing())
        with mock.patch.object(QtWidgets.QApplication, "quit") as left:
            made.quit()
            left.assert_not_called()
            self.settle()
            self.assertIn(FAILED, self.text())
            made.quit()
            left.assert_called_once()


class JapaneseTest(WindowCase):
    """Japanese texts are wider than English ones, and wrap without spaces."""

    def test_only_long_words_get_places_to_break(self):
        sentence = "空の場合は、名前の順に並びます。ほかの設定はそのまま残ります。"
        self.assertEqual(window.label(sentence).text(), sentence)  # or a "。" could begin a line
        self.assertEqual(window.label("次のファイルを作ります：blue.exe。").text(), "次のファイルを作ります：blue.exe。")
        self.assertEqual(window.label("C:/a/very/long/path").text(), "C:/a/very/lo\u200bng/path")

    def test_a_long_choice_gets_more_lines(self):
        rows = [window.row(title, "", lambda: None, "choice") for title in ("使う", "このセーブデータを使う。" * 20)]
        shown = window.card(*rows)
        self.addCleanup(shown.close)
        shown.setStyleSheet(theme.sheet())
        shown.resize(800, 600)
        shown.show()
        self.app.processEvents()
        short, long = rows
        shown.resize(800, shown.heightForWidth(800))
        self.app.processEvents()
        self.assertGreaterEqual(short.height(), 56)
        self.assertGreater(long.height(), short.height())
        said = long.findChild(QtWidgets.QLabel)
        self.assertGreaterEqual(said.height(), said.heightForWidth(said.width()))
        self.assertLessEqual(long.width(), 800)


class NameTest(WindowCase):
    def test_a_name_is_never_formatted_text(self):
        picture = self.base / "x.png"
        QtGui.QImage(300, 200, QtGui.QImage.Format_RGB32).save(str(picture))
        name = '<img src="%s">' % picture.as_posix()
        pick = mock.Mock(app_id=1, cloud=False)
        pick.name = name
        shown = [window.OneLine(name).toolTip()]
        for made in (picker.Picker([pick]), picker.Chooser([pick])):
            shown += [made.list.item(0).toolTip()]
        for tip in shown:
            made = QtGui.QTextDocument()
            made.setHtml(tip)
            self.assertEqual(made.toPlainText(), name)
        self.assertEqual(text.tip("C:/Games/Blue Novel"), "C:/Games/Blue Novel")


if __name__ == "__main__":
    unittest.main()
