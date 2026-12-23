"""Tests for packing a game and checking one that arrived. Everything happens in temporary folders."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from shiroha import __main__ as cli  # noqa: E402
from shiroha import linking, links, packing, shortcuts, steam  # noqa: E402
from shiroha.linking import LinkError  # noqa: E402

DEVICE = "0123456789ab"
GAME = {"novel.exe": b"exe", "Data/Voice.arc": b"voice", "data2/絵.arc": b"pictures", "readme.txt": b"read"}


class Crash(BaseException):
    """Stands for a power cut: no cleanup code may run after it."""


class PackingTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(os.path.realpath(temp.name))
        self.game = self.base / "games/Blue Novel"
        self.transfer = self.base / "sync/Shiroha-chan transfer"
        self.vnsaves = self.base / "sync/Shiroha-chan saves"
        for folder in (self.transfer, self.vnsaves):
            (folder / ".stfolder").mkdir(parents=True)
        for name, content in GAME.items():
            self.write(name, content)

    def write(self, name, content=b"x", top=None):
        path = (top or self.game) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def plan(self, title="Blue Novel", exe="novel.exe", **options):
        options.setdefault("programs", [])
        return packing.make_plan(title, options.pop("folder", self.game), self.game / exe,
                                 self.transfer, self.vnsaves, **options)

    def pack(self, plan=None, **options):
        return packing.pack(plan or self.plan(), self.transfer, DEVICE, self.base / "state", **options)

    def names(self, plan):
        return {name for name, _, _ in plan.files}

    def out(self, plan):
        return {item.path: item.why for item in plan.left_out}

    def drafts(self):
        return list((self.base / "sync" / linking.WAITING_FOLDER).glob("*"))

    def everything(self, top):
        return {path.relative_to(top).as_posix(): path.read_bytes() if path.is_file() else None
                for path in top.rglob("*")}

    # ------------------------------------------------------------ what is sent

    def test_the_copy_is_the_same_and_the_game_stays_as_it_was(self):
        os.utime(self.game / "readme.txt", (1_000_000_000, 1_000_000_000))
        (self.game / "empty").mkdir()
        before, seen = self.everything(self.game), []
        path = self.pack(progress=lambda done, size: seen.append((done, size)))
        found = packing.read(path)
        packing.check(found)
        self.assertEqual({name: Path(packing.file_in(found, name)).read_bytes()
                          for name, _, _ in found.files}, GAME)
        self.assertEqual((found.title, found.exe, found.folder, found.kind, found.device, found.folders),
                         ("Blue Novel", "novel.exe", "Blue Novel", packing.GAME, DEVICE, ("empty",)))
        self.assertTrue((path / "game/empty").is_dir())
        self.assertEqual((path / "game/readme.txt").stat().st_mtime, 1_000_000_000)
        self.assertEqual(self.everything(self.game), before)
        self.assertEqual(seen[-1], (found.size, found.size))
        self.assertEqual(packing.packages(self.transfer), [path])
        self.assertEqual(self.drafts(), [])

    def test_the_note_holds_no_paths_of_this_device(self):
        text = (self.pack() / packing.NOTE).read_text(encoding="utf-8")
        self.assertNotIn(self.base.name, text)

    def test_linked_saves_and_their_backup_are_never_sent(self):
        self.write("savedata/1.sav", b"save")
        game = steam.Game(1, "Blue Novel", False, self.game, self.game / "novel.exe", "exe", None)
        linking.link(game, self.game / "savedata", self.vnsaves, linking.Journal(self.base / "state"),
                     programs=[])
        self.assertTrue(links.is_link(self.game / "savedata"))
        backup = next(p.name for p in self.game.iterdir() if ".backup-" in p.name)
        # Even if the user asks for them
        plan = self.plan(send=["savedata", backup])
        self.assertEqual(self.out(plan), {"savedata": packing.SAVES, backup: packing.SAVES})
        self.assertEqual((self.names(plan), plan.warnings), (set(GAME), []))
        path = self.pack(plan)
        self.assertEqual(packing.read(path).saves, ("savedata",))
        self.assertNotIn(b"save", self.everything(path).values())

    def test_what_looks_like_saves_is_left_out_until_the_user_wants_it(self):
        self.write("UserData/a/1.dat", b"save")
        self.write("save01.dat", b"save")
        self.write("Data/quick.ksd", b"save")
        self.write("save.dll", b"a program")
        self.write("save_button.png", b"a picture")
        plan = self.plan()
        self.assertEqual(set(self.out(plan).values()), {packing.MAYBE})
        left = {item.path for item in plan.left_out}
        self.assertTrue({"UserData", "save01.dat"} <= left, left)
        self.assertTrue({"save.dll", "save_button.png", "novel.exe"} <= self.names(plan))
        item = next(i for i in plan.left_out if i.path == "UserData")
        self.assertEqual((item.files, item.size), (1, 4))
        self.assertGreater(item.newest, 0)
        plan = self.plan(send=["userdata"])
        self.assertIn("UserData/a/1.dat", self.names(plan))
        self.assertIn("save01.dat", self.out(plan))

    def test_saves_among_the_data_of_the_game_do_not_hide_the_data(self):
        self.write("Data/quick.ksd", b"save")
        self.write("save/novel2.exe")
        self.write("save/deep/1.sav", b"save")
        (self.game / "savedata").mkdir()
        plan = self.plan(exe="save/novel2.exe")
        self.assertEqual(self.out(plan), dict.fromkeys(("Data/quick.ksd", "save/deep/1.sav"), packing.MAYBE))
        self.assertTrue(set(GAME) <= self.names(plan))
        self.assertIn("savedata", plan.folders)

    def test_folders_that_syncthing_has_are_saves(self):
        self.write("progress/.stfolder/x")
        self.write("progress/1.bin")
        self.write(".stversions/old.bin")
        self.assertEqual(self.out(self.plan()),
                         {"progress": packing.SAVES, ".stversions": packing.SAVES})

    def test_files_for_the_pc_stay_there(self):
        self.write("steam-launch.bat")
        self.write("novel.exe.le.config")
        (self.game / "steam_appid.txt").mkdir()
        self.assertEqual(self.out(self.plan()), dict.fromkeys(
            ("steam-launch.bat", "novel.exe.le.config", "steam_appid.txt"), packing.PC_ONLY))
        # As a file it belongs to the game
        (self.game / "steam_appid.txt").rmdir()
        self.write("steam_appid.txt", b"480")
        self.assertIn("steam_appid.txt", self.names(self.plan()))

    def test_other_links_are_not_followed_but_mentioned(self):
        self.write("private.txt", b"private", self.base / "elsewhere")
        links.make_link(self.game / "more", self.base / "elsewhere")
        plan = self.plan()
        self.assertEqual(self.out(plan), {"more": packing.LINK})
        self.assertIn("more is a link to", plan.warnings[0])
        self.assertNotIn(b"private", self.everything(self.pack(plan)).values())

    def test_an_installer(self):
        self.write("setup.exe")
        plan = self.plan(exe="setup.exe", installer=True)
        self.assertEqual(packing.read(self.pack(plan)).kind, packing.INSTALLER)

    # ------------------------------------------------------------ names

    def test_the_folder_keeps_its_name_on_the_deck(self):
        game = self.base / "games/シュヴァルツェスマーケン 紅血の紋章"
        os.rename(self.game, game)
        self.game = game
        exe = "シュヴァルツェスマーケンA.exe"
        os.rename(game / "novel.exe", game / exe)
        plan = self.plan(title="紅血の紋章", exe=exe)
        self.assertEqual((plan.folder, plan.exe, plan.problems), (game.name, exe, []))
        found = packing.read(self.pack(plan))
        self.assertEqual((found.folder, found.exe, found.title), (game.name, exe, "紅血の紋章"))
        self.assertTrue(found.path.name.startswith(game.name + "-"))
        packing.check(found)
        for name in ("Alice's Tale & Co", "Da Capo I", "紅血"):
            self.assertEqual(self.plan(exe=exe, name=name).folder, name)

    def test_folder_names_that_can_not_be(self):
        for name in ("", " ", "a/b", "a\\b", "a:b", 'a"b', "a\nb", ".hidden", "end.", "end ", "あ" * 81):
            self.assertTrue(packing.name_problem(name), name)
            self.assertTrue(self.plan(name=name or " ").problems, name)
        self.assertEqual(packing.name_problem("あ" * 80), "")

    def test_japanese_names_with_marks_on_their_own(self):
        apart = unicodedata.normalize("NFD", "ブブ.arc")
        self.write("音/" + apart, b"sound")
        found = packing.read(self.pack())
        self.assertIn("音/" + apart, {name for name, _, _ in found.files})
        self.assertIn(unicodedata.normalize("NFC", apart),
                      [p.name for p in (found.path / "game/音").iterdir()])
        packing.check(found)

    def test_names_that_the_deck_can_not_have(self):
        self.assertTrue(packing._name_problems(["a/" + "あ" * 86]))
        self.assertTrue(packing._name_problems(["\ud800.arc"]))
        self.assertTrue(packing._name_problems(["ブ.arc", unicodedata.normalize("NFD", "ブ.arc")]))
        self.assertEqual(packing._name_problems(["a/" + "あ" * 85, "a/b", "a/c"]), [])

    def test_names_that_windows_can_not_have(self):
        for name in ("a:b.txt", "what?.txt", "a\\b", "dir./x", "end ", "aux", "CON.txt", "a\tb"):
            self.assertIn("Windows", " ".join(packing._name_problems(["ok.txt", name])), name)
        for names in (["A.txt", "a.txt"], ["Data/1.arc", "data/2.arc"]):
            problem, = packing._name_problems(names)
            self.assertIn("only differ in", problem)
        self.assertEqual(packing._name_problems(["Data/1.arc", "Data/2.arc", "console.txt", ".hidden", "COM/x"]), [])

    def test_very_long_paths(self):
        deep = "/".join(["folder" * 8] * 6) + "/end.arc"
        target = packing._reach(self.game / deep)
        os.makedirs(os.path.dirname(target))
        with open(target, "wb") as handle:
            handle.write(b"deep")
        self.addCleanup(shutil.rmtree, packing._reach(self.game), True)
        path = self.pack()
        self.addCleanup(shutil.rmtree, packing._reach(path), True)
        found = packing.read(path)
        self.assertIn(deep, {name for name, _, _ in found.files})
        packing.check(found)

    # ------------------------------------------------------------ problems

    def problem(self, text, **options):
        plan = self.plan(**options)
        self.assertIn(text, " ".join(plan.problems))
        with self.assertRaises(LinkError):
            self.pack(plan)
        self.assertEqual(packing.packages(self.transfer), [])

    def test_refusals(self):
        other = steam.Game(2, "Red Novel", False, self.game / "red", None, "exe", None)
        self.problem("other games too: Red Novel", others=[other])
        self.problem("Still open: novel.exe", programs=[str(self.game / "novel.exe")])
        self.problem("needs a name", title=" ")
        self.problem("doesn’t exist", exe="missing.exe")
        self.problem("isn’t in the folder", folder=self.game / "Data")
        self.problem("overlap", folder=self.base)
        with mock.patch.object(Path, "home", return_value=self.game):
            self.problem("far more than one game")
        usage = mock.Mock(free=packing.SPARE)
        with mock.patch.object(packing.shutil, "disk_usage", return_value=usage):
            self.problem("isn’t enough free space")
        shutil.rmtree(self.transfer / ".stfolder")
        self.problem("Syncthing doesn’t use")

    def test_a_game_that_changes_while_it_is_copied(self):
        plan = self.plan()
        self.write("readme.txt", b"a longer text")
        with self.assertRaisesRegex(LinkError, "changed while it was copied"):
            self.pack(plan)
        self.assertEqual((packing.packages(self.transfer), self.drafts()), ([], []))

    def test_the_user_stops_it(self):
        def stop(done, size):
            raise LinkError("Stopped.")

        with self.assertRaisesRegex(LinkError, "Stopped"):
            self.pack(progress=stop)
        self.assertEqual((packing.packages(self.transfer), self.drafts()), ([], []))

    def test_power_cuts(self):
        before, passed = self.everything(self.game), []
        with mock.patch.object(packing, "checkpoint", passed.append):
            shutil.rmtree(self.pack())
        self.assertGreater(len(passed), len(GAME))
        # Saves that wait in the same folder belong to linking.py
        save = self.write("link-1/1.sav", b"save", self.base / "sync" / linking.WAITING_FOLDER)
        for stop in range(1, len(passed) + 1):
            count = []

            def checkpoint(name):
                count.append(name)
                if len(count) == stop:
                    raise Crash()

            with mock.patch.object(packing, "checkpoint", checkpoint), self.assertRaises(Crash):
                self.pack()
            for path in packing.packages(self.transfer):
                packing.check(packing.read(path))
                shutil.rmtree(path)
            packing.clean(self.transfer, self.base / "state")
            self.assertEqual(self.drafts(), [save.parent])
        self.assertEqual(save.read_bytes(), b"save")
        self.assertEqual(self.everything(self.game), before)

    # ------------------------------------------------------------ arriving

    def test_every_order_of_arriving(self):
        path = self.pack()
        there = self.base / "deck" / path.name
        there.mkdir(parents=True)
        self.assertIsNone(packing.read(there))  # the list is not here yet
        shutil.copy(path / packing.NOTE, there)
        found, before = packing.read(there), -1
        self.assertEqual(packing.arrived(found)[0], 0)
        for name, _, _ in found.files:
            self.assertFalse(packing.is_complete(found))
            with self.assertRaisesRegex(LinkError, "hasn’t arrived completely"):
                packing.check(found)
            self.write("game/" + name, (path / "game" / name).read_bytes(), there)
            self.assertGreater(packing.arrived(found)[0], before)
            before = packing.arrived(found)[0]
        self.assertTrue(packing.is_complete(found))
        packing.check(found)

    def test_damaged_files(self):
        found = packing.read(self.pack())
        self.write("game/readme.txt", b"dear", found.path)  # the same size
        self.assertTrue(packing.is_complete(found))
        with self.assertRaisesRegex(LinkError, "readme.txt"):
            packing.check(found)

    def test_files_behind_a_link_do_not_count(self):
        found = packing.read(self.pack())
        data = found.path / "game/Data"
        os.rename(data, self.base / "outside")
        links.make_link(data, self.base / "outside")
        self.assertFalse(packing.is_complete(found))
        with self.assertRaises(LinkError):
            packing.check(found)

    def test_extra_files_are_not_part_of_the_game(self):
        found = packing.read(self.pack())
        self.write("game/extra.dll", b"bad", found.path)
        packing.check(found)
        self.assertNotIn("extra.dll", {name for name, _, _ in found.files})

    def test_bad_lists_are_refused(self):
        path = self.pack()
        note = path / packing.NOTE
        good = json.loads(note.read_text(encoding="utf-8"))
        digest = "0" * 64
        for change in (
                {"files": [["../novel.exe", 1, digest]], "exe": "../novel.exe"},
                {"files": [["/novel.exe", 1, digest]], "exe": "/novel.exe"},
                {"files": [["C:/novel.exe", 1, digest]], "exe": "C:/novel.exe"},
                {"files": [["a\\b.exe", 1, digest]], "exe": "a\\b.exe"},
                {"files": [["a//b.exe", 1, digest]], "exe": "a//b.exe"},
                {"files": good["files"] + [good["files"][0]]},
                {"files": [["novel.exe", -1, digest]]}, {"files": [["novel.exe", 1, "x"]]},
                {"files": []}, {"files": None}, {"files": [1]}, {"exe": "other.exe"}, {"exe": None},
                {"folders": [".."]}, {"saves": ["../x"]}, {"folders": None}, {"folder": "../x"},
                {"folder": ".hidden"}, {"folder": ""}, {"folder": None}, {"title": "a\nb"}, {"title": 1},
{"kind": "other"},
                {"kind": []}, {"device": "../../etc"}, {"sent": "now"}, {"format": 0},
                {"sort_as": 5}, {"sort_as": "a\nb"}, {"sort_as": None}):
            note.write_text(json.dumps(dict(good, **change)), encoding="utf-8")
            with self.assertRaisesRegex(LinkError, "damaged", msg=change):
                packing.read(path)
        for text in ("", "[]", "{}", "null", "{", "[" * 100000):
            note.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(LinkError, "damaged", msg=text[:9]):
                packing.read(path)
        note.write_text(json.dumps(dict(good, format=2)), encoding="utf-8")
        with self.assertRaisesRegex(LinkError, "newer version"):
            packing.read(path)
        note.write_text(json.dumps(dict(good, later="unknown")), encoding="utf-8")
        self.assertEqual(packing.read(path).title, "Blue Novel")

    # ------------------------------------------------------------ the command

    def run_command(self, *arguments):
        root = self.base / "Steam"
        place = root / "userdata/1/config/shortcuts.vdf"
        if not place.exists():
            made = shortcuts.Shortcut(0x80000001, "Blue Novel", '"%s"' % (self.game / "novel.exe"),
                                      str(self.game))
            place.parent.mkdir(parents=True)
            place.write_bytes(shortcuts.add(shortcuts.EMPTY, made, sys.platform == "win32"))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli.main(["send", *arguments, "--steam", str(root), "--state", str(self.base / "state")])
        return code, output.getvalue()

    def test_preview(self):
        self.write("savedata/1.sav", b"save")
        before = self.everything(self.base / "games"), self.everything(self.base / "sync")
        code, text = self.run_command("blue")
        self.assertEqual(code, 0, text)
        self.assertIn("4 files", text)
        self.assertRegex(text, r"Looks like saves[^\n]*\n    savedata \(1 file")
        self.assertIn("Nothing was copied or changed", text)
        self.assertIn("5 files", self.run_command("blue", "--include", "savedata")[1])
        self.assertEqual((self.everything(self.base / "games"), self.everything(self.base / "sync")), before)
        self.assertFalse((self.base / "state").exists())
        self.assertEqual(self.run_command("red")[0], 1)
        setup = self.write("setup.exe", top=self.base / "installers/blue")
        code, text = self.run_command("Blue Novel", "--installer", str(setup))
        self.assertEqual(code, 0, text)
        self.assertIn("its installer", text)


if __name__ == "__main__":
    unittest.main()
