"""Tests for a link that is gone, such as after a reinstall. The app tells, and the user decides."""

import itertools
import json
import shutil
import sys
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import attention, backend, helper, linking, links, processes, saves, steam, syncthing  # noqa: E402
from shiroha import uninstalling  # noqa: E402
from test_helper import FakeClient  # noqa: E402
from test_linking import Crash  # noqa: E402
from test_notes import Device, TempTest  # noqa: E402
from test_window import WindowCase  # noqa: E402

NAME = "Blue Novel"
_seconds, _real_entry = itertools.count(time.time()), linking._new_entry


def later_entry(*values):
    """As if each change came a second after the last one, because the backups are named after the time."""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(next(_seconds)))
    return dict(_real_entry(*values), stamp=stamp)


class LostLinkTest(TempTest):
    def setUp(self):
        super().setUp()
        self.pc = Device(self.base, "pc")
        self.pc.save("1.sav", b"one")
        self.arriving = ""
        for patch in (
            mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
                self.base, [self.base], self.pc.games, [])),
            mock.patch.object(saves, "windows_user_folders", return_value={}),
            mock.patch.object(linking, "_new_entry", later_entry),
            mock.patch.object(syncthing, "folder_problem", return_value=""),
            mock.patch.object(syncthing, "arrival_problem", side_effect=lambda *a: self.arriving),
            mock.patch.object(processes, "list_programs", return_value={}),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.client = FakeClient()
        code, text = self.pc.run("link", "blue", "--folder", self.pc.source, "--apply")
        self.assertEqual(code, 0, text)
        self.target = self.pc.vnsaves / NAME
        self.app = backend.Backend(self.base, self.pc.state, connect=lambda: self.client)
        self.app.overview()

    def reinstall(self, content=None):
        links.remove_link(self.pc.source)
        if content:
            self.pc.save("1.sav", content)

    def state(self):
        row, = self.app.overview().rows
        return row.state

    def waiting(self):
        return [(i.kind, i.game) for i in self.app.overview().waiting]

    def test_it_is_noticed(self):
        self.assertEqual((self.state(), self.waiting()), (backend.LINKED, []))
        self.assertFalse(self.app.has_news())
        self.reinstall(b"new")
        self.assertTrue(self.app.has_news())
        self.assertEqual((self.state(), self.waiting()), (backend.LOST, [(attention.LOST, NAME)]))
        self.assertFalse(self.app.has_news())
        self.assertFalse(links.is_link(self.pc.source))  # nothing happens by itself

    def test_the_other_devices_hear_about_it(self):
        self.reinstall()
        attention.publish(self.app.settings, self.app.journal, self.app.store, self.pc.games)
        item, = attention.from_others(self.pc.vnsaves, "another-device")
        self.assertEqual((item.kind, item.game, item.options), (attention.LOST, NAME, ()))

    def test_no_false_alarm_if_a_drive_is_missing(self):
        self.reinstall()
        self.pc.game.folder.rename(self.base / "unplugged")
        self.assertEqual((self.state(), self.waiting()), (backend.LINKED, []))
        (self.base / "unplugged").rename(self.pc.game.folder)
        self.pc.vnsaves.rename(self.base / "unplugged")
        self.assertEqual(self.state(), backend.LINKED)

    def test_the_drive_of_the_saves_is_missing(self):
        gone = "Q:/Saves/Blue" if sys.platform == "win32" else "/run/media/nobody/card/Blue"
        entry = {"source": gone, "target": str(self.target)}
        self.assertFalse(linking.lost(entry, self.pc.game))

    def test_no_false_alarm_during_a_change(self):
        self.reinstall()
        entry = linking._new_entry("undo", NAME, self.pc.source, self.target)
        self.app.journal.write(entry)
        self.assertNotIn((attention.LOST, NAME), self.waiting())

    def test_link_again_without_new_saves(self):
        self.reinstall()
        change = self.app.accept(NAME)
        self.assertEqual((change.problems, change.choice), ([], ""))
        self.app.do(change)
        self.assertTrue(links.points_to(self.pc.source, self.target))
        self.assertEqual((self.state(), self.waiting()), (backend.LINKED, []))
        self.assertEqual(self.pc.seen(), {"1.sav": b"one"})

    def test_both_have_saves(self):
        for keep, kept, other in (("here", b"new", b"one"), ("synced", b"one", b"new")):
            with self.subTest(keep=keep):
                self.setUp()
                self.reinstall(b"new")
                change = self.app.accept(NAME)
                self.assertEqual((change.choice, change.action), ("keep", None))
                self.assertEqual(len(change.files), 2)
                self.app.do(self.app.accept(NAME, keep))
                self.assertTrue(links.points_to(self.pc.source, self.target))
                self.assertEqual(self.pc.seen(), {"1.sav": kept})
                entry, = self.app.journal.active_links()
                backup = Path(entry["aside"] if keep == "here" else entry["backup"])
                self.assertEqual((backup / "1.sav").read_bytes(), other)

    def test_what_the_other_devices_know_stays(self):
        path, = (self.pc.state / "journal").glob("*.json")
        entry = json.loads(path.read_text(encoding="utf-8"))
        entry.update(linked_as="Old name", old_folder="abc", where={"place": "game folder", "inside": "Saves"})
        path.write_text(json.dumps(entry), encoding="utf-8")
        self.reinstall()
        self.app.overview()
        self.app.do(self.app.accept(NAME))
        new, = self.app.journal.active_links()
        self.assertNotEqual(new["id"], entry["id"])
        self.assertEqual([new[k] for k in ("linked_as", "old_folder", "where")],
                         ["Old name", "abc", entry["where"]])

    def test_another_folder_takes_the_place_of_the_old_one(self):
        self.reinstall()
        place = self.pc.game.folder / "other"
        place.mkdir()
        self.app.do(self.app.accept(NAME, folder=place))
        entry, = self.app.journal.active_links()
        self.assertEqual((entry["source"], self.state()), (str(place), backend.LINKED))

    def test_saves_that_are_still_arriving(self):
        self.reinstall()
        self.arriving = "Still arriving."
        self.assertTrue(self.app.accept(NAME).arriving)

    def test_a_link_to_another_place_is_left_alone(self):
        self.reinstall()
        links.make_link(self.pc.source, self.base)
        self.assertEqual(self.state(), backend.LOST)
        self.assertIn("already a link", self.app.accept(NAME).problems[0])
        self.app.do(self.app.unlink(NAME))
        self.assertTrue(links.points_to(self.pc.source, self.base))

    def test_stop_syncing_only_updates_the_record(self):
        self.reinstall(b"new")
        change = self.app.unlink(NAME)
        self.assertEqual(change.problems, [])
        self.app.do(change)
        self.assertEqual(self.pc.seen(), {"1.sav": b"new"})
        self.assertEqual((self.target / "1.sav").read_bytes(), b"one")
        self.assertEqual((self.state(), self.waiting()), (backend.NOT_LINKED, []))

    def test_a_link_that_came_back_is_not_forgotten(self):
        self.reinstall()
        change = self.app.unlink(NAME)
        links.make_link(self.pc.source, self.target)
        with self.assertRaisesRegex(linking.LinkError, "is there again"):
            self.app.do(change)
        self.assertEqual(self.state(), backend.LINKED)

    def test_leaving_the_app(self):
        self.reinstall(b"new")
        change = self.app.leave()
        self.assertEqual(change.problems, [])
        with mock.patch.object(backend.startup, "state", return_value=backend.startup.OFF):
            self.app.do(change)
        self.assertEqual(self.pc.seen(), {"1.sav": b"new"})
        self.assertEqual(self.app.journal.active_links(), [])

    def test_a_proton_prefix_is_never_created(self):
        prefix = self.base / "compatdata/7/pfx"
        inside = "drive_c/users/steamuser/Documents/Blue"
        entry = self.app.journal.active_links()[0]
        entry.update(source=str(prefix / inside), where={"place": "Documents", "inside": "Blue"})
        self.app.journal.write(entry)
        self.assertEqual(self.state(), backend.LOST)
        self.assertIn("Start the game once", self.app.accept(NAME).problems[0])
        self.assertFalse(prefix.exists())
        (prefix / inside).parent.mkdir(parents=True)
        self.app.do(self.app.accept(NAME))
        self.assertTrue(links.points_to(prefix / inside, self.target))

    def test_a_game_that_was_added_to_steam_again_has_a_new_prefix(self):
        entry = self.app.journal.active_links()[0]
        inside = "drive_c/users/steamuser/Documents/Blue"
        entry.update(source=str(self.base / "compatdata/7/pfx" / inside),
                     where={"place": "Documents", "inside": "Blue"})
        self.app.journal.write(entry)
        prefix = self.base / "compatdata/8/pfx"
        (prefix / inside).parent.mkdir(parents=True)
        self.pc.use(replace(self.pc.game, app_id=8, prefix=prefix))
        real = saves.places
        with mock.patch.object(saves, "places", side_effect=lambda game, *a: real(game, False)):
            self.assertEqual(self.state(), backend.LOST)
            self.app.do(self.app.accept(NAME))
        self.assertTrue(links.points_to(prefix / inside, self.target))
        self.assertEqual(self.state(), backend.LINKED)

    def test_the_helper_does_not_say_that_it_syncs(self):
        lines = []
        tool = helper.Helper(self.base, self.pc.state, apply=True, report=lines.append, connect=lambda: self.client)
        self.reinstall(b"new")
        tool.closed([self.pc.game], time.time() - 60)
        self.assertNotIn("  Syncthing is syncing.", lines)
        self.assertTrue(any("link to its synced saves is gone" in line for line in lines), lines)
        tool.refresh()
        self.assertTrue(any("New: Blue Novel" in line for line in lines), lines)
        self.assertEqual(self.pc.seen(), {"1.sav": b"new"})

    def uninstall(self):
        journal = self.app.journal
        plan = uninstalling.make_plan(self.pc.game, self.pc.games, journal, self.base / "backups",
                                      uninstalling.protected([self.base / "Steam"], [self.pc.vnsaves]),
                                      user_folders={})
        self.assertEqual(plan.problems, [])
        uninstalling.uninstall(plan, self.pc.game, journal, mock.Mock(), True, [])
        return plan

    def test_uninstalling_backs_up_the_saves_that_never_synced(self):
        (self.pc.game.folder / "blue.exe").write_bytes(b"exe")
        self.reinstall()
        self.pc.source.mkdir()
        (self.pc.source / "data01.bin").write_bytes(b"new")  # nothing about it looks like a save
        plan = self.uninstall()
        self.assertFalse(self.pc.game.folder.exists())
        self.assertEqual((plan.backup / "game/savedata/data01.bin").read_bytes(), b"new")
        self.assertEqual(self.app.journal.active_links(), [])
        self.assertEqual((self.target / "1.sav").read_bytes(), b"one")

    def test_power_cut_at_every_step_of_linking_again(self):
        for keep in ("here", "synced"):
            number = 0
            while True:
                number += 1
                self.setUp()
                self.reinstall(b"new")
                left = [number]

                def checkpoint(name):
                    left[0] -= 1
                    if not left[0]:
                        raise Crash()

                change = self.app.accept(NAME, keep)
                with self.subTest(keep=keep, step=number), mock.patch.object(linking, "checkpoint", checkpoint):
                    try:
                        self.app.do(change)
                        break
                    except Crash:
                        pass
                linking.recover(self.app.journal)
                self.assertEqual(self.app.journal.unfinished(), [])
                state = self.state()
                self.assertIn(state, (backend.LINKED, backend.LOST))
                found = {p.read_bytes() for p in self.pc.base.rglob("1.sav")}
                self.assertLessEqual({b"one", b"new"}, found)
                self.assertEqual(state == backend.LINKED, links.points_to(self.pc.source, self.target))
            self.assertGreater(number, 4)


