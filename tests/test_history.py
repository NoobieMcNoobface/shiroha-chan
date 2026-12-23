"""Tests for conflict copies and older saves. Temporary folders only."""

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

from shiroha import (attention, backend, helper, history, linking, processes, steam,  # noqa: E402
                     syncthing)
from test_notes import Device, TempTest  # noqa: E402

COPY = "1.sync-conflict-20261219-120000-ABCDEFG.sav"
OTHER_COPY = "1.sync-conflict-20261219-130000-ABCDEFG.sav"


class HistoryTest(TempTest):
    def setUp(self):
        super().setUp()
        self.device = Device(self.base, "pc")
        self.device.save("1.sav", b"current one")
        self.device.save("2.sav", b"current two")
        code, text = self.run_command("link", "blue", "--folder", self.device.source, "--apply")
        self.assertEqual(code, 0, text)
        self.target = self.device.vnsaves / "Blue Novel"
        self.backups = self.device.base / "VNSaves backups"

    def run_command(self, *arguments):
        return self.device.run(*arguments)

    def write(self, name, content, when=None, versions=False):
        top = self.device.vnsaves / ".stversions/Blue Novel" if versions else self.target
        path = top / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        if when:
            seconds = time.mktime(time.strptime(when, "%Y%m%d-%H%M%S"))
            os.utime(path, (seconds, seconds))

    def done(self, *arguments):
        """The preview must change nothing. Then do it for real."""
        before = self.device.everything()
        code, text = self.run_command(*arguments)
        self.assertEqual(code, 0, text)
        self.assertIn("preview", text)
        self.assertEqual(before, self.device.everything())
        code, text = self.run_command(*arguments, "--apply")
        self.assertEqual(code, 0, text)
        return text

    def refused(self, expected, *arguments):
        before, seen = self.device.everything(), self.device.seen()
        code, text = self.run_command(*arguments, "--apply")
        self.assertEqual(code, 1, text)
        self.assertIn(expected, text)
        self.assertEqual(before, self.device.everything())
        self.assertEqual(seen, self.device.seen())

    def backup_contents(self):
        return [{p.name: p.read_bytes() for p in folder.iterdir()}
                for folder in sorted(self.backups.iterdir())]


