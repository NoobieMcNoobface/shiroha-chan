"""Tests for sharing the saves of a switcheroo with Steam's version, on made-up folders and catalogues."""

import dataclasses
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

import test_switcheroo  # noqa: E402  (it skips this file without PySide6)
from PySide6 import QtWidgets  # noqa: E402
from shiroha import (attention, cloud, cloudsaves, helper, linking, links, notes, saves, steam,  # noqa: E402
                     steamchanges, storage)
from shiroha.linking import LinkError  # noqa: E402
from shiroha.settings import Settings  # noqa: E402
from test_cloud import COMMON, WITHOUT, shards  # noqa: E402
from test_linking import Crash, stop_at  # noqa: E402
from test_notes import TempTest  # noqa: E402

ACCOUNT = "1001"
ENGLISH, OTHER = "Maker/novel (English edition)", "Maker/NOVEL(dl)"
OURS = {"1.sav": b"ours", "slot/2.sav": b"ours too"}
THEIRS = {"1.sav": b"theirs"}


def facts(*rules):
    return {"common": COMMON, "ufs": {"quota": 5, "savefiles": {
        str(n): dict({"root": "WinMyDocuments", "path": ENGLISH, "pattern": "*"}, **rule)
        for n, rule in enumerate(rules or ({},))}}}


def write(folder, files):
    for name, content in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content)


def read(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in Path(os.path.realpath(folder)).rglob("*")
            if p.is_file()} if not links.is_link(folder) else read(Path(os.path.realpath(folder)))


class World:
    """A game in a pretend Steam with two save folders. On the Deck they are in its prefix."""

    def __init__(self, base, windows=True):
        self.base, self.root = Path(os.path.realpath(base)), Path(os.path.realpath(base)) / "Steam"
        shards(self.root, {100: facts()})
        self.prefix = None if windows else self.root / "steamapps/compatdata/100/pfx"
        self.documents = self.base / "Documents" if windows else \
            self.prefix / "drive_c/users/steamuser/Documents"
        self.documents.mkdir(parents=True)
        folder = self.root / "steamapps/common/novel"
        folder.mkdir(parents=True)
        self.game = steam.Game(100, "Novel", True, folder, None, "steam", self.prefix, self.root)
        self.exe = self.base / "Other/NOVEL(dl)/novel_dl.exe"
        write(self.exe.parent, {self.exe.name: b""})
        self.played = cloudsaves.played(self.game, {100: {"exe": str(self.exe)}})
        self.source, self.target = self.documents / OTHER, self.documents / ENGLISH
        self.journal = linking.Journal(self.base / "state")

    def record(self, *names, root="2"):
        path = self.root / "userdata" / ACCOUNT / "100/remotecache.vdf"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('"100"\n{\n\t"ChangeNumber"\t\t"5"\n\t"ostype"\t\t"16"\n%s}\n' % "".join(
            '\t"%s"\n\t{\n\t\t"root"\t\t"%s"\n\t\t"size"\t\t"4"\n\t\t"syncstate"\t\t"1"\n\t}\n' % (name, root)
            for name in names), encoding="utf-8")
        return path

    def folder(self):
        found, = cloudsaves.folders(self.game, ACCOUNT)
        return found

    def plan(self, **more):
        return cloudsaves.make_plan(self.played, self.folder(), self.source, ACCOUNT, programs=[], **more)

    def share(self, **more):
        return cloudsaves.share(self.played, self.folder(), self.source, ACCOUNT, self.journal, programs=[], **more)

    def undo(self):
        return linking.undo(self.journal.cloud_links()[0], self.journal, self.played, [])

    def sets(self):
        """The contents of all folders beside the two, without following links."""
        return [read(p) for p in self.target.parent.iterdir() if not links.is_link(p)]


class Folders(TempTest):
    def setUp(self):
        super().setUp()
        self.documents = None
        patch = mock.patch.object(saves, "windows_user_folders",
                                  side_effect=lambda: {"Documents": self.world.documents})
        patch.start()
        self.addCleanup(patch.stop)
        self.world = self.new()

    def new(self, name="one"):
        self.world = World(self.base / name)
        return self.world


