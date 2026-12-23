"""Tests for moving older Syncthing folders. Made-up folders and a made-up Syncthing only."""

import copy
import dataclasses
import json
import os
import shutil
import sys
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import (attention, backend, helper, linking, links, migrate, notes, saves,  # noqa: E402
                     steam, syncthing)
from shiroha.linking import LinkError  # noqa: E402
from shiroha.settings import Settings  # noqa: E402
from shiroha.syncthing import FOLDER_ID, SyncthingError  # noqa: E402
from shiroha.unsynced import Unsynced  # noqa: E402
from test_notes import Device, TempTest, sync  # noqa: E402

GAME, OLD = "Blue Novel", "blue old"
IDS = {"pc": "AAAAAAA-PC", "deck": "BBBBBBB-DECK"}


class PowerCut(BaseException):
    """No cleanup code may run after this."""


class Client:
    """The Syncthing of one device, with the synced folder and older ones."""

    def __init__(self, name, vnsaves):
        self.own, self.ignored, self.lines, self.writes = IDS[name], set(), [], []
        self.connected, self.off, self.needs, self.remote, self.need = True, False, 0, "valid", 0
        self.meddle = False
        self.folders = [self.folder(FOLDER_ID, vnsaves, "Shiroha-chan saves")]

    @staticmethod
    def folder(name, path, label=""):
        return {"id": name, "label": label, "path": str(path), "paused": False, "type": "sendreceive",
                "devices": [{"deviceID": i} for i in IDS.values()], "maxConflicts": 10}

    def add(self, name, path, label=""):
        self.folders.append(self.folder(name, path, label))
        path.mkdir(parents=True, exist_ok=True)
        (path / ".stfolder").mkdir(exist_ok=True)

    def get(self, name):
        return next(f for f in self.folders if f["id"] == name)

    def call(self, path, method="GET", body=None):
        if self.off:
            raise SyncthingError("Syncthing doesn’t answer. Is it running?")
        parts = urllib.parse.urlsplit(path)
        asked = dict(urllib.parse.parse_qsl(parts.query))
        if method == "PATCH":
            name = urllib.parse.unquote(parts.path.rpartition("/")[2])
            self.writes.append((name, body))
            self.folders = [dict(f, **body) if f["id"] == name else f for f in self.folders]
            if self.meddle:
                self.meddle = False
                self.folders[0] = dict(self.folders[0], maxConflicts=3)
            return None
        if parts.path == "/rest/db/ignores":
            assert asked["folder"] == FOLDER_ID
            if method == "POST":
                self.lines = body["ignore"]
            return {"ignore": self.lines, "error": None}
        if method == "POST":
            assert parts.path == "/rest/db/scan", path
            return None
        if parts.path == "/rest/db/file":
            folder = self.get(asked["folder"])
            assert not folder["paused"]
            if asked["file"] in self.ignored or not (Path(folder["path"]) / asked["file"]).is_file():
                raise SyncthingError("Syncthing answered with error 404.", 404)
            return {"local": {"version": ["AAAAAAA:1"]}, "global": {}}
        return copy.deepcopy({
            "/rest/config/folders": self.folders,
            "/rest/config/devices": [{"deviceID": i, "name": n} for n, i in IDS.items()],
            "/rest/system/status": {"myID": self.own},
            "/rest/system/connections": {"connections": {
                i: {"connected": self.connected} for i in IDS.values()}},
            "/rest/db/status": {"state": "idle", "needTotalItems": self.need},
            "/rest/db/completion": {"needItems": self.needs, "needDeletes": 0,
                                    "remoteState": self.remote},
            "/rest/db/need": {},
        }[parts.path])


