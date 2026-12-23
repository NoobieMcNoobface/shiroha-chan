"""Tests for a linked game that was removed in Steam itself. The user can still stop syncing it.

Temporary folders only.
"""

import dataclasses
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import backend, linking, links, processes, startup, steam  # noqa: E402
from test_notes import Device, sync  # noqa: E402
from test_window import WindowCase  # noqa: E402

NAME = "Blue Novel"


class GoneFromSteamTest(WindowCase):
    def setUp(self):
        super().setUp()
        self.programs, self.problems = processes.Programs(), []
        for patch in (
            mock.patch.object(processes, "list_programs", side_effect=lambda: self.programs),
            mock.patch.object(startup, "state", return_value=startup.OFF),
            mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
                self.base, [self.base], self.device.games, self.problems)),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.device.save("1.sav", b"one")
        (self.device.game.folder / "blue.exe").write_bytes(b"exe")
        code, text = self.device.run("link", "blue", "--folder", self.device.source, "--apply")
        self.assertEqual(code, 0, text)
        self.made = backend.Backend(self.base, self.device.state)
        self.made.overview()
        self.device.games = []

    def row(self):
        row, = self.made.overview().rows
        return row

    def test_stop_syncing_in_the_window(self):
        self.open()
        self.press("Games", "Blue Novel, No longer in Steam")
        self.assertNotIn("which all your devices share", self.text())
        self.assertNotIn("Uninstall or remove", self.buttons())
        self.press("Stop entrusting this game’s saves")
        self.assertIn("Close the game first", self.text())
        self.assertTrue(links.is_link(self.device.source))
        self.press("Stop entrusting this game’s saves", "Got it", "Games", "Blue Novel, Not on this device",
                   "Uninstall or remove", "Continue", "Take it off your list")
        self.assertFalse(links.is_link(self.device.source))
        self.assertEqual(self.device.seen(), {"1.sav": b"one"})

    def test_leaving_says_where_to_go(self):
        self.made.overview()
        self.assertIn("Stop entrusting its saves on its page first", self.made.leave().problems[0])
        self.made.do(self.made.let_go(self.row().link))
        self.assertEqual(self.made.leave().problems, [])

    def test_it_can_not_be_taken_off_the_list_before(self):
        with self.assertRaisesRegex(linking.LinkError, "Take them back first"):
            self.made.remove_game(self.row().key)

    def test_shown_even_if_it_is_off_the_list(self):
        self.device.list().path.unlink()
        row = self.row()
        self.assertEqual((row.name, row.state), (NAME, backend.GONE))

    def test_not_while_it_is_open(self):
        link = self.row().link
        self.programs[str(self.device.game.folder / "blue.exe")] = {1}
        self.assertIn("Still open", self.made.let_go(link).problems[0])
        self.programs.clear()
        self.programs.games[self.device.game.app_id] = set()  # Steam still says that it runs
        self.assertIn("Still open", self.made.let_go(link).problems[0])
        self.programs.games.clear()
        change = self.made.let_go(link)
        self.programs[str(self.device.game.folder / "blue.exe")] = {1}
        with self.assertRaisesRegex(linking.LinkError, "Still open"):
            self.made.do(change)
        self.assertTrue(links.is_link(self.device.source))

    def test_the_folder_is_gone_too(self):
        links.remove_link(self.device.source)
        shutil.rmtree(self.device.game.folder)
        change = self.made.let_go(self.row().link)
        self.assertEqual(change.problems, [])
        self.made.do(change)
        self.assertEqual(self.made.journal.active_links(), [])
        self.assertFalse(self.device.game.folder.exists())
        self.assertEqual((self.device.vnsaves / NAME / "1.sav").read_bytes(), b"one")

    def test_a_missing_drive_is_no_reason(self):
        with mock.patch.object(links, "points_to", return_value=False), \
                mock.patch.object(linking, "_folder_above", return_value=None):
            self.assertEqual(self.row().state, backend.MISSING)
            self.assertIn("Connect its drive", self.made.leave().problems[0])

    def test_steams_list_can_not_be_read(self):
        link = self.row().link
        self.problems.append("Could not read shortcuts.vdf: it is damaged")
        self.assertEqual(self.row().state, backend.MISSING)
        with self.assertRaisesRegex(linking.LinkError, "can’t read Steam’s list"):
            self.made.let_go(link)

    def test_in_steam_again(self):
        link = self.row().link
        change = self.made.let_go(link)
        self.device.games = [dataclasses.replace(self.device.game, app_id=99)]
        with self.assertRaisesRegex(linking.LinkError, "in Steam again"):
            self.made.do(change)
        self.assertEqual(self.row().state, backend.LINKED)

    def test_the_other_devices_keep_it(self):
        other = Device(self.base, "deck")
        sync(self.device, other)
        self.made.do(self.made.let_go(self.row().link))
        sync(self.device, other)
        self.assertEqual((other.vnsaves / NAME / "1.sav").read_bytes(), b"one")

    def test_command_line(self):
        code, text = self.device.run("undo", "blue")
        self.assertEqual(code, 0, text)
        self.assertIn("Close the game first", text)
        self.assertTrue(links.is_link(self.device.source))
        code, text = self.device.run("undo", "blue", "--apply")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.device.seen(), {"1.sav": b"one"})
        self.assertFalse(links.is_link(self.device.source))


if __name__ == "__main__":
    unittest.main()