class CatalogueTest(Folders):
    def found(self, *rules, account=ACCOUNT):
        cloud._cache.clear()
        shards(self.world.root, {100: facts(*rules)})
        return cloudsaves.folders(self.world.game, account)

    def test_the_folder_that_steam_syncs(self):
        w = self.world
        self.assertEqual(self.found(), [cloudsaves.Folder(w.target, ENGLISH, False)])
        self.assertEqual(self.found({"path": "Maker\\x\\{64BitSteamID}\\{Steam3AccountID}"})[0].path,
                         w.documents / "Maker/x/76561197960266729/1001")
        self.assertEqual(self.found({"pattern": "*.a"}, {"pattern": "*.b", "recursive": "1"}),
                         [cloudsaves.Folder(w.target, ENGLISH, True)])
        self.assertEqual(self.found({"root": "gameinstall", "path": "save"})[0].path, w.game.folder / "save")
        self.assertEqual(self.found({"root": "WinSavedGames"}), [])  # not on this device
        for wrong in ("../x", "{Unknown}/x", "a:b", "x*"):
            self.assertEqual(self.found({"path": wrong}), [], wrong)

    def test_capitals_of_a_folder_that_is_there(self):
        (self.world.documents / "maker").mkdir()
        self.assertEqual(self.found()[0].path.parent.name, "Maker" if os.name == "nt" else "maker")

    def test_the_record(self):
        w = self.world
        self.assertIsNone(cloudsaves.recorded(w.game, ACCOUNT))
        path = w.record(ENGLISH + "/1.sav", "%WinMyDocuments%" + ENGLISH + "/SLOT/2.sav")
        self.assertEqual(cloudsaves.recorded(w.game, ACCOUNT), {
            linking.plain(ENGLISH) + "/1.sav", linking.plain(ENGLISH) + "/slot/2.sav"})
        entry = {"account": ACCOUNT, "cloud_key": ENGLISH, "target": str(w.target)}
        write(w.target, dict(OURS, **{cloud.MARKER: b"x"}))
        self.assertEqual(cloudsaves.skipped(entry, w.game), [])
        write(w.target, {"slot/config.dat": b"x"})
        self.assertEqual(cloudsaves.skipped(entry, w.game), ["slot/config.dat"])
        path.write_text('"100" {', encoding="utf-8")
        with self.assertRaisesRegex(LinkError, "couldn’t be read"):
            cloudsaves.recorded(w.game, ACCOUNT)


