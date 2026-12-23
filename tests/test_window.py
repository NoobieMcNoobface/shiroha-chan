"""Tests for the window. They press its buttons, on mock folders only."""

import contextlib
import copy
import dataclasses
import io
import json
import os
import shutil
import sys
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
except ImportError:
    raise unittest.SkipTest("the window needs PySide6")

from shiroha import attention, backend, formats, linking, links, notes, picker, saves, steam, syncthing  # noqa: E402
from shiroha import settings, transfers, window  # noqa: E402
from shiroha.linking import LinkError  # noqa: E402
from test_cloud import WITH, WITHOUT, shards  # noqa: E402
from test_notes import Device, TempTest, sync  # noqa: E402
from test_syncthing import KEY, FakeSyncthing  # noqa: E402
import test_migrate  # noqa: E402
import test_unsynced  # noqa: E402

COPY = "1.sync-conflict-20261219-120000-ABCDEFG.sav"


class WindowCase(TempTest):
    """Opens the window and presses its buttons. Has no tests of its own."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        super().setUp()
        self.device, self.arriving, self.taken = Device(self.base, "pc"), "", ""
        for patch in (
            mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
                self.base, [self.base], self.device.games, [])),
            mock.patch.object(saves, "windows_user_folders", return_value={}),
            # Never talk to the real Syncthing.
            mock.patch.object(syncthing, "connect", side_effect=syncthing.SyncthingError("Off.")),
            mock.patch.object(syncthing, "arrival_problem", side_effect=lambda *a: self.arriving),
            mock.patch.object(syncthing, "folder_problem", side_effect=lambda *a: self.taken),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def open(self, preview=False):
        made = window.Window(backend.Backend(self.base, self.device.state), preview)
        self.addCleanup(made.close)
        made.show()
        self.window = made
        self.settle()
        return made

    def settle(self):
        end = time.monotonic() + 20
        while self.window.tasks or self.window.busy:
            self.assertLess(time.monotonic(), end, "the window is stuck")
            self.app.processEvents(QtCore.QEventLoop.AllEvents, 50)
        self.app.processEvents()

    def buttons(self):
        page = self.window.area.widget()
        shown = [b for b in page.findChildren(QtWidgets.QPushButton) if not b.isHidden()]
        texts = [b.text() for b in shown]
        found = {b.text() if b.text() and texts.count(b.text()) == 1 else b.accessibleName() or b.text(): b
                 for b in shown}
        for made in shown:  # and by the other of the two
            found.setdefault(made.accessibleName() or made.text(), made)
        return found

    def press(self, *names):
        for name in names:
            found = dict(self.buttons(), **{b.text(): b for b in self.window.nav.values()})
            self.assertIn(name, found, self.text())
            self.assertTrue(found[name].isEnabled(), name + " is disabled")
            found[name].click()
            self.settle()

    def text(self):
        labels = self.window.area.widget().findChildren(QtWidgets.QLabel)
        return "\n".join(("%d.  " % l.property("number") if l.property("number") else "") + l.text() for l in labels).replace("\u200b", "")


class WindowTest(WindowCase):
    def test_the_picture_is_in_the_middle_of_a_window_of_any_size(self):
        made = self.open()
        quiet = made.page.findChild(window.Quiet)
        self.assertIsNotNone(quiet, self.text())
        for width in (1024, 2400, 1280):
            made.resize(width, 900)
            self.app.processEvents()
            left = quiet.speech.mapTo(made.page, QtCore.QPoint(0, 0)).x()
            self.assertAlmostEqual(left, made.page.width() - left - quiet.speech.width(), delta=8)

    def test_link_and_stop(self):
        self.device.save("1.sav", b"one")
        self.open()
        self.assertIn("I have no questions for you right now.", self.text())
        before = self.device.everything()
        self.press("Games", "Blue Novel, Not entrusted yet", "Entrust the saves to Shiroha-chan", "Use this folder")
        self.assertIn("1.  Copy 1 file ", self.text())
        self.assertEqual([p for p in self.device.everything() if not p.endswith(".lock")], before)

        self.press("Entrust the saves to Shiroha-chan")
        self.assertIn("The saves are entrusted to Shiroha-chan", self.text())
        self.assertTrue(links.is_link(self.device.source))
        note = next((self.device.vnsaves / notes.NOTES_FOLDER).glob("*.json"))
        self.assertEqual(len(json.loads(note.read_text(encoding="utf-8"))["games"]), 1)

        self.press("Got it", "Games", "Blue Novel, Entrusted to Shiroha-chan", "Take the saves back from Shiroha-chan…",
                   "Take the saves back from Shiroha-chan")
        self.assertFalse(links.is_link(self.device.source))
        self.assertEqual(self.device.seen(), {"1.sav": b"one"})

    def test_cancel_and_back_change_nothing(self):
        self.device.save("1.sav", b"one")
        self.open()
        before = self.device.everything()
        self.press("Games", "Blue Novel, Not entrusted yet", "Entrust the saves to Shiroha-chan", "Use this folder",
                   "Cancel")
        self.press("Games", "Blue Novel, Not entrusted yet", "Entrust the saves to Shiroha-chan", "Back")
        self.assertEqual(self.device.everything(), before)

    def test_preview_mode(self):
        self.device.save("1.sav", b"one")
        self.open(preview=True)
        before = self.device.everything()
        self.press("Games", "Blue Novel, Not entrusted yet", "Entrust the saves to Shiroha-chan", "Use this folder")
        self.assertFalse(self.buttons()["Entrust the saves to Shiroha-chan (not in preview)"].isEnabled())
        self.window.carry_out(None)
        self.window.ignore("Blue Novel")
        self.settle()
        self.assertEqual(self.device.everything(), before)

    def test_syncthing_does_not_run(self):
        self.device.save("1.sav", b"one")
        self.link()
        place = self.device.state / attention.TROUBLE_FILE
        place.write_text("{}", encoding="utf-8")  # the helper has waited long enough
        self.open()
        self.assertEqual(self.window.nav["attention"].text(), "Needs attention (1)")
        self.assertIn("Your saves aren’t syncing", self.text())
        self.assertIn("Off.", self.text())
        self.press("Games", "Blue Novel, Entrusted to Shiroha-chan")
        self.assertIn("not syncing right now", self.text())
        self.assertNotIn("Syncthing is running normally here", self.text())
        with mock.patch.object(syncthing, "trouble", return_value=""):  # it runs again, seen before the helper does
            self.press("Needs attention (1)", "Look again")
            self.assertIn("I have no questions for you right now.", self.text())

    def test_another_device_has_a_newer_app(self):
        folder = self.device.vnsaves / notes.NOTES_FOLDER
        folder.mkdir(exist_ok=True)
        (folder / "newer.json").write_text(json.dumps({"format": 2, "device": {"name": "Steam Deck"}}), "utf-8")
        self.open()
        self.assertIn("Steam Deck has a newer version of the app", self.text())
        self.assertNotIn("Entrust the saves to Shiroha-chan", self.buttons())

    def test_question_after_playing(self):
        self.device.save("1.sav", b"one")
        tool = backend.attention.Store(self.device.state)
        tool.set("Blue Novel", "Its saves were found.", self.device.source)
        self.open()
        self.assertEqual(self.window.nav["attention"].text(), "Needs attention (1)")
        self.press("Don’t ask again", "Needs attention")
        self.assertIn("I have no questions for you right now.", self.text())
        self.press("Games", "Blue Novel, Not entrusted, as you asked", "Ask about this game again")
        self.assertIn("Blue Novel, Not entrusted yet", self.buttons())

    def other_device(self, content):
        other = Device(self.base, "deck")
        other.save("1.sav", content)
        code, text = other.run("link", "blue", "--folder", other.source, "--apply")
        self.assertEqual(code, 0, text)
        sync(other, self.device)

    def test_both_devices_have_saves(self):
        self.other_device(b"other")
        self.device.save("1.sav", b"mine")
        self.open()
        self.press("Look at it")
        self.assertIn("Which ones do you want to use?", self.text())
        self.assertEqual(self.text().count("1 file, newest %s" % formats.full(time.time())[:6]), 2)
        self.assertNotIn("--keep", self.text())
        self.assertRegex(self.text(), "This device’s saves\n1 file, newest .+\n1.sav\n")
        self.assertRegex(self.text(), "Saves already entrusted to Shiroha-chan\n1 file, newest .+\n1.sav\n")
        self.press("Use these saves: This device’s saves")
        self.assertFalse(links.is_link(self.device.source))
        self.press("Entrust the saves to Shiroha-chan")
        self.assertEqual(self.device.seen(), {"1.sav": b"mine"})
        self.assertIn("Kept as a backup", self.text())

    def browse(self, folder):
        with mock.patch.object(QtWidgets.QFileDialog, "getExistingDirectory",
                               return_value=str(folder or "")):
            self.press("Browse")

    def test_choose_another_folder_for_saves_from_another_device(self):
        self.other_device(b"other")
        real = self.base / "elsewhere/savedata"
        real.mkdir(parents=True)
        (real.parent / "blue_dl.exe").write_bytes(b"x")
        self.open()
        self.press("Look at it")
        self.assertIn("Is this the right place?", self.text())
        self.browse(None)  # closed without choosing
        self.assertIn("Is this the right place?", self.text())
        self.browse(real.parent)
        self.assertIn("Create a link at", self.text())
        self.assertIn("Browse", self.buttons())
        self.press("Use the entrusted saves")
        self.assertEqual((real / "1.sav").read_bytes(), b"other")
        self.assertFalse(self.device.source.exists())

    def test_the_chosen_folder_is_kept_while_deciding(self):
        self.other_device(b"other")
        real = self.base / "elsewhere/save"
        real.mkdir(parents=True)
        (real / "1.sav").write_bytes(b"mine")
        self.open()
        self.press("Look at it")
        self.browse(real)
        self.press("Use these saves: This device’s saves", "Entrust the saves to Shiroha-chan")
        self.assertEqual((real / "1.sav").read_bytes(), b"mine")
        self.assertTrue(links.is_link(real))

    def test_folders_that_syncthing_uses_already(self):
        self.device.save("1.sav", b"one")
        self.open()
        fake = self.syncthing()
        fake.folders.append({"id": "x", "label": "Old saves", "path": str(self.device.source)})
        self.press("Games", "Blue Novel, Not entrusted yet", "Entrust the saves to Shiroha-chan")
        self.assertIn("belongs to the Syncthing folder “Old saves”", self.text())
        self.assertIn("None of the save folders can be used", self.text())
        self.assertNotIn("No save folder was found", self.text())
        self.assertNotIn("Use this folder", self.buttons())

        # Added to Syncthing while the page was open, or chosen with Browse.
        fake.folders.pop()
        self.press("Games", "Blue Novel, Not entrusted yet", "Entrust the saves to Shiroha-chan", "Use this folder")
        self.taken = "It was just added."
        self.press("Entrust the saves to Shiroha-chan")
        self.assertIn("It was just added.", self.text())
        self.press("Got it", "Games", "Blue Novel, Not entrusted yet", "Entrust the saves to Shiroha-chan",
                   "Use this folder")
        self.assertIn("This isn’t possible now", self.text())
        self.assertFalse(links.is_link(self.device.source))
        self.assertEqual(fake.writes(), [])

    def test_offer_for_a_folder_that_syncthing_uses_already(self):
        self.other_device(b"other")
        self.device.save("1.sav", b"mine")
        self.open()
        self.taken = "Left alone."
        self.press("Look at it")
        self.assertIn("This isn’t possible now", self.text())
        self.assertIn("Left alone.", self.text())
        self.assertEqual(self.device.seen(), {"1.sav": b"mine"})

    def from_steam(self, facts):
        shards(self.base, {100: facts})
        self.device.use(dataclasses.replace(self.device.game, from_steam=True, app_id=100,
                                            steam=self.base))

    def test_game_from_steam_without_steam_cloud(self):
        self.from_steam(WITHOUT)
        self.device.save("1.sav", b"one")
        self.open()
        self.press("Games")
        self.press("Blue Novel, Not entrusted yet")
        self.press("Entrust the saves to Shiroha-chan", "Use this folder")
        self.assertNotIn("Cloud", self.text())
        self.press("Entrust the saves to Shiroha-chan")
        self.assertTrue(links.is_link(self.device.source))

    def library(self):
        """Steam with several games, and only Blue Novel on the list."""
        shards(self.base, {100: WITH, 101: WITHOUT})
        names = ((100, "Cloud Novel", True), (101, "Plain Novel", True), (102, "Odd Novel", True),
                 (8, "\u9752\u3044\u5c0f\u8aac & Co", False), (9, "Red Novel II", False))
        made = []
        for app_id, name, from_steam in names:
            folder = self.base / "games" / str(app_id)
            folder.mkdir(parents=True)
            made.append(steam.Game(app_id, name, from_steam, folder, folder / "x.exe", "exe", None,
                                   self.base if from_steam else None))
        self.device.games = self.device.games + made

    def pick(self):
        self.press("Games", "Add games")
        return self.window.picker

    def shown(self, dialog):
        return [item.text() for item in dialog.rows.values() if not item.isHidden()]

    def click(self, dialog, text):
        item = next(i for i in dialog.rows.values() if i.text() == text)
        self.assertFalse(item.isHidden())
        place = dialog.list.visualItemRect(item).center()
        for kind, buttons in ((QtCore.QEvent.MouseButtonPress, QtCore.Qt.LeftButton),
                              (QtCore.QEvent.MouseButtonRelease, QtCore.Qt.NoButton)):
            self.app.sendEvent(dialog.list.viewport(), QtGui.QMouseEvent(
                kind, place, dialog.list.viewport().mapToGlobal(place), QtCore.Qt.LeftButton, buttons,
                QtCore.Qt.NoModifier))

    def test_only_listed_games_are_shown(self):
        self.library()
        self.open()
        self.press("Games")
        self.assertEqual(list(self.buttons()), ["Add games", "Put a new game into Steam", "More",
                                                "Blue Novel, Not entrusted yet"])

    def test_adding_games(self):
        self.library()
        self.open()
        dialog = self.pick()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(self.shown(dialog), ["Red Novel II", "\u9752\u3044\u5c0f\u8aac & Co"])
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertIn("Nothing is selected yet", dialog.summary.text())
        dialog.tabs[True].click()
        self.assertEqual(self.shown(dialog), ["Odd Novel (Steam Cloud: not known)", "Plain Novel"])
        self.assertEqual(dialog.cloud.text(), "Show games with Steam Cloud (1)")
        dialog.cloud.click()
        self.assertIn("Cloud Novel (uses Steam Cloud)", self.shown(dialog))

        self.click(dialog, "Plain Novel")
        self.click(dialog, "Cloud Novel (uses Steam Cloud)")
        dialog.tabs[False].click()
        dialog.search.setText("red 2")
        self.assertEqual(self.shown(dialog), [])
        self.assertIn("No game here matches", dialog.empty.text())
        dialog.search.setText("  NOVEL red ")
        self.assertEqual(self.shown(dialog), ["Red Novel II"])
        self.click(dialog, "Red Novel II")
        self.assertEqual(dialog.confirm.text(), "Add 3 games")
        chips = {b.accessibleName(): b for b in dialog.strip.findChildren(QtWidgets.QPushButton)}
        self.assertIn("Take out Plain Novel", chips)
        chips["Take out Cloud Novel"].click()  # although the search hides it
        self.assertEqual(dialog.summary.text(), "Selected: 2 games")

        before = self.device.everything()
        QtTest.QTest.keyClick(dialog.search, QtCore.Qt.Key_Return)
        self.assertTrue(dialog.isVisible())  # Enter confirms nothing
        self.assertEqual(self.device.everything(), before)
        dialog.confirm.click()
        self.settle()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(sorted(self.buttons()), ["Add games", "Blue Novel, Not entrusted yet", "More",
                                                  "Plain Novel, Not entrusted yet", "Put a new game into Steam",
                                                  "Red Novel II, Not entrusted yet"])
        dialog = self.pick()
        self.assertEqual(self.shown(dialog), ["\u9752\u3044\u5c0f\u8aac & Co"])  # not offered twice
        dialog.reject()

    def test_space_ticks_and_cancel_adds_nothing(self):
        self.library()
        self.open()
        before = self.device.everything()
        dialog = self.pick()
        dialog.list.setCurrentItem(dialog.rows[9])
        QtTest.QTest.keyClick(dialog.list, QtCore.Qt.Key_Space)
        self.assertEqual(list(dialog.chosen), [9])
        QtTest.QTest.keyClick(dialog.list, QtCore.Qt.Key_Space)
        self.assertEqual(list(dialog.chosen), [])
        self.click(dialog, "Red Novel II")
        dialog.cancel.click()
        self.settle()
        self.assertEqual(self.device.everything(), before)
        self.assertNotIn("Red Novel II, Not entrusted yet", self.buttons())

    def test_adding_waits_for_a_look_at_the_news(self):
        self.library()
        self.open()
        dialog = self.pick()
        self.click(dialog, "Red Novel II")
        self.window.look_for_news()
        dialog.confirm.click()
        self.wait("Red Novel II")

    def test_picker_in_preview_and_on_a_small_screen(self):
        self.library()
        self.device.games.append(dataclasses.replace(self.device.games[-1], app_id=10, name="Very long " * 40))
        self.open(preview=True)
        dialog = self.pick()
        for app_id in (9, 10):
            dialog.toggle(app_id)
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertLessEqual(dialog.minimumSizeHint().width(), 1000)
        self.assertLessEqual(dialog.minimumSizeHint().height(), 700)
        for made in dialog.findChildren(QtWidgets.QPushButton):
            if made.isVisible():
                self.assertGreaterEqual(made.height(), picker.ROW_HEIGHT, made.text())
        dialog.reject()

    def test_steam_and_shortcut_with_the_same_name(self):
        """Like a switcheroo that is in Steam twice. The one on the list is meant."""
        self.library()
        self.device.games.append(dataclasses.replace(self.device.games[1], name="Blue Novel"))
        self.device.save("1.sav", b"one")
        self.open()
        self.press("Games", "Blue Novel, Not entrusted yet", "Entrust the saves to Shiroha-chan", "Use this folder",
                   "Entrust the saves to Shiroha-chan")
        self.assertEqual(self.device.seen(), {"1.sav": b"one"})

    def choices(self):
        return self.window.page.findChildren(QtWidgets.QRadioButton)

    def test_removing_a_game(self):
        self.link()
        self.open()
        self.press("Games", "Blue Novel, Entrusted to Shiroha-chan", "Uninstall or remove")
        uninstall, remove = self.choices()
        self.assertEqual((uninstall.isChecked(), remove.isEnabled()), (True, False))
        self.assertIn("Take its saves back first, on every device where they’re entrusted.", self.text())
        self.press("Cancel", "Take the saves back from Shiroha-chan…", "Take the saves back from Shiroha-chan",
                   "Got it", "Games", "Blue Novel, Not entrusted yet", "Uninstall or remove")
        self.assertNotIn("Take its saves back first", self.text())
        self.assertEqual([choice.text() for choice in self.choices()],
                         ["Uninstall from this device", "Take this game off your list"])
        self.choices()[1].click()
        self.assertFalse(self.choices()[0].isChecked())
        self.assertFalse(any(tick.isEnabled() for tick in self.window.page.findChildren(QtWidgets.QCheckBox)))
        self.press("Continue")
        self.assertIn("on all your devices", self.text())
        self.press("Cancel", "Games", "Blue Novel, Not entrusted yet", "Uninstall or remove")
        self.choices()[1].click()
        self.press("Continue", "Take it off your list", "Got it", "Games")
        self.assertEqual(sorted(self.buttons()), ["Add games", "More", "Put a new game into Steam"])
        self.assertEqual(self.device.seen(), {"1.sav": b"one", "2.sav": b"two"})

    def test_game_that_only_the_other_device_has(self):
        other = Device(self.base, "deck", "Green Novel", "green.exe")
        backend.attention.publish(backend.Settings(other.state), backend.linking.Journal(other.state),
                                  backend.attention.Store(other.state), other.games)
        sync(other, self.device)
        self.open()
        self.press("Games", "Green Novel, Not on this device")
        self.assertIn("isn’t in Steam on this device", self.text())
        self.press("Uninstall or remove")
        self.assertEqual([choice.text() for choice in self.choices()], ["Take this game off your list"])
        self.press("Continue", "Take it off your list", "Got it", "Games")
        self.assertNotIn("Green Novel, Not on this device", self.buttons())

    def test_covers(self):
        """Of games from Steam itself, linked or not, and of games that were added by hand."""
        def picture(path, colour):
            path.parent.mkdir(parents=True, exist_ok=True)
            image = QtGui.QImage(60, 90, QtGui.QImage.Format_RGB32)
            image.fill(QtGui.QColor(colour))
            self.assertTrue(image.save(str(path)))
            return path.read_bytes()

        cache = self.base / "appcache/librarycache"
        red = picture(cache / "100/library_600x900.jpg", "red")
        blue = picture(cache / "200/0123abcd/library_600x900.jpg", "blue")
        green = picture(self.base / "userdata/1/config/grid" / ("%dp.png" % 0x80000123), "green")
        (self.base / "userdata/1/config/shortcuts.vdf").write_bytes(b"\0shortcuts\0\x08\x08")
        game = self.device.games[0]
        shards(self.base, {100: WITHOUT, 200: WITHOUT})
        self.device.use(dataclasses.replace(game, app_id=100, from_steam=True, steam=self.base))
        self.link()
        self.device.use(
            *self.device.games,
            dataclasses.replace(game, name="Red Novel", app_id=200, from_steam=True, steam=self.base),
            dataclasses.replace(game, name="Green Novel", app_id=0x80000123, from_steam=False))
        self.open()
        rows = {row.name: row for row in self.window.overview.rows}
        self.assertEqual(rows["Blue Novel"].state, backend.LINKED)
        self.assertEqual({name: self.window.backend.cover(row) for name, row in rows.items()},
                         {"Blue Novel": red, "Red Novel": blue, "Green Novel": green})
        self.press("Games", "Blue Novel, Entrusted to Shiroha-chan")
        self.window.grab()  # the page asks for the cover once it is drawn
        self.window.covers.pool.waitForDone()
        self.settle()
        self.assertFalse(self.window.covers.found[rows["Blue Novel"].key, 386].isNull())

    def test_a_game_linked_on_another_device_stays_on_the_list(self):
        other = Device(self.base, "deck", "Green Novel", "green.exe")
        other.save("1.sav", b"green")
        code, text = other.run("link", "green", "--folder", other.source, "--apply")
        self.assertEqual(code, 0, text)
        sync(other, self.device)
        self.open()
        self.press("Games", "Green Novel, Not on this device")
        self.assertRegex(self.text(), "Its saves are entrusted on .+, so the game stays on your list")
        self.press("Uninstall or remove")
        self.assertFalse(self.choices()[0].isEnabled())
        self.assertFalse(self.buttons()["Continue"].isEnabled())
        key = next(row.key for row in self.window.overview.rows if row.name == "Green Novel")
        with self.assertRaisesRegex(backend.linking.LinkError, "stays on your list"):
            self.window.backend.remove_game(key)

    def test_get_a_game_from_another_device(self):
        other = Device(self.base, "deck", "Green Novel", "green.exe")
        other.save("1.sav", b"green")
        code, text = other.run("link", "green", "--folder", other.source, "--apply")
        self.assertEqual(code, 0, text)
        sync(other, self.device)
        transfer = self.device.base / "Shiroha-chan transfer"
        (transfer / ".stfolder").mkdir(parents=True)
        backend.Settings(self.device.state).transfer = transfer
        self.open()
        self.press("Games", "Green Novel, Not on this device")
        get = next(name for name in self.buttons() if name.startswith("Get it from "))
        installer = next(name for name in self.buttons() if name.startswith("Get its installer from "))
        self.press(installer)
        self.assertIn("If it doesn’t know one, you choose it on that device.", self.text())
        self.press("Cancel", "Games", "Green Novel, Not on this device", get)
        self.assertIn("through the transfer folder", self.text())
        self.press("Ask for it")
        self.assertIn("It arrives under Needs attention", self.text())
        request, = backend.resend.requests(transfer)
        self.assertEqual((request["mode"], request["title"]), ("get", "Green Novel"))
        self.press("Got it", "Games", "Green Novel, Not on this device")
        self.assertIn("Asked for it", self.text())
        self.assertIn("hasn’t seen it yet", self.text())
        # The other device says how far it is. The page follows it by itself.
        backend.resend._tell(transfer, request, request["to"], backend.resend.PACKING, 50, 100)
        self.window.looked = 0
        self.window.follow()
        self.settle()
        self.assertIn("is copying it into the transfer folder: 50%", self.text())
        backend.resend._tell(transfer, request, request["to"], backend.resend.WAITING, text="Close the game.")
        self.window.looked = 0
        self.window.follow()
        self.settle()
        self.assertIn("got it, but has to wait: Close the game.", self.text())
        self.press("Withdraw the request")
        self.assertEqual(backend.resend.requests(transfer), [])
        self.assertTrue(any(name.startswith("Get it from ") for name in self.buttons()))

    def test_status_of_a_game_with_steam_cloud(self):
        self.open()
        for switched, status in ((0, "Synced by Steam"), (100, "Not entrusted yet")):
            row = backend.Row("Cloud Novel", backend.NOT_LINKED, cloud=True, switched=switched)
            self.window.overview = dataclasses.replace(self.window.overview, rows=(row,))
            self.window.show_games()
            self.assertIn("Cloud Novel, " + status, self.buttons())

    def test_a_game_from_steam_can_only_leave_the_list(self):
        self.from_steam(WITHOUT)
        self.device.save("1.sav", b"one")
        self.open()
        self.press("Games", "Blue Novel, Not entrusted yet", "Uninstall or remove")
        self.assertEqual([choice.text() for choice in self.choices()], ["Take this game off your list"])
        self.assertTrue(self.choices()[0].isChecked())
        self.press("Continue", "Take it off your list")
        self.assertIn("The game is off your list.", self.text())

    def test_warning_about_steam_cloud(self):
        self.from_steam(WITH)
        self.device.save("1.sav", b"one")
        self.open()
        self.press("Games", "Blue Novel, Synced by Steam", "Entrust the saves to Shiroha-chan", "Use this folder")
        self.assertIn("This game uses Steam Cloud. Steam syncs: Documents/Maker", self.text())
        self.press("Cancel")
        self.assertFalse(links.is_link(self.device.source))
        self.press("Games", "Blue Novel, Synced by Steam", "Entrust the saves to Shiroha-chan", "Use this folder")
        self.press("Entrust the saves to Shiroha-chan")  # below the warning
        self.assertTrue(links.is_link(self.device.source))

    def test_steam_cloud_that_shows_up_late(self):
        self.from_steam(WITHOUT)
        self.device.save("1.sav", b"one")
        self.open()
        self.press("Games", "Blue Novel, Not entrusted yet", "Entrust the saves to Shiroha-chan", "Use this folder")
        shards(self.base, {100: WITH})
        self.press("Entrust the saves to Shiroha-chan")  # no warning was shown
        self.assertIn("This game uses Steam Cloud", self.text())
        self.assertFalse(links.is_link(self.device.source))

    def test_offer_for_a_game_with_steam_cloud(self):
        other = Device(self.base, "deck")
        other.use(dataclasses.replace(other.game, from_steam=True, app_id=100, steam=self.base))
        other.save("1.sav", b"other")
        shards(self.base, {100: WITHOUT})
        code, text = other.run("link", "blue", "--folder", other.source, "--apply")
        self.assertEqual(code, 0, text)
        sync(other, self.device)
        self.from_steam(WITH)
        self.device.save("1.sav", b"mine")
        self.open()
        self.press("Look at it")
        self.assertIn("This game uses Steam Cloud", self.text())
        self.press("Use these saves: Saves already entrusted to Shiroha-chan")
        self.assertIn("This game uses Steam Cloud", self.text())
        self.press("Use the entrusted saves")
        self.assertEqual(self.device.seen(), {"1.sav": b"other"})

    def wait(self, text):
        end = time.monotonic() + 15
        while text not in self.text() + "\n".join(self.buttons()):
            self.assertLess(time.monotonic(), end, self.text())
            self.app.processEvents(QtCore.QEventLoop.AllEvents, 50)

    def test_goes_on_once_all_saves_are_here(self):
        self.other_device(b"other")
        self.device.save("1.sav", b"mine")
        self.open()
        self.arriving = "Syncthing is still receiving 2 files of this game."
        self.press("Look at it")
        self.assertIn("still receiving 2 files", self.text())
        self.assertEqual(sorted(self.buttons()), ["Back", "Cancel"])
        self.arriving = "Syncthing is still receiving 1 file of this game."
        self.wait("still receiving 1 file")
        self.arriving = ""
        self.wait("Which ones do you want to use?")

        self.press("Use these saves: Saves already entrusted to Shiroha-chan")
        self.arriving = "More came."  # between looking and confirming
        self.press("Use the entrusted saves")
        self.assertIn("More came.", self.text())
        self.assertEqual(self.device.seen(), {"1.sav": b"mine"})

    def test_waiting_stops_if_the_user_goes_elsewhere(self):
        self.other_device(b"other")
        self.device.save("1.sav", b"mine")
        self.open()
        self.arriving = "Still receiving."
        with mock.patch.object(window, "NEWS", 10):
            self.press("Look at it", "Games")
            self.arriving = ""
            end = time.monotonic() + 0.5
            while time.monotonic() < end:
                self.app.processEvents(QtCore.QEventLoop.AllEvents, 50)
        self.assertIn("Blue Novel, Not entrusted yet", self.buttons())

    def test_list_follows_another_device(self):
        """The question goes away by itself, as it should have on the real devices."""
        deck = Device(self.base, "deck")
        deck.save("1.sav", b"deck")
        store, settings = backend.attention.Store(deck.state), backend.Settings(deck.state)
        journal = backend.linking.Journal(deck.state)
        store.set("Blue Novel", "Its saves were found.", deck.source)
        backend.attention.publish(settings, journal, store, deck.games)
        sync(deck, self.device)
        self.open()
        self.press("Entrust the saves to Shiroha-chan", "Send the answer", "Got it")
        self.assertIn("Waiting for", self.text())
        self.assertEqual(deck.run("link", "blue", "--apply")[0], 0)  # done there by hand
        sync(deck, self.device)
        self.wait("can be used here too.")
        self.assertNotIn("Waiting for", self.text())
        self.assertIn("Look at it", self.buttons())

    def test_use_the_synced_saves(self):
        self.other_device(b"other")
        self.device.save("1.sav", b"mine")
        self.open()
        self.press("Look at it", "Use these saves: Saves already entrusted to Shiroha-chan", "Use the entrusted saves")
        self.assertEqual(self.device.seen(), {"1.sav": b"other"})

    def test_missing_folder_is_asked_about(self):
        self.other_device(b"other")
        self.open()
        self.press("Look at it")
        self.assertIn("doesn’t exist here yet", self.text())
        self.assertNotIn("--create", self.text())
        with mock.patch.object(QtWidgets.QFileDialog, "getExistingDirectory", return_value="") as ask:
            self.press("Browse")  # starts at the nearest folder above the suggested one
        self.assertFalse(self.device.source.exists())
        self.assertEqual(Path(ask.call_args[0][2]), next(
            p for p in self.device.source.parents if p.is_dir()))
        self.press("Yes, create this folder", "Use the entrusted saves")
        self.assertEqual(self.device.seen(), {"1.sav": b"other"})

    def link(self):
        self.device.save("1.sav", b"one")
        self.device.save("2.sav", b"two")
        code, text = self.device.run("link", "blue", "--folder", self.device.source, "--apply")
        self.assertEqual(code, 0, text)
        self.target = self.device.vnsaves / "Blue Novel"

    def test_storage(self):
        def delete(text):  # the first button with this text: Delete is the one of the newest item
            [b for b in self.window.findChildren(QtWidgets.QPushButton) if b.text() == text][0].click()
            self.settle()

        self.link()
        self.open()
        self.press("Storage")
        self.assertIn("Save backups\n6 bytes", self.text())  # of all games
        self.assertIn("Game files: 6 bytes · Entrusted saves: 6 bytes · Save backups: 6 bytes", self.text())
        self.assertNotIn("Shiroha-chan notes", self.text())
        self.press("Delete…")
        self.assertIn("Entrusted saves", self.text())
        self.assertIn("They’re never deleted here", self.text())
        self.assertIn("Save backups: 6 bytes", self.text())
        self.assertIn("1 item. Made before your saves are entrusted", self.text())
        self.assertIn("This device’s saves from before they were entrusted.", self.text())
        self.window.findChild(QtWidgets.QCheckBox).setChecked(False)
        delete("Delete these…")  # older than a week: nothing
        self.assertIn("Nothing of this kind is older than that.", self.text())
        self.press("Got it")
        self.assertIn("1 item. Made before your saves are entrusted", self.text())  # back on the game's page
        delete("Delete…")
        self.assertIn("the last backup of all saves of Blue Novel", self.text())
        self.assertIn("put back from the", self.text())
        self.press("Cancel")
        self.window.findChild(QtWidgets.QCheckBox).setChecked(True)
        delete("Delete all…")
        self.assertIn("can’t be undone", self.text())
        self.press("Delete for good", "Got it")
        self.assertNotIn("Save backups", self.text())
        self.assertIn("Entrusted saves", self.text())
        self.assertEqual(self.device.seen(), {"1.sav": b"one", "2.sav": b"two"})
        self.press("Back")
        self.assertNotIn("Save backups", self.text())

    def test_uninstall(self):
        self.link()
        folder = self.device.game.folder
        (folder / "blue.exe").write_bytes(b"exe")
        self.open()
        self.window.backend.state = None  # like the real app: its usual folder
        for module in (backend, settings):  # settings: for the lock
            stay = mock.patch.object(module, "state_folder", return_value=self.device.state)
            stay.start()
            self.addCleanup(stay.stop)
        remove = mock.patch.object(self.window.backend.changes, "remove")
        removed = remove.start()
        self.addCleanup(remove.stop)
        can = mock.patch.object(self.window.backend.changes, "check_remove", return_value=False)
        can.start()
        self.addCleanup(can.stop)
        self.press("Games", "Blue Novel, Entrusted to Shiroha-chan", "Uninstall or remove")
        ticks = {tick.text(): tick for tick in self.window.findChildren(QtWidgets.QCheckBox)}
        self.assertEqual(sorted(ticks), ["Delete for good", "Delete the game’s folder"])
        self.assertTrue(all(tick.isChecked() for tick in ticks.values()))
        self.press("Cancel")
        self.assertIn("The saves are entrusted to Shiroha-chan", self.text())
        self.press("Uninstall or remove")
        ticks = {tick.text(): tick for tick in self.window.findChildren(QtWidgets.QCheckBox)}
        ticks["Delete for good"].setChecked(False)
        self.press("Continue")
        self.assertIn("Remove the link at", self.text())
        self.assertIn("Move the game’s folder to the %s" % backend.deleting.bin_name(), self.text())
        self.press("Cancel")
        self.assertIn("The saves are entrusted to Shiroha-chan", self.text())
        self.press("Uninstall or remove", "Continue")
        self.assertIn("Delete the game’s folder", self.text())
        self.assertIn("It can’t be undone", self.text())
        self.press("Uninstall")
        self.assertIn("is removed from Steam when Steam restarts", self.text())
        self.assertFalse(folder.exists())
        self.assertEqual(sorted(p.name for p in self.target.iterdir()), ["1.sav", "2.sav"])
        removed.assert_called_once_with(self.device.game.app_id)
        with mock.patch.object(window.addgame.AddGame, "show_steam") as steam_page:
            self.press("Got it")
        steam_page.assert_called_once()

    def test_conflicts(self):
        self.link()
        (self.target / COPY).write_bytes(b"copy one")
        (self.target / COPY.replace("1.", "2.", 1)).write_bytes(b"copy two")
        self.open()
        self.press("Choose")
        self.assertIn("All 2 files at once", self.text())
        self.press("Use all that were set aside", "Use the ones set aside")
        self.assertEqual(self.device.seen(), {"1.sav": b"copy one", "2.sav": b"copy two"})
        self.press("Got it")
        self.assertIn("I have no questions for you right now.", self.text())

    def test_send_this_build(self):
        with mock.patch.object(backend.startup, "state", return_value=backend.startup.OFF):
            self.open()
            self.press("Settings")
            self.assertIn("Not sent yet.", self.text())
            self.press("Send this version")
            found = self.device.vnsaves / notes.NOTES_FOLDER
            self.assertEqual(list(found.glob("*.pyz")), [])
            self.press("Send this version")
            self.assertEqual(len(list(found.glob("*.pyz"))), 1)
            self.press("Got it", "Settings")
            self.assertIn("This version was sent on %s" % formats.full(time.time())[:6], self.text())
            self.assertIn("Send again", self.buttons())

    def test_install_a_build(self):
        offer = backend.builds.Offer(Path("x"), "a" * 64, "pc", 1000000, "9.8.7")
        with mock.patch.object(backend.builds, "offer", return_value=offer), \
                mock.patch.object(backend.builds, "install") as install:
            self.open()
            self.assertIn("New version of Shiroha-chan", self.text())
            self.press("Update")
            self.assertIn("version 9.8.7 from pc arrived complete", self.text())
            install.assert_not_called()
            self.press("Update")
            install.assert_called_once_with(offer, self.device.state)
            self.assertIn("close it, then open Shiroha-chan again", self.text())

    def test_offer_to_send_this_version(self):
        self.device.vnsaves.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(backend.builds, "behind", side_effect=lambda settings: [] if settings.not_sending else ["deck"]):
            self.open()
            self.assertIn("Send this version of the app to deck", self.text())
            self.assertIn("Send this version", self.buttons())
            self.press("Don’t send it")
            self.assertNotIn("Send this version of the app to deck", self.text())
            self.press("Settings")
            self.assertIn("Version of the app", self.text())

    def test_restore(self):
        self.link()
        old = self.device.vnsaves / ".stversions/Blue Novel/1~20261201-100000.sav"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"older")
        self.open()
        self.press("Games", "Blue Novel, Entrusted to Shiroha-chan", "Restore an older save")
        self.assertIn("Before the sync on %s" % formats.full(time.mktime((2026, 12, 1, 10, 0, 0, 0, 0, -1))) + "", self.text())
        self.press("Restore this")
        self.assertEqual(self.device.seen()["1.sav"], b"one")
        self.press("Restore this save")
        self.assertEqual(self.device.seen(), {"1.sav": b"older", "2.sav": b"two"})

    def test_save_files_are_listed(self):
        self.link()
        (self.target / "sub").mkdir()
        for name, content, when in (("1.sav", b"one", 1000000), ("sub/3.sav", b"x", 3000000),
                                    (".syncthing.4.sav.tmp", b"x", 4000000), ("2.sav", b"two", 2000000)):
            (self.target / name).write_bytes(content)
            os.utime(self.target / name, (when, when))
        self.open()
        before = self.device.everything()
        self.press("Games", "Blue Novel, Entrusted to Shiroha-chan")
        order = [self.text().index(name) for name in ("sub/3.sav", "2.sav", "1.sav")]
        self.assertEqual(order, sorted(order))
        self.assertIn("2.sav\n%s" % formats.when(2000000),
                      self.text())
        self.assertNotIn(".syncthing", self.text())
        self.assertIn("Restore an older save", self.buttons())
        self.assertEqual(self.device.everything(), before)

        with mock.patch.object(backend.history, "listing", side_effect=LinkError("There is a link.")):
            self.press("Games", "Blue Novel, Entrusted to Shiroha-chan")
        self.assertIn("There is a link.", self.text())
        self.assertIn("Restore an older save", self.buttons())  # still possible

    def test_many_files_with_long_names(self):
        self.link()
        for number in range(230):
            (self.target / ("とても長い名前" * 12 + "%d.sav" % number)).write_bytes(b"x")
        self.open()
        self.press("Games", "Blue Novel, Entrusted to Shiroha-chan")
        self.assertEqual(self.text().count(".sav"), 200)
        self.press("Show all 232 files")
        self.assertEqual(self.text().count(".sav"), 232)
        self.assertNotIn("Show all 232 files", self.buttons())
        self.assertLessEqual(self.window.area.widget().minimumSizeHint().width(),
                             self.window.area.viewport().width())

    def test_devices(self):
        self.open()
        self.press("Devices")
        self.assertIn("Off.", self.text())

    def syncthing(self):
        """Use a fake Syncthing. Returns it."""
        fake = FakeSyncthing(self.base)
        self.addCleanup(fake.stop)
        config = self.base / "syncthing.xml"
        config.write_text(
            "<configuration><gui tls='false'><address>127.0.0.1:%d</address><apikey>%s</apikey>"
            "</gui></configuration>" % (fake.server.server_port, KEY), encoding="utf-8")
        self.window.backend._connect = lambda: syncthing.Client(config)
        return fake

    def not_set_up(self, preview=False):
        (self.device.state / "settings.json").unlink()
        backend.Settings(self.device.state).first_run_done = True  # test_firstrun.py has the first run
        self.open(preview)
        return self.syncthing()

    def test_set_up_vnsaves(self):
        fake, place = self.not_set_up(), self.base / "drive/Shiroha-chan saves"
        old = list(fake.folders)
        with mock.patch.object(QtWidgets.QFileDialog, "getExistingDirectory",
                               return_value=str(self.base / "drive")):
            self.press("Set it up", "Choose another place")
        self.assertIn("Shiroha-chan saves", self.text())
        self.press("steamdeck, No", "Continue")
        self.assertIn("Sync it with steamdeck", self.text())
        self.assertEqual(fake.writes(), [])
        self.assertFalse(place.exists())

        self.press("Create the Shiroha-chan saves folder")
        self.assertIn("The Shiroha-chan saves folder is ready", self.text())
        self.assertEqual([f for f in fake.folders if f["id"] != "shiroha-chan-saves"], old)
        mine = fake.folders[-1]
        self.assertEqual((mine["path"], mine["versioning"]["type"]), (str(place), "staggered"))
        self.assertEqual(len(mine["devices"]), 2)
        note = json.loads(next((place / notes.NOTES_FOLDER).glob("*.json")).read_text("utf-8"))
        self.assertIs(note["device"]["keeps_versions"], True)
        self.assertNotIn(KEY, json.dumps(note))

        self.press("Got it", "Devices")
        self.assertIn("3 changes still to send", self.text())
        self.assertIn("only this device keeps old versions", self.text())

        # The other device tells that it keeps them too.
        other = {"format": 1, "games": [], "device": {
            "id": "x", "name": "deck", "syncthing": "DECK-ID", "keeps_versions": True}}
        (place / notes.NOTES_FOLDER / "x.json").write_text(json.dumps(other), encoding="utf-8")
        self.press("Devices")
        self.assertNotIn("As far as the app knows", self.text())

        self.press("Stop keeping old versions…")
        self.assertIn("only steamdeck keeps old versions", self.text())
        self.assertIn("already has stay", self.text())
        self.press("Save the changes")
        self.assertEqual(fake.folders[-1]["versioning"]["type"], "")
        self.assertEqual(len(fake.folders[-1]["devices"]), 2)

    def test_setup_in_preview_and_without_devices(self):
        fake = self.not_set_up(preview=True)
        before = self.device.everything()
        with mock.patch.object(backend.Backend, "suggested_place",
                               return_value=self.base / "VNSaves"):
            self.press("Set it up", "Keep old versions, Yes", "Continue")
        self.assertIn("the saves stay on this device", self.text())
        self.assertIn("none of your devices keeps old versions", self.text())
        self.assertFalse(self.buttons()["Create the Shiroha-chan saves folder (not in preview)"].isEnabled())
        with self.assertRaises(LinkError):
            self.window.backend.do(None)
        self.assertEqual(fake.writes(), [])
        self.assertEqual(self.device.everything(), before)

    def test_share_later_and_use_an_existing_folder(self):
        fake = self.not_set_up()
        fake.devices.append({"deviceID": "PHONE-ID", "name": "My iPhone"})
        fake.folders.append({
            "id": "shiroha-chan-saves", "path": str(self.device.vnsaves), "maxConflicts": -1,
            "versioning": {"type": "", "params": {}}, "devices": [{"deviceID": "OWN-ID"}]})
        self.press("Set it up")
        self.assertIn("that Syncthing already has", self.text())
        self.press("Save the changes", "Got it")
        self.assertEqual(fake.writes(), [])
        self.press("Devices")
        self.window.propose(lambda: self.window.backend.setup(share=["My iPhone"]))
        self.settle()
        self.assertIn("while its Syncthing app is open", self.text())
        self.press("Save the changes")
        self.assertEqual(fake.folders[-1]["versioning"]["type"], "")  # not switched on by the way
        self.assertEqual(len(fake.folders[-1]["devices"]), 2)

    def test_set_up_sending_games(self):
        self.open()
        fake = self.syncthing()
        fake.devices.append({"deviceID": "PHONE-ID", "name": "My iPhone"})
        fake.replies["/rest/db/completion?folder=shiroha-chan-saves&device=PHONE-ID"] = {
            "needItems": 0, "needDeletes": 0}
        fake.folders.append({
            "id": "shiroha-chan-saves", "path": str(self.device.vnsaves), "maxConflicts": -1,
            "versioning": {"type": "staggered", "params": {"maxAge": "0"}},
            "devices": [{"deviceID": "OWN-ID"}, {"deviceID": "DECK-ID"}, {"deviceID": "PHONE-ID"}]})
        saves, place = copy.deepcopy(fake.folders), self.device.vnsaves.parent / "Shiroha-chan transfer"
        self.press("Devices")
        self.assertIn("Not set up on this device yet", self.text())
        self.press("Set up sending games")
        self.assertIn(str(place.name), self.text())
        self.assertIn("steamdeck, Yes", self.buttons())  # not the phone, because of the size
        self.assertIn("My iPhone, No", self.buttons())
        self.press("Continue")
        self.assertIn("Sync it with steamdeck", self.text())
        self.assertEqual(fake.writes(), [])
        self.press("Create the transfer folder")
        self.assertIn("The transfer folder is ready", self.text())
        self.assertEqual(fake.folders[:-1], saves)
        self.assertEqual(fake.folders[-1]["devices"], [{"deviceID": "OWN-ID"}, {"deviceID": "DECK-ID"}])
        self.assertTrue(place.is_dir())

        self.press("Got it", "Devices")
        self.assertIn("Games go through", self.text())
        self.assertIn("Gets games.", self.text())
        self.assertIn("Doesn’t get games.", self.text())
        self.press("Choose what it gets")
        self.assertIn("It gets them already.", self.text())  # the saves
        self.assertFalse(self.buttons()["Continue"].isEnabled())
        self.press("It gets them, No", "Continue")
        self.assertIn("Games are large", self.text())
        self.press("Save the changes", "Got it", "Devices")
        self.assertNotIn("Doesn’t get games.", self.text())
        self.assertEqual(len(fake.folders[-1]["devices"]), 3)
        self.assertEqual(fake.folders[:-1], saves)

    def test_set_up_sending_games_in_preview(self):
        self.open(preview=True)
        fake = self.syncthing()
        self.press("Devices", "Set up sending games")
        self.assertIn("steamdeck, No", self.buttons())  # it does not get the saves either
        self.press("Continue")
        self.assertIn("no games can be sent yet", self.text())
        self.assertFalse(self.buttons()["Create the transfer folder (not in preview)"].isEnabled())
        self.assertEqual(fake.writes(), [])
        self.assertFalse((self.device.vnsaves.parent / "Shiroha-chan transfer").exists())

    def test_answer_for_another_device(self):
        deck = Device(self.base, "deck")
        deck.save("1.sav", b"deck")
        store = backend.attention.Store(deck.state)
        store.set("Blue Novel", "isn’t sure which folder holds the saves", folders=[
            (deck.source, "game folder, %s (1 file)" % ("long/" * 40))])
        backend.attention.publish(backend.Settings(deck.state), backend.linking.Journal(deck.state),
                                  store, deck.games)
        sync(deck, self.device)
        self.open()
        self.assertLessEqual(self.window.area.widget().minimumSizeHint().width(),
                             self.window.area.viewport().width())
        long_name = next(name for name in self.buttons() if name.startswith("Use game folder"))
        self.press(long_name)
        self.assertIn("long/" * 40, self.text())
        self.press("Send the answer", "Got it")
        self.assertIn("Your answer: Use game folder", self.text())
        self.press("Withdraw my answer")
        self.assertIn(long_name, self.buttons())

    def test_compare_for_another_device(self):
        deck = Device(self.base, "deck")
        deck.save("deck only.sav", b"deck")
        self.link()
        sync(self.device, deck)
        backend.attention.publish(backend.Settings(deck.state), backend.linking.Journal(deck.state),
                                  backend.attention.Store(deck.state), deck.games)
        sync(deck, self.device)
        self.open()
        self.press("Compare the saves")
        self.assertRegex(self.text(), "Its own saves\n1 file, newest .+\ndeck only.sav\n")
        self.assertIn("Saves already entrusted to Shiroha-chan", self.text())
        self.assertLessEqual(self.window.area.widget().minimumSizeHint().width(),
                             self.window.area.viewport().width())
        self.press("Use these saves: Its own saves",
                   "Send the answer", "Got it")
        self.assertIn("Your answer: Use its own saves", self.text())

    def test_drive_is_missing(self):
        self.device.vnsaves.rename(self.base / "elsewhere")
        self.open()
        self.assertIn("Is the drive connected?", self.text())
        self.assertNotIn("Set it up", self.buttons())

    def test_errors_are_shown(self):
        self.open()
        for error, expected in ((LinkError("It broke."), "It broke."),
                                (KeyError("x"), "Something unexpected went wrong (KeyError)")):
            with contextlib.redirect_stderr(io.StringIO()):
                self.window.propose(mock.Mock(side_effect=error))
                self.settle()
            self.assertIn(expected, self.text())
            self.press("Got it")  # and the window still works

    def test_news_arrives_by_itself(self):
        self.link()
        self.open()
        (self.target / COPY).write_bytes(b"copy")
        self.window.look_for_news()
        self.settle()
        self.assertIn("A save has two versions, made before your devices could sync. Choose which one to keep.",
                      self.text())

        self.press("Choose")  # a page in the middle of something stays
        (self.target / COPY).unlink()
        self.window.look_for_news()
        self.settle()
        self.assertIn("Use the one set aside", self.buttons())

    def test_the_files_of_an_open_page_stay_right(self):
        for number in range(30):
            self.device.save("%02d.sav" % number, b"x")
        self.link()
        self.open()
        self.press("Games", "Blue Novel, Entrusted to Shiroha-chan")
        bar = self.window.area.verticalScrollBar()
        bar.setValue(200)
        def button_of(file):
            return next(b for b in self.window.page.findChildren(QtWidgets.QPushButton)
                        if b.accessibleName() == "Don’t sync: " + file)

        button_of("05.sav").setFocus()
        page = self.window.page
        self.window.quick_look()
        self.settle()
        self.assertIs(self.window.page, page)  # nothing changed, so nothing is drawn again

        old = self.target.parent / ".stversions/Blue Novel"  # what Syncthing does if another device deletes a save
        old.mkdir(parents=True)
        (self.target / "07.sav").rename(old / "07~20261220-120000.sav")
        (self.target / "new.sav").write_bytes(b"new")
        place = bar.value()
        with mock.patch.object(QtWidgets.QApplication, "mouseButtons", return_value=QtCore.Qt.LeftButton):
            self.window.quick_look()
            self.settle()
        self.assertIs(self.window.page, page)  # not under the finger of the user
        self.window.quick_look()
        self.settle()
        self.app.processEvents()
        lines = self.text().splitlines()
        self.assertNotIn("07.sav", lines)
        self.assertIn("new.sav", lines)
        self.assertNotIn("stversions", self.text())
        self.assertEqual((bar.value(), self.window.focusWidget()), (place, button_of("05.sav")))

        with mock.patch.object(self.window.backend, "files", return_value=backend.Files(problem="Gone.")):
            self.window.quick_look()
            self.settle()
        self.assertIn("new.sav", self.text())
        self.press("Take the saves back from Shiroha-chan…")
        (self.target / "new.sav").unlink()
        self.window.quick_look()
        self.settle()
        self.assertIn("This will happen", self.text())  # another page stays

    def test_long_names_fit(self):
        name = "とても長い題名の小説 " * 8 + "AVeryLongTitleWithoutAnySpaces" * 4
        self.device.use(dataclasses.replace(self.device.game, name=name))
        self.device.save("1.sav", b"one")
        self.open()
        room = self.window.area.viewport().width()
        for step in ("Games", name + ", Not entrusted yet", "Entrust the saves to Shiroha-chan", "Use this folder"):
            self.press(step)
            self.assertLessEqual(self.window.area.widget().minimumSizeHint().width(), room, step)

    def test_targets_are_big_enough_for_touch(self):
        self.device.save("1.sav", b"one")
        self.open()
        self.press("Games")
        for made in list(self.buttons().values()) + list(self.window.nav.values()):
            self.assertGreaterEqual(made.height(), 56, made.text())


class MoveTest(WindowTest):
    """The page for folders that were synced by hand before."""

    def setUp(self):
        super().setUp()
        self.client = test_migrate.Client("pc", self.device.vnsaves)
        syncthing.connect.side_effect = lambda: self.client
        self.device.save("1.sav", b"one")
        self.client.add("old", self.device.source, "By hand")
        self.client.add("photos", self.base / "photos")

    def test_move(self):
        self.open()
        self.press("Games", "More", "Move older Syncthing folders")
        self.assertIn("Syncthing folder “By hand”", self.text())
        self.assertIn("1 other Syncthing folder holds no saves", self.text())
        self.press("Move it")
        self.assertIn("1.  Pause the Syncthing folder", self.text())
        self.assertEqual(self.client.writes, [])
        self.press("Cancel", "Games", "More", "Move older Syncthing folders", "Move it", "Entrust the saves to Shiroha-chan")
        self.assertIn("The saves are entrusted to Shiroha-chan, and the old folder is paused", self.text())
        self.assertTrue(links.is_link(self.device.source))
        self.press("Got it", "Games", "More", "Move older Syncthing folders")
        self.assertIn("No older folder was found", self.text())

    def test_reason_and_preview(self):
        self.open(preview=True)
        self.press("Games", "More", "Move older Syncthing folders", "Move it")
        self.assertFalse(self.buttons()["Entrust the saves to Shiroha-chan (not in preview)"].isEnabled())
        self.client.connected = False
        self.press("Cancel", "Games", "More", "Move older Syncthing folders", "Move it")
        self.assertIn("deck isn’t connected", self.text())
        self.assertNotIn("Entrust the saves to Shiroha-chan", self.buttons())
        self.assertEqual(self.client.writes, [])


class LeaveOutTest(WindowTest):
    """The buttons for files that are left out of syncing."""

    def setUp(self):
        super().setUp()
        self.net, self.pc = test_unsynced.Net(), self.device
        self.pc.save("1020.sav", b"save")
        self.pc.save("1020.png", b"picture")
        self.pc.save("window.ini", b"old")
        self.node = test_unsynced.Node(self.net, "AAAAAAA", self.pc.vnsaves)
        syncthing.connect.side_effect = lambda: self.node
        linking.link(self.pc.game, self.pc.source, self.pc.vnsaves, linking.Journal(self.pc.state), [])
        self.file = self.pc.vnsaves / "Blue Novel/window.ini"

    def find(self, name):
        page = self.window.area.widget()
        return [b for b in page.findChildren(QtWidgets.QPushButton) if b.accessibleName() == name]

    def click(self, name):
        found = self.find(name)
        self.assertEqual(len(found), 1, name)
        found[0].click()
        self.settle()

    def show(self, preview=False):
        self.open(preview)
        self.press("Games", "Blue Novel, Entrusted to Shiroha-chan")

    def test_leave_out_and_sync_again(self):
        self.show()
        self.assertNotIn("No longer synced", self.text())
        self.click("Don’t sync: window.ini")
        self.assertIn("Nothing is deleted", self.text())
        self.assertNotIn("looks like a save", self.text())
        self.assertEqual(self.node.lines, [])
        self.press("Don’t sync it")
        self.assertIn("No longer synced: window.ini", self.text())
        self.assertEqual(self.node.lines, ["/Blue Novel/window.ini"])
        self.assertEqual(self.file.read_bytes(), b"old")

        self.press("Got it")  # back to the same game
        self.assertIn("Not synced. Each device keeps its own", self.text())
        self.assertEqual(self.find("Don’t sync: window.ini"), [])
        self.click("Sync again: window.ini")
        self.press("Sync it again")
        self.assertIn("window.ini is synced again", self.text())
        self.assertEqual(self.node.lines, [])
        self.assertEqual(self.file.read_bytes(), b"old")
        self.press("Got it")
        self.assertNotIn("No longer synced", self.text())

    def test_save_and_picture(self):
        self.show()
        self.click("Don’t sync: 1020.sav")
        self.assertIn("1020.png belongs together with 1020.sav", self.text())
        self.press("Only 1020.sav")
        self.assertIn("1020.sav looks like a save", self.text())
        self.press("Cancel")
        self.click("Don’t sync: 1020.sav")
        self.press("Both files", "Don’t sync them")
        self.assertEqual(sorted(self.node.lines), ["/Blue Novel/1020.png", "/Blue Novel/1020.sav"])

    def test_different_versions(self):
        deck = Device(self.base, "deck")
        test_unsynced.Node(self.net, "BBBBBBB", deck.vnsaves)
        self.show()
        self.click("Don’t sync: window.ini")
        self.press("Don’t sync it")
        settings = backend.Settings(deck.state)
        left_out = backend.unsynced.Unsynced(settings, linking.Journal(deck.state))

        def deck_helper():
            self.net.exchange()
            left_out.apply(lambda: self.net.nodes[1], deck.games, [])
            backend.attention.publish(settings, linking.Journal(deck.state),
                                      backend.attention.Store(deck.state), deck.games)
            self.net.exchange()

        other = deck.vnsaves / "Blue Novel/window.ini"
        deck_helper()
        other.write_bytes(b"deck's")
        deck_helper()
        self.press("Got it")
        self.click("Sync again: window.ini")
        self.assertIn("different versions of window.ini", self.text())
        name = next(b for b in self.buttons() if "’s version (" in b and not b.startswith("This"))
        self.press(name, "Sync it again")
        self.assertIn("finishes this by itself", self.text())
        self.assertEqual(self.file.read_bytes(), b"old")
        self.press("Got it")
        self.assertIn("Waiting to be synced again", self.text())
        deck_helper()
        self.window.backend.unsynced.apply(lambda: self.node, self.pc.games, [])
        self.net.exchange()
        self.assertEqual((self.file.read_bytes(), other.read_bytes()), (b"deck's", b"deck's"))
        self.assertEqual(self.net.conflicts, [])

    def test_syncthing_is_off(self):
        self.node.refuse = True
        self.show()
        self.click("Don’t sync: window.ini")
        self.press("Don’t sync it")
        self.assertIn("Syncthing doesn’t answer", self.text())
        self.node.refuse = False
        self.assertEqual(self.window.backend.unsynced.read(), {})  # nothing is left half done

    def test_preview(self):
        self.show(preview=True)
        before = self.pc.everything()
        self.click("Don’t sync: window.ini")
        self.assertFalse(self.buttons()["Don’t sync it (not in preview)"].isEnabled())
        self.assertEqual(self.pc.everything(), before)


class SendingTest(WindowTest):
    """A game goes from the PC to the Deck, with a progress bar on both."""

    def setUp(self):
        super().setUp()
        self.pc = self.device
        folder = self.pc.game.folder
        (folder / "blue.exe").write_bytes(b"exe" * 1000)
        (folder / "voice.arc").write_bytes(b"voice" * 1000)
        self.pc.save("1.sav", b"one")  # in savedata, which looks like saves
        self.pc_transfer = self.pc.base / "Shiroha-chan transfer"
        self.deck = Device(self.base, "deck", "Other Novel", "other.exe")
        self.deck_transfer = self.deck.base / "Shiroha-chan transfer"
        for device, place in ((self.pc, self.pc_transfer), (self.deck, self.deck_transfer)):
            (place / ".stfolder").mkdir(parents=True)
            backend.Settings(device.state).transfer = place
        (self.base / "userdata/1/config").mkdir(parents=True)
        (self.base / "steamapps/common").mkdir(parents=True)

    def fake(self):
        fake = self.syncthing()
        fake.folders.append({"id": "shiroha-chan-transfer", "path": str(self.pc_transfer),
                             "devices": [{"deviceID": "OWN-ID"}, {"deviceID": "DECK-ID"}]})
        fake.replies["/rest/db/completion?folder=shiroha-chan-transfer&device=DECK-ID"] = {
            "remoteState": "valid"}
        return fake

    def look_again(self):
        """As the window does by itself every few seconds. A first look may only find news."""
        for _ in range(2):
            self.window.looked = 0
            self.window.quick_look()
            self.settle()

    def test_a_paused_folder_on_the_devices_page(self):
        self.open()
        fake = self.fake()
        folder = {"id": "shiroha-chan-saves", "path": str(self.device.vnsaves), "versioning": {"type": "staggered"},
                  "devices": [{"deviceID": "OWN-ID"}, {"deviceID": "DECK-ID"}]}
        fake.folders.append(folder)
        done = "/rest/db/completion?folder=shiroha-chan-saves&device=DECK-ID"
        fake.replies[done] = {"needItems": 0, "needDeletes": 0}
        self.press("Devices")
        self.assertIn("Has all saves", self.text())
        fake.replies["/rest/db/status?folder=shiroha-chan-saves"] = {"state": "error", "error": "marker missing"}
        self.press("Devices")
        self.assertIn("marker missing", self.text())
        self.assertNotIn("Has all saves", self.text())
        folder["paused"] = True
        del fake.replies[done]  # Syncthing answers with an error then
        self.press("Devices")
        self.assertIn("is paused in Syncthing", self.text())
        self.assertIn("steamdeck", self.text())
        self.assertNotIn("Has all saves", self.text())

    def test_the_devices_page_follows_a_device_that_comes_back(self):
        self.open()
        fake = self.fake()
        both = [{"deviceID": "OWN-ID"}, {"deviceID": "DECK-ID"}]
        fake.folders[:] = [{"id": "shiroha-chan-saves", "path": str(self.device.vnsaves), "devices": both,
                            "versioning": {"type": "staggered"}},
                           {"id": "shiroha-chan-transfer", "path": str(self.base / "transfer"), "devices": both}]
        fake.replies["/rest/db/completion?folder=shiroha-chan-saves&device=DECK-ID"] = {"needItems": 0, "needDeletes": 0}
        links = {"connections": {"DECK-ID": {"connected": False}}}
        fake.replies["/rest/system/connections"] = links
        fake.replies["/rest/stats/device"] = {"DECK-ID": {"lastSeen": "2026-12-19T10:00:00Z"}}
        self.press("Devices")
        self.assertRegex(self.text(), r"Last seen: .*\. Looking for it\.")

        fake.devices[1]["paused"] = True
        self.look_again()
        self.assertIn("Last seen", self.text())
        self.assertNotIn("Looking for it", self.text())

        del fake.devices[1]["paused"]
        links["connections"]["DECK-ID"]["connected"] = True
        self.look_again()
        self.assertIn("Connected now", self.text())
        page = self.window.page
        fake.replies["/rest/stats/device"]["DECK-ID"]["lastSeen"] = "2026-12-19T10:00:09Z"
        self.look_again()
        self.assertIs(self.window.page, page)  # nothing new, so it isn't drawn again

    def test_room_for_saves(self):
        self.open()
        fake = self.fake()
        fake.folders[-1].update(versioning={"type": ""}, minDiskFree={"value": 1, "unit": "%"})
        self.press("Devices", "Keep room for saves")
        self.assertIn("so there’s always room for saves", self.text())
        self.press("Save the changes")
        self.assertEqual(fake.folders[-1]["minDiskFree"]["unit"], "GB")
        self.press("Devices")
        self.assertNotIn("Keep room for saves", self.buttons())

    def test_send_and_install(self):
        self.open()
        fake = self.fake()
        game_files = sorted(p for p in self.pc.game.folder.rglob("*"))
        self.press("Games", "Blue Novel, Not entrusted yet", "Send to devices")
        self.assertIn("This sends the installed game", self.text())
        self.assertIn("Goes to steamdeck", self.text())
        self.assertIn("These look like saves", self.text())
        maybe = next(name for name in self.buttons() if name.startswith("savedata (1 file, newest"))
        self.assertTrue(maybe.endswith("Send it too"))
        self.press(maybe)
        self.assertIn("savedata, Will be sent. Leave it out", self.buttons())
        self.press("savedata, Will be sent. Leave it out", "Send to devices")

        sent, = backend.packing.packages(self.pc_transfer)
        package = backend.packing.read(sent)
        self.assertEqual(sorted(name for name, _, _ in package.files), ["blue.exe", "voice.arc"])
        self.assertEqual(sorted(p for p in self.pc.game.folder.rglob("*")), game_files)
        self.assertIn("Games on their way", self.text())
        self.assertIn("The app can’t tell how far it is", self.text())  # Syncthing has no answer yet

        need = "/rest/db/remoteneed?folder=shiroha-chan-transfer&device=DECK-ID&page=1&perpage=500"
        fake.replies[need] = {"files": [{"name": sent.name + "\\game\\voice.arc", "size": 5000},
                                        {"name": "older/game/x", "size": 9}]}
        self.look_again()
        self.assertIn("Waits for steamdeck, which is off", self.text())
        self.assertIn("37%", self.text())
        self.assertNotIn("You can turn this device off", self.text())
        # Syncthing has not read all files yet, so it can't say that the other device misses them.
        fake.replies[need] = {"files": []}
        known = "/rest/db/browse?folder=shiroha-chan-transfer&prefix=" + urllib.parse.quote(sent.name, safe="")
        voice = {"name": "voice.arc", "type": "FILE_INFO_TYPE_FILE", "size": 5000}
        game = {"name": "game", "type": "FILE_INFO_TYPE_DIRECTORY", "children": [
            {"name": "blue.exe", "type": "FILE_INFO_TYPE_FILE", "size": 3}]}
        fake.replies[known] = [game, {"name": "package.json", "type": "FILE_INFO_TYPE_FILE", "size": 9}]
        self.look_again()
        self.assertIn("Syncthing on this device is still reading it (2 of 3 files)", self.text())
        self.assertNotIn("It’s safe on", self.text())
        self.assertNotIn("You can turn this device off", self.text())
        game["children"].append(voice)
        self.look_again()
        self.assertIn("It’s safe on steamdeck now.", self.text())
        self.assertIn("You can turn this device off", self.text())
        self.press("Got it", "Devices")
        self.assertIn("1 game on its way", self.text())
        self.look_again()
        page = self.window.page
        fake.replies["/rest/stats/device"] = {"DECK-ID": {"lastSeen": "2026-12-20T10:00:00Z"}}
        self.look_again()
        self.assertIs(self.window.page, page)  # only the time moved on, so it isn't drawn again
        self.window.close()

        # The Deck: first the files without their list, then the list, then all of it.
        arriving = self.deck_transfer / sent.name
        shutil.copytree(sent, arriving)
        (arriving / "package.json").rename(self.base / "list.json")
        (arriving / "game/voice.arc").unlink()
        self.device = self.deck
        self.open()
        self.assertIn("A game is arriving", self.text())
        self.assertIn("Its list of files hasn’t arrived yet", self.text())
        (self.base / "list.json").rename(arriving / "package.json")
        self.look_again()
        self.assertIn("Arriving from another device", self.text())
        self.assertIn("37%", self.text())
        self.assertEqual(self.window.nav["attention"].text(), "Needs attention")
        shutil.copy(sent / "game/voice.arc", arriving / "game")
        self.look_again()
        self.assertIn("Everything is here", self.text())
        self.assertEqual(self.window.nav["attention"].text(), "Needs attention (1)")

        before = self.deck.everything()
        windows = self.window.backend.changes.windows
        self.window.backend.changes.windows = False  # the Deck asks about the locale, like for a new game
        self.press("Install")
        self.assertIn("Should it start with a Japanese locale?", self.text())
        self.press("Japanese locale, No")
        self.assertIn("Japanese locale, Yes", self.buttons())
        self.press("Japanese locale, Yes", "Older graphics mode, No")
        self.assertIn("Older graphics mode, Yes", self.buttons())
        self.press("Older graphics mode, Yes")
        self.window.backend.changes.windows = windows
        self.press("Cancel", "Install")
        self.assertIn("Goes to", self.text())
        self.assertIn("This will happen", self.text())
        self.press("Entrust its saves to Shiroha-chan, Yes")
        self.assertIn("Entrust its saves to Shiroha-chan, No", self.buttons())
        self.assertEqual(self.deck.everything(), before)
        self.press("Install it")
        installed = self.base / "steamapps/common/Blue Novel"
        self.assertEqual((installed / "voice.arc").read_bytes(), b"voice" * 1000)
        self.assertFalse(arriving.exists())
        self.assertIn("Waiting for a restart of Steam", self.text())
        self.assertIn("Blue Novel", self.text())
        self.assertIn("Restart now", self.buttons())
        waiting, = self.window.backend.changes.read()["games"]
        self.assertFalse(waiting["sync"])
        self.press("Needs attention")
        self.assertIn("I have no questions for you right now.", self.text())

    def test_verify_and_repair(self):
        from shiroha import installing, resend
        pc_backend = backend.Backend(self.base, self.pc.state)
        pc_backend.library = steam.Library(self.base, [self.base], self.pc.games, [])
        sending = pc_backend.send_plan("Blue Novel")
        sent = pc_backend.send(sending)
        shutil.copytree(sent, self.deck_transfer / sent.name)
        self.device = self.deck  # the mock Steam is the Deck's now
        deck = backend.Backend(self.base, self.deck.state)
        result = deck.install_plan(self.deck_transfer / sent.name)
        self.assertEqual(result.plan.problems, [])
        deck.install(result)
        record = installing.Records(self.deck.state).installed()[-1]
        target = Path(record["target"])
        self.deck.use(steam.Game(record["app_id"], "Blue Novel", False, target, target / "blue.exe",
                                 "exe", None))
        self.device = self.deck
        self.open()
        self.press("Games", "Blue Novel, Not entrusted yet")
        self.assertIn("From another device", self.text())
        self.press("Verify files")
        self.assertIn("All files are as they were sent", self.text())
        self.press("Got it")
        (target / "voice.arc").write_bytes(b"x")
        self.press("Verify files")
        self.assertIn("1 of 2 files differs", self.text())
        self.assertIn("voice.arc (changed)", self.text())
        self.press("Repair 1 file")
        self.assertIn("Asked the other device for these files. They arrive under Needs", self.text())
        self.press("Got it")
        self.assertIn("for 1 file", self.text())

        # The PC sends it by itself, and Syncthing brings it over.
        shutil.copytree(self.deck_transfer / resend.ASKED, self.pc_transfer / resend.ASKED)
        request, = resend.for_me(self.pc_transfer, backend.Settings(self.pc.state).device_id,
                                 self.pc.state)
        again = resend.answer(request, self.pc_transfer, backend.Settings(self.pc.state).device_id,
                              self.pc.state, programs=[])
        shutil.rmtree(self.deck_transfer / resend.ASKED)
        shutil.copytree(self.pc_transfer / resend.ASKED, self.deck_transfer / resend.ASKED)
        shutil.copytree(again, self.deck_transfer / again.name)
        self.press("Needs attention")
        self.look_again()
        self.assertIn("Files for Blue Novel", self.text())
        self.assertEqual(self.window.nav["attention"].text(), "Needs attention (1)")
        self.press("Put them back")
        self.assertIn("Only files that were sent before are replaced", self.text())
        self.press("Put them back")
        self.assertIn("1 file was put back", self.text())
        self.assertEqual((target / "voice.arc").read_bytes(), b"voice" * 1000)
        self.assertFalse((self.deck_transfer / again.name).exists())

    def test_which_device_has_not_accepted(self):
        said = transfers._travel_text({"accepted": False, "name": "deck"}, 0, 1)
        self.assertEqual(said, "deck hasn’t accepted the transfer folder yet. Accept it in Syncthing there.")

    def test_ask_before_sending_again(self):
        self.open()
        if "settings" not in self.window.nav:
            self.skipTest("no settings page here")
        self.press("Settings")
        self.assertIn("This device sends them automatically", self.text())
        self.press("Ask me first")
        self.assertTrue(backend.Settings(self.pc.state).ask_before_sending_again)
        self.assertIn("This device asks you first", self.text())
        self.press("Send them automatically")
        self.assertFalse(backend.Settings(self.pc.state).ask_before_sending_again)

    def test_preview(self):
        self.open(preview=True)
        self.fake()
        self.press("Games", "Blue Novel, Not entrusted yet", "Send to devices")
        self.assertFalse(self.buttons()["Send to devices (not in preview)"].isEnabled())
        self.assertEqual(backend.packing.packages(self.pc_transfer), [])

    def test_stop(self):
        self.open()
        results, started = [], []

        def work(progress):
            started.append(True)
            end = time.monotonic() + 20
            while time.monotonic() < end:
                progress(1, 10)
                time.sleep(0.01)
            return "not stopped"

        self.window.run_copy("Copying", "A test.", work, results.append)
        while not started:
            self.app.processEvents(QtCore.QEventLoop.AllEvents, 20)
        self.press("Stop")
        self.assertIsInstance(results[0], backend.transfers.Stopped)
        self.assertTrue(self.window.side.isEnabled())


def load_tests(loader, tests, pattern):
    """The other classes only borrow the helpers of WindowTest, so run their own tests only."""
    suite = unittest.TestSuite()
    for case in (value for value in list(globals().values()) if isinstance(value, type)
                 and issubclass(value, unittest.TestCase) and value.__module__ == __name__):
        names = loader.getTestCaseNames(case)
        if case is not WindowTest:
            names = [name for name in names if name in vars(case)]
        suite.addTests(case(name) for name in names)
    return suite


if __name__ == "__main__":
    unittest.main()
