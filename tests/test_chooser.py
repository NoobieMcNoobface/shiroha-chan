"""The pop-ups for choosing a file or a folder, and for typing a name."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

try:
    from PySide6 import QtCore, QtTest, QtWidgets
    from PySide6.QtCore import Qt
except ImportError:
    raise unittest.SkipTest("PySide6 is not installed")

from shiroha import chooser, theme  # noqa: E402

KINDS = chooser._kinds("Programs (*.exe *.EXE);;All files (*)")


class ChooserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        for name in ("Games/青い小説", "Games/.hidden", "empty"):
            (self.base / name).mkdir(parents=True)
        for name in ("青い小説.EXE", "config.exe", "readme.txt"):
            (self.base / "Games" / name).write_bytes(b"x" * 2000)

    def open(self, *more, start="Games"):
        made = chooser.Chooser(None, "Title", self.base / start, *more)
        made.setStyleSheet(theme.sheet())
        made.show()
        self.addCleanup(made.deleteLater)
        return made

    @staticmethod
    def rows(made):
        return [made.list.item(n).text() for n in range(made.list.count())]

    @staticmethod
    def press(made, name, key=Qt.Key_Return):
        made.list.setCurrentItem(made.list.findItems(name, Qt.MatchExactly)[0])
        QtTest.QTest.keyClick(made.list, key)

    def test_a_file(self):
        made = self.open(KINDS)
        self.assertEqual(self.rows(made), ["青い小説", ".hidden", "config.exe", "青い小説.EXE"])
        self.assertFalse(made.choose.isEnabled())
        self.press(made, "青い小説.EXE")  # the first press only marks it
        self.assertEqual((made.name.text(), made.chosen), ("青い小説.EXE", ""))
        self.assertTrue(made.choose.isEnabled())
        made.grab()  # draws every kind of row
        self.press(made, "青い小説.EXE")
        self.assertEqual(made.chosen, str(self.base / "Games/青い小説.EXE"))
        self.assertEqual(made.result(), QtWidgets.QDialog.Accepted)

    def test_all_files(self):
        made = self.open(KINDS)
        self.assertEqual([made.kind.itemText(n) for n in range(2)], ["Programs (*.exe)", "All files (*)"])
        made.kind.setCurrentIndex(1)
        self.assertIn("readme.txt", self.rows(made))

    def test_in_and_out_of_folders(self):
        made = self.open(KINDS)
        self.press(made, "青い小説")
        self.assertEqual(made.place, self.base / "Games/青い小説")
        self.assertEqual(self.rows(made), [])
        self.assertTrue(made.empty.text())
        self.assertTrue(made.up.hasFocus() or not made.isActiveWindow())  # the list is gone
        made.up.click()
        self.assertEqual(made.list.currentItem().text(), "青い小説")  # where the user came from

    def test_a_typed_path(self):
        made = self.open(KINDS)
        made.path.setText(str(self.base / "empty"))
        made.go_to_path()
        self.assertEqual(made.place, self.base / "empty")
        made.path.setText(str(self.base / "nowhere"))
        made.go_to_path()
        self.assertEqual(made.empty.text(), "This folder can’t be opened.")
        made.path.setText(str(self.base / "Games/config.exe"))
        made.go_to_path()
        self.assertEqual(made.chosen, str(self.base / "Games/config.exe"))

    def test_a_typed_name_has_to_be_a_file(self):
        made = self.open(KINDS)
        for name in ("nothing.exe", "青い小説", ""):
            made.name.setText(name)
            self.assertFalse(made.choose.isEnabled())
            made.take()
            self.assertEqual(made.chosen, "")

    def test_a_folder(self):
        made = self.open()
        self.assertEqual(self.rows(made), ["青い小説", ".hidden"])  # no files
        self.press(made, "青い小説")
        made.choose.click()
        self.assertEqual(made.chosen, str(self.base / "Games/青い小説"))

    def test_a_new_folder(self):
        made = self.open(start="empty")
        with mock.patch.object(chooser, "name", return_value="New"):
            made.make_folder()
        self.assertEqual(made.place, self.base / "empty/New")
        for bad in ("../outside", "a/b"):
            with mock.patch.object(chooser, "name", return_value=bad):
                made.make_folder()
            self.assertEqual(made.place, self.base / "empty/New")
            self.assertTrue(made.empty.isVisibleTo(made))
        self.assertFalse((self.base / "empty/outside").exists())

    def test_the_preview_makes_no_folder(self):
        parent = QtWidgets.QWidget()
        self.addCleanup(parent.deleteLater)
        for preview in (True, False):
            parent.preview = preview
            made = chooser.Chooser(parent, "Title", self.base)
            texts = [button.text() for button in made.findChildren(QtWidgets.QPushButton)]
            self.assertEqual("New folder" in texts, not preview)

    def test_a_name(self):
        made = chooser.Name(None, "Title", "Old")
        self.addCleanup(made.deleteLater)
        made.line.setText("  New ")
        made.take()
        self.assertEqual(made.chosen, "New")

    def test_closed_without_choosing(self):
        def close():
            self.app.activeModalWidget().reject()

        with mock.patch.object(chooser, "WINDOWS", False):
            QtCore.QTimer.singleShot(0, close)
            self.assertEqual(chooser.file(None, "Title", self.base, "Programs (*.exe)"), "")
            QtCore.QTimer.singleShot(0, close)
            self.assertEqual(chooser.folder(None, "Title"), "")


if __name__ == "__main__":
    unittest.main()