class ShareTest(Folders):
    def test_like_the_working_example(self):
        w = self.world
        write(w.target, dict(THEIRS, **{cloud.MARKER: b"x"}))
        write(w.source, OURS)
        plan = w.plan()
        self.assertEqual(plan.here, "different")
        self.assertIn("Choose which ones", plan.problems[0])
        entry = w.share(keep="steam")
        self.assertTrue(links.points_to(w.source, w.target))
        self.assertEqual(read(w.source)["1.sav"], b"theirs")
        self.assertEqual(read(Path(entry["backup"])), OURS)
        self.assertEqual(entry["aside"], "")
        self.assertEqual(w.journal.active_links(), [])  # it is no link into the synced folder
        self.assertEqual(len(w.journal.cloud_links()), 1)

        write(w.source, {"3.sav": b"new"})
        self.assertEqual(read(w.target)["3.sav"], b"new")
        w.undo()
        self.assertFalse(links.is_link(w.source))
        self.assertEqual(read(w.source), dict(THEIRS, **{"3.sav": b"new"}))  # without Steam's own file
        self.assertIn(cloud.MARKER, read(w.target))
        self.assertEqual(w.journal.cloud_links(), [])

    def test_keep_the_saves_of_this_version(self):
        w = self.world
        write(w.target, THEIRS)
        write(w.source, OURS)
        entry = w.share(keep="here")
        self.assertEqual(read(w.source), OURS)
        self.assertEqual(read(Path(entry["aside"])), THEIRS)
        self.assertEqual(read(Path(entry["backup"])), OURS)
        self.assertEqual(len([i for i in storage.save_backups(w.base / "x/saves", {}, w.journal.entries())]), 2)

    def test_no_choice_needed(self):
        for name, ours, here in (("same", THEIRS, "same"), ("empty", {}, "empty")):
            w = self.new(name)
            write(w.target, dict(THEIRS, **{cloud.MARKER: b"x"}))
            w.source.mkdir()
            write(w.source, ours)
            self.assertEqual((w.plan().here, w.plan().problems), (here, []))
            w.share()
            self.assertEqual(read(w.source)["1.sav"], b"theirs")

    def test_steam_first_has_to_download(self):
        w = self.world
        write(w.source, OURS)
        self.assertIn("hasn’t synced this game on this device yet", w.plan().problems[0])
        w.record(ENGLISH + "/1.sav")
        self.assertIn("aren’t on this device yet. Start", w.plan().problems[0])
        w.record("Maker/else/1.sav")
        self.assertIn("They are on pc.", w.plan(elsewhere=["pc"]).problems[0])
        for number, empty in enumerate((False, True)):  # Steam Cloud really has none
            w = self.new("none %d" % number)
            write(w.source, OURS)
            w.record()
            if empty:
                w.target.mkdir()
            self.assertEqual((w.plan().problems, w.plan().new), ([], not empty))
            w.share()
            self.assertEqual(read(w.target), OURS)
        w = self.new("nothing")
        w.source.mkdir(parents=True)
        w.record()
        self.assertIn("There are no saves yet", w.plan().problems[0])

    def test_a_folder_that_is_not_there(self):
        w = self.world
        write(w.target, THEIRS)
        self.assertIn("doesn’t exist", w.plan().problems[0])
        entry = w.share(create=True)
        self.assertEqual((read(w.source), entry["backup"]), (THEIRS, ""))

    def refused(self, w, text, **more):
        before = sorted(str(p) for p in w.base.rglob("*"))
        with self.assertRaisesRegex(LinkError, text):
            cloudsaves.share(w.played, more.pop("folder", None) or w.folder(), w.source, ACCOUNT, w.journal,
                             keep="here", **dict({"programs": []}, **more))
        self.assertEqual(before, sorted(str(p) for p in w.base.rglob("*")))

    def test_refusals_change_nothing(self):
        def ready(name):
            w = self.new(name)
            write(w.target, THEIRS)
            write(w.source, OURS)
            return w

        w = ready("a")
        self.refused(w, "Still open", programs=[str(w.exe)])
        w = ready("b")
        self.refused(w, "holds more than saves", folder=cloudsaves.Folder(w.documents, "", True))
        self.refused(w, "syncs this folder already", folder=cloudsaves.Folder(w.source, OTHER, False))
        self.refused(w, "syncs this folder already", folder=cloudsaves.Folder(w.source.parent, "Maker", True))
        self.refused(w, "overlap", folder=cloudsaves.Folder(w.source / "slot", OTHER + "/slot", True))
        (w.source / ".stfolder").mkdir()
        self.refused(w, "Syncthing")
        w = ready("c")
        (w.target / ".stfolder").mkdir()
        self.refused(w, "The Steam game’s save folder is in a Syncthing folder")
        w = ready("d")
        links.make_link(w.source / "inner", w.game.folder)
        self.refused(w, "link inside")
        w = ready("e")
        write(w.source, {"x.exe": b""})
        self.refused(w, "There is a program")

    def test_a_link_that_works_is_left_alone(self):
        w = self.world
        write(w.target, THEIRS)
        links.make_link(w.source, w.target)
        self.refused(w, "already a link to .*left alone")
        links.remove_link(w.source)
        write(w.source, OURS)
        w.target.rename(w.base / "real")
        links.make_link(w.target, w.base / "real")
        self.refused(w, "itself a link")

    def test_saves_that_change_meanwhile(self):
        for step, folder in (("copied", "source"), ("published", "source"), ("copied", "target")):
            w = self.new(step + folder)
            write(w.target, THEIRS)
            write(w.source, OURS)

            def late(name, step=step, w=w, folder=folder):
                if name == step:
                    write(getattr(w, folder), {"late.sav": b"late"})

            with mock.patch.object(linking, "checkpoint", late), self.assertRaises(LinkError):
                w.share(keep="here")
            more = {"late.sav": b"late"}
            self.assertEqual(read(w.source), dict(OURS, **more if folder == "source" else {}))
            self.assertEqual(read(w.target), dict(THEIRS, **more if folder == "target" else {}))

    def interrupted(self, prepare, error, **more):
        """Stop at each step. Yields the world after the repair."""
        number = 0
        while True:
            number += 1
            w = self.new("%s %d %s %s" % (type(error).__name__, number, prepare.__name__, more.get("keep")))
            prepare(w)
            with stop_at(number, error) as passed:
                try:
                    w.share(**more)
                except (Crash, LinkError):
                    pass
            if len(passed) < number:
                self.assertGreater(number, 4)
                return
            linking.recover(w.journal)
            self.assertEqual(w.journal.unfinished(), [], number)
            yield number, w

    def test_interrupted_at_every_step(self):
        def both(w):
            write(w.target, THEIRS)
            write(w.source, OURS)

        def only_ours(w):
            write(w.source, OURS)
            w.record()

        def only_theirs(w):
            write(w.target, THEIRS)

        for error in (Crash(), OSError("disk trouble")):
            for prepare, more in ((both, {"keep": "here"}), (both, {"keep": "steam"}), (only_ours, {}),
                                  (only_theirs, {"create": True})):
                for number, w in self.interrupted(prepare, error, **more):
                    with self.subTest(step=number, prepare=prepare.__name__, error=repr(error), **more):
                        kept = w.sets()
                        if prepare is not only_theirs:
                            self.assertIn(OURS, kept)
                        if prepare is not only_ours:
                            self.assertIn(THEIRS, kept)
                        if links.is_link(w.source):
                            self.assertEqual(read(w.source), OURS if prepare is only_ours
                                             or more.get("keep") == "here" else THEIRS)
                            continue
                        # Everything is as it was, and it works the next time.
                        self.assertEqual(w.target.exists(), prepare is not only_ours)
                        self.assertEqual(w.source.exists(), prepare is not only_theirs)
                        time.sleep(0.01)
                        w.share(**more)
                        self.assertTrue(links.points_to(w.source, w.target))

    def test_undo_interrupted_at_every_step(self):
        for number in range(1, 20):
            w = self.new("undo %d" % number)
            write(w.target, dict(THEIRS, **{cloud.MARKER: b"x"}))
            write(w.source, OURS)
            w.share(keep="steam")
            with stop_at(number, Crash()) as passed:
                try:
                    w.undo()
                except Crash:
                    pass
            linking.recover(w.journal)
            self.assertEqual(w.journal.unfinished(), [])
            self.assertEqual(read(w.source)["1.sav"], b"theirs")
            self.assertEqual(read(w.target)["1.sav"], b"theirs")
            if len(passed) < number:
                return
        self.fail("it never ended")