class MigrateTest(TempTest):
    def setUp(self):
        super().setUp()
        for target, value in (("shiroha.migrate.WAIT_SECONDS", 0),
                              ("shiroha.processes.list_programs", lambda: {}),
                              ("shiroha.saves.windows_user_folders", self.user_folders)):
            patch = mock.patch(target, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.pc, self.deck = self.device("pc"), self.device("deck")

    def user_folders(self):
        (self.base / "Documents").mkdir(exist_ok=True)
        return {"Documents": self.base / "Documents"}

    def device(self, name, top=None):
        made = Device(top or self.base, name)
        made.client = Client(name, made.vnsaves)
        made.save("1.sav", b"save")
        made.save("window.ini", name.encode())
        (made.source / "deep").mkdir()
        (made.source / "deep/2.sav").write_bytes(b"deep")
        made.client.add(OLD, made.source, "Blue, by hand")
        (made.source / ".stignore").write_text("*.ini")
        (made.source / ".stversions").mkdir()
        (made.source / ".stversions/1~20261201-120000.sav").write_bytes(b"older")
        made.client.ignored.add("window.ini")
        made.journal, made.settings = linking.Journal(made.state), Settings(made.state)
        return made

    def backend(self, device):
        library = steam.Library(self.base, [self.base], device.games, [])
        made = backend.Backend(self.base, device.state, lambda: device.client)
        made.library = library
        return made

    def move(self, device=None):
        made = self.backend(device or self.pc)
        return made.do(made.move(OLD))

    def files(self, folder):
        return {p.relative_to(folder).as_posix(): p.read_bytes()
                for p in folder.rglob("*") if p.is_file()}

    SAVES = {"1.sav": b"save", "deep/2.sav": b"deep", "window.ini": b"pc"}

    def check_moved(self, device):
        target = device.vnsaves / GAME
        self.assertTrue(links.points_to(device.source, target))
        self.assertTrue(device.client.get(OLD)["paused"])
        self.assertFalse((device.state / "moving.json").exists())
        self.assertIn("/Blue Novel/window.ini", device.client.lines)
        backup = next(device.source.parent.glob("savedata.backup-*"))
        self.assertTrue((backup / ".stfolder").is_dir())
        self.assertTrue((backup / ".stversions/1~20261201-120000.sav").is_file())
        return self.files(target), self.files(backup)

    def test_preview_then_move(self):
        before = self.files(self.base)
        made = self.backend(self.pc)
        found, others = made.older_folders()
        self.assertEqual([(o.game.name, o.name, o.problem) for o in found],
                         [(GAME, "Blue, by hand", "")])
        self.assertEqual(others, 0)
        change = made.move(OLD)
        self.assertEqual(change.problems, [])
        self.assertIn("Pause the Syncthing folder “Blue, by hand”", change.steps[0])
        self.assertIn("Copy 3 files", change.steps[1])
        self.assertIn("1 file, and the app keeps it that way: window.ini", "\n".join(change.notes))
        self.assertEqual((self.files(self.base), self.pc.client.writes), (before, []))
        made.preview = True
        with self.assertRaises(LinkError):
            made.do(change)
        made.preview = False

        self.assertIn("The saves are entrusted to Shiroha-chan", made.do(change))
        self.assertEqual(self.check_moved(self.pc)[0], self.SAVES)
        self.assertEqual(self.pc.client.writes, [(OLD, {"paused": True})])
        note = json.loads(next((self.pc.vnsaves / notes.NOTES_FOLDER).glob("*.json")).read_text(
            encoding="utf-8"))
        self.assertEqual(note["games"][0]["old_folder"], OLD)
        self.assertEqual(made.older_folders(), ([], 0))  # it is done with

    def test_command_line(self):
        with mock.patch.object(syncthing, "connect", lambda: self.pc.client):
            code, text = self.pc.run("move")
            self.assertEqual(code, 0, text)
            self.assertIn("Can be moved", text)
            code, text = self.pc.run("move", "blue")
            self.assertEqual((code, self.pc.client.writes), (0, []), text)
            code, text = self.pc.run("move", "blue", "--apply")
            self.assertEqual(code, 0, text)
            self.check_moved(self.pc)
        sync(self.pc, self.deck)
        with mock.patch.object(syncthing, "connect", lambda: self.deck.client):
            code, text = self.deck.run("accept", "blue")
            self.assertEqual((code, self.deck.client.writes), (0, []), text)
            self.assertIn("Pause the Syncthing folder", text)
            code, text = self.deck.run("accept", "blue", "--apply")
            self.assertEqual(code, 0, text)
        self.check_moved(self.deck)

    def test_power_cuts(self):
        steps = []

        def note(name):
            steps.append(name)

        with mock.patch.object(linking, "checkpoint", note), \
                mock.patch.object(migrate, "checkpoint", note):
            self.move()
        self.assertGreater(len(steps), 10)
        for stop in range(len(steps)):
            with self.subTest(steps[stop], stop=stop):
                pc = self.device("pc", self.base / ("cut%d" % stop))
                seen = []

                def cut(name):
                    seen.append(name)
                    if len(seen) > stop:
                        raise PowerCut

                with mock.patch.object(linking, "checkpoint", cut), \
                        mock.patch.object(migrate, "checkpoint", cut), self.assertRaises(PowerCut):
                    self.move(pc)
                # Nothing more may be changed before this is put right.
                if migrate.interrupted(pc.state) and not pc.journal.unfinished() \
                        and not pc.journal.active_links():
                    self.assertIn("interrupted", " ".join(self.backend(pc).move(OLD).problems))
                with mock.patch.object(steam, "scan", return_value=steam.Library(
                        self.base, [], pc.games, [])):
                    watching = helper.Helper(self.base, pc.state, True, lambda text: None,
                                             lambda: pc.client)
                    watching.start()
                    watching.refresh()
                self.assertFalse((pc.state / "moving.json").exists())
                if pc.journal.active_links():
                    self.assertEqual(self.check_moved(pc)[0], self.SAVES)
                else:
                    self.assertFalse(pc.client.get(OLD)["paused"])
                    self.assertEqual({k: v for k, v in self.files(pc.source).items()
                                      if not k.startswith(".st")}, self.SAVES)
                    self.assertTrue((pc.source / ".stfolder").is_dir())
                    self.move(pc)
                    self.assertEqual(self.check_moved(pc)[0], self.SAVES)

    def test_failure_starts_the_old_folder_again(self):
        before = self.files(self.pc.source)
        made = self.backend(self.pc)
        with mock.patch.object(linking, "_copy_checked", side_effect=LinkError("Bad copy.")), \
                self.assertRaisesRegex(LinkError, "Bad copy.*syncs again"):
            made.do(made.move(OLD))
        self.assertFalse(self.pc.client.get(OLD)["paused"])
        self.assertEqual((self.files(self.pc.source), self.pc.client.lines), (before, []))
        self.assertEqual(Unsynced(self.pc.settings, self.pc.journal).read(), {})
        self.pc.client.meddle = True
        with self.assertRaisesRegex(LinkError, "Another Syncthing folder changed"):
            made.do(made.move(OLD))
        self.assertFalse(self.pc.client.get(OLD)["paused"])
        self.assertEqual(self.files(self.pc.source), before)

    def test_repair_that_fails_at_first(self):
        made = self.backend(self.pc)
        with mock.patch.object(links, "make_link", side_effect=OSError("No links here.")), \
                self.assertRaisesRegex(LinkError, "couldn’t be repaired"):
            made.do(made.move(OLD))
        # The saves are in a backup now, so the old folder must not start.
        self.assertTrue(self.pc.client.get(OLD)["paused"])
        self.assertEqual(migrate.recover(lambda: self.pc.client, self.pc.state, self.pc.journal), "")
        made.do(made.recover())
        self.assertEqual(self.check_moved(self.pc)[0], self.SAVES)

    def test_syncthing_stops_answering(self):
        made = self.backend(self.pc)
        real = linking.link

        def link(*arguments):
            self.pc.client.off = True
            raise LinkError("Something went wrong.")

        with mock.patch.object(linking, "link", link), self.assertRaisesRegex(
                LinkError, "still paused"):
            made.do(made.move(OLD))
        self.assertIs(linking.link, real)
        self.pc.client.off = False
        self.assertIn("syncs again", made.do(made.recover()))
        self.assertFalse(self.pc.client.get(OLD)["paused"])

    def problems(self, device=None):
        made = self.backend(device or self.pc)
        found = " ".join(made.move(OLD).problems)
        with self.assertRaises(LinkError):
            made.do(made.move(OLD))
        self.assertEqual([w for w in self.pc.client.writes if w[0] != OLD], [])
        self.assertFalse(links.is_link(self.pc.source))
        return found

    def test_devices_have_to_be_up_to_date(self):
        client = self.pc.client
        for name, value, normal, expected in (
                ("connected", False, True, "deck isn’t connected"),
                ("needs", 2, 0, "deck still has to get 2 changes"),
                ("remote", "paused", "valid", "paused on deck"), ("need", 1, 0, "still busy")):
            setattr(client, name, value)
            self.assertIn(expected, self.problems())
            setattr(client, name, normal)
        conflict = self.pc.source / "1.sync-conflict-20261219-120000-ABCDEFG.sav"
        conflict.write_bytes(b"other")
        self.assertIn("1 conflict copy", self.problems())
        conflict.unlink()
        (self.pc.source / "deep/.stfolder").mkdir()
        self.assertIn("There is a Syncthing folder inside", self.problems())
        (self.pc.source / "deep/.stfolder").rmdir()
        client.ignored.add("odd?.ini")
        if sys.platform != "win32":
            (self.pc.source / "odd?.ini").write_bytes(b"")
            self.assertIn("with this name", self.problems())
            (self.pc.source / "odd?.ini").unlink()
        self.assertEqual(client.writes, [])
        client.folders[1]["paused"] = True
        self.assertIn("is paused in Syncthing", self.problems())

    def test_left_out_files_changed_since_the_preview(self):
        made = self.backend(self.pc)
        change = made.move(OLD)
        self.pc.client.ignored.add("1.sav")
        with self.assertRaisesRegex(LinkError, "look at it again"):
            made.do(change)
        self.assertEqual(self.pc.client.writes, [])

    def test_which_folders_are_listed(self):
        client, documents = self.pc.client, self.user_folders()["Documents"]
        games = [self.pc.game] + [self.game(n, name) for n, name in enumerate(
            ("Red Story", "Green Story"), 20)]
        self.pc.games = games
        for name in ("Red Story", "Green Story/save"):
            (documents / "Company" / name).mkdir(parents=True)
            (documents / "Company" / name / "1.sav").write_bytes(b"x")
        client.add("both", documents / "Company")
        client.add("photos", self.base / "photos")
        client.add("game", games[1].folder)
        client.add("games", self.base / "pc/games")
        client.add("docs", documents)
        found, others = self.backend(self.pc).older_folders()
        problems = {o.id: o.problem for o in found}
        self.assertEqual(others, 1)
        self.assertEqual(problems[OLD], "")  # the overlap with "games" is found by the check
        self.assertIn("overlaps", " ".join(self.backend(self.pc).move(OLD).problems))
        self.assertIn("several games: Green Story, Red Story", problems["both"])
        self.assertIn("far more", problems["docs"])
        self.assertIn("several games", problems["games"])
        self.assertIn("whole game", problems["game"])
        client.folders = [f for f in client.folders if f["id"] not in ("both", "docs")]
        client.add("red", documents / "Company/Red Story")
        red = next(o for o in self.backend(self.pc).older_folders()[0] if o.id == "red")
        self.assertEqual((red.game.name, red.problem), ("Red Story", ""))

    def game(self, number, name):
        folder = self.pc.base / "games" / name
        folder.mkdir(parents=True)
        return steam.Game(number, name, False, folder, folder / (name.split()[0] + ".exe"), "exe", None)

    def test_games_themselves_are_not_searched(self):
        """Doing that took minutes with many games."""
        documents = self.user_folders()["Documents"]
        games = [self.pc.game] + [self.game(n, "Story %d" % n) for n in range(20, 30)]
        for game in games:
            for part in ("data/a", "data/b", "voice"):
                (game.folder / part).mkdir(parents=True)
        for n in range(30):
            (documents / ("Program %d" % n) / "data").mkdir(parents=True)
        own = documents / "Company/Story 25"
        own.mkdir(parents=True)
        (own / "1.sav").write_bytes(b"x")
        looked, real = [], os.scandir

        def scandir(path):
            looked.append(Path(path))
            return real(path)

        with mock.patch.object(os, "scandir", scandir):
            matcher = migrate.Matcher(games)
            self.assertEqual(matcher.match(own)[0].name, "Story 25")
            for number in range(8):
                self.assertEqual(matcher.match(self.base / str(number)), (None, ""))
        self.assertEqual([p for p in looked if p.name in ("a", "b", "voice", "data")], [])
        self.assertLess(len(looked), 40)

    def test_name_inside_the_longer_name_of_another_game(self):
        documents = self.user_folders()["Documents"]
        own = documents / "Sword&Horse Warlord Savegames/Big Mod"
        own.mkdir(parents=True)
        (own / "sg00.sav").write_bytes(b"x")
        short = self.game(20, "Horse")
        games = [steam.Game(20, "Crimson Night", True, short.folder, None, "steam", None),
                 self.game(21, "Sword & Horse Warlord")]
        self.assertEqual(migrate.Matcher(games).match(own), (games[1], ""))
        # The same for a link with such a name.
        elsewhere = self.base / "Sync/horse"
        elsewhere.parent.mkdir(exist_ok=True)
        shutil.move(own.parent, elsewhere)
        links.make_link(own.parent, elsewhere)
        game, problem = migrate.Matcher(games).match(elsewhere)
        self.assertEqual(game, games[1])
        self.assertIn("through a link", problem)

    def test_file_that_two_games_share(self):
        own = self.user_folders()["Documents"] / "Sword&Horse Warlord Savegames/Big Mod (Workshop)"
        own.mkdir(parents=True)
        (own / "sg00.sav").write_bytes(b"x")
        games = [self.game(20, "Crimson Night"), self.game(21, "Sword & Horse Warlord")]
        for name in ("steam_autocloud.vdf", "engine_log.dat"):
            for folder in (own, games[0].folder):
                (folder / name).write_bytes(b"x")
            self.assertEqual(migrate.Matcher(games).match(own), (games[1], ""))

    def test_save_folder_that_is_a_link_already(self):
        elsewhere = self.base / "Sync/blue"
        shutil.move(self.pc.source, elsewhere)
        links.make_link(self.pc.source, elsewhere)
        self.pc.client.folders[1]["path"] = str(elsewhere)
        found, _ = self.backend(self.pc).older_folders()
        self.assertIn("through a link", found[0].problem)

    # ------------------------------------------------------------ the second device

    def both(self):
        self.move()
        sync(self.pc, self.deck)
        # The files that are left out do not travel.
        (self.deck.vnsaves / GAME / "window.ini").unlink()
        return self.backend(self.deck)

    def test_second_device_with_the_same_saves(self):
        made = self.both()
        with mock.patch.object(steam, "scan", return_value=made.library):
            waiting = made.overview().waiting
        self.assertEqual([(i.game, i.kind, [o for o, _ in i.options]) for i in waiting],
                         [(GAME, attention.OFFER, ["ignore"])])
        self.assertIn("older Syncthing folder to Shiroha-chan", waiting[0].text)
        self.assertIn("already", made.older_folders()[0][0].problem)
        change = made.accept(GAME)
        self.assertEqual((change.problems, change.choice), ([], ""))
        self.assertEqual(self.deck.client.writes, [])
        made.do(change)
        target, _ = self.check_moved(self.deck)
        self.assertEqual(target, dict(self.SAVES, **{"window.ini": b"deck"}))

    def test_second_device_writes_the_name_differently(self):
        """Such as with other signs around the subtitle, and a space at the end."""
        name = "〜Blue・Novel〜 "
        game = self.deck.game = dataclasses.replace(self.deck.game, name=name)
        self.deck.use(game)
        made = self.both()
        self.assertEqual([(g.name, p) for g, p in [migrate.Matcher([game]).match(self.deck.source)]],
                         [(name, "")])
        change = made.accept(name)
        self.assertEqual(change.problems, [])
        made.do(change)
        target, _ = self.check_moved(self.deck)  # in the same folder as on the first device
        self.assertEqual(target, dict(self.SAVES, **{"window.ini": b"deck"}))
        self.assertEqual([p.name for p in self.deck.vnsaves.iterdir() if p.name[0] not in ".S"], [GAME])

    def test_second_device_with_other_saves(self):
        for keep, expected in (("here", b"newer"), ("synced", b"save")):
            with self.subTest(keep):
                shutil.rmtree(self.base / "pc"), shutil.rmtree(self.base / "deck")
                self.pc, self.deck = self.device("pc"), self.device("deck")
                made = self.both()
                (self.deck.source / "1.sav").write_bytes(b"newer")
                change = made.accept(GAME)
                self.assertEqual((change.problems, change.choice), ([], "keep"))
                self.assertEqual(sorted(name for name, _ in change.files[0][1]),
                                 ["1.sav", "deep/2.sav", "window.ini"])
                made.do(made.accept(GAME, keep))
                target, backup = self.check_moved(self.deck)
                self.assertEqual(target, {"1.sav": expected, "deep/2.sav": b"deep",
                                          "window.ini": b"deck"})
                self.assertEqual(backup["1.sav"], b"newer")

    def test_second_device_has_it_elsewhere(self):
        made = self.both()
        elsewhere = self.user_folders()["Documents"] / GAME
        shutil.move(self.deck.source, elsewhere)
        self.deck.source = elsewhere
        self.deck.client.folders[1]["path"] = str(elsewhere)
        made.do(made.accept(GAME))
        self.assertTrue(links.points_to(elsewhere, self.deck.vnsaves / GAME))

    def test_second_device_leaves_out_something_else(self):
        self.deck.save("deck.cfg", b"own")
        self.deck.client.ignored.add("deck.cfg")
        made = self.both()
        made.do(made.accept(GAME))
        self.assertIn("/Blue Novel/deck.cfg", self.deck.client.lines)
        self.assertEqual(self.check_moved(self.deck)[0]["deck.cfg"], b"own")

    def test_note_names_a_wrong_folder(self):
        made = self.both()
        self.deck.client.add("photos", self.base / "photos")
        (self.base / "photos/me.jpg").write_bytes(b"x")
        path = next((self.deck.vnsaves / notes.NOTES_FOLDER).glob("*.json"))
        note = json.loads(path.read_text(encoding="utf-8"))
        note["games"][0]["old_folder"] = "photos"
        path.write_text(json.dumps(note), encoding="utf-8")
        change = made.accept(GAME)
        self.assertIn("doesn’t seem to hold the saves", " ".join(change.problems))
        note["games"][0]["old_folder"] = ["photos"]
        path.write_text(json.dumps(note), encoding="utf-8")
        self.assertEqual(made.accept(GAME).problems, [])  # found by its place instead

    def test_stop_syncing_and_link_again(self):
        self.move()
        made = self.backend(self.pc)
        made.do(made.unlink(GAME))
        self.assertEqual(self.files(self.pc.source), self.SAVES)
        self.assertEqual(syncthing.folder_problem(lambda: self.pc.client, self.pc.source), "")


if __name__ == "__main__":
    unittest.main()
