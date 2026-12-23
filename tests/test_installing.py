"""Tests for installing a game that another device sent. Mock folders and a mock Steam only."""

import contextlib
import io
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
from shiroha import installing, packing, resend, shortcuts, steam, steamchanges, transfers  # noqa: E402
from shiroha.linking import WAITING_FOLDER, LinkError  # noqa: E402
from shiroha.settings import Settings  # noqa: E402

WINDOWS = sys.platform == "win32"
APART = unicodedata.normalize("NFD", "ブ.arc")  # as some programs write Japanese names
GAME = {"novel.exe": b"exe", "Data/Voice.arc": b"voice", "音/" + APART: b"sound", "readme.txt": b"read"}


class Crash(BaseException):
    """Stands for a power cut: no cleanup code may run after it."""


class InstallTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(os.path.realpath(temp.name))
        self.game = self.base / "pc/games/紅血の紋章"
        for name, content in GAME.items():
            self.write(self.game / name, content)
        self.pc_transfer = self.base / "pc/Shiroha-chan transfer"
        self.transfer = self.base / "deck/Shiroha-chan transfer"
        for folder in (self.pc_transfer, self.transfer):
            (folder / ".stfolder").mkdir(parents=True)
        self.root = self.base / "deck/Steam"
        (self.root / "userdata/1/config").mkdir(parents=True)
        self.place = self.root / "steamapps/common"
        self.place.mkdir(parents=True)
        self.state = self.base / "deck/state"
        self.changes = steamchanges.SteamChanges(self.root, self.state, windows=WINDOWS)

    def write(self, path, content=b"x"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def send(self, art=None, sort_as="", **options):
        """Pack it on the PC, and let Syncthing bring it to the Deck."""
        plan = packing.make_plan("紅血の紋章", self.game, self.game / "novel.exe", self.pc_transfer,
                                 programs=[], **options)
        plan.art, plan.sort_as = art or {}, sort_as
        sent = packing.pack(plan, self.pc_transfer, "0123456789ab", self.base / "pc/state")
        shutil.copytree(packing._reach(sent), packing._reach(self.transfer / sent.name))
        return packing.read(self.transfer / sent.name)

    def plan(self, package=None, **options):
        return installing.make_plan(package or self.send(), self.place, self.changes, self.transfer,
                                    **options)

    def installed(self, target=None):
        target = target or self.place / "紅血の紋章"
        return {path.relative_to(target).as_posix(): path.read_bytes()
                for path in target.rglob("*") if path.is_file()}

    def waiting(self):
        return [game for game in self.changes.read()["games"]]

    def test_install(self):
        before = self.installed(self.game)
        package = self.send()
        plan = self.plan(package)
        self.assertEqual(plan.problems, [])
        self.assertEqual(plan.target, self.place / "紅血の紋章")
        record = installing.install(plan, self.changes, self.state)
        self.assertEqual(self.installed(), GAME)  # every name as it was, the Japanese ones too
        self.assertIn(APART, os.listdir(plan.target / "音"))
        self.assertEqual(record["step"], installing.DONE)
        game, = self.waiting()
        self.assertEqual((game["name"], game["exe"], game["options"], game["sync"]),
                         ("紅血の紋章", '"%s"' % (plan.target / "novel.exe"), "", True))
        self.assertFalse(package.path.exists())  # cleared, so on every device
        self.assertFalse((self.place / WAITING_FOLDER).exists())
        self.assertEqual(self.installed(self.game), before)  # the original is untouched
        self.assertEqual(installing.Records(self.state).unfinished(), [])

    @unittest.skipUnless(WINDOWS, "Locale Emulator is for Windows")
    def test_japanese_locale_on_the_pc(self):
        leproc = self.base / "LE/LEProc.exe"
        self.write(leproc)
        package = self.send()
        self.assertIn("wasn’t found", self.plan(package, japanese=True).problems[0])
        plan = self.plan(package, japanese=True, leproc=str(leproc))
        self.assertEqual(plan.problems, [])
        self.assertIn("beside its exe: steam-launch.bat, steam_appid.txt, novel.exe.le.config.", " ".join(plan.notes))

        def checkpoint(name):
            if name == "placed":
                raise Crash(name)

        with mock.patch.object(installing, "checkpoint", checkpoint), self.assertRaises(Crash):
            installing.install(plan, self.changes, self.state)
        installing.recover(self.changes, self.state)
        game, = self.waiting()
        self.assertEqual((game["exe"], game["options"], game["leproc"]), (
            '"%s"' % (plan.target / "steam-launch.bat"), "novel.exe", str(leproc)))
        self.assertEqual(self.installed(), GAME)  # the rest is created just before Steam's list changes

        self.write(self.game / "steam_appid.txt", b"123")
        shutil.rmtree(self.pc_transfer)
        (self.pc_transfer / ".stfolder").mkdir(parents=True)
        package = self.send()
        other = self.base / "deck/more games"
        other.mkdir()
        self.changes.drop(game["app_id"])
        shutil.rmtree(plan.target)
        plan = installing.make_plan(package, other, self.changes, self.transfer, japanese=True, leproc=str(leproc))
        self.assertIn("a file called steam_appid.txt", " ".join(plan.problems))

    def test_pictures_come_along(self):
        art = {"cover": b"cover png", "logo": b"logo png"}
        package = self.send(art)
        self.assertEqual(package.art, ("cover", "logo"))
        self.assertEqual(packing.art_in(package), art)
        self.assertEqual(sorted(n for n, _, _ in package.files), sorted(GAME))  # not part of the game
        self.assertEqual(self.plan(package).art, art)
        plan = self.plan(package, art={"cover": b"chosen"})  # chosen on the install page
        def checkpoint(name):
            if name == "placed":  # the game is in its place, but not in Steam's changes yet
                raise Crash(name)

        with mock.patch.object(installing, "checkpoint", checkpoint), self.assertRaises(Crash):
            installing.install(plan, self.changes, self.state)
        installing.recover(self.changes, self.state)  # the pictures were kept for this
        game, = self.waiting()
        self.assertEqual(game["art"], ["cover"])
        self.assertEqual(self.changes._art(game, "cover").read_bytes(), b"chosen")
        self.assertFalse((self.state / "install-art").exists() and any((self.state / "install-art").iterdir()))

    def test_the_sort_name_comes_along(self):
        self.assertEqual(self.plan().shortcut.sort_as, "")
        package = self.send(sort_as="Schwarzesmarken 1")
        plan = self.plan(package, title="Kouketsu")
        self.assertIn("Steam sorts it by Schwarzesmarken 1", " ".join(plan.notes))
        installing.install(plan, self.changes, self.state)
        game, = self.waiting()
        self.assertEqual((game["name"], game["sort_as"]), ("Kouketsu", "Schwarzesmarken 1"))
        self.changes._write(self.changes.read(), games=[
            {key: value for key, value in game.items() if key != "sort_as"}])  # as older versions wrote it
        path, before, after, fits, refused, _ = self.changes._planned(self.changes.read())
        self.assertEqual((len(fits), refused), (1, []))
        self.assertEqual(shortcuts.find(after, game["app_id"]).sort_as, "")

    def test_an_install_that_an_older_version_began(self):
        plan = self.plan()

        def checkpoint(name):
            if name == "placed":
                raise Crash(name)

        with mock.patch.object(installing, "checkpoint", checkpoint), self.assertRaises(Crash):
            installing.install(plan, self.changes, self.state)
        records = installing.Records(self.state)
        record, = records.unfinished()
        del record["shortcut"]["sort_as"]
        records.write(record)
        installing.recover(self.changes, self.state)
        self.assertEqual(self.waiting()[0]["name"], "紅血の紋章")

    def test_pictures_that_are_still_arriving(self):
        package = self.send({"cover": b"cover png"})
        (package.path / packing.ART / "cover.png").unlink()
        self.assertIn("Its pictures are still arriving.", self.plan(package).problems)

    def test_choices(self):
        plan = self.plan(title="Kouketsu", sync=False)
        installing.install(plan, self.changes, self.state)
        game, = self.waiting()
        self.assertEqual((game["name"], game["sync"]), ("Kouketsu", False))

    @unittest.skipIf(WINDOWS, "Japanese locale is only for the Deck")
    def test_japanese_locale(self):
        installing.install(self.plan(japanese=True), self.changes, self.state)
        self.assertEqual(self.waiting()[0]["options"], shortcuts.JAPANESE)

    def test_older_graphics_mode(self):
        plan = self.plan(older=True)
        self.assertEqual(plan.shortcut.options, "" if WINDOWS else "PROTON_USE_WINED3D=1 %command%")
        self.assertEqual(self.plan().shortcut.options, "")

    def test_installer(self):
        self.write(self.game / "setup.exe")
        package = self.send()
        plan = packing.make_plan("紅血の紋章", self.game, self.game / "setup.exe", self.pc_transfer,
                                 installer=True, programs=[])
        packed = packing.pack(plan, self.pc_transfer, "0123456789ab", self.base / "pc/state")
        shutil.rmtree(package.path)
        shutil.copytree(packed, self.transfer / packed.name)
        plan = self.plan(packing.read(self.transfer / packed.name))
        self.assertIn("This is its installer", " ".join(plan.notes))
        installing.install(plan, self.changes, self.state)
        self.assertTrue(self.waiting()[0]["installer"])

    # ------------------------------------------------------------ refusals

    def refused(self, text, package=None, **options):
        package, before = package or self.send(), self.waiting()
        plan = self.plan(package, **options)
        self.assertIn(text, " ".join(plan.problems))
        with self.assertRaises(LinkError):
            installing.install(plan, self.changes, self.state)
        self.assertEqual(self.waiting(), before)
        self.assertTrue(package.path.is_dir())
        return plan

    def test_still_arriving(self):
        package = self.send()
        os.remove(packing.file_in(package, "Data/Voice.arc"))
        self.refused("still arriving", package)

    def test_a_game_is_never_replaced(self):
        package = self.send()
        self.write(self.place / "紅血の紋章/save.dat", b"mine")
        self.refused("never replaces a game", package)
        self.assertEqual(self.installed(), {"save.dat": b"mine"})

    def test_the_same_game_under_another_name(self):
        package = self.send()
        made = shortcuts.make("紅血の紋章", self.base / "elsewhere/novel.exe", 0x80000001, WINDOWS)
        self.changes.add("1", made)
        self.refused("already on this device, as 紅血の紋章", package)
        data = shortcuts.add(shortcuts.EMPTY, shortcuts.make(
            "Kouketsu", self.base / "other/紅血の紋章/novel.exe", 0x80000002, WINDOWS), WINDOWS)
        self.changes.drop(0x80000001)
        (self.root / "userdata/1/config/shortcuts.vdf").write_bytes(data)
        self.refused("as Kouketsu", package)

    def test_places_that_are_refused(self):
        package = self.send()
        for place, text in ((self.transfer, "transfer folder"), (self.base / "missing", "doesn’t exist"),
                            (Path(self.place.anchor), "whole drive")):
            plan = installing.make_plan(package, place, self.changes, self.transfer)
            self.assertIn(text, " ".join(plan.problems))
        (self.place / ".stfolder").mkdir()
        self.refused("synced by Syncthing", package)

    def test_not_enough_space(self):
        package = self.send()
        with mock.patch.object(installing.shutil, "disk_usage", return_value=mock.Mock(free=100)):
            self.refused("isn’t enough free space", package)

    def test_steam_accounts(self):
        (self.root / "userdata/2/config").mkdir(parents=True)
        self.refused("Several Steam accounts")
        installing.install(self.plan(account="2"), self.changes, self.state)
        self.assertEqual(self.changes.read()["account"], "2")

    # ------------------------------------------------------------ while it installs

    def test_nothing_is_checked_while_it_installs(self):
        package = self.send()
        self.write(Path(packing.file_in(package, "readme.txt")), b"dear")  # the same size
        plan = self.plan(package)
        with mock.patch.object(installing.copying.hashlib, "sha256", side_effect=AssertionError):
            installing.install(plan, self.changes, self.state)
        self.assertEqual(self.installed()["readme.txt"], b"dear")
        self.assertFalse(package.path.exists())
        found = installing.verify(installing.Records(self.state).installed()[-1])
        self.assertEqual((found.changed, found.missing, found.total), (["readme.txt"], [], len(GAME)))

    def test_something_appears_in_its_place(self):
        package = self.send()
        plan = self.plan(package)
        self.write(plan.target / "other.txt", b"other")
        with self.assertRaisesRegex(LinkError, "appeared"):
            installing.install(plan, self.changes, self.state)
        self.assertEqual(self.installed(), {"other.txt": b"other"})
        self.assertTrue(package.path.is_dir())
        self.assertEqual(self.waiting(), [])

    def test_power_cuts(self):
        passed = []
        with mock.patch.object(installing, "checkpoint", passed.append):
            installing.install(self.plan(), self.changes, self.state)
        self.assertGreater(len(passed), len(GAME))
        for stop in range(1, len(passed) + 1):
            shutil.rmtree(self.place)
            self.place.mkdir()
            self.changes.path.unlink()
            package, count = self.send(), []

            def checkpoint(name):
                count.append(name)
                if len(count) == stop:
                    raise Crash()

            with mock.patch.object(installing, "checkpoint", checkpoint), self.assertRaises(Crash):
                installing.install(self.plan(package), self.changes, self.state)
            installing.recover(self.changes, self.state)
            self.assertTrue(self.place.is_dir(), stop)
            self.assertEqual(installing.Records(self.state).unfinished(), [])
            self.assertFalse((self.place / WAITING_FOLDER).exists(), stop)
            if not (self.place / "紅血の紋章").exists():
                self.assertEqual(self.waiting(), [], stop)
                self.assertTrue(packing.is_complete(package), stop)  # it can be installed again
                installing.install(self.plan(package), self.changes, self.state)
            self.assertEqual(self.installed(), GAME, stop)
            self.assertEqual(len(self.waiting()), 1, stop)
            self.assertFalse(package.path.exists(), stop)

    # ------------------------------------------------------------ verify, repair and reinstall

    def install_it(self):
        installing.install(self.plan(), self.changes, self.state)
        return installing.Records(self.state).installed()[-1]

    def again(self, install, mode, names=(), programs=()):
        """The Deck asks, the PC sends, Syncthing brings it over. Returns the package on the Deck."""
        resend.ask(self.transfer, "fedcba987654", install, mode, names)
        shutil.copytree(self.transfer / resend.ASKED, self.pc_transfer / resend.ASKED, dirs_exist_ok=True)
        request, = resend.for_me(self.pc_transfer, "0123456789ab", self.base / "pc/state")
        sent = resend.answer(request, self.pc_transfer, "0123456789ab", self.base / "pc/state",
                             programs=list(programs))
        self.assertEqual(resend.requests(self.pc_transfer), [])
        shutil.rmtree(self.transfer / resend.ASKED)  # Syncthing brings back that it was removed
        shutil.copytree(self.pc_transfer / resend.ASKED, self.transfer / resend.ASKED)
        shutil.copytree(packing._reach(sent), packing._reach(self.transfer / sent.name))
        return packing.read(self.transfer / sent.name)

    def test_verify_and_repair(self):
        install = self.install_it()
        target = self.place / "紅血の紋章"
        found = installing.verify(install)
        self.assertEqual(found.wrong, [])
        (target / "readme.txt").write_bytes(b"dear")
        os.remove(target / "Data/Voice.arc")
        (target / "save.dat").write_bytes(b"mine")  # made by the game here: never in the list
        found = installing.verify(install)
        self.assertEqual((found.changed, found.missing), (["readme.txt"], ["Data/Voice.arc"]))
        before = self.installed(self.game)

        package = self.again(install, packing.REPAIR, found.wrong)
        self.assertEqual(sorted(name for name, _, _ in package.files), ["Data/Voice.arc", "readme.txt"])
        self.assertEqual(package.purpose["mode"], packing.REPAIR)
        text = installing.put_back(package, self.state, programs=[])
        self.assertIn("2 files were put back", text)
        self.assertEqual(self.installed(), dict(GAME, **{"save.dat": b"mine"}))
        self.assertEqual(installing.verify(installing.Records(self.state).installed()[-1]).wrong, [])
        self.assertFalse(package.path.exists())
        self.assertEqual(self.installed(self.game), before)  # the original is only read
        self.assertEqual(len(self.waiting()), 1)  # Steam is not changed again

    def test_reinstall_keeps_what_was_not_sent(self):
        install = self.install_it()
        target = self.place / "紅血の紋章"
        (target / "save.dat").write_bytes(b"mine")
        (target / "notes.txt").write_bytes(b"made here")
        (target / "readme.txt").write_bytes(b"dear")
        self.write(self.game / "notes.txt", b"pc")  # the PC has one now too: it is not put over mine
        package = self.again(install, packing.REINSTALL)
        self.assertEqual(package.purpose["mode"], packing.REINSTALL)
        text = installing.put_back(package, self.state, programs=[])
        self.assertIn("4 files were put back. 1 file wasn’t replaced, because it was made on this"
                      " device.", text)
        self.assertEqual(self.installed(), dict(GAME, **{"save.dat": b"mine", "notes.txt": b"made here"}))

    def test_newer_saves_stay_and_other_changes_are_kept(self):
        """Files that were sent can be saves: the user sent them along, or nobody knew that they are some."""
        for mode in (packing.REPAIR, packing.REINSTALL):
            with self.subTest(mode):
                self.setUp()
                self.write(self.game / "savedata/1.sav", b"pc save")
                self.write(self.game / "user/progress.dat", b"pc progress")
                package = self.send(send=["savedata"])
                install = installing.install(self.plan(package), self.changes, self.state)
                target, backups = Path(install["target"]), self.base / "backups"
                (target / "savedata/1.sav").write_bytes(b"40 hours")
                (target / "user/progress.dat").write_bytes(b"40 hours too")
                os.remove(target / "readme.txt")
                found = installing.verify(install)
                self.assertEqual(found.wrong, ["readme.txt", "savedata/1.sav", "user/progress.dat"])
                package = self.again(install, mode, found.wrong)
                text = installing.put_back(package, self.state, programs=[], backups=backups)
                self.assertEqual((target / "savedata/1.sav").read_bytes(), b"40 hours")
                self.assertEqual((target / "user/progress.dat").read_bytes(), b"pc progress")
                self.assertTrue((target / "readme.txt").is_file())
                kept = [p for p in backups.rglob("*") if p.is_file()]
                self.assertEqual([p.read_bytes() for p in kept], [b"40 hours too"])  # not the whole game
                self.assertIn("1 file was left alone, because it looks like a save.", text)
                self.assertIn("1 file had changed here before.", text)
                self.assertIn(str(kept[0].parent.parent), text)

    def test_a_damaged_file_needs_no_backup(self):
        install = self.install_it()
        path = self.place / "紅血の紋章/readme.txt"
        when = path.stat().st_mtime_ns
        path.write_bytes(b"r\0ad")  # the drive damaged it, so its time is still the same
        os.utime(path, ns=(when, when))
        text = installing.put_back(self.again(install, packing.REINSTALL), self.state, programs=[],
                                   backups=self.base / "backups")
        self.assertEqual((path.read_bytes(), text), (b"read", "紅血の紋章: 4 files were put back."))
        self.assertFalse((self.base / "backups").exists())

    def test_played_after_an_interrupted_repair(self):
        install = self.install_it()
        target, backups = self.place / "紅血の紋章", self.base / "backups"
        (target / "readme.txt").write_bytes(b"dear")
        package = self.again(install, packing.REPAIR, ["readme.txt"])
        with mock.patch.object(installing, "_finish_repair", side_effect=Crash), self.assertRaises(Crash):
            installing.put_back(package, self.state, programs=[], backups=backups)
        (target / "readme.txt").write_bytes(b"newer than the repair")
        installing.recover(self.changes, self.state)
        self.assertEqual((target / "readme.txt").read_bytes(), b"read")
        self.assertEqual([p.read_bytes() for p in backups.rglob("*") if p.is_file()], [b"newer than the repair"])

    def test_the_name_is_taken_while_copying(self):
        for moment, there in (("copied", False), ("placed", True)):
            with self.subTest(moment):
                self.setUp()
                package = self.send()
                plan = self.plan(package)

                def checkpoint(name):
                    if name == moment:
                        self.changes.add("1", shortcuts.make("紅血の紋章", str(self.base / "other/o.exe"),
                                                             0x90000009, WINDOWS))

                with mock.patch.object(installing, "checkpoint", checkpoint), \
                        self.assertRaisesRegex(LinkError, "already a game called") as raised:
                    installing.install(plan, self.changes, self.state)
                self.assertEqual(plan.target.exists(), there)  # what is in its place is never deleted
                self.assertEqual(str(plan.target) in str(raised.exception), there)
                self.assertTrue(package.path.exists())
                self.assertEqual(installing.Records(self.state).unfinished(), [])  # nothing is stuck
                self.assertFalse((self.place / WAITING_FOLDER).exists())
                self.assertEqual(installing.recover(self.changes, self.state), [])

    def test_an_older_stuck_install_ends(self):
        plan = self.plan()

        def checkpoint(name):
            if name == "placed":
                raise Crash(name)

        with mock.patch.object(installing, "checkpoint", checkpoint), self.assertRaises(Crash):
            installing.install(plan, self.changes, self.state)
        self.changes.add("1", shortcuts.make("紅血の紋章", str(self.base / "other/o.exe"), 0x90000009, WINDOWS))
        said, = installing.recover(self.changes, self.state)
        self.assertIn(str(plan.target), said)
        self.assertTrue(plan.target.exists())
        self.assertEqual(installing.recover(self.changes, self.state), [])

    def test_put_back_refusals(self):
        install = self.install_it()
        target = self.place / "紅血の紋章"
        package = self.again(install, packing.REINSTALL)
        with self.assertRaisesRegex(LinkError, "Close the game first"):
            installing.put_back(package, self.state, programs=[str(target / "novel.exe")])
        os.remove(packing.file_in(package, "readme.txt"))
        with self.assertRaisesRegex(LinkError, "still arriving"):
            installing.put_back(package, self.state, programs=[])
        self.assertEqual(self.installed(), GAME)
        self.assertTrue(package.path.is_dir())

    def test_put_back_power_cuts(self):
        install = self.install_it()
        target = self.place / "紅血の紋章"
        passed = []
        (target / "readme.txt").write_bytes(b"dear")
        package = self.again(install, packing.REINSTALL)
        with mock.patch.object(installing, "checkpoint", passed.append):
            installing.put_back(package, self.state, programs=[])
        for stop in range(1, len(passed) + 1):
            (target / "readme.txt").write_bytes(b"dear")
            package, count = self.again(install, packing.REINSTALL), []

            def checkpoint(name):
                count.append(name)
                if len(count) == stop:
                    raise Crash()

            with mock.patch.object(installing, "checkpoint", checkpoint), self.assertRaises(Crash):
                installing.put_back(package, self.state, programs=[])
            installing.recover(self.changes, self.state)
            self.assertEqual(installing.Records(self.state).unfinished(), [], stop)
            self.assertFalse((self.place / WAITING_FOLDER).exists(), stop)
            if package.path.exists():  # not done: it can be put back again
                installing.put_back(packing.read(package.path), self.state, programs=[])
            self.assertEqual(self.installed(), GAME, stop)
            self.assertFalse(package.path.exists(), stop)

    def test_a_request_that_can_not_be_answered(self):
        install = self.install_it()
        before = packing.packages(self.pc_transfer)
        resend.ask(self.transfer, "fedcba987654", install, packing.REPAIR, ["readme.txt"])
        shutil.copytree(self.transfer / resend.ASKED, self.pc_transfer / resend.ASKED)
        request, = resend.for_me(self.pc_transfer, "0123456789ab", self.base / "pc/state")
        self.assertEqual(resend.for_me(self.pc_transfer, "aaaaaaaaaaaa", self.base / "pc/state"), [])
        with self.assertRaises(resend.Wait):  # stays, and is tried again later
            resend.answer(request, self.pc_transfer, "0123456789ab", self.base / "pc/state",
                          programs=[str(self.game / "novel.exe")])
        self.assertEqual(len(resend.requests(self.pc_transfer)), 1)
        shutil.rmtree(self.game)
        with self.assertRaises(LinkError):
            resend.answer(request, self.pc_transfer, "0123456789ab", self.base / "pc/state", programs=[])
        self.assertEqual(resend.requests(self.pc_transfer), [])
        shutil.copytree(self.pc_transfer / resend.ASKED, self.transfer / resend.ASKED, dirs_exist_ok=True)
        (install_id, problem), = resend.answers(self.transfer, "fedcba987654").values()
        self.assertEqual(install_id, install["id"])
        self.assertIn("doesn’t exist", problem)
        self.assertEqual(packing.packages(self.pc_transfer), before)

    def test_ask_for_a_game_that_this_device_does_not_have(self):
        pc_state = self.base / "pc/state"
        game = steam.Game(0x80000001, "紅血の紋章", False, self.game, self.game / "novel.exe", "exe", None)
        resend.ask_for_game(self.transfer, "fedcba987654", "0123456789ab", "name-x", "紅血の紋章")
        shutil.copytree(self.transfer / resend.ASKED, self.pc_transfer / resend.ASKED)
        self.assertEqual(resend.for_me(self.pc_transfer, "aaaaaaaaaaaa", pc_state), [])
        request, = resend.for_me(self.pc_transfer, "0123456789ab", pc_state)
        self.assertIsNone(resend.status(self.pc_transfer, request["id"]))  # not seen yet

        with self.assertRaises(resend.Wait):  # stays while the game is open there
            resend.answer(request, self.pc_transfer, "0123456789ab", pc_state, programs=[
                str(self.game / "novel.exe")], find={"name-x": game}.get)
        told = resend.status(self.pc_transfer, request["id"])
        self.assertEqual(told["state"], resend.WAITING)
        self.assertIn("Close the game", told["text"])
        self.assertEqual(resend.requests(self.pc_transfer), [request])  # the status is no request

        seen = []

        def progress(done, size):  # while it copies, the asking device can see how far it is
            seen.append(resend.status(self.pc_transfer, request["id"]))

        before = self.installed(self.game)
        sent = resend.answer(request, self.pc_transfer, "0123456789ab", pc_state, progress=progress, programs=[],
                             find={"name-x": game}.get, sort_name={0x80000001: "Schwarzesmarken 1"}.get)
        self.assertEqual(packing.read(sent).sort_as, "Schwarzesmarken 1")
        self.assertEqual(seen[0]["state"], resend.PACKING)
        self.assertGreater(seen[0]["size"], 0)
        self.assertEqual(self.installed(self.game), before)  # the original is only read
        self.assertEqual(resend.requests(self.pc_transfer), [])
        self.assertIsNone(resend.status(self.pc_transfer, request["id"]))  # gone with the request
        package = packing.read(sent)
        self.assertEqual((package.title, package.purpose["mode"]), ("紅血の紋章", packing.GET))
        self.assertIsNotNone(packing.sent(pc_state, package.number))  # so it can be repaired later

        shutil.rmtree(self.transfer / resend.ASKED)  # Syncthing brings back that it was removed
        shutil.copytree(self.pc_transfer / resend.ASKED, self.transfer / resend.ASKED)
        shutil.copytree(packing._reach(sent), packing._reach(self.transfer / sent.name))
        off = mock.Mock(side_effect=transfers.syncthing.SyncthingError("Off."))
        arrived, = transfers.incoming(self.transfer, "fedcba987654", {}, off)
        self.assertEqual(arrived.mode, "")  # installed like any game that was sent
        self.assertEqual(transfers.incoming(self.transfer, "aaaaaaaaaaaa", {}, off), [])
        installing.install(self.plan(packing.read(self.transfer / sent.name)), self.changes, self.state)
        self.assertEqual(self.installed(), GAME)
        install = installing.Records(self.state).installed()[-1]
        (self.place / "紅血の紋章/readme.txt").write_bytes(b"changed")
        self.again(install, packing.REPAIR, ["readme.txt"])  # the PC answers a repair too

    def test_ask_for_the_installer(self):
        pc_state = self.base / "pc/state"
        game = steam.Game(0x80000001, "紅血の紋章", False, self.game, self.game / "novel.exe", "exe", None)
        setup = self.base / "installers/紅血の紋章"
        setup.mkdir(parents=True)
        (setup / "setup.exe").write_bytes(b"setup")
        (setup / "data.cab").write_bytes(b"cab" * 100)
        find = {"name-x": game}.get

        def ask():
            resend.ask_for_game(self.transfer, "fedcba987654", "0123456789ab", "name-x", "紅血の紋章", True)
            shutil.rmtree(self.pc_transfer / resend.ASKED, ignore_errors=True)
            shutil.copytree(self.transfer / resend.ASKED, self.pc_transfer / resend.ASKED)
            shutil.rmtree(self.transfer / resend.ASKED)
            request, = resend.for_me(self.pc_transfer, "0123456789ab", pc_state)
            return request

        # It does not know the installer: the user there chooses it.
        request = ask()
        self.assertTrue(resend.wants_installer(request, pc_state, find))
        with self.assertRaises(resend.NeedsInstaller):
            resend.answer(request, self.pc_transfer, "0123456789ab", pc_state, programs=[], find=find)
        self.assertEqual(resend.status(self.pc_transfer, request["id"])["text"], resend.needs_installer())
        sent = resend.answer(request, self.pc_transfer, "0123456789ab", pc_state, programs=[], find=find,
                             installer=str(setup / "setup.exe"))
        package = packing.read(sent)
        self.assertEqual((package.kind, package.purpose["mode"]), (packing.INSTALLER, packing.GET))
        self.assertEqual(sorted(name for name, _, _ in package.files), ["data.cab", "setup.exe"])
        self.assertEqual(resend.requests(self.pc_transfer), [])

        # Next time it knows it: from that send.
        request = ask()
        self.assertFalse(resend.wants_installer(request, pc_state, find))
        again = resend.answer(request, self.pc_transfer, "0123456789ab", pc_state, programs=[], find=find)
        self.assertEqual(packing.read(again).kind, packing.INSTALLER)

        # Or from when the app added it with its installer.
        shutil.rmtree(pc_state / "sent")
        request = ask()
        self.assertTrue(resend.wants_installer(request, pc_state, find))
        packing.remember_installer(pc_state, game.app_id, '"%s"' % (setup / "setup.exe"))
        self.assertFalse(resend.wants_installer(request, pc_state, find))
        (setup / "setup.exe").unlink()  # an installer that is gone is not used
        self.assertTrue(resend.wants_installer(request, pc_state, find))

    def test_a_game_that_the_other_device_does_not_have(self):
        pc_state = self.base / "pc/state"
        resend.ask_for_game(self.transfer, "fedcba987654", "0123456789ab", "name-x", "紅血の紋章")
        shutil.copytree(self.transfer / resend.ASKED, self.pc_transfer / resend.ASKED)
        request, = resend.for_me(self.pc_transfer, "0123456789ab", pc_state)
        with self.assertRaisesRegex(LinkError, "isn’t on the other device"):
            resend.answer(request, self.pc_transfer, "0123456789ab", pc_state, programs=[], find={}.get)
        self.assertIsNone(resend.status(self.pc_transfer, request["id"]))
        shutil.rmtree(self.transfer / resend.ASKED)
        shutil.copytree(self.pc_transfer / resend.ASKED, self.transfer / resend.ASKED)
        self.assertEqual(resend.requests(self.transfer), [])
        (install, problem), = resend.answers(self.transfer, "fedcba987654").values()
        self.assertEqual(install, "")
        self.assertIn("isn’t on the other device", problem)

    def test_the_helper_sends_by_itself_unless_asked_to_ask(self):
        from shiroha import helper
        install = self.install_it()
        pc = self.base / "pc/state"
        Settings(pc).transfer = self.pc_transfer
        (Settings(pc).path.parent).mkdir(parents=True, exist_ok=True)
        values = Settings(pc)._read()
        values["device"] = "0123456789ab"
        Settings(pc).path.write_text(__import__("json").dumps(values), encoding="utf-8")
        resend.ask(self.pc_transfer, "fedcba987654", install, packing.REPAIR, ["readme.txt"])
        tool = mock.Mock(apply=True, settings=Settings(pc), state=pc, report=lambda text: None,
                         library=mock.Mock(games=[]), _resending=None,
                         _connect=mock.Mock(side_effect=helper.SyncthingError("off")))
        before = packing.packages(self.pc_transfer)
        Settings(pc).ask_before_sending_again = True
        helper.Helper.send_again(tool, wait=True)
        self.assertEqual(packing.packages(self.pc_transfer), before)
        Settings(pc).ask_before_sending_again = False
        with mock.patch.object(packing.processes, "list_programs", return_value=[]):
            helper.Helper.send_again(tool, wait=True)
        sent, = set(packing.packages(self.pc_transfer)) - set(before)
        self.assertEqual(packing.read(sent).purpose["mode"], packing.REPAIR)
        self.assertEqual(resend.requests(self.pc_transfer), [])

    # ------------------------------------------------------------ the commands

    def command(self, *arguments, state):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli.main([*arguments, "--state", str(state)])
        return code, output.getvalue()

    def test_commands(self):
        pc, deck = self.base / "pc/state", self.state
        Settings(pc).transfer, Settings(deck).transfer = self.pc_transfer, self.transfer
        pc_steam = self.base / "pc/Steam"
        (pc_steam / "userdata/1/config").mkdir(parents=True)
        made = shortcuts.make("紅血の紋章", self.game / "novel.exe", 0x80000001, WINDOWS)
        (pc_steam / "userdata/1/config/shortcuts.vdf").write_bytes(
            shortcuts.add(shortcuts.EMPTY, made, WINDOWS))

        code, text = self.command("send", "紅血", "--steam", str(pc_steam), state=pc)
        self.assertEqual(code, 0, text)
        self.assertIn("Add --apply to send it", text)
        self.assertEqual(packing.packages(self.pc_transfer), [])
        code, text = self.command("send", "紅血", "--steam", str(pc_steam), "--apply", state=pc)
        self.assertEqual(code, 0, text)
        self.assertIn("Copied 100%", text)
        sent, = packing.packages(self.pc_transfer)

        self.assertIn("No games from other devices", self.command("arrived", state=deck)[1])
        self.assertIn("No games from other devices", self.command("arrived", state=pc)[1])  # its own
        shutil.copytree(sent, self.transfer / sent.name)
        os.remove(self.transfer / sent.name / "game/readme.txt")
        self.assertIn("Still arriving", self.command("arrived", state=deck)[1])
        shutil.copy(sent / "game/readme.txt", self.transfer / sent.name / "game")
        self.assertIn("Complete", self.command("arrived", state=deck)[1])

        everything = sorted(self.base.rglob("*"))
        code, text = self.command("install-game", "紅血", "--steam", str(self.root), state=deck)
        self.assertEqual(code, 0, text)
        self.assertIn("This was a preview", text)
        self.assertEqual(sorted(self.base.rglob("*")), everything)

        code, text = self.command("install-game", "紅血", "--steam", str(self.root), "--apply", state=deck)
        self.assertEqual(code, 0, text)
        self.assertIn("waits for a restart of Steam", text)
        self.assertEqual(self.installed(), GAME)
        self.assertEqual(Settings(deck).games, self.place)
        self.assertEqual(packing.packages(self.transfer), [])
        self.assertEqual(self.command("install-game", "紅血", "--steam", str(self.root), state=deck)[0], 1)


if __name__ == "__main__":
    unittest.main()