class DeckFoldersTest(TempTest):
    def test_inside_the_prefix(self):
        w = World(self.base, windows=False)
        with mock.patch.object(saves.sys, "platform", "linux"):
            write(w.target, THEIRS)
            write(w.source, OURS)
            folder, = cloudsaves.folders(w.game, ACCOUNT)
            self.assertEqual(folder.path, w.target)
            where = notes.describe_place(w.played, w.source)
            self.assertEqual(where, {"place": "Documents", "inside": OTHER})
            self.assertEqual(notes.local_folder(where, w.played), w.source)
            fresh = dataclasses.replace(w.game, prefix=None)
            self.assertEqual(cloudsaves.folders(fresh, ACCOUNT), [])  # before the first launch


class ProtonTest(TempTest):
    def test_its_own_folders_are_hidden(self):
        w = World(self.base, windows=False)
        with mock.patch.object(saves.sys, "platform", "linux"):
            write(w.prefix / "drive_c/users/steamuser/AppData/Roaming/wine_gecko", {"prefs.js": b"x"})
            write(w.source, OURS)
            self.assertEqual([c.path for c in saves.find(w.played).candidates], [w.source])


class HelperTest(Folders):
    def setUp(self):
        super().setUp()
        w = self.world
        self.state, self.lines = w.base / "state", []
        settings = Settings(self.state)
        settings.vnsaves = w.base / "sync/saves"
        (settings.vnsaves / ".stfolder").mkdir(parents=True)
        for patch in (
            mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
                w.root, [w.root], [w.game], [])),
            mock.patch.object(steamchanges.SteamChanges, "switches", return_value={
                100: {"name": "Novel", "account": ACCOUNT, "exe": str(w.exe)}}),
            mock.patch.object(helper.syncthing, "folder_problem", return_value=""),
            mock.patch.object(helper.syncthing, "other_folders", return_value=[]),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.tool = helper.Helper(w.root, self.state, True, self.lines.append,
                                  mock.Mock(side_effect=helper.SyncthingError("Off.")))
        self.tool.list.add([w.game], [w.game])
        self.tool._watch()

    def play(self, save=None):
        now = time.time()
        program = {str(self.world.exe): {7}}  # also if Steam stops counting too early
        self.tool.tick(program, now - 20)
        if save:
            save()
        self.tool.tick({}, now - helper.GRACE)
        self.tool.tick({}, now)
        return now

    def waiting(self):
        return attention.Store(self.state).items()

    def test_files_that_steam_skipped(self):
        w = self.world
        write(w.target, THEIRS)
        write(w.source, THEIRS)
        w.share()
        old = w.record(ENGLISH + "/1.sav")
        os.utime(old, (1, 1))
        now = self.play(lambda: write(w.source, {"2.dat": b"x"}))
        self.tool.tick({}, now + 30)
        self.assertTrue(self.tool._cloud_checks)  # Steam gets some time
        self.tool.tick({}, now + 120)
        self.assertEqual(self.waiting(), [])  # its record is older than the session, so this says nothing
        self.assertFalse(w.journal.cloud_links()[0].get("checked"))

        now = self.play()
        w.record(ENGLISH + "/1.sav")
        self.tool.tick({}, now + 120)
        item, = self.waiting()
        self.assertEqual((item.kind, item.text), (attention.SKIPPED, "Steam Cloud didn’t sync 1 file: 2.dat."))
        self.assertEqual(attention.Store(self.state).questions(), [item])  # nothing to answer elsewhere
        self.assertTrue(w.journal.cloud_links()[0]["checked"])
        attention.Store(self.state).clear("Novel")
        now = self.play()
        self.tool.tick({}, now + 120)
        self.assertEqual(self.waiting(), [])  # only after the first session

        note = json.loads(next((w.base / "sync/saves" / notes.NOTES_FOLDER).glob("*.json")).read_text("utf-8"))
        self.assertEqual(note["cloud"], [{"place": "Documents", "inside": OTHER, "steam_id": 100}])
        self.assertEqual(notes.read_others(w.base / "sync/saves", "x")[0]["cloud"], note["cloud"])
        self.assertEqual(note["games"], [])

    def test_all_synced(self):
        w = self.world
        write(w.target, THEIRS)
        w.share(create=True)
        w.record(ENGLISH + "/1.sav")
        self.tool.tick({}, self.play() + 120)
        self.assertEqual(self.waiting(), [])
        self.assertIn("Steam Cloud has synced all saves of Novel", "\n".join(self.lines))

    def test_it_never_asks_about_steam_cloud(self):
        self.play(lambda: write(self.world.source, OURS))
        self.assertEqual(self.waiting(), [])
        self.assertFalse(links.is_link(self.world.source))

    def test_without_steam_cloud_it_is_like_any_other_game(self):
        shards(self.world.root, {100: WITHOUT})
        self.play(lambda: write(self.world.source, OURS))
        item, = self.waiting()
        self.assertIn("1 folder is possible", item.text)
        self.assertEqual(attention.Store(self.state).folder_for("Novel", "folder-1"), self.world.source)

    def test_strange_notes_are_left_out(self):
        for wrong in (5, {}, {"steam_id": "1", "place": "Documents", "inside": "x"},
                      {"steam_id": 1, "place": "Documents", "inside": "../x"}):
            self.assertFalse(notes._is_shared(wrong), wrong)