class ConflictTest(HistoryTest):
    def test_list(self):
        self.assertIn("no conflicts", self.run_command("conflicts")[1])
        self.write(COPY, b"other", "20261219-115900")
        code, text = self.run_command("conflicts")
        self.assertEqual(code, 0)
        self.assertIn("Blue Novel: 1 conflict copy", text)
        self.assertIn("2026-12-19 11:59:00", text)
        self.assertRegex(text, "current: .*, from pc\n    copy: .*, from deck")

    def syncthing(self, *names, by="P"):
        """A made-up Syncthing. by: the device that saved the current files, by file if a dict."""
        devices = [{"deviceID": n[0].upper() * 7 + "-REST", "name": n} for n in names]
        answers = {"/rest/config/devices": devices + [{"deviceID": "X" * 7, "name": "no part"}],
                   "/rest/config/folders": [{"id": "shiroha-chan-saves", "devices": devices}],
                   "/rest/system/status": {"myID": devices[0]["deviceID"]}}

        def call(path, method="GET"):
            if method == "POST":
                return None  # a scan
            if not path.startswith("/rest/db/file?"):
                return answers[path]
            name = urllib.parse.unquote(path.partition("&file=")[2])
            stat = (self.device.vnsaves / name).stat()
            saved_by = by[Path(name).name] if isinstance(by, dict) else by
            return {"local": {"version": ["PPPPPPP:1"], "size": stat.st_size, "modifiedBy": saved_by * 7,
                              "modified": time.strftime("%Y-%m-%dT%H:%M:%S.123456789Z",
                                                        time.gmtime(stat.st_mtime))}}
        return lambda: mock.Mock(call=call)

    def conflict(self, name, winner, content=b"other"):
        self.write(name + COPY[1:].replace("ABCDEFG", winner * 7), content, "20261219-115900")

    def page(self, client):
        made = backend.Backend(self.base, self.device.state, client)
        made.library = steam.Library(self.base, [self.base], self.device.games, [])
        return made, made.conflicts("Blue Novel")

    def test_devices_are_named_only_if_it_is_certain(self):
        self.conflict("1", "P")
        found = history.conflicts(self.target)

        def owners(*names, **more):
            return syncthing.conflict_owners(self.syncthing(*names, **more), "Blue Novel", found)

        self.assertEqual(owners("pc", "deck"), ("pc", [("pc", "deck")]))
        self.assertEqual(owners("deck", "pc"), ("deck", [("pc", "deck")]))  # the same on both
        for names, more in ((("pc", "deck", "iphone"), {}),  # it could be from either
                            (("pc",), {}), (("same", "same"), {}), (("deck", "iphone"), {}),
                            (("pc", "deck"), {"by": "D"})):  # the Deck saved again since
            self.assertEqual(owners(*names, **more)[1], [("", "")], names)
        client = self.syncthing("pc", "deck")
        self.write("1.sav", b"CURRENT ONE", "20261219-150000")
        self.assertEqual(syncthing.conflict_owners(client, "Blue Novel", found)[1], [("", "")])
        off = mock.Mock(side_effect=syncthing.SyncthingError("Off."))
        self.assertEqual(syncthing.conflict_owners(off, "Blue Novel", found), ("", [("", "")]))

    def test_one_device_for_all_files(self):
        """The newer version of each file stays, so the current files can be from both devices."""
        self.conflict("1", "P", b"deck one")
        self.conflict("2", "D", b"pc two")
        for device, seen in (("deck", {"1.sav": b"deck one", "2.sav": b"current two"}),
                             ("pc", {"1.sav": b"current one", "2.sav": b"pc two"})):
            made, (top, every, *each) = self.page(
                self.syncthing("pc", "deck", by={"1.sav": "P", "2.sav": "D"}))
            self.assertIn("both devices", top.title)
            for choice in each:
                self.assertEqual([a[0].rpartition(" ")[2] for a in choice.answers], ["deck", "pc"])
            self.assertEqual([a[0] for a in every.answers], [  # each file is newer on another device
                "Use the saves from deck", "Use the saves from pc", "Keep the mix of both that the game uses now"])
            self.assertRegex(each[1].text, r"deck: saved .* \(the game uses this one now\)\npc: saved")
            before = self.device.everything()
            change = dict(every.answers)["Use the saves from " + device]()
            self.assertEqual(self.device.everything(), before)
            old, new = ("1", "2") if device == "deck" else ("2", "1")
            self.assertEqual(change.steps, [
                "Back up all current saves on this device, including the ones from %s"
                % ("pc" if device == "deck" else "deck"),
                "Replace %s.sav with the one from %s" % (old, device),
                "Keep the current %s.sav, already the one from %s" % (new, device),
                "Syncthing then makes the same change on deck. You don’t have to do anything there"])
            current = {p.name: p.read_bytes() for p in self.target.iterdir()}
            made.do(change)
            self.assertEqual(self.device.seen(), seen)
            self.assertIn(current, self.backup_contents())
            shutil.rmtree(self.backups)
            for name, content in current.items():  # and once more for the other device
                self.write(name, content, "20261219-115900")

    def test_one_device_for_a_file_with_several_copies(self):
        """Syncthing can set aside one file several times. The newest copy from that device is used."""
        self.write("1.sync-conflict-20261219-110000-PPPPPPP.sav", b"older from deck", "20261219-110000")
        self.write("1.sync-conflict-20261219-115900-PPPPPPP.sav", b"newer from deck", "20261219-115900")
        self.conflict("2", "P", b"deck two")
        made, (top, every, *each) = self.page(self.syncthing("pc", "deck"))
        self.assertEqual(len(each), 3)
        self.assertEqual([a[0] for a in every.answers], ["Use the saves from deck", "Use the saves from pc"])
        current = {p.name: p.read_bytes() for p in self.target.iterdir()}
        change = dict(every.answers)["Use the saves from deck"]()
        self.assertEqual(change.problems, [])
        self.assertIn("Replace 1.sav and 2.sav with the ones from deck", change.steps)
        made.do(change)
        self.assertEqual(self.device.seen(), {"1.sav": b"newer from deck", "2.sav": b"deck two"})
        self.assertIn(current, self.backup_contents())  # every copy is kept in the backup

    def test_without_names(self):
        self.conflict("1", "P", b"aside")
        self.conflict("2", "P", b"aside")
        (self.target / "2.sav").unlink()
        made, (top, every, one, two) = self.page(self.syncthing("pc", "deck", "iphone"))
        self.assertNotIn("both", top.title)
        self.assertRegex(one.text, "The game uses now: saved .*\nSet aside by Syncthing: saved ")
        self.assertIn("it was deleted", two.text)
        self.assertEqual(two.answers[0][0], "Leave it deleted")
        made.do(dict(every.answers)["Use all that were set aside"]())
        self.assertEqual(self.device.seen(), {"1.sav": b"aside", "2.sav": b"aside"})

        self.conflict("1", "P", b"first")
        self.write(OTHER_COPY, b"second")
        _, (_, every, *_) = self.page(self.syncthing("pc", "deck"))
        self.assertEqual([text for text, _ in every.answers], ["Keep the saves that the game uses now"])

    def test_saves_that_change_meanwhile(self):
        self.conflict("1", "P")
        made, (_, one) = self.page(self.syncthing("pc", "deck"))
        change = one.answers[0][1]()
        self.assertEqual(change.problems, [])
        self.write("1.sav", b"just arrived")
        with self.assertRaisesRegex(linking.LinkError, "changed just now"):
            made.do(change)
        self.assertIn("changed just now", one.answers[0][1]().problems[0])
        self.assertEqual(self.device.seen()["1.sav"], b"just arrived")

    def test_new_copies_are_noticed_at_once(self):
        made = backend.Backend(self.base, self.device.state)
        made._place = (self.device.vnsaves, made.settings.device_id)
        tool = helper.Helper(self.base, self.device.state, apply=True, report=lambda text: None)
        deep = self.target / "deep/er"
        deep.mkdir(parents=True)
        for look in (made._signature, tool._notes_seen):
            before = look()
            (deep / "3.sav").write_bytes(b"a normal save is no news")
            self.assertEqual(look(), before)
            (deep / COPY).write_bytes(b"x")
            self.assertNotEqual(look(), before)
            (deep / COPY).unlink()
            self.assertEqual(look(), before)

    def test_only_changed_folders_are_read_again(self):
        self.write(COPY, b"x")
        os.utime(self.target, (1e9, 1e9))
        watch = attention.ConflictWatch()
        self.assertEqual(watch.look(self.device.vnsaves), [str(self.target / COPY)])
        with mock.patch("shiroha.notes.game_folders", return_value=[self.target]), \
                mock.patch.object(os, "scandir", side_effect=AssertionError):
            self.assertEqual(watch.look(self.device.vnsaves), [str(self.target / COPY)])

    def test_keep_copy(self):
        self.write(COPY, b"other", "20261219-115900")
        self.done("resolve", "blue", "--keep", "copy")
        self.assertEqual(self.device.seen(), {"1.sav": b"other", "2.sav": b"current two"})
        self.assertEqual(self.backup_contents(), [
            {"1.sav": b"current one", "2.sav": b"current two", COPY: b"other"}])
        self.assertIn("no conflicts", self.run_command("conflicts")[1])

    def test_keep_current(self):
        self.write(COPY, b"other")
        self.done("resolve", "blue", "--keep", "current")
        self.assertEqual(self.device.seen(), {"1.sav": b"current one", "2.sav": b"current two"})
        self.assertEqual(self.backup_contents()[0][COPY], b"other")

    def test_one_file_only(self):
        second = COPY.replace("1.", "2.", 1)
        self.write(COPY, b"other one")
        self.write(second, b"other two")
        self.done("resolve", "blue", "--keep", "copy", "--file", "2.sav")
        self.assertEqual(self.device.seen(), {
            "1.sav": b"current one", "2.sav": b"other two", COPY: b"other one"})
        self.refused("no conflict with that name", "resolve", "blue", "--keep", "copy",
                     "--file", "2.sav")

    def test_several_copies_of_one_file(self):
        self.write(COPY, b"first")
        self.write(OTHER_COPY, b"second")
        self.refused("several copies", "resolve", "blue", "--keep", "copy")
        self.done("resolve", "blue", "--keep", "copy", "--file", OTHER_COPY)
        self.assertEqual(self.device.seen()["1.sav"], b"second")
        self.assertEqual(self.device.seen()[COPY], b"first")  # still there to choose from
        self.done("resolve", "blue", "--keep", "current")
        self.assertEqual(set(self.device.seen()), {"1.sav", "2.sav"})

    def test_file_that_was_deleted_on_one_device(self):
        (self.target / "1.sav").unlink()
        self.write(COPY, b"other")
        self.assertIn("current: deleted", self.run_command("conflicts")[1])
        self.done("resolve", "blue", "--keep", "copy")
        self.assertEqual(self.device.seen()["1.sav"], b"other")

    def test_names(self):
        for name, original in ((COPY, "1.sav"), ("a.b" + COPY[1:], "a.b.sav"),
                               ("global.sync-conflict-20261219-120000-ABCDEFG", "global"),
                               ("1.sav", None), ("sync-conflict.sav", None),
                               (COPY.replace(".sav", ".sync-conflict-20261219-130000-HIJKLMN.sav"),
                                "1.sav")):
            self.assertEqual(history._original_name(name)[0], original)


