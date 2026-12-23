"""Tests for saves that are entrusted again, while their folder from before is still in the synced folder."""

import dataclasses
import itertools
import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import attention, backend, helper, linking, links, notes, processes, saves, steam  # noqa: E402
from shiroha import syncthing  # noqa: E402
from shiroha.settings import LINK, Settings  # noqa: E402
from test_helper import FakeClient  # noqa: E402
from test_linking import Crash, Mock, stop_at  # noqa: E402
from test_notes import Device, TempTest  # noqa: E402
from test_window import WindowCase  # noqa: E402

NAME = "Blue Novel"
REFUSED = "may belong to another game"
_seconds, _real_entry = itertools.count(time.time()), linking._new_entry


def later_entry(*values):
    """As if each change came a second after the last one, because the backups are named after the time."""
    now = next(_seconds)
    entry = _real_entry(*values)
    return dict(entry, stamp=time.strftime("%Y%m%d-%H%M%S", time.localtime(now)))


def files(folder):
    return {p.name: p.read_bytes() for p in Path(folder).iterdir()}


class AgainTest(TempTest):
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
        self.target = self.pc.vnsaves / NAME
        self.app = backend.Backend(self.base, self.pc.state, connect=FakeClient)
        self.app.overview()
        self.app.do(self.app.link(NAME, self.pc.source))
        self.app.do(self.app.unlink(NAME))
        self.app.overview()
        self.assertFalse(links.is_link(self.pc.source))
        self.assertEqual(files(self.target), {"1.sav": b"one"})

    def linked(self):
        return links.points_to(self.pc.source, self.target)

    def use(self, *games):
        self.pc.use(*games)
        self.app.overview()

    def other_game(self):
        """Another game with the same name."""
        folder = self.base / "pc/games/Other"
        (folder / "savedata").mkdir(parents=True)
        (folder / "savedata/1.sav").write_bytes(b"other")
        return steam.Game(99, NAME, False, folder, folder / "other.exe", "exe", None)

    def aside(self):
        return [files(path) for path in linking.backups_folder(self.target).glob("*")]

    def deck(self, **changes):
        """The notes of another device arrive. changes: to what it says about its game"""
        deck = Device(self.base, "deck")
        deck.save("1.sav", b"deck")
        self.assertEqual(deck.run("link", "blue", "--folder", deck.source, "--apply")[0], 0)
        shutil.copytree(deck.vnsaves / notes.NOTES_FOLDER, self.pc.vnsaves / notes.NOTES_FOLDER, dirs_exist_ok=True)
        path = self.pc.vnsaves / notes.NOTES_FOLDER / (Settings(deck.state).device_id + ".json")
        note = json.loads(path.read_text(encoding="utf-8"))
        note["games"][0].update(changes)
        note["list"] = []
        path.write_text(json.dumps(note), encoding="utf-8")

    def test_the_same_saves(self):
        change = self.app.link(NAME, self.pc.source)
        self.assertEqual((change.title, change.problems, change.choice), (NAME, [], ""))
        self.app.do(change)
        self.assertTrue(self.linked())
        self.assertEqual((self.pc.seen(), self.aside()), ({"1.sav": b"one"}, []))
        self.app.do(self.app.unlink(NAME))  # and once more
        self.app.do(self.app.link(NAME, self.pc.source))
        self.assertTrue(self.linked())

    def test_the_user_chooses(self):
        for keep, kept in (("here", b"played on"), ("synced", b"one")):
            with self.subTest(keep):
                self.pc.save("1.sav", b"played on")
                (self.target / "1.sav").write_bytes(b"one")
                change = self.app.link(NAME, self.pc.source)
                self.assertEqual((change.choice, change.problems), ("keep", []))
                self.assertIn("Both places have saves", change.question)
                self.assertEqual(len(change.files), 2)
                self.assertIsNone(change.action)
                self.assertEqual((files(self.pc.source), files(self.target)),
                                 ({"1.sav": b"played on"}, {"1.sav": b"one"}))
                self.app.do(self.app.accept(NAME, keep, folder=change.folder or self.pc.source))
                self.assertTrue(self.linked())
                self.assertEqual(self.pc.seen(), {"1.sav": kept})
                everywhere = self.aside() + [files(p) for p in self.pc.source.parent.glob("savedata.backup-*")]
                self.assertIn({"1.sav": b"played on"}, everywhere)
                self.assertIn({"1.sav": b"one"}, everywhere)
                self.app.do(self.app.unlink(NAME))

    def test_the_choice_keeps_the_folder(self):
        """The page asks accept() again, with the folder that the change names."""
        other = self.pc.source.with_name("other saves")
        other.mkdir()
        (other / "1.sav").write_bytes(b"other place")
        change = self.app.link(NAME, other)
        self.assertEqual((change.choice, change.folder), ("keep", other))

    def test_renamed_or_added_to_steam_again(self):
        for game in (dataclasses.replace(self.pc.game, name="Blue Novel HD"),
                     dataclasses.replace(self.pc.game, app_id=8)):
            with self.subTest(game.name, app_id=game.app_id):
                self.use(game)
                self.app.do(self.app.link(game.name, self.pc.source))
                self.assertTrue(self.linked())  # in the same folder as before
                self.app.do(self.app.unlink(game.name))
                self.use(self.pc.game)

    def forget(self):
        shutil.rmtree(self.pc.state / "journal")
        self.app.overview()

    def test_after_the_app_was_uninstalled(self):
        self.forget()
        self.app.do(self.app.link(NAME, self.pc.source))
        self.assertTrue(self.linked())

    def test_without_records_the_user_still_chooses(self):
        self.forget()
        self.pc.save("1.sav", b"played on")
        self.assertEqual(self.app.link(NAME, self.pc.source).choice, "keep")

    def test_the_folder_of_another_game(self):
        other = self.other_game()
        self.use(self.pc.game, other)
        both = [notes.left_behind(self.pc.vnsaves, "x", game, self.pc.games, self.app.journal)
                for game in (self.pc.game, other)]
        self.assertEqual([offer and offer.target for offer in both], [self.target, None])
        with mock.patch.object(self.app, "_game", return_value=other):
            change = self.app.link(NAME, other.folder / "savedata")
        self.assertIn(REFUSED, " ".join(change.problems))
        self.assertEqual(files(self.target), {"1.sav": b"one"})

    def test_a_folder_that_is_in_use_here(self):
        self.app.do(self.app.link(NAME, self.pc.source))
        self.assertIsNone(self.app._left_behind(self.pc.game))

    def test_another_device_uses_it_for_another_game(self):
        self.deck(title="Green Novel", exe="green.exe")
        self.assertIsNone(self.app._offer(self.pc.game))
        self.assertIn(REFUSED, " ".join(self.app.link(NAME, self.pc.source).problems))

    def test_another_device_has_a_newer_app(self):
        self.deck()
        path = next(p for p in (self.pc.vnsaves / notes.NOTES_FOLDER).glob("*.json")
                    if p.stem != self.app.settings.device_id)
        path.write_text(json.dumps({"format": notes.FORMAT + 1, "device": {"name": "deck"}}), encoding="utf-8")
        self.assertIn(REFUSED, " ".join(self.app.link(NAME, self.pc.source).problems))

    def test_another_device_shares_them(self):
        self.deck()
        change = self.app.link(NAME, self.pc.source)
        self.assertIn(", from ", change.title)  # as always, when another device was first
        self.assertEqual(change.question, "")

    def test_an_empty_folder(self):
        (self.target / "1.sav").unlink()
        (self.target / "slot").mkdir()
        change = self.app.link(NAME, self.pc.source)
        self.assertEqual((change.problems, change.choice), ([], ""))
        self.assertIn("aside", change.steps[0])
        self.app.do(change)
        self.assertTrue(self.linked())
        self.assertEqual(self.pc.seen(), {"1.sav": b"one"})
        self.assertEqual([[p.name for p in path.iterdir()]
                          for path in linking.backups_folder(self.target).iterdir()], [["slot"]])

    def test_an_empty_folder_whose_saves_are_on_their_way(self):
        (self.target / "1.sav").unlink()
        self.arriving = "Syncthing is still receiving files."
        change = self.app.link(NAME, self.pc.source)
        self.assertTrue(change.arriving)
        self.assertIsNone(change.action)
        self.arriving = ""
        change = self.app.link(NAME, self.pc.source)
        self.arriving = "Syncthing is still receiving files."  # they started meanwhile
        with self.assertRaisesRegex(linking.LinkError, "receiving"):
            self.app.do(change)
        self.assertFalse(self.linked())

    def test_only_a_file_that_is_not_synced_is_left(self):
        (self.target / "1.sav").rename(self.target / "window.cfg")
        with mock.patch.object(self.app.unsynced, "names", return_value={"window.cfg"}):
            self.assertIsNone(self.app._left_behind(self.pc.game))
            self.assertEqual(self.app.link(NAME, self.pc.source).problems, [])

    def test_the_synced_folder_was_moved(self):
        moved = self.base / "pc/Elsewhere"
        self.pc.vnsaves.rename(moved)
        self.app.settings.vnsaves = moved
        self.app.do(self.app.link(NAME, self.pc.source))
        self.assertTrue(links.points_to(self.pc.source, moved / NAME))

    def test_the_helper_asks(self):
        self.pc.save("1.sav", b"played on")
        tool = helper.Helper(self.base, self.pc.state, apply=True, report=lambda line: None, connect=FakeClient)
        tool.refresh()
        tool.settings.choose(self.pc.game, LINK)  # even if it may entrust the saves without asking
        tool.closed([self.pc.game], time.time() - 60)
        item, = attention.Store(self.pc.state).items()
        self.assertIn("entrusted before", item.text)
        self.assertFalse(links.is_link(self.pc.source))
        self.assertEqual(files(self.target), {"1.sav": b"one"})

    def test_the_command_line(self):
        code, text = self.pc.run("link", "blue", "--folder", self.pc.source, "--apply")
        self.assertEqual(code, 1, text)
        self.assertIn("accept", text)
        self.pc.save("1.sav", b"played on")
        code, text = self.pc.run("accept", "blue", "--apply")
        self.assertEqual(code, 1, text)
        self.assertIn("Both have saves", text)
        self.assertFalse(self.linked())
        code, text = self.pc.run("accept", "blue", "--keep", "here", "--apply")
        self.assertEqual(code, 0, text)
        self.assertTrue(self.linked())
        self.assertEqual((self.pc.seen(), self.aside()), ({"1.sav": b"played on"}, [{"1.sav": b"one"}]))

    def test_the_command_line_with_an_empty_folder(self):
        (self.target / "1.sav").unlink()
        code, text = self.pc.run("link", "blue", "--folder", self.pc.source, "--apply", arriving="Still arriving.")
        self.assertEqual(code, 1, text)
        self.assertFalse(self.linked())
        code, text = self.pc.run("link", "blue", "--folder", self.pc.source, "--apply")
        self.assertEqual(code, 0, text)
        self.assertTrue(self.linked())