class LostLinkWindowTest(WindowCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(linking, "_new_entry", later_entry)
        patch.start()
        self.addCleanup(patch.stop)
        self.device.save("1.sav", b"one")
        code, text = self.device.run("link", "blue", "--folder", self.device.source, "--apply")
        self.assertEqual(code, 0, text)
        links.remove_link(self.device.source)
        self.device.save("1.sav", b"new")

    def test_link_again(self):
        self.open()
        self.assertIn("link to the saves is missing", self.text())
        self.press("Set up the link again")
        self.assertIn("Both places have saves", self.text())
        self.press("Use these saves: Saves already entrusted to Shiroha-chan", "Use the entrusted saves", "Got it", "Games",
                   "Blue Novel, Entrusted to Shiroha-chan")
        self.assertEqual(self.device.seen(), {"1.sav": b"one"})

    def test_stop_syncing_on_its_page(self):
        self.open()
        self.press("Games", "Blue Novel, Link missing")
        self.assertIn("Set up the link again", self.buttons())
        self.assertNotIn("Restore an older save", self.buttons())
        self.assertNotIn("Take the saves back from Shiroha-chan…", self.buttons())  # nothing would come back
        self.press("Stop entrusting this game’s saves", "Stop entrusting this game’s saves", "Got it",
                   "Games", "Blue Novel, Not entrusted yet")
        self.assertEqual(self.device.seen(), {"1.sav": b"new"})


if __name__ == "__main__":
    unittest.main()