class RestoreTest(HistoryTest):
    def add_versions(self):
        """Two syncs. The first replaced both files, the second only 1.sav."""
        self.write("1~20261201-100000.sav", b"first one", "20261130-090000", True)
        self.write("2~20261201-100005.sav", b"first two", "20261130-090000", True)
        self.write("1~20261210-100000.sav", b"second one", "20261209-090000", True)

    def test_nothing_kept(self):
        code, text = self.run_command("restore", "blue")
        self.assertEqual(code, 0)
        self.assertIn("kept no older saves", text)

    def test_list_and_restore(self):
        self.add_versions()
        text = self.run_command("restore", "blue")[1]
        self.assertLess(text.index("--version 20261210-100000"), text.index("20261201-100000"))
        self.assertNotIn("20261201-100005", text)  # the same sync
        self.done("restore", "blue", "--version", "20261201-100000")
        self.assertEqual(self.device.seen(), {"1.sav": b"first one", "2.sav": b"first two"})
        restored = (self.target / "1.sav").stat().st_mtime
        self.assertEqual(time.strftime("%Y%m%d", time.localtime(restored)), "20261130")

    def test_state_before_the_second_sync(self):
        self.add_versions()
        self.write("3.sav", b"new slot")  # made later, so it stays
        self.done("restore", "blue", "--version", "20261210-100000")
        self.assertEqual(self.device.seen(), {
            "1.sav": b"second one", "2.sav": b"current two", "3.sav": b"new slot"})

    def test_a_restore_can_be_taken_back(self):
        self.add_versions()
        before = self.device.seen()
        self.done("restore", "blue", "--version", "20261201-100000")
        self.write("new.sav", b"new")
        moment = next(m for m in history.moments(self.target) if m.whole)
        self.done("restore", "blue", "--version", moment.id)
        self.assertEqual(self.device.seen(), before)
        self.assertEqual(len(self.backup_contents()), 2)
        self.assertIn("new.sav", self.backup_contents()[1])

    def test_deleted_file_in_a_subfolder_comes_back(self):
        self.write("slots/9~20261201-100000.sav", b"nine", None, True)
        self.done("restore", "blue", "--version", "20261201-100000")
        self.assertEqual((self.target / "slots/9.sav").read_bytes(), b"nine")

    def test_other_files_in_the_versions_folder(self):
        self.write("readme.txt", b"x", None, True)
        self.write("1~20269999-100000.sav", b"x", None, True)
        self.write(COPY.replace(".sav", "~20261201-100000.sav"), b"x", None, True)
        self.assertEqual(history.moments(self.target), [])

    def test_refusals(self):
        self.add_versions()
        version = ("restore", "blue", "--version", "20261201-100000")
        self.refused("no version with that ID", "restore", "blue", "--version", "x")
        with mock.patch.object(processes, "running_in", return_value=["blue.exe"]):
            self.refused("Still open", *version)
        self.write("~syncthing~1.sav.tmp", b"half")
        self.refused("still receiving", *version)
        (self.target / "~syncthing~1.sav.tmp").unlink()

        self.done(*version)
        self.refused("already the same", *version)

    def test_error_while_building_changes_nothing(self):
        self.add_versions()
        seen = self.device.seen()
        with mock.patch.object(history.shutil, "copy2", side_effect=OSError("disk full")):
            code, text = self.run_command("restore", "blue", "--version", "20261201-100000",
                                          "--apply")
        self.assertEqual(code, 1)
        self.assertEqual(self.device.seen(), seen)
        self.assertEqual(linking.Journal(self.device.state).unfinished(), [])

    def test_undo_still_works_after_a_restore(self):
        self.add_versions()
        self.done("restore", "blue", "--version", "20261201-100000")
        self.done("undo", "blue")
        self.assertFalse(linking.links.is_link(self.device.source))
        self.assertEqual(self.device.seen()["1.sav"], b"first one")


if __name__ == "__main__":
    unittest.main()
