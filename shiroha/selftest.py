"""Try every kind of change on mock folders, with a power cut at every step.

Runs on the real disk of the device, because links differ between systems. It
only uses a new folder of its own, and removes that folder afterwards.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import installing, linking, links, packing, processes, steam
from .text import say, sentences

LOCAL = {"global.dat": b"local", "slot1/1.sav": b"one", "slot2/セーブ.sav": b"two"}
SYNCED = {"global.dat": b"synced", "slot1/1.sav": b"other"}


class _PowerCut(BaseException):
    """No cleanup code may run after this, as with a real power cut."""


class _Mock:
    def __init__(self, base, local, synced):
        self.base = base
        folder = base / "games/Blue Novel ブルー"
        folder.mkdir(parents=True)
        self.source = folder / "savedata"
        self.vnsaves = base / "sync/Shiroha-chan saves"
        (self.vnsaves / ".stfolder").mkdir(parents=True)
        self.target = self.vnsaves / "Blue Novel"
        self.game = steam.Game(1, "Blue Novel", False, folder, folder / "blue.exe", "exe", None)
        self.journal = linking.Journal(base / "state")
        for top, files in ((self.source, local), (self.target, synced)):
            if files is not None:
                top.mkdir()
                for name, content in files.items():
                    (top / name).parent.mkdir(exist_ok=True)
                    (top / name).write_bytes(content)

    def seen(self):
        """What the game sees in its save folder."""
        if not os.path.lexists(self.source):
            return None
        top = Path(os.path.realpath(self.source))
        return {path.relative_to(top).as_posix(): path.read_bytes()
                for path in top.rglob("*") if path.is_file()}

    def kept(self, files):
        """True if one folder still holds this complete set of saves."""
        for folder, names, _ in os.walk(self.base):
            names[:] = [n for n in names if not links.is_link(os.path.join(folder, n))]
            if all(os.path.isfile(os.path.join(folder, name))
                   and Path(folder, name).read_bytes() == content
                   for name, content in files.items()):
                return True
        return False


def _link(m):
    linking.link(m.game, m.source, m.vnsaves, m.journal, programs=[])


def _undo(m):
    linking.undo(m.journal.active_links()[0], m.journal, m.game, programs=[])


def _accept(keep=None):
    def action(m):
        linking.accept(m.game, m.source, m.target, m.journal, keep, create=True, programs=[])
    return action


def _replace(m):
    linking.replace_saves("restore", m.journal.active_links()[0],
                          lambda folder: (folder / "global.dat").write_bytes(b"older"),
                          m.journal, m.game, programs=[])


def _accept_with_own_file(m):
    linking.accept(m.game, m.source, m.target, m.journal, "synced", create=True, programs=[],
                   unsynced=["global.dat"])


# name, local saves, synced saves, preparation, action, what the game sees afterwards
SCENARIOS = (
    ("link", LOCAL, None, None, _link, LOCAL),
    ("undo", LOCAL, None, _link, _undo, LOCAL),
    ("second device, no folder yet", None, SYNCED, None, _accept(), SYNCED),
    ("second device, empty folder", {}, SYNCED, None, _accept(), SYNCED),
    ("second device, same saves", SYNCED, SYNCED, None, _accept(), SYNCED),
    ("both have saves, keep synced", LOCAL, SYNCED, None, _accept("synced"), SYNCED),
    ("both have saves, keep here", LOCAL, SYNCED, None, _accept("here"), LOCAL),
    ("both have saves, keep synced and one own file", LOCAL, SYNCED, None, _accept_with_own_file,
     dict(SYNCED, **{"global.dat": LOCAL["global.dat"]})),
    ("undo on the second device", LOCAL, SYNCED, _accept("synced"), _undo, SYNCED),
    ("restore or solve a conflict", LOCAL, SYNCED, _accept("synced"), _replace,
     dict(SYNCED, **{"global.dat": b"older"})),
)


def _shown(name):
    """What people see of a scenario."""
    return say("scenarios." + re.sub("[^a-z]+", "_", name))


def _expect(condition, name, step, what):
    if not condition:
        raise AssertionError(say("selftest.step", scenario=name, step=step, what=what))


def _try(base, scenario, stop_at):
    """Run one scenario, cutting the power at one step. Returns the steps passed."""
    name, local, synced, prepare, action, expected = _shown(scenario[0]), *scenario[1:]
    m = _Mock(base, local, synced)
    if prepare:
        prepare(m)
    before, passed = m.seen(), []

    def checkpoint(step):
        passed.append(step)
        if len(passed) == stop_at:
            raise _PowerCut()

    original, linking.checkpoint = linking.checkpoint, checkpoint
    try:
        action(m)
    except _PowerCut:
        pass
    finally:
        linking.checkpoint = original

    def check_kept(lost):
        for files in (local, synced):
            _expect(not files or m.kept(files), name, stop_at, lost)

    check_kept(say("selftest.saves_were_lost_at_the_power_cut"))
    linking.recover(m.journal)
    check_kept(say("selftest.saves_were_lost_by_the_repair"))
    _expect(not m.journal.unfinished(), name, stop_at, say("selftest.the_repair_did_not_finish"))
    if m.seen() != expected or links.is_link(m.source) == (action is _undo):
        _expect(m.seen() == before, name, stop_at, say("selftest.the_game_sees_something_unexpected"))
        action(m)  # it was undone, so doing it again must work
    _expect(m.seen() == expected, name, stop_at, say("selftest.the_game_does_not_see_the_right"))
    _expect(links.is_link(m.source) == (action is not _undo), name, stop_at, say("selftest.wrong_kind_of_folder"))
    check_kept(say("selftest.saves_were_lost_at_the_end"))
    return len(passed)


def _try_waiting():
    """Start a small program, and see if the app notices when it ends."""
    name = say("selftest.noticing_that_a_program_closes")
    child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                             stdin=subprocess.PIPE)
    try:
        listed = set().union(*processes.list_programs().values())
        _expect(child.pid in listed, name, 0, say("selftest.the_program_is_not_in_the_list"))
        start = time.monotonic()
        processes.wait_for_exit({child.pid}, 1.5)
        _expect(time.monotonic() - start > 1.4, name, 1, say("selftest.it_did_not_wait_for_an_open"))
        child.stdin.close()
        start = time.monotonic()
        processes.wait_for_exit({child.pid}, 20)
        _expect(time.monotonic() - start < 10, name, 2, say("selftest.it_did_not_notice_the_end"))
    finally:
        child.kill()
        child.wait()
    return name


def _try_packing(base):
    """Pack a game with Japanese names, with a power cut at every step, and check what arrives."""
    name, game, transfer = say("selftest.packing_a_game"), base / "games/ブルー", base / "Shiroha-chan transfer"
    files = {"ゲーム.exe": b"exe", "Data/音声.arc": b"voice", "data2/\u30d5\u3099.arc": b"two marks",
             "savedata/1.sav": b"save"}
    for inside, content in files.items():
        (game / inside).parent.mkdir(parents=True, exist_ok=True)
        (game / inside).write_bytes(content)
    (transfer / ".stfolder").mkdir(parents=True)
    expected = {inside: content for inside, content in files.items() if not inside.startswith("save")}
    plan = packing.make_plan("ブルー", game, game / "ゲーム.exe", transfer, programs=[])
    _expect(not plan.problems, name, 0, sentences(*plan.problems))

    def pack(stop_at):
        passed = []

        def checkpoint(step):
            passed.append(step)
            if len(passed) == stop_at:
                raise _PowerCut()

        original, packing.checkpoint = packing.checkpoint, checkpoint
        try:
            packing.pack(plan, transfer, "0" * 12, base / "state")
        except _PowerCut:
            pass
        finally:
            packing.checkpoint = original
        for path in packing.packages(transfer):
            found = packing.read(path)
            _expect(found is not None, name, stop_at, say("selftest.half_a_game_was_sent"))
            packing.check(found)
            got = {inside: Path(packing.file_in(found, inside)).read_bytes()
                   for inside, _, _ in found.files}
            _expect(got == expected, name, stop_at, say("selftest.the_wrong_files_were_sent"))
            installed = base / ("installed-%d" % stop_at)
            installing._copy_out(found, installed)  # with the names that the game knows
            _expect(all((installed / inside).read_bytes() == content
                        for inside, content in expected.items())
                    and not installing.verify({"target": str(installed),
                                               "files": found.files}).wrong, name, stop_at,
                    say("selftest.the_installed_copy_is_not_the_same"))
            shutil.rmtree(installed)
            shutil.rmtree(path)
        _expect(all((game / inside).read_bytes() == content for inside, content in files.items()),
                name, stop_at, say("selftest.the_game_itself_was_changed"))
        return len(passed)

    steps = pack(0)
    for step in range(1, steps + 1):
        pack(step)
    packing.clean(transfer, base / "state")
    _expect(not list((base / linking.WAITING_FOLDER).iterdir()), name, steps, say("selftest.a_copy_was_left_behind"))
    return say("selftest.power_cuts", scenario=name, steps=steps)


def run(top=None, report=print):
    """Run every scenario. Raises AssertionError if a save could be lost."""
    base = Path(tempfile.mkdtemp(prefix=".shiroha-selftest-", dir=top or Path.home()))
    try:
        for number, scenario in enumerate(SCENARIOS):
            steps = _try(base / ("%d-0" % number), scenario, 0)
            for step in range(1, steps + 1):
                _try(base / ("%d-%d" % (number, step)), scenario, step)
            report(say("selftest.ok_power_cuts", scenario=_shown(scenario[0]), steps=steps))
        report(say("selftest.ok", scenario=_try_packing(base / "packing")))
        report(say("selftest.ok", scenario=_try_waiting()))
    finally:
        shutil.rmtree(base)