class PageTest(test_switcheroo.Base):
    """The pages. The change in Steam itself is tested with the other switcheroos."""

    def setUp(self):
        super().setUp()
        self.documents = self.base / "Documents"
        self.documents.mkdir()
        self.source, self.target = self.documents / OTHER, self.documents / ENGLISH
        patches = [mock.patch.object(saves, "windows_user_folders", return_value={"Documents": self.documents}),
                   mock.patch.object(steamchanges.SteamChanges, "switches", side_effect=lambda: {100: {
                       "name": "Eden*", "account": ACCOUNT, "exe": str(self.exe), "options": self.line,
                       "japanese": False}})]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.catalogue(facts())

    def catalogue(self, found):
        cloud._cache.clear()
        shards(self.steam.root, {100: found, 200: WITHOUT})

    def show(self, **more):
        self.open(**more)
        self.window.reload(self.window.show_games)
        self.settle()
        from shiroha.switcheroo import Switcheroos
        Switcheroos(self.window).show_saves(100, "Eden*", self.window.show_games)
        self.settle()

    def browse(self, folder):
        with mock.patch.object(type(self.window), "choose_folder", return_value=str(folder)):
            self.press("Browse")

    @unittest.skipUnless(os.name == "nt", "the folders are those of Windows")
    def test_the_whole_way(self):
        write(self.target, THEIRS)
        write(self.source, OURS)
        self.show()
        self.assertIn("Which folder does blue.exe save into?", self.text())
        self.browse(self.source)
        self.assertIn("The stand-in and the Steam game both have saves. Which ones do you want to use?", self.text())
        self.assertIn("slot/2.sav", self.text())
        self.press("Use the Steam game’s saves")
        self.assertIn("Create a link at", self.text())
        self.assertFalse(links.is_link(self.source))
        self.press("Use the Steam game’s save folder")
        self.assertIn("Kept as a backup", self.text())
        self.assertTrue(links.points_to(self.source, self.target))
        self.press("Got it")
        self.assertIn("Steam Cloud syncs the stand-in’s saves", self.text())
        self.press("Back")
        self.window.reload(self.window.show_games)
        self.settle()
        self.press("Eden*, Synced by Steam", "Stop using the Steam game’s save folder",
                   "Stop using the Steam game’s save folder")
        self.assertFalse(links.is_link(self.source))
        self.assertEqual(read(self.source), THEIRS)

    @unittest.skipUnless(os.name == "nt", "the folders are those of Windows")
    def test_preview_changes_nothing(self):
        write(self.target, THEIRS)
        write(self.source, THEIRS)
        self.show(preview=True)
        self.browse(self.source)
        self.assertIn("This will happen", self.text())
        self.assertFalse(next(b for b in self.window.findChildren(QtWidgets.QPushButton)
                              if "Use the Steam game’s save folder (not in preview)" in (b.accessibleName(), b.text())).isEnabled())
        with self.assertRaisesRegex(LinkError, "only a preview"):
            self.work.do(self.work.share_saves(100, self.source))
        self.assertFalse(links.is_link(self.source))

    @unittest.skipUnless(os.name == "nt", "the folders are those of Windows")
    def test_a_link_made_by_hand(self):
        write(self.target, THEIRS)
        links.make_link(self.source, self.target)
        self.show()
        self.browse(self.source)
        self.assertIn("so it is left alone", self.text())

    @unittest.skipUnless(os.name == "nt", "the folders are those of Windows")
    def test_a_link_made_by_hand_is_recognised(self):
        self.exe = self.base / "Games/NOVEL(dl)/novel_dl.exe"
        write(self.exe.parent, {self.exe.name: b""})
        write(self.target, THEIRS)
        write(self.documents / "NOVEL(dl)", OURS)  # another folder that fits is not offered then
        links.make_link(self.source, self.target)
        self.show()
        self.assertIn("You have set this up yourself, and it works.", self.text())
        self.assertNotIn("Browse", self.buttons())
        self.assertNotIn("Use this folder", self.buttons())
        self.assertNotIn("Stop using the Steam game’s save folder", self.buttons())

        links.remove_link(self.source)
        links.make_link(self.source, self.exe.parent)  # leads somewhere else
        self.window.show_games()
        self.show()
        self.assertIn("already a link to", self.text())
        self.assertIn("Use this folder", self.buttons())

    @unittest.skipUnless(os.name == "nt", "the folders are those of Windows")
    def test_the_second_device(self):
        """It suggests the folder of the first one, and waits for Steam to download the saves."""
        self.open()
        vnsaves = self.base / "sync/saves"
        (vnsaves / ".stfolder").mkdir(parents=True)
        self.work.settings.vnsaves = vnsaves
        note = notes.make_note({"id": "bbb", "name": "deck"}, [], [], shared=[
            {"app_id": 100, "source": "x", "where": {"place": "Documents", "inside": OTHER}}])
        notes.publish(vnsaves, note)
        found = self.work.shared_saves(100)
        self.assertEqual([(o.key, o.text) for o in found.folders],
                         [(self.source, "Not there yet. The same folder as on deck")])
        change = self.work.share_saves(100, self.source)
        self.assertIn("Start it once through Steam", change.problems[0])
        write(self.target, THEIRS)
        change = self.work.share_saves(100, self.source)
        self.assertEqual(change.problems, [])
        self.work.do(change)
        self.assertEqual(read(self.source), THEIRS)

    def test_no_steam_cloud(self):
        self.catalogue(WITHOUT)
        self.show()
        self.assertIn("The Steam game doesn’t use Steam Cloud", self.text())
        self.press("Look for its saves")
        self.assertIn("No save folder was found", self.text())

    def test_no_folder_is_known(self):
        self.catalogue({"common": COMMON, "ufs": {"quota": 5, "maxnumfiles": 1}})
        self.show()
        self.assertIn("Steam doesn’t tell which folder it syncs", self.text())

    def test_several_folders(self):
        self.catalogue(facts({}, {"path": "Maker/config"}))
        self.open()
        write(self.source, OURS)
        change = self.work.share_saves(100, self.source)
        self.assertEqual(len(change.options), 2 if os.name == "nt" else 0)
        write(self.target, THEIRS)  # only this one has files
        self.assertIn("The stand-in and the Steam game both have saves", self.work.share_saves(100,
                      self.source).question)


if __name__ == "__main__":
    unittest.main()
