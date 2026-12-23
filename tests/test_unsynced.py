"""Tests for files that are left out of syncing. Made-up folders and a made-up Syncthing only."""

import json
import os
import sys
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import (attention, helper, history, linking, links, notes, steam, syncthing,  # noqa: E402
                     unsynced)
from shiroha.settings import Settings  # noqa: E402
from shiroha.syncthing import SyncthingError  # noqa: E402
from shiroha.unsynced import Unsynced  # noqa: E402
from test_notes import Device, TempTest  # noqa: E402

FOLDER, FILE = "Blue Novel", "window.ini"
NAME = FOLDER + "/" + FILE


class PowerCut(BaseException):
    """No cleanup code may run after this."""


class Net:
    """Moves files between made-up devices by the rules that the real Syncthing showed."""

    def __init__(self):
        self.nodes, self.clock, self.conflicts = [], 0, []

    def exchange(self):
        for node in self.nodes:
            node.look()
        for name in sorted({name for node in self.nodes for name in node.index}):
            online = [n for n in self.nodes if n.online]
            known = [n.index[name] for n in online if name in n.index]
            if not known:
                continue
            best = known[0]
            for other in known[1:]:
                if newer(other, best):
                    best = other
                elif not newer(best, other) and other["version"] != best["version"]:
                    self.conflicts.append(name)
            for node in online:
                if not node.ignores(name) and node.index.get(name) != best:
                    node.take(name, best)


def newer(one, other):
    have, wanted = one["version"], other["version"]
    return have != wanted and all(have.get(k, 0) >= v for k, v in wanted.items())


class Node:
    """The Syncthing of one device."""

    def __init__(self, net, short_id, top):
        self.net, self.id, self.top, self.online = net, short_id, top, True
        self.lines, self.index, self.refuse = [], {}, False
        net.nodes.append(self)

    def ignores(self, name):
        escape = "|" if sys.platform == "win32" else "\\"
        return syncthing.ignore_line(name, escape) in self.lines

    def look(self):
        files = {p.relative_to(self.top).as_posix(): p for p in self.top.rglob("*")
                 if p.is_file() and not p.relative_to(self.top).parts[0].startswith(".")}
        for name in set(files) | set(self.index):
            if self.ignores(name):
                self.index.pop(name, None)
                continue
            content = files[name].read_bytes() if name in files else None
            old = self.index.get(name)
            if old and old["content"] == content or not old and content is None:
                continue
            self.net.clock += 1
            self.index[name] = {"content": content, "version": dict(
                old["version"] if old else {}, **{self.id: self.net.clock})}

    def take(self, name, entry):
        path = self.top / name
        if entry["content"] is None:
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(entry["content"])
        self.index[name] = dict(entry)

    @staticmethod
    def _facts(entry):
        return {"version": ["%s:%d" % pair for pair in sorted(entry["version"].items())],
                "deleted": entry["content"] is None, "size": len(entry["content"] or b"")}

    def call(self, path, method="GET", body=None):
        if self.refuse:
            raise SyncthingError("Syncthing doesn’t answer. Is it running?")
        if path == "/rest/config/folders":
            return [{"id": syncthing.FOLDER_ID}]
        if path == "/rest/system/status":  # only the overview asks who else is there
            raise SyncthingError("Syncthing answered with error 404.", 404)
        path = path.replace("folder=" + syncthing.FOLDER_ID, "folder=ours")
        if path == "/rest/db/ignores?folder=ours":
            if method == "POST":
                self.lines = body["ignore"]
            return {"ignore": self.lines or None, "error": None}
        if path.startswith("/rest/db/scan?folder=ours") and method == "POST":
            self.net.exchange()
            return None
        if path == "/rest/db/status?folder=ours":
            return {"state": "idle"}
        start = "/rest/db/file?folder=ours&file="
        assert path.startswith(start), path
        name = urllib.parse.unquote(path[len(start):])
        known = [(n, n.index[name]) for n in self.net.nodes if name in n.index]
        if not known:
            raise SyncthingError("Syncthing answered with error 404.", 404)
        best = known[0][1]
        for _, other in known[1:]:
            best = other if newer(other, best) else best
        return {"global": self._facts(best),
                "local": self._facts(self.index[name]) if name in self.index else {},
                "availability": [{"id": n.id} for n, entry in known
                                 if entry == best and n is not self and n.online]}