class PowerCutTest(unittest.TestCase):
    """Entrusting while an empty folder is there, stopped at every step."""

    def test_at_every_step(self):
        for number in itertools.count():
            with self.subTest(number), tempfile.TemporaryDirectory() as base:
                m = Mock(base)
                (m.target / "slot").mkdir(parents=True)
                before = m.saves()
                with stop_at(number, Crash()) as passed:
                    try:
                        m.link(left_out=())
                    except Crash:
                        pass
                    else:
                        self.assertIn("set aside", passed)
                        return
                linking.recover(m.journal)
                self.assertEqual(m.journal.unfinished(), [])
                self.assertEqual(m.saves(), before)
                self.assertTrue(m.target.is_dir())  # the empty one or the entrusted one
                if not m.journal.active_links():
                    self.assertEqual([p.name for p in m.target.iterdir()], ["slot"])
                    m.link(left_out=())  # it still works afterwards
                    self.assertEqual(m.saves(), before)


class AgainInTheWindowTest(WindowCase):
    def test_choose(self):
        self.device.save("1.sav", b"one")
        self.assertEqual(self.device.run("link", "blue", "--folder", self.device.source, "--apply")[0], 0)
        self.assertEqual(self.device.run("undo", "blue", "--apply")[0], 0)
        self.device.save("1.sav", b"played on")
        self.open()
        self.window.propose(lambda: self.window.backend.link(NAME, self.device.source))
        self.settle()
        self.assertIn("Both places have saves", self.text())
        self.press("Use these saves: This device’s saves")
        self.press("Entrust the saves to Shiroha-chan", "Got it")
        self.assertTrue(links.is_link(self.device.source))
        self.assertEqual(self.device.seen(), {"1.sav": b"played on"})


if __name__ == "__main__":
    unittest.main()
