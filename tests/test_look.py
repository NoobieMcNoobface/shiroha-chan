"""The theme, the language, the forms of dates and sizes, and the icon."""

import os
import struct
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PROJECT = Path(__file__).resolve().parent.parent
for folder in (PROJECT, PROJECT / "tests", PROJECT / "tools"):
    sys.path.insert(0, str(folder))

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
    raise unittest.SkipTest("PySide6 is not installed")

import build_setup  # noqa: E402
from shiroha import app_art, artpages, formats, look_art, text, theme, widgets, window  # noqa: E402
from shiroha.settings import Settings  # noqa: E402
from test_notes import TempTest  # noqa: E402


class LookTest(TempTest):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        super().setUp()
        for undo in ((theme.choose, theme.LIGHT), (text.use, text.ENGLISH)):
            self.addCleanup(*undo)

    def test_the_settings_are_kept(self):
        settings = Settings(self.base)
        self.assertEqual((settings.theme, settings.language), ("system", text.SYSTEM))
        settings.theme, settings.language = "dark", "ja"
        self.assertEqual((Settings(self.base).theme, Settings(self.base).language), ("dark", "ja"))
        settings.theme, settings.language = "pink", "xx"  # such as from a newer version
        self.assertEqual((Settings(self.base).theme, Settings(self.base).language), ("system", text.SYSTEM))

    def test_same_as_the_system(self):
        for dark in (True, False):
            with mock.patch.object(theme, "system_is_dark", return_value=dark):
                theme.choose(theme.SYSTEM)
                self.assertEqual(theme.is_dark(), dark)
                for fixed in (theme.LIGHT, theme.DARK):
                    theme.choose(fixed)
                    self.assertEqual(theme.is_dark(), fixed == theme.DARK)

    def test_both_themes_have_every_colour(self):
        for look in (theme.LIGHT, theme.DARK):
            theme.choose(look)
            self.assertNotIn("@", theme.sheet())

    def test_the_language(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("SHIROHA_LANGUAGE", None)
            with mock.patch.object(text, "system_language", return_value="ja"):
                text.use_setting("en")
                self.assertEqual(text.language(), "en")
                self.assertTrue(text.use_setting(text.SYSTEM))
                self.assertEqual(text.language(), "ja")
                self.assertFalse(text.use_setting("ja"))
            os.environ["SHIROHA_LANGUAGE"] = "en"  # for testing, it goes before the setting
            text.use_setting("ja")
            self.assertEqual(text.language(), "en")

    def test_dates(self):
        now = time.mktime((2026, 12, 22, 12, 0, 0, 0, 0, -1))
        at = [time.mktime((*day, 9, 5, 0, 0, 0, -1)) for day in (
            (2026, 12, 22), (2026, 12, 21), (2026, 12, 9), (2025, 3, 1))]
        self.assertEqual([formats.when(then, now) for then in at],
                         ["Today 09:05", "Yesterday 09:05", "9 Dec 09:05", "1 Mar 2025 09:05"])
        text.use("ja")
        shown = [formats.when(then, now) for then in at]
        self.assertIn("12月9日", shown[2])
        self.assertIn("2025年3月1日", shown[3])

    def test_sizes(self):
        self.assertEqual([formats.size(number) for number in (12.4e9, 84e6, 1.1e6, 6000)],
                         ["12.4 GB", "84 MB", "1.1 MB", "6 KB"])

    def test_brackets_and_colons(self):
        self.assertEqual((text.about("A", "b"), text.with_more("A", "b")), ("A: b", "A (b)"))
        text.use("ja")
        self.assertEqual((text.about("A", "b"), text.with_more("A", "b")), ("A：b", "A（b）"))

    def test_every_kind_of_button_is_drawn(self):
        for look in (theme.LIGHT, theme.DARK):
            theme.choose(look)
            for kind in ("", "main", "delete", "back", "option", "tab", "nav", "small", "place"):
                for chosen in (False, True):
                    made = widgets.Button("青い小説", kind, "folder")
                    made.setCheckable(True)
                    made.setChecked(chosen)
                    self.assertFalse(made.grab().isNull())
                    made.setEnabled(False)
                    self.assertFalse(made.grab().isNull())

    def test_steps_of_something_longer(self):
        made = widgets.StepBar(["Exe", "Title", "Japanese locale", "Pictures", "Summary"], 2)
        made.setStyleSheet(theme.sheet())  # as on a page, where it comes after the bar was made
        made.resize(made.whole, 40)
        made.show()
        self.app.processEvents()
        names = [label for label in made.findChildren(QtWidgets.QLabel)]
        self.assertTrue(all(label.isVisible() for label in names))
        for label in names:
            self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))
        made.resize(420, 40)
        self.assertEqual([label.text() for label in names if label.isVisible()], ["Japanese locale"])
        self.assertIn("Japanese locale", made.accessibleName())

    def test_the_header_is_never_stretched_to_one_side(self):
        for look in (theme.LIGHT, theme.DARK):
            theme.choose(look)
            picture = theme.scene("header").toImage().convertToFormat(QtGui.QImage.Format_RGB32)
            self.assertEqual((picture.width(), picture.height()), (2560, widgets.Header.HIGH))
            for wide in (1036, 2560, 3200):
                header = widgets.Header()
                header.resize(wide, header.heightForWidth(wide))
                shown = header.grab().toImage().convertToFormat(QtGui.QImage.Format_RGB32)
                self.assertEqual((shown.width(), shown.height()), (wide, 214))
                if wide <= 2560:  # its real size, at the right edge
                    self.assertEqual(shown, picture.copy(2560 - wide, 0, wide, 214))
                    continue
                for x, y in ((10, 60), (1600, 107), (2900, 150)):  # as much larger in both directions, from the middle
                    near = [picture.pixelColor(round(x * 0.8) + a, round(107 + (y - 107) * 0.8) + b)
                            for a in (-2, -1, 0, 1, 2) for b in (-2, -1, 0, 1, 2)]
                    for part in ("red", "green", "blue"):
                        values = [getattr(colour, part)() for colour in near]
                        found = getattr(shown.pixelColor(x, y), part)()
                        self.assertTrue(min(values) - 2 <= found <= max(values) + 2, (look, x, y, part))

    def test_the_speech_box_is_high_enough_in_a_wide_window(self):
        words = "word"  # too long for the box, but not for the page
        while QtGui.QFontMetrics(theme.font()).horizontalAdvance(words) < 750:
            words += " word"
        with mock.patch.object(window, "say", return_value=words):
            made = window.Quiet()
        made.setStyleSheet(theme.sheet())
        made.resize(1200, 800)
        made.show()
        self.app.processEvents()
        labels = made.findChildren(QtWidgets.QLabel)
        self.assertEqual((len(labels), made.speech.width()), (2, 640))
        for label in labels:
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))

    def test_a_picture_to_choose(self):
        pressed = []
        image = QtGui.QImage(60, 40, QtGui.QImage.Format_ARGB32)
        image.fill(0)
        made = artpages.PictureButton(image, (120, 180), lambda: pressed.append(1))
        self.assertFalse(made.grab().isNull())  # with what shows through it
        made.click()
        self.assertEqual(pressed, [1])

    def test_the_icon_of_the_app_has_every_size(self):
        for waiting, ending in ((False, ""), (True, "_dot")):
            made = theme.app_icon(waiting)
            self.assertEqual(sorted(size.width() for size in made.availableSizes()), [16, 24, 32, 48, 64, 256])
            for size in (16, 24, 32, 48, 64, 256):
                wanted = theme.picture("icon_%d%s" % (size, ending)).toImage()
                self.assertEqual((wanted.width(), wanted.height()), (size, size))
                shown = made.pixmap(QtCore.QSize(size, size), 1.0).toImage()
                self.assertEqual(shown.convertToFormat(wanted.format()), wanted)  # not a scaled one

    def test_steam_and_the_menu_of_the_deck_get_the_large_icon(self):
        self.assertEqual(app_art.get("icon"), look_art.picture("icon_256"))

    def test_the_icon_of_the_setup_program(self):
        place = self.base / "shiroha.ico"
        build_setup.draw_icon(place)
        content = place.read_bytes()
        self.assertEqual(struct.unpack("<HHH", content[:6]), (0, 1, 6))
        end = 6 + 6 * 16
        for number, size in enumerate((16, 24, 32, 48, 64, 0)):
            wide, high, _, _, _, bits, length, at = struct.unpack("<BBBBHHII", content[6 + 16 * number:][:16])
            self.assertEqual((wide, high, bits, at), (size, size, 32, end))
            end += length
        self.assertEqual(end, len(content))


if __name__ == "__main__":
    unittest.main()