class UnsyncedTest(TempTest):
    def setUp(self):
        super().setUp()
        for target, value in (("shiroha.unsynced.WAIT_SECONDS", 0),):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.net = Net()
        self.pc, self.deck = self.device("pc", "AAAAAAA"), self.device("deck", "BBBBBBB")
        self.pc.save("1.sav", b"save")
        self.pc.save(FILE, b"old")
        linking.link(self.pc.game, self.pc.source, self.pc.vnsaves, self.pc.journal, [])
        self.everyone()
        self.deck.source.mkdir()
        linking.accept(self.deck.game, self.deck.source, self.deck.vnsaves / FOLDER,
                       self.deck.journal, programs=[])

    def device(self, name, short_id):
        made = Device(self.base, name)
        made.node = Node(self.net, short_id, made.vnsaves)
        made.journal = linking.Journal(made.state)
        made.settings = Settings(made.state)
        made.id = made.settings.device()["id"]
        made.unsynced = Unsynced(made.settings, made.journal)
        return made

    def step(self, device, programs=()):
        """What the helper does at each look."""
        waiting = device.unsynced.apply(lambda: device.node, device.games, programs)
        attention.publish(device.settings, device.journal, attention.Store(device.state),
                          device.games)
        self.net.exchange()
        return [why for _, why in waiting]

    def everyone(self, times=2):
        for _ in range(times):
            for device in (self.pc, self.deck):
                self.step(device)

    def path(self, device, file=FILE):
        return device.vnsaves / FOLDER / file

    def read(self, device):
        path = self.path(device)
        return path.read_bytes() if path.is_file() else None

    def both(self):
        return self.read(self.pc), self.read(self.deck)

    def backups(self, device):
        top = device.base / "VNSaves backups"
        return sorted(p.read_bytes() for p in top.rglob(FILE))

    def leave_out(self):
        self.pc.unsynced.choose(FOLDER, [FILE], True)
        self.everyone()
        self.path(self.pc).write_bytes(b"pc's")
        self.path(self.deck).write_bytes(b"deck's")
        self.everyone()

    def test_left_out_on_all_devices(self):
        self.assertEqual(self.both(), (b"old", b"old"))
        self.leave_out()
        self.assertEqual(self.both(), (b"pc's", b"deck's"))
        self.assertEqual([len(d.node.lines) for d in (self.pc, self.deck)], [1, 1])
        self.path(self.pc, "1.sav").write_bytes(b"newer")  # saves still travel
        self.everyone()
        self.assertEqual(self.path(self.deck, "1.sav").read_bytes(), b"newer")
        self.path(self.deck).unlink()  # this device only
        self.everyone()
        self.assertEqual(self.both(), (b"pc's", None))

    def test_the_other_device_ignores_it_later(self):
        self.pc.unsynced.choose(FOLDER, [FILE], True)
        self.step(self.pc)
        self.path(self.pc).write_bytes(b"pc's")
        self.net.exchange()
        self.assertEqual(self.both(), (b"pc's", b"old"))

    def test_sync_again(self):
        for keeper, other, content in ((self.pc, self.deck, b"pc's"), (self.deck, self.pc, b"deck's")):
            with self.subTest(content):
                self.leave_out()
                before = len(self.backups(other))
                self.pc.unsynced.choose(FOLDER, [FILE], False, keeper.id)
                self.everyone(3)
                self.assertEqual(self.both(), (content, content))
                self.assertEqual(self.net.conflicts, [])
                self.assertEqual([d.node.lines for d in (self.pc, self.deck)], [[], []])
                kept = {b"pc's", b"deck's"} - {content}
                self.assertEqual(len(self.backups(other)), before + 1)
                self.assertTrue(kept <= set(self.backups(other)))
                self.path(other).write_bytes(b"changed")  # it travels like any other file again
                self.net.exchange()
                self.assertEqual(self.both(), (b"changed", b"changed"))

    def test_a_third_device_with_the_old_version(self):
        pi = Node(self.net, "CCCCCCC", self.base / "pi")
        pi.top.mkdir()
        self.net.exchange()
        self.leave_out()
        self.assertEqual((pi.top / NAME).read_bytes(), b"old")
        self.pc.unsynced.choose(FOLDER, [FILE], False, self.deck.id)
        pi.online = False
        self.everyone(3)
        self.assertEqual(self.both(), (b"pc's", b"deck's"))  # it waits, and nothing was moved
        self.assertEqual(self.backups(self.deck), [])
        pi.online = True
        self.everyone(3)
        self.assertEqual((*self.both(), (pi.top / NAME).read_bytes()), (b"deck's",) * 3)
        self.assertEqual(self.net.conflicts, [])
        self.assertEqual(self.backups(self.deck), [b"deck's", b"old"])  # what came is kept too

    def test_waits_until_the_game_is_closed(self):
        self.leave_out()
        self.pc.unsynced.choose(FOLDER, [FILE], False, self.pc.id)
        self.assertEqual(self.step(self.pc, [str(self.pc.game.exe)]), ["The game is still open."])
        self.assertEqual(self.read(self.pc), b"pc's")
        self.assertEqual(self.step(self.pc), [])
        self.assertEqual(self.step(self.deck, [str(self.deck.game.exe)]), ["The game is still open."])
        self.assertEqual(self.both(), (b"pc's", b"deck's"))
        self.everyone()
        self.assertEqual(self.both(), (b"pc's", b"pc's"))

    def test_waits_for_the_other_device(self):
        self.leave_out()
        self.pc.unsynced.choose(FOLDER, [FILE], False, self.deck.id)
        self.assertEqual(self.step(self.pc), ["Waiting for %s." % self.deck.settings.device()["name"]])
        self.assertEqual(self.both(), (b"pc's", b"deck's"))
        self.pc.unsynced.choose(FOLDER, [FILE], True)  # the user changed their mind
        self.everyone()
        self.assertEqual(self.both(), (b"pc's", b"deck's"))

    def test_syncthing_stops_answering(self):
        self.leave_out()
        self.pc.unsynced.choose(FOLDER, [FILE], False, self.pc.id)

        def stop(name):
            self.pc.node.refuse = name == "set aside"

        with mock.patch.object(linking, "checkpoint", stop):
            self.assertEqual(len(self.step(self.pc)), 1)
        self.assertEqual(self.both(), (b"pc's", b"deck's"))
        self.assertEqual(self.pc.journal.unfinished(), [])
        self.pc.node.refuse = False
        self.everyone()
        self.assertEqual(self.both(), (b"pc's", b"pc's"))

    def test_power_cuts(self):
        steps = []
        with mock.patch.object(linking, "checkpoint", steps.append):
            self.leave_out()
            self.pc.unsynced.choose(FOLDER, [FILE], False, self.pc.id)
            self.everyone(3)
        self.assertIn("returned", steps)
        for number in range(len(steps)):
            with self.subTest(steps[number], number=number):
                self.leave_out()
                self.pc.unsynced.choose(FOLDER, [FILE], False, self.pc.id)
                passed = []

                def cut(name):
                    passed.append(name)
                    if len(passed) == number + 1:
                        raise PowerCut

                with mock.patch.object(linking, "checkpoint", cut):
                    for _ in range(6):
                        try:
                            self.everyone(1)
                        except PowerCut:
                            pass
                for device in (self.pc, self.deck):
                    linking.recover(device.journal)
                    self.assertEqual(device.journal.unfinished(), [])
                found = {*self.both(), *self.backups(self.pc), *self.backups(self.deck)}
                found |= {p.read_bytes() for p in self.base.rglob("*sync-conflict*")}
                self.assertLessEqual({b"pc's", b"deck's"}, found)
                self.everyone(3)
                self.assertEqual(len(set(self.both())), 1)
                self.assertIsNotNone(self.read(self.pc))

    def test_other_lines_stay(self):
        node = self.pc.node
        node.lines = ["// mine", "*.log", "!/keep"]
        syncthing.change_ignores(node, ["Game [x]/a*b.ini", "Game/c.ini"], [])
        escape = "|" if sys.platform == "win32" else "\\"
        self.assertEqual(node.lines, ["/Game #[x#]/a#*b.ini".replace("#", escape), "/Game/c.ini",
                                      "// mine", "*.log", "!/keep"])
        syncthing.change_ignores(node, ["Game/c.ini"], ["Game [x]/a*b.ini"])
        self.assertEqual(node.lines, ["/Game/c.ini", "// mine", "*.log", "!/keep"])
        node.lines = ["// mine", "#escape=^", "*.log"]
        syncthing.change_ignores(node, ["Game/{a}^.ini"], [])
        self.assertEqual(node.lines, ["// mine", "#escape=^", "/Game/^{a^}^^.ini", "*.log"])
        syncthing.change_ignores(node, [], ["Game/{a}^.ini"])
        self.assertEqual(node.lines, ["// mine", "#escape=^", "*.log"])

    def test_restoring_leaves_them_alone(self):
        entry = self.pc.journal.active_links()[0]
        linking.replace_saves("restore", entry, lambda folder: (folder / "1.sav").write_bytes(b"new"),
                              self.pc.journal, self.pc.game, [])
        self.leave_out()
        moment = next(m for m in history.moments(entry["target"]) if m.whole)
        names = self.pc.unsynced.names(FOLDER)
        self.assertEqual(history.changes(entry["target"], moment, names), (["1.sav"], []))
        history.restore(entry, moment, self.pc.journal, self.pc.game, [], names)
        self.assertEqual(self.read(self.pc), b"pc's")
        self.assertEqual(self.path(self.pc, "1.sav").read_bytes(), b"save")

    def test_linking_another_device_keeps_its_own(self):
        self.leave_out()
        laptop = self.device("laptop", "DDDDDDD")
        self.net.exchange()
        self.assertFalse(self.path(laptop).exists())  # nobody sends it
        laptop.save("1.sav", b"save")
        laptop.save(FILE, b"laptop's")
        names = laptop.unsynced.prepare(lambda: laptop.node, FOLDER)
        self.assertEqual(names, {FILE})
        entry = linking.accept(laptop.game, laptop.source, laptop.vnsaves / FOLDER, laptop.journal,
                               programs=[], unsynced=names)
        self.assertTrue(links.is_link(laptop.source))
        self.assertEqual(laptop.seen(), {"1.sav": b"save", FILE: b"laptop's"})
        self.assertEqual((Path(entry["backup"]) / FILE).read_bytes(), b"laptop's")
        self.step(laptop)
        self.everyone()
        self.assertEqual((*self.both(), self.read(laptop)), (b"pc's", b"deck's", b"laptop's"))

    def test_notes_are_not_trusted(self):
        good = {"saves_in": FOLDER, "file": "sub/" + FILE, "on": True, "at": 5, "keep": ""}
        self.assertTrue(notes.is_unsynced(good))
        for bad in (dict(good, file="../x"), dict(good, file="a//b"), dict(good, file="/x"),
                    dict(good, file="C:/x"), dict(good, file="a\\b"), dict(good, file="a\n*"),
                    dict(good, file=".stignore"), dict(good, file=".stversions/x"),
                    dict(good, file="x "), dict(good, file=""), dict(good, saves_in=".."),
                    dict(good, saves_in="a/b"), dict(good, saves_in=notes.NOTES_FOLDER),
                    dict(good, at=0), dict(good, at=True), dict(good, at=1 << 60),
                    dict(good, on=1), dict(good, keep="../x"), dict(good, keep=None), None, []):
            self.assertFalse(notes.is_unsynced(bad), bad)
        path = self.pc.vnsaves / notes.NOTES_FOLDER / "evil.json"
        path.write_text(json.dumps({
            "format": 1, "device": {"name": "evil"}, "games": [],
            "unsynced": [dict(good, file="../../x"), good], "unsynced_here": [{"file": 1}]}),
            encoding="utf-8")
        self.assertEqual([c.file for c in self.pc.unsynced.read().values()], ["sub/" + FILE])

    def test_wrong_clock(self):
        with mock.patch.object(unsynced.time, "time", return_value=5e9):
            self.pc.unsynced.choose(FOLDER, [FILE], True)
        self.everyone()
        self.deck.unsynced.choose(FOLDER, [FILE], False, self.deck.id)
        self.everyone(3)
        self.assertEqual([c.on for c in self.pc.unsynced.read().values()], [False])

    def test_pairs(self):
        names = ["1020.sav", "1020.png", "1021.sav", "a/1020.png", "window.ini", "window.png"]
        self.assertEqual(unsynced.pair_of("1020.sav", names), "1020.png")
        self.assertEqual(unsynced.pair_of("1020.png", names), "1020.sav")
        for name in ("1021.sav", "a/1020.png", "window.ini"):
            self.assertIsNone(unsynced.pair_of(name, names))

    def test_helper(self):
        self.pc.unsynced.choose(FOLDER, [FILE], True)
        self.step(self.pc)
        library = steam.Library(self.base, [self.base], self.deck.games, [])
        with mock.patch.object(steam, "scan", return_value=library):
            said = []
            preview = helper.Helper(self.base, self.deck.state, False, said.append,
                                    lambda: self.deck.node)
            preview.tick({}, 1000)
            self.assertIn("Would leave out %s." % NAME, said)
            self.assertEqual(self.deck.node.lines, [])
            real = helper.Helper(self.base, self.deck.state, True, said.append,
                                 lambda: self.deck.node)
            real.tick({}, 1000)
            self.assertEqual(self.deck.node.lines, ["/" + NAME])

            self.pc.unsynced.choose(FOLDER, [FILE], False, self.pc.id)
            self.step(self.pc)
            self.assertTrue(real.has_news())
            real.tick({}, 1001)
            self.assertEqual(self.deck.node.lines, [])
            self.net.exchange()
            self.assertEqual(self.both(), (b"old", b"old"))


if __name__ == "__main__":
    unittest.main()
