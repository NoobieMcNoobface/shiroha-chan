"""Tests for linking, undo and recovery. Everything happens in temporary folders."""

import contextlib
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from shiroha import __main__ as cli  # noqa: E402
from shiroha import linking, links, processes, steam, syncthing  # noqa: E402


class Crash(BaseException):
    """Stands for a power cut: no cleanup code may run after it."""


SAVES = {"global.dat": b"global", "slot1/a.sav": b"one", "slot2/セーブ.sav": b"two"}


class Mock:
    """One game, one VNSaves folder and one journal in a temporary folder."""

    def __init__(self, base):
        self.base = Path(os.path.realpath(base))
        folder = self.base / "games/Blue Novel"
        self.source = folder / "savedata"
        self.vnsaves = self.base / "sync/VNSaves"
        (self.vnsaves / ".stfolder").mkdir(parents=True)
        for name, content in SAVES.items():
            self.write(self.source / name, content)
        self.game = steam.Game(1, "Blue Novel", False, folder, folder / "blue.exe", "exe", None)
        self.target = self.vnsaves / "Blue Novel"
        self.journal = linking.Journal(self.base / "state")

    def write(self, path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def link(self, **options):
        return linking.link(self.game, self.source, self.vnsaves, self.journal,
                            programs=options.pop("programs", []), **options)

    def undo(self):
        return linking.undo(self.journal.active_links()[0], self.journal, self.game, [])

    def saves(self):
        """What the game sees."""
        return {p.relative_to(self.source).as_posix(): p.read_bytes()
                for p in Path(os.path.realpath(self.source)).rglob("*") if p.is_file()} \
            if not links.is_link(self.source) else \
            {p.relative_to(self.target).as_posix(): p.read_bytes()
             for p in self.target.rglob("*") if p.is_file()}

    def copies(self):
        """Every complete set of saves anywhere, without following links."""
        found = []
        for folder, names, _ in os.walk(self.base):
            names[:] = [n for n in names if not links.is_link(os.path.join(folder, n))]
            path = Path(folder)
            if all((path / name).is_file() and (path / name).read_bytes() == content
                   for name, content in SAVES.items()):
                found.append(path)
        return found


@contextlib.contextmanager
def stop_at(number, error):
    """Raise error at one checkpoint. Yields the list of checkpoints that were passed."""
    passed = []

    def checkpoint(name):
        passed.append(name)
        if len(passed) == number:
            raise error

    with mock.patch.object(linking, "checkpoint", checkpoint):
        yield passed


class LinkingTest(unittest.TestCase):
    def mock(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return Mock(temp.name)

    def count(self, action, prepare=lambda m: None):
        m = self.mock()
        prepare(m)
        with stop_at(0, None) as passed:
            action(m)
        self.assertGreater(len(passed), 4)
        return len(passed)

    def test_link(self):
        m = self.mock()
        entry = m.link()
        self.assertTrue(links.points_to(m.source, m.target))
        self.assertEqual(m.saves(), SAVES)
        backup = Path(entry["backup"])
        self.assertEqual(backup.parent, m.source.parent)
        self.assertEqual(sorted(m.copies()), sorted([m.target, backup]))
        (m.source / "new.sav").write_bytes(b"new")  # the game saves as before
        self.assertEqual((m.target / "new.sav").read_bytes(), b"new")
        self.assertFalse((backup / "new.sav").exists())
        self.assertEqual(m.journal.unfinished(), [])

    def test_undo_keeps_the_newest_saves(self):
        m = self.mock()
        entry = m.link()
        (m.source / "new.sav").write_bytes(b"new")
        m.undo()
        self.assertFalse(links.is_link(m.source))
        self.assertEqual(m.saves(), dict(SAVES, **{"new.sav": b"new"}))
        self.assertTrue((m.target / "new.sav").is_file())
        self.assertIn(Path(entry["backup"]), m.copies())
        self.assertEqual(m.journal.active_links(), [])

    def test_power_cut_at_every_step_of_linking(self):
        for number in range(1, self.count(Mock.link) + 1):
            with self.subTest(step=number):
                m = self.mock()
                with stop_at(number, Crash()), self.assertRaises(Crash):
                    m.link()
                self.assertTrue(m.copies(), "no complete copy is left")
                if m.journal.unfinished():
                    with self.assertRaises(linking.LinkError):
                        m.link()  # nothing new before the old change is repaired
                linking.recover(m.journal)
                self.assertEqual(m.journal.unfinished(), [])
                self.assertEqual(m.saves(), SAVES)
                if not links.is_link(m.source):
                    self.assertFalse(m.target.exists())
                    m.link()
                self.assertTrue(links.points_to(m.source, m.target))

    def test_power_cut_at_every_step_of_undo(self):
        for number in range(1, self.count(Mock.undo, Mock.link) + 1):
            with self.subTest(step=number):
                m = self.mock()
                m.link()
                (m.source / "new.sav").write_bytes(b"new")
                newest = dict(SAVES, **{"new.sav": b"new"})
                with stop_at(number, Crash()), self.assertRaises(Crash):
                    m.undo()
                linking.recover(m.journal)
                self.assertEqual(m.journal.unfinished(), [])
                self.assertEqual(m.saves(), newest)
                if links.is_link(m.source):
                    m.undo()
                self.assertFalse(links.is_link(m.source))
                self.assertEqual(m.saves(), newest)

    def test_ordinary_error_at_every_step(self):
        for number in range(1, self.count(Mock.link) + 1):
            with self.subTest(step=number):
                m = self.mock()
                with stop_at(number, OSError("disk trouble")):
                    try:
                        m.link()
                    except linking.LinkError as error:
                        self.assertIn("disk trouble", str(error))
                        self.assertFalse(links.is_link(m.source))
                        self.assertFalse(m.target.exists())
                self.assertEqual(m.saves(), SAVES)
                self.assertEqual(m.journal.unfinished(), [])

    @contextlib.contextmanager
    def in_use(self, place, times):
        """Let Windows refuse to move this folder, as while a virus scanner looks at the files in it.
        Yields what the disk looked like each time just after the refusal."""
        real, refused = os.rename, []

        def rename(old, new):
            if place(str(old)) and len(refused) < times:
                refused.append(old)
                raise PermissionError(13, "Access is denied")
            real(old, new)

        with mock.patch.object(linking.os, "rename", rename), \
                mock.patch.object(linking.time, "sleep") as sleep:
            sleep.side_effect = lambda seconds: self.pauses.append(self.look())
            yield refused

    def restore(self, m):
        return linking.replace_saves(
            "restore", m.journal.active_links()[0],
            lambda folder: (folder / "global.dat").write_bytes(b"older"), m.journal, m.game, [])

    def test_restoring_waits_for_a_virus_scanner(self):
        m = self.mock()
        m.link()
        self.pauses, self.look = [], m.saves
        with self.in_use(lambda old: linking.WAITING_FOLDER in old, 2):
            entry = self.restore(m)
        self.assertEqual(self.pauses, [SAVES, SAVES])  # the saves are never missing while it waits
        self.assertEqual((entry["state"], m.saves()["global.dat"]), (linking.DONE, b"older"))
        self.assertIn(Path(entry["backup"]), m.copies())

    def test_restoring_gives_up_and_the_saves_stay(self):
        m = self.mock()
        m.link()
        self.pauses, self.look = [], m.saves
        with self.in_use(lambda old: linking.WAITING_FOLDER in old, 999), \
                self.assertRaisesRegex(linking.LinkError, "in use.*The saves are unchanged"):
            self.restore(m)
        self.assertEqual((m.saves(), m.journal.unfinished()), (SAVES, []))
        self.assertTrue(links.points_to(m.source, m.target))

    def test_saves_that_change_while_it_waits_are_not_replaced(self):
        m = self.mock()
        m.link()

        def play():
            (m.target / "new.sav").write_bytes(b"new")

        self.pauses, self.look = [], play
        with self.in_use(lambda old: linking.WAITING_FOLDER in old, 1), \
                self.assertRaisesRegex(linking.LinkError, "changed just now"):
            self.restore(m)
        self.assertEqual(m.saves(), dict(SAVES, **{"new.sav": b"new"}))
        self.assertEqual(m.journal.unfinished(), [])

    def test_repair_puts_the_old_saves_back_if_the_new_ones_are_in_use(self):
        m = self.mock()
        m.link()
        with mock.patch.object(linking, "checkpoint", lambda name: (_ for _ in ()).throw(Crash())
                               if name == "cleared" else None), self.assertRaises(Crash):
            self.restore(m)
        self.assertFalse(m.target.exists())
        self.pauses, self.look = [], lambda: None
        with self.in_use(lambda old: linking.WAITING_FOLDER in old, 999):
            linking.recover(m.journal)
        self.assertEqual((m.saves(), m.journal.unfinished()), (SAVES, []))

    def test_stop_syncing_waits_or_puts_the_link_back(self):
        for times in (2, 999):
            with self.subTest(times=times):
                m = self.mock()
                m.link()
                self.pauses, self.look = [], lambda: links.points_to(m.source, m.target)
                with self.in_use(lambda old: ".returning-" in old, times):
                    if times == 2:
                        m.undo()
                    else:
                        with self.assertRaisesRegex(linking.LinkError, "in use.*The link is unchanged"):
                            m.undo()
                self.assertTrue(all(self.pauses) and self.pauses)
                self.assertEqual(links.is_link(m.source), times == 999)
                self.assertEqual((m.saves(), m.journal.unfinished()), (SAVES, []))

    def test_repair_puts_the_link_back_if_the_copy_is_in_use(self):
        m = self.mock()
        m.link()
        with mock.patch.object(linking, "checkpoint", lambda name: (_ for _ in ()).throw(Crash())
                               if name == "cleared" else None), self.assertRaises(Crash):
            m.undo()
        self.pauses, self.look = [], lambda: None
        with self.in_use(lambda old: ".returning-" in old, 999):
            linking.recover(m.journal)
        self.assertTrue(links.points_to(m.source, m.target))
        self.assertEqual((m.saves(), m.journal.unfinished()), (SAVES, []))

    @unittest.skipUnless(sys.platform == "win32", "only Windows refuses this")
    def test_a_file_that_is_really_open(self):
        m = self.mock()
        m.link()
        opened = []

        def checkpoint(name):
            if name == "built":
                opened.append(open(next((m.base / "sync" / linking.WAITING_FOLDER).rglob("global.dat")), "rb"))

        with mock.patch.object(linking, "checkpoint", checkpoint), \
                mock.patch.object(linking, "PAUSES", (0.01, 0.01)), \
                self.assertRaisesRegex(linking.LinkError, "in use"):
            self.restore(m)
        opened[0].close()
        self.assertEqual((m.saves(), m.journal.unfinished()), (SAVES, []))

    def test_bad_copy_is_noticed(self):
        m = self.mock()

        def checkpoint(name):
            if name == "copied":
                copy = next((m.vnsaves.parent / linking.WAITING_FOLDER).iterdir())
                (copy / "global.dat").write_bytes(b"GLOBAL")

        with mock.patch.object(linking, "checkpoint", checkpoint), \
                self.assertRaisesRegex(linking.LinkError, "doesn’t match"):
            m.link()
        self.assertEqual(m.saves(), SAVES)
        self.assertFalse(m.target.exists())

    def test_save_written_while_copying_is_noticed(self):
        m = self.mock()

        def checkpoint(name):
            if name == "published":
                (m.source / "late.sav").write_bytes(b"late")

        with mock.patch.object(linking, "checkpoint", checkpoint), \
                self.assertRaisesRegex(linking.LinkError, "still open"):
            m.link()
        self.assertEqual(m.saves(), dict(SAVES, **{"late.sav": b"late"}))
        self.assertFalse(links.is_link(m.source))

    def refused(self, m, text, **options):
        before = sorted(str(p) for p in m.base.rglob("*"))
        with self.assertRaisesRegex(linking.LinkError, text):
            m.link(**options)
        self.assertEqual(before, sorted(str(p) for p in m.base.rglob("*")))

    def test_refusals_change_nothing(self):
        m = self.mock()
        self.refused(m, "Still open", programs=[str(m.game.folder / "blue.exe")])

        m = self.mock()
        m.target.mkdir()
        self.refused(m, "may belong to another game")

        m = self.mock()
        (m.source / ".stfolder").mkdir()
        self.refused(m, "Syncthing")

        m = self.mock()
        (m.source / "slot1/.stfolder").mkdir()
        self.refused(m, "Syncthing")

        m = self.mock()
        links.make_link(m.source / "inner", m.vnsaves)
        self.refused(m, "link inside")

        m = self.mock()
        m.source = m.game.folder
        self.refused(m, "whole game folder")

        m = self.mock()
        m.vnsaves = m.source / "VNSaves"
        m.vnsaves.mkdir()
        self.refused(m, "overlap")

        m = self.mock()
        m.vnsaves = m.base / "missing"
        self.refused(m, "doesn’t exist yet")

        m = self.mock()
        (m.vnsaves / ".stfolder").rmdir()
        self.refused(m, "isn’t set up in Syncthing yet")

        m = self.mock()
        m.source = m.game.folder / "empty"
        m.source.mkdir()
        self.refused(m, "empty")

        m = self.mock()
        m.game = steam.Game(1, "Blue Novel", True, m.game.folder, None, "steam", None)
        self.refused(m, "Steam Cloud")

        m = self.mock()
        m.link()
        self.refused(m, "already a link")

    def test_changed_link_is_not_undone(self):
        m = self.mock()
        m.link()
        links.remove_link(m.source)
        links.make_link(m.source, m.base / "games")
        with self.assertRaisesRegex(linking.LinkError, "left alone"):
            m.undo()
        self.assertTrue(links.points_to(m.source, m.base / "games"))

    def test_unexpected_folders_are_not_touched(self):
        m = self.mock()
        with stop_at(0, None) as passed:
            pass
        with mock.patch.object(linking, "checkpoint",
                               lambda name: (_ for _ in ()).throw(Crash())
                               if name == "backed up" else passed.append(name)), \
                self.assertRaises(Crash):
            m.link()
        m.write(m.source / "other.sav", b"someone made a new folder")
        before = sorted(str(p) for p in m.base.rglob("*"))
        self.assertIn("aren’t as expected", linking.recover(m.journal)[0])
        self.assertEqual(before, sorted(str(p) for p in m.base.rglob("*")))
        self.assertTrue(m.journal.unfinished())

    def test_records_stay_in_order_when_a_second_ends(self):
        second = 1_800_000_000 * 10**9
        made = []
        for now in (second - 1000, second, second + 999_999_000):
            with mock.patch.object(linking.time, "time_ns", return_value=now):
                made.append(linking._new_entry("link", "Blue Novel", "a", "b"))
        self.assertEqual([e["stamp"] for e in made], [time.strftime("%Y%m%d-%H%M%S", time.localtime(s)) for s in (
            1_799_999_999, 1_800_000_000, 1_800_000_000)])
        self.assertEqual([e["id"][16:22] for e in made], ["999999", "000000", "999999"])
        self.assertTrue(all(e["id"].startswith(e["stamp"]) for e in made))
        self.assertEqual(sorted(made, key=lambda e: e["id"]), made)

    def test_folder_names(self):
        for title, expected in (("A: B?", "A B"), ("CON", "Game CON"), ("What... ", "What"),
                                ("紅血の物語", "紅血の物語"), ("???", "Game")):
            self.assertEqual(linking.folder_name(title), expected)

    def test_running_programs(self):
        here = os.path.dirname(sys.executable)
        if sys.platform == "win32":
            self.assertIn(os.path.basename(sys.executable).lower(),
                          [name.lower() for name in processes.running_in(here)])
        folder = Path(here) / "Blue"
        self.assertEqual(processes.running_in(folder, [str(Path(here) / "Blue 2" / "b.exe")]), [])
        self.assertEqual(processes.running_in(folder, [str(folder / "b.exe")]), ["b.exe"])

    def test_wine_paths(self):
        with tempfile.TemporaryDirectory() as proc:
            (Path(proc) / "12").mkdir()
            (Path(proc) / "12/cmdline").write_bytes(b"Z:\\games\\Blue\\b.exe\0-x\0")
            (Path(proc) / "self").mkdir()
            self.assertEqual(list(processes._linux_programs(Path(proc))), [(12, "/games/Blue/b.exe")])

    def test_commands_preview_first(self):
        m = self.mock()
        library = steam.Library(m.base, [m.base], [m.game])
        common = ["--steam", str(m.base), "--state", str(m.base / "state")]
        link = ["link", "blue", "--vnsaves", str(m.vnsaves), "--folder", str(m.source)] + common

        def run(arguments):
            output = io.StringIO()
            with contextlib.redirect_stdout(output), \
                    mock.patch.object(syncthing, "folder_problem", return_value=""), \
                    mock.patch.object(steam, "scan", return_value=library):
                code = cli.main(arguments)
            return code, output.getvalue()

        before = sorted(str(p) for p in m.base.rglob("*"))
        code, text = run(link)
        self.assertEqual(code, 0, text)
        self.assertIn("Nothing was changed", text)
        self.assertEqual(before, sorted(str(p) for p in m.base.rglob("*")))

        self.assertEqual(run(link + ["--apply"])[0], 0)
        self.assertTrue(links.points_to(m.source, m.target))
        self.assertIn("Nothing was changed", run(["undo", "blue"] + common)[1])
        self.assertTrue(links.is_link(m.source))
        self.assertEqual(run(["undo", "blue", "--apply"] + common)[0], 0)
        self.assertFalse(links.is_link(m.source))
        self.assertEqual(m.saves(), SAVES)


if __name__ == "__main__":
    unittest.main()
