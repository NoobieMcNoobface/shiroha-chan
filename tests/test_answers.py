"""Tests for answering a question on the other device. Mock folders only."""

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

from shiroha import (attention, backend, formats, helper, links, notes, processes, saves,  # noqa: E402
                     steam, syncthing)
from shiroha.settings import IGNORE, Settings, lock  # noqa: E402
from test_notes import Device, TempTest, sync  # noqa: E402


class AnswerTest(TempTest):
    def setUp(self):
        super().setUp()
        self.pc, self.deck = Device(self.base, "pc"), Device(self.base, "deck")
        self.lines, self.arriving, self.taken = [], "", ""
        games = {device.base: device.games for device in (self.pc, self.deck)}
        for patch in (
            mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
                root, [root], games[root], [])),
            mock.patch.object(saves, "windows_user_folders", return_value={}),
            mock.patch.object(syncthing, "connect", side_effect=syncthing.SyncthingError("Off.")),
            mock.patch.object(syncthing, "arrival_problem", side_effect=lambda *a: self.arriving),
            mock.patch.object(syncthing, "folder_problem", side_effect=lambda *a: self.taken),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.tool = self.helper()

    def helper(self, apply=True):
        return helper.Helper(self.deck.base, self.deck.state, apply, self.lines.append)

    def ask(self):
        """The Deck finds saves after playing, and the question reaches the PC."""
        self.tool.closed([self.deck.game], 0)
        self.tool.refresh()
        sync(self.deck, self.pc)

    def questions(self):
        self.backend = backend.Backend(self.pc.base, self.pc.state)
        self.overview = self.backend.overview()
        return [item for item in self.overview.waiting if item.device]

    def answer(self, option, send=True):
        item = self.questions()[0]
        self.backend.do(self.backend.answer(item, option))
        if send:
            sync(self.pc, self.deck)

    def own_note(self, device):
        path = device.vnsaves / notes.NOTES_FOLDER / (Settings(device.state).device_id + ".json")
        return path, json.loads(path.read_text(encoding="utf-8"))

    def text(self):
        return "\n".join(self.lines)

    def test_link(self):
        self.deck.save("1.sav", b"deck")
        self.ask()
        self.answer("link")
        self.assertFalse(links.is_link(self.deck.source))  # the PC changes nothing there
        self.assertEqual(list(self.questions()[0].options)[0], ("link", "Entrust the saves to Shiroha-chan"))
        self.assertEqual(len(self.overview.answers), 1)

        self.tool.refresh()
        self.assertTrue(links.is_link(self.deck.source), self.text())
        self.assertEqual(self.deck.seen(), {"1.sav": b"deck"})
        self.assertEqual(len(list(self.deck.game.folder.glob("savedata.backup-*"))), 1)

        sync(self.deck, self.pc)
        self.assertEqual(self.questions(), [])
        self.backend.do(backend.Change("x", "x", action=lambda: ""))  # writes the note again
        self.assertEqual(self.own_note(self.pc)[1]["answers"], [])

    def test_old_answer_is_not_used_again(self):
        self.deck.save("1.sav", b"deck")
        self.ask()
        self.answer("link")
        self.tool.refresh()
        # The user changes their mind on the Deck, while the PC is off.
        self.assertEqual(self.deck.run("undo", "blue", "--apply")[0], 0)
        self.tool.closed([self.deck.game], 0)
        self.tool.refresh()
        self.tool.refresh()
        self.assertFalse(links.is_link(self.deck.source))

    def test_dont_ask_again(self):
        self.deck.save("1.sav", b"deck")
        self.ask()
        self.answer("ignore")
        self.tool.refresh()
        self.assertEqual(Settings(self.deck.state).choice(self.deck.game), IGNORE)
        self.assertEqual(self.own_note(self.deck)[1]["attention"], [])

    def both_have_saves(self):
        self.pc.save("1.sav", b"pc")
        self.assertEqual(self.pc.run("link", "blue", "--folder", self.pc.source, "--apply")[0], 0)
        self.deck.save("1.sav", b"deck")
        sync(self.pc, self.deck)
        self.tool.refresh()
        sync(self.deck, self.pc)

    def test_both_have_saves(self):
        self.both_have_saves()
        texts = dict(self.questions()[0].options)
        self.assertIn("Use its own saves (1 file, newest %s" % formats.full(time.time())[:6], texts["here"])
        self.assertIn("Use the saves already entrusted to Shiroha-chan (1 file, newest %s" % formats.full(time.time())[:6], texts["synced"])
        self.answer("here")
        self.tool.refresh()
        self.assertEqual(self.deck.seen(), {"1.sav": b"deck"}, self.text())
        kept = list((self.deck.base / "VNSaves backups").glob("*/1.sav"))
        self.assertEqual([p.read_bytes() for p in kept], [b"pc"])

    def test_waits_until_all_saves_are_here(self):
        self.both_have_saves()
        self.answer("here")
        self.arriving = "Still receiving."
        self.tool.refresh()
        self.assertFalse(links.is_link(self.deck.source))
        self.assertIn("has to wait. Blue Novel: Still receiving.", self.text())
        self.assertFalse(self.tool.has_news())
        self.tool._retry_at -= helper.RETRY
        self.assertTrue(self.tool.has_news())
        self.arriving = ""
        self.tool.refresh()
        self.assertEqual(self.deck.seen(), {"1.sav": b"deck"})
        self.assertFalse(self.tool.has_news())

    def test_folder_that_syncthing_uses_already(self):
        self.deck.save("1.sav", b"deck")
        self.ask()
        self.answer("link")
        self.taken = "Left alone."
        waits = []
        for _ in range(7):
            self.tool.refresh()
            waits.append(round(self.tool._retry_at - time.monotonic()))
        self.assertEqual(waits, [3, 6, 12, 24, 48, 60, 60])  # it does not ask all the time
        self.assertFalse(links.is_link(self.deck.source))
        self.assertEqual(self.text().count("Left alone."), 1)
        self.taken = ""
        self.tool.refresh()
        self.assertTrue(links.is_link(self.deck.source))
        self.assertEqual(self.tool._delay, helper.RETRY)

    def test_offer_for_a_folder_that_syncthing_uses_already(self):
        self.both_have_saves()
        self.answer("here")
        self.taken = "Left alone."
        self.tool.refresh()
        self.assertFalse(links.is_link(self.deck.source))
        self.assertEqual(self.deck.seen(), {"1.sav": b"deck"})

    def test_both_devices_react_within_seconds(self):
        """The real helper loop, with a Syncthing that copies when it is told to scan."""
        class Client:
            def __init__(self, one, other):
                self.ends = one, other

            def call(self, path, method="GET", body=None):
                if method == "POST":
                    sync(*self.ends)

        self.deck.save("1.sav", b"deck")
        self.ask()
        tool = helper.Helper(self.deck.base, self.deck.state, True, self.lines.append,
                             lambda: Client(self.deck, self.pc))
        stopped = threading.Event()

        def programs():
            if stopped.is_set():
                sys.exit()  # ends only the thread
            return {}

        with mock.patch.object(processes, "list_programs", side_effect=programs), \
                mock.patch.object(tool, "learn"):
            thread = threading.Thread(target=tool.run)
            thread.start()
            try:
                item = self.questions()[0]
                work = backend.Backend(self.pc.base, self.pc.state, lambda: Client(self.pc, self.deck))
                work.overview()
                time.sleep(1.5)  # the helper is asleep now
                start = time.monotonic()
                work.do(work.answer(item, "link"))
                work.overview()
                while [i for i in work.overview().waiting if i.kind == attention.LINK]:
                    self.assertLess(time.monotonic() - start, 8, self.text())
                    while not work.has_news():
                        self.assertLess(time.monotonic() - start, 8, self.text())
                        time.sleep(0.05)
            finally:
                stopped.set()
                thread.join(20)
        self.assertFalse(thread.is_alive())
        self.assertTrue(links.is_link(self.deck.source))

    def test_a_change_being_made_is_no_news(self):
        work = backend.Backend(self.pc.base, self.pc.state)
        work.overview()
        self.assertFalse(work.has_news())
        entry = {"id": "x", "stamp": "x", "kind": "link", "game": "Blue Novel", "state": "open",
                 "step": "copy", "source": "a", "target": "b"}
        with lock("changes", self.pc.state):
            work.journal.write(entry)
            self.assertEqual(len(work.journal.unfinished()), 1)
            self.assertFalse(work.has_news())
        self.assertTrue(work.has_news())  # it really was interrupted
        work.overview()
        self.assertFalse(work.has_news())

    def test_answer_to_an_older_question(self):
        self.both_have_saves()
        self.answer("synced")
        self.deck.save("2.sav", b"played since")
        self.tool.refresh()
        self.assertFalse(links.is_link(self.deck.source))
        sync(self.deck, self.pc)
        self.assertIn("2 files", dict(self.questions()[0].options)["here"])
        self.assertNotIn(self.questions()[0].key, self.overview.answers)  # it asks again

    def test_missing_folder(self):
        self.pc.save("1.sav", b"pc")
        self.pc.run("link", "blue", "--folder", self.pc.source, "--apply")
        sync(self.pc, self.deck)
        self.tool.refresh()
        sync(self.deck, self.pc)
        self.assertIn("(game folder, savedata)", dict(self.questions()[0].options)["create"])
        self.answer("create")
        self.tool.refresh()
        self.assertEqual(self.deck.seen(), {"1.sav": b"pc"})

    def test_choosing_a_folder(self):
        self.deck.save("1.sav", b"deck")
        other = self.deck.game.folder / "save"
        other.mkdir()
        (other / "1.sav").write_bytes(b"other")
        self.ask()
        texts = dict(self.questions()[0].options)
        self.assertNotIn(self.base.name, json.dumps(self.own_note(self.deck)[1]))
        self.answer(next(key for key, text in texts.items() if "game folder, save (" in text))
        self.tool.refresh()
        self.assertTrue(links.is_link(other), self.text())
        self.assertFalse(links.is_link(self.deck.source))

    def test_waits_until_the_game_is_closed(self):
        self.deck.save("1.sav", b"deck")
        self.ask()
        self.answer("link")
        with mock.patch.object(processes, "running_in", return_value=["blue.exe"]):
            self.tool.refresh()
            self.tool.refresh()
        self.assertFalse(links.is_link(self.deck.source))
        self.assertEqual(self.text().count("Still open"), 1)
        self.tool.refresh()
        self.assertTrue(links.is_link(self.deck.source))

    def test_take_back(self):
        self.deck.save("1.sav", b"deck")
        self.ask()
        self.answer("link", send=False)
        self.backend.do(self.backend.withdraw(self.questions()[0]))
        sync(self.pc, self.deck)
        self.tool.refresh()
        self.assertFalse(links.is_link(self.deck.source))

    def test_preview(self):
        self.deck.save("1.sav", b"deck")
        self.ask()
        self.answer("link")
        before = self.deck.everything()
        self.helper(apply=False).refresh()
        self.assertIn("Would follow the answer", self.text())
        self.assertEqual(self.deck.everything(), before)

    def test_strange_answers(self):
        self.deck.save("1.sav", b"deck")
        self.ask()
        item = self.questions()[0]
        good = {"for": item.owner, "key": item.key, "option": "link"}
        bad = [dict(good, key="0" * 16), dict(good, option="folder-9"), dict(good, option="../x"),
               dict(good, option="repair"), dict(good, **{"for": "another"}), dict(good, key=5),
               {"for": item.owner}, "text", None]
        note = {"format": 1, "device": {"name": "x"}, "games": [], "answers": bad}
        path = self.deck.vnsaves / notes.NOTES_FOLDER / "x.json"
        for answers in (bad, "text", {"a": 1}):
            path.write_text(json.dumps(dict(note, answers=answers)), encoding="utf-8")
            self.tool.refresh()
            self.assertFalse(links.is_link(self.deck.source))
        path.write_text(json.dumps(dict(note, answers=bad + [good])), encoding="utf-8")
        self.tool.refresh()
        self.assertTrue(links.is_link(self.deck.source))

    def test_strange_options(self):
        folder = self.pc.vnsaves / notes.NOTES_FOLDER
        folder.mkdir()
        bad = ["text", [["a"]], [["a", "b", "c"]], [["a/b", "text"]], [["a", "\x1b[2J"]], [["a", 5]],
               [["a", "b"]] * 50, [5], {"a": "b"}]
        items = [{"game": "G%d" % n, "text": "t", "kind": "link", "options": options}
                 for n, options in enumerate(bad)]
        note = {"format": 1, "device": {"name": "x"}, "games": [], "attention": items}
        (folder / "x.json").write_text(json.dumps(note), encoding="utf-8")
        found = attention.from_others(self.pc.vnsaves, "own")
        self.assertEqual(len(found), len(bad))
        self.assertEqual({item.options for item in found}, {()})

    def test_strange_file_lists(self):
        good = [["Own", [["1.sav", "2026-12-19 12:00"], ["and 5 more", ""]]], ["Synced", []]]
        bad = [None, "text", good[:1], good * 2, [["Own", "x"], good[1]], [["Own", [["a"]]], good[1]],
               [["Own", [["a", 5]]], good[1]], [["\x1b", []], good[1]], [["Own", [["a", "b"]] * 300], good[1]]]
        self.assertEqual([notes.files_of({"files": files}) for files in bad], [()] * len(bad))
        self.assertEqual(notes.files_of({"files": good})[0][1][0], ("1.sav", "2026-12-19 12:00"))

    def test_paths_never_leave_the_device(self):
        self.deck.save("1.sav", b"deck")
        self.ask()
        self.assertNotIn(self.base.name, json.dumps(self.own_note(self.deck)[1]))
        self.assertTrue(os.path.isdir(self.deck.source))


if __name__ == "__main__":
    unittest.main()
