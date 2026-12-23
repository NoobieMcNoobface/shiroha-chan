"""Install a game that another device sent, and clear it from the transfer folder.

install: copy the game out of the transfer folder into a waiting folder beside its place >
         move that copy into its place in one go > let its entry in Steam wait for a restart of
         Steam > remove the package from the transfer folder

Nothing is checked on the way, so that it is fast. The list of files that came with the game is
kept, and verify() compares the game with it when the user asks for that. A repair puts back files
that another device sent again. It only replaces files that were sent. If one of them looks like a save
and has changed, it stays. Any other one that has changed is copied to a backup first.

Removing the package removes it on every device, which is why it comes last. The original on the
device that sent it is never in a synced folder, so it stays. A game that is already on this
device is never replaced, also if it has another name here.

Every step is written down first. recover() finishes an install that was interrupted after the
game was in its place, and otherwise takes back the copy, which is only ever a copy.
"""

import json
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from . import (copying, deleting, formats, japanese as japanese_locale, links, packing, processes, saves,
               shortcuts, steam, steamchanges)
from .linking import WAITING_FOLDER, LinkError
from .settings import lock, state_folder, write_json
from .syncthing import overlap
from .text import commas, say, sentences

DRAFT = "install-"  # start of the names in the waiting folder
COPY, PLACE, STEAM, CHECK, DONE, UNDONE = "copy", "place", "steam", "check", "done", "undone"


def checkpoint(name):
    """Does nothing. Tests replace it to stop the work at any point."""


@dataclass
class Plan:
    package: packing.Package
    target: Path
    account: str = ""
    title: str = ""
    japanese: bool = False
    sync: bool = True  # sync its saves, once it was played
    app_id: int = 0
    shortcut: object = None
    problems: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    art: dict = field(default_factory=dict)  # {slot: contents of a PNG} for Steam
    leproc: str = ""  # LEProc.exe, if it starts through Locale Emulator
    older: bool = False  # on the Deck: with the older graphics mode

    def steps(self):
        return [say("installing.copy_to", game=self.package.title, size=formats.size(self.package.size),
                    folder=self.target),
                say("installing.add_its_installer_to_steam_as_at", game=self.title)
                if self.package.kind == packing.INSTALLER else
                say("installing.add_it_to_steam_as_at_the", game=self.title),
                say("installing.remove_it_from_the_transfer_folder_which")]


def place_problem(place, transfer=None, vnsaves=None):
    """Say why games can't be installed in this folder. Empty if they can."""
    place = Path(place)
    if not place.is_dir():
        return say("installing.the_folder_for_games_does_not_exist", folder=place)
    if place.parent == place or place == Path.home() or place in Path.home().parents:
        return say("installing.choose_a_folder_for_games_not_a")
    if transfer and overlap(place, transfer):
        return say("installing.games_cant_be_installed_in_the_transfer")
    if vnsaves and overlap(place, vnsaves):
        return say("installing.games_cant_be_installed_in_the_folder")
    if saves._synced_above(place):
        return say("installing.this_folder_is_synced_by_syncthing_choose")
    return ""


def already_here(package, games, waiting=()):
    """Return the name of a game on this device that is most likely the same, or None.

    waiting: names of games that wait for a restart of Steam.
    """
    title, exe = saves.title(package.title), Path(package.exe).name.casefold()
    for game in games:
        if saves.title(game.name) == title:
            return game.name
        if game.exe and game.exe.name.casefold() == exe and game.folder \
                and game.folder.name.casefold() == package.folder.casefold():
            return game.name
    return next((name for name in waiting if saves.title(name) == title), None)


def choose_account(root, wanted=""):
    """Return the Steam account to add the game for, or raise LinkError."""
    found = steamchanges.accounts(root)
    if wanted:
        if wanted not in found:
            raise LinkError(say("common.this_steam_account_was_not_found_on"))
        return wanted
    if len(found) == 1:
        return found[0]
    if not found:
        raise LinkError(say("common.no_steam_account_was_used_on_this"))
    raise LinkError(say("installing.several_steam_accounts_were_used_on_this", accounts=commas(found)))


def make_plan(package, place, changes, transfer=None, vnsaves=None, account="", title="",
              japanese=False, sync=True, art=None, leproc="", older=False):
    """Check everything that can be checked without changing anything.

    package: from packing.read. place: the folder for games here. changes: a SteamChanges.
    art: {slot: contents} of the pictures to use. None: the ones that came with it.
    leproc: the path of LEProc.exe. A Japanese locale needs it on Windows.
    older: start it with the older graphics mode. Only on the Deck.
    """
    place = Path(os.path.abspath(place))
    came = packing.art_in(package)
    plan = Plan(package, place / package.folder, title=(title or package.title).strip(),
                japanese=japanese, sync=sync, art=dict(came if art is None else art),
                leproc=str(leproc) if japanese and changes.windows else "",
                older=older and not changes.windows)
    problems = plan.problems
    there, size = packing.arrived(package)
    if there < size:
        problems.append(say("installing.is_still_arriving_of_are_here", game=package.title, done="%.2f" % (there / 1e9),
                            size=formats.size(size)))
    elif len(came) < len(package.art):
        problems.append(say("installing.its_pictures_are_still_arriving"))
    problems += [text for text in [place_problem(place, transfer, vnsaves)] if text]
    if problems:
        return plan
    if os.path.lexists(plan.target):
        problems.append(say("installing.there_is_already_a_folder_with_this", folder=plan.target))
    try:
        record = changes.read()
        library = steam.scan(changes.root, changes.windows)
        same = already_here(package, library.games, [g["name"] for g in record["games"]])
        if same:
            problems.append(say("installing.this_game_is_already_on_this_device", game=same))
        plan.account = choose_account(changes.root, account)
        plan.app_id = changes.new_id()
        plan.shortcut = shortcuts.make(plan.title, plan.target / package.exe, plan.app_id,
                                       changes.windows, japanese, package.sort_as, plan.older)
        changes.check(plan.account, plan.shortcut)
        if japanese and changes.windows:
            beside = [place.name for place, _ in japanese_locale.plan(plan.target / package.exe, leproc)]
            files = {name.casefold() for name, _, _ in package.files}
            for name in beside:  # the app would find it in the way later
                if (Path(package.exe).parent / name).as_posix().casefold() in files:
                    raise LinkError(say("installing.the_game_has_a_file_called_which", file=name))
            plan.notes.append(say("installing.it_starts_through_locale_emulator_the_app", files=commas(beside)))
    except LinkError as error:
        problems.append(str(error))
    short_of = size + packing.SPARE - shutil.disk_usage(place).free
    if short_of > 0:
        problems.append(say("installing.there_is_not_enough_free_space_for", size="%.1f GB" % (short_of / 1e9 + 0.05)))
    if package.saves:
        plan.notes.append(say("installing.its_saves_were_not_sent_if_they"))
    if package.sort_as:
        plan.notes.append(say("installing.steam_sorts_it_by_like_on_the", name=package.sort_as))
    if package.kind == packing.INSTALLER:
        plan.notes.append(say("installing.this_is_its_installer_start_it_from"))
    if not changes.windows:
        plan.notes.append(say("installing.steam_creates_the_games_proton_prefix_when"))
    return plan


# ---------------------------------------------------------------- the steps


class Records:
    """What each install did. One file for each, in this device's own folder."""

    def __init__(self, state=None):
        self.folder = Path(state or state_folder()) / "installs"

    def write(self, record):
        write_json(self.folder / (record["id"] + ".json"), record)

    def all(self):
        if not self.folder.is_dir():
            return []
        try:
            return [json.loads(path.read_text(encoding="utf-8"))
                    for path in sorted(self.folder.glob("*.json"))]
        except ValueError as error:
            raise LinkError(say("common.the_apps_own_records_in_are_damaged", folder=self.folder)) from error

    def unfinished(self):
        return [record for record in self.all() if record["step"] not in (DONE, UNDONE)]

    def installed(self, app_id=None):
        """The games that were installed from other devices, the newest last. Not the repairs."""
        return [record for record in self.all() if record["step"] == DONE and record.get("files")
                and not record.get("kind") and app_id in (None, record["app_id"])]


def _step(records, record, step):
    record.update(step=step, at=int(time.time()))
    records.write(record)


def _copy_out(package, waiting, progress=None, names=None):
    """Copy the files of the package, with the names that the game knows. names: only these."""
    done, total = 0, sum(size for name, size, _ in package.files if names is None or name in names)

    def report(number):
        nonlocal done
        done += number
        if progress:
            progress(done, total)

    for name, size, expected in package.files:
        if names is not None and name not in names:
            continue
        target = waiting / name
        target.parent.mkdir(parents=True, exist_ok=True)
        source = packing.file_in(package, name)
        copying.copy(source, target, report, fingerprint=False)
        when = os.stat(source).st_mtime_ns
        os.utime(target, ns=(when, when))
        checkpoint("copied a file")
    for name in package.folders:
        (waiting / name).mkdir(parents=True, exist_ok=True)


def _remove_package(path):
    """Remove a package from the transfer folder. Its list goes last, so a half removed one never
    looks like a game that is still arriving."""
    if links.is_link(path):
        raise LinkError(say("installing.the_package_in_the_transfer_folder_is"))
    shutil.rmtree(packing._reach(path / packing.FILES), ignore_errors=True)
    checkpoint("removed the files")
    (path / packing.NOTE).unlink(missing_ok=True)
    shutil.rmtree(packing._reach(path), ignore_errors=True)


def install(plan, changes, state=None, progress=None):
    """Install the game. Its entry in Steam waits for a restart of Steam. Returns the record."""
    if plan.problems:
        raise LinkError(sentences(*plan.problems))
    package, records = plan.package, Records(state)
    waiting = plan.target.parent / WAITING_FOLDER / (DRAFT + uuid.uuid4().hex[:8])
    record = {"id": "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:6]),
              "title": plan.title, "package": str(package.path), "target": str(plan.target),
              "waiting": str(waiting), "account": plan.account, "app_id": plan.app_id,
              "shortcut": {key: getattr(plan.shortcut, key) for key in steamchanges._FIELDS},
              "sync": plan.sync, "installer": package.kind == packing.INSTALLER, "leproc": plan.leproc,
              # To verify it later, and to ask the other device for it again.
              "files": [list(item) for item in package.files], "folders": list(package.folders),
              "sender": package.device, "number": package.number,
              "art": sorted(slot for slot in plan.art if slot in packing.ART_SLOTS)}
    with lock("transfer", state, say("installing.another_game_is_being_sent_or_installed")):
        # Kept here until the game waits for Steam, so an interrupted install still gets them.
        for slot in record["art"]:
            place = _art_folder(state, record) / (slot + ".png")
            place.parent.mkdir(parents=True, exist_ok=True)
            write_bytes(place, plan.art[slot])
        _step(records, record, COPY)
        checkpoint("started")
        try:
            if os.path.lexists(plan.target):
                raise LinkError(say("installing.something_appeared_at_in_the_meantime_so", folder=plan.target))
            _copy_out(package, waiting, progress)
            checkpoint("copied")
            changes.check(plan.account, plan.shortcut)  # Steam's list may have changed during a long copy
        except Exception as error:
            shutil.rmtree(waiting, ignore_errors=True)
            _tidy(waiting)
            _step(records, record, UNDONE)
            shutil.rmtree(_art_folder(state, record), ignore_errors=True)
            if isinstance(error, OSError):
                raise LinkError(say("common.the_game_could_not_be_copied", problem=error)) from error
            raise
        if os.path.lexists(plan.target):
            shutil.rmtree(waiting, ignore_errors=True)
            _step(records, record, UNDONE)
            shutil.rmtree(_art_folder(state, record), ignore_errors=True)
            raise LinkError(say("installing.something_appeared_at_in_the_meantime_so", folder=plan.target))
        _step(records, record, PLACE)
        try:
            os.rename(waiting, plan.target)
        except OSError as error:
            shutil.rmtree(waiting, ignore_errors=True)
            _step(records, record, UNDONE)
            raise LinkError(say("installing.the_game_could_not_be_put_in", problem=error)) from error
        checkpoint("placed")
        _finish(record, records, changes, state)
    return record


def _finish(record, records, changes, state):
    """Do the steps after the game is in its place."""
    if record["step"] == PLACE:
        _tidy(Path(record["waiting"]))
        _step(records, record, STEAM)
    if record["step"] == STEAM:
        with lock("changes", state):
            waiting = {game["app_id"] for game in changes.read()["games"]}
            in_steam = {game.app_id for game in steam.scan(changes.root, changes.windows).games}
            try:
                if record["app_id"] not in waiting | in_steam:
                    changes.add(record["account"], shortcuts.Shortcut(**record["shortcut"]),
                                _art_of(state, record), record["sync"], record["installer"],
                                record.get("leproc", ""))
            except shortcuts.ShortcutError as error:  # trying again would never help
                _step(records, record, UNDONE)
                shutil.rmtree(_art_folder(state, record), ignore_errors=True)
                raise LinkError(say("installing.was_copied_to_but_it_cant_be", game=record["title"],
                                    folder=record["target"], problem=error)) from error
        checkpoint("queued")
        shutil.rmtree(_art_folder(state, record), ignore_errors=True)  # Steam's changes have their own copy
        _step(records, record, CHECK)
    if record["step"] == CHECK:  # older records had a check here. Now it only clears the package
        package = Path(record["package"])
        if package.is_dir():
            _remove_package(package)
        checkpoint("removed")
        _step(records, record, DONE)


def _art_folder(state, record):
    return Path(state or state_folder()) / "install-art" / record["id"]


def _art_of(state, record):
    """(slot, contents) of the pictures of an install, as far as they are kept."""
    found = []
    for slot in record.get("art", []):
        try:
            found.append((slot, (_art_folder(state, record) / (slot + ".png")).read_bytes()))
        except OSError:
            continue
    return tuple(found)


def write_bytes(place, data):
    draft = place.with_name(place.name + ".draft")
    draft.write_bytes(data)
    os.replace(draft, place)


def _tidy(waiting):
    """Remove the empty waiting folder, if nothing else waits in it. Never the folder for games."""
    for folder in (waiting, waiting.parent):
        try:
            if folder.is_dir():
                folder.rmdir()
        except OSError:
            break


def recover(changes, state=None):
    """Finish or take back installs that were interrupted. Returns what happened, for each."""
    records, outcome = Records(state), []
    with lock("transfer", state, say("installing.another_game_is_being_sent_or_installed")):
        for record in records.unfinished():
            if record.get("kind") == REPAIRING:
                outcome.append(_recover_repair(record, records))
                continue
            waiting, target = Path(record["waiting"]), Path(record["target"])
            # Still waiting means that it was not moved into its place. Then whatever is there
            # now is not this game.
            if record["step"] == COPY or record["step"] == PLACE and (
                    waiting.is_dir() and os.path.lexists(target) or not os.path.lexists(target)
                    and not waiting.is_dir()):
                if waiting.name.startswith(DRAFT) and waiting.parent.name == WAITING_FOLDER:
                    shutil.rmtree(waiting, ignore_errors=True)  # only a copy
                    _tidy(waiting)
                _step(records, record, UNDONE)
                outcome.append(say("installing.was_not_installed_you_can_install_it", game=record["title"]))
                continue
            if record["step"] == PLACE and not os.path.lexists(target):
                os.rename(waiting, target)
            try:
                _finish(record, records, changes, state)
                outcome.append(say("installing.is_installed_it_waits_for_a_restart", game=record["title"]))
            except LinkError as error:
                outcome.append(str(error))
    return outcome


# ---------------------------------------------------------------- the copies of installers


@dataclass(frozen=True)
class InstallerCopy:
    """An installer that came from another device, and that the app put here."""
    app_id: int
    title: str
    folder: Path
    files: tuple  # those that are still as the app copied them
    size: int  # of these files
    others: bool  # there is something else in the folder too, which is never deleted
    folders: tuple  # the ones that the app made in it
    when: int

    @property
    def exists(self):
        return bool(self.files)


def _look_at(record):
    """Compare the folder of an installer with what the app copied there. Links are not followed."""
    folder, known = Path(record["target"]), {}
    for name, size, _ in record["files"]:
        known[os.path.normcase(str(Path(name)))] = size
    files, total, others, todo = [], 0, False, [folder]
    if links.is_link(folder) or not folder.is_dir():
        todo = []
    while todo:
        try:
            entries = list(os.scandir(todo.pop()))
        except OSError:
            others = True
            continue
        for entry in entries:
            path = Path(entry.path)
            if links.is_link(path):
                others = True
            elif entry.is_dir(follow_symlinks=False):
                todo.append(path)
            else:
                size = os.lstat(path).st_size
                if known.get(os.path.normcase(str(path.relative_to(folder)))) == size:
                    files.append(path)
                    total += size
                else:
                    others = True
    made = {folder / name for name in record["folders"]}
    made |= {parent for path in files for parent in path.parents if folder in parent.parents}
    return InstallerCopy(record["app_id"], record["title"], folder, tuple(files), total, others,
                         tuple(sorted(made, key=lambda path: -len(path.parts))), int(record.get("at") or 0))


def installer_copies(state=None):
    """Return the InstallerCopy of each installer that is still here, also of games that are gone."""
    newest = {}
    for record in Records(state).installed():  # what came last into a folder is what is there
        newest[os.path.normcase(record["target"])] = record
    found = [_look_at(record) for record in newest.values() if record.get("installer")]
    return [copy for copy in found if copy.exists]


def delete_installer(state, folder, for_good=True):
    """Delete the copy of an installer. Only what the app put there: everything else stays. Returns its
    InstallerCopy, or None if there is none any more."""
    copy = next((copy for copy in installer_copies(state)
                 if os.path.normcase(copy.folder) == os.path.normcase(folder)), None)
    if copy is None:
        return None
    if not copy.others:
        deleting.delete(copy.folder, for_good)
        return copy
    for path in copy.files:
        deleting.delete(path, for_good)
    for made in copy.folders:
        try:
            if not links.is_link(made):
                made.rmdir()
        except OSError:
            continue  # something else is in it
    return copy


# ---------------------------------------------------------------- verify and repair

REPAIRING = "repair"  # the kind of the records of repairs


@dataclass
class Verified:
    total: int  # files that were sent
    changed: List[str] = field(default_factory=list)
    missing: List[str] = field(default_factory=list)

    @property
    def wrong(self):
        return sorted(self.changed + self.missing)


def verify(record, progress=None):
    """Compare an installed game with the list of files that it was sent with. Changes nothing.

    record: of its install. progress(done, size): called while it reads.
    """
    target, files = Path(record["target"]), record["files"]
    found, done, total = Verified(len(files)), 0, sum(size for _, size, _ in files)

    def report(number):
        nonlocal done
        done += number
        if progress:
            progress(done, total)

    for name, size, expected in files:
        path = target / name
        try:
            facts = os.lstat(path)
        except OSError:
            found.missing.append(name)
            report(size)
            continue
        if links.is_link(path) or not path.is_file() or facts.st_size != size:
            found.changed.append(name)
            report(size)
            continue
        before = done
        try:
            same = copying.checksum(path, report) == expected
        except OSError:
            same = False
        report(size - (done - before))  # a file can change while it is read
        if not same:
            found.changed.append(name)
    return found


def _inside(target, name):
    """True if the path stays inside the game folder, without passing a link."""
    path = target
    for part in name.split("/"):
        if part in ("", ".", "..") or links.is_link(path):
            return False
        path = path / part
    return not links.is_link(path)


def _changed(old, new, sent):
    """True if somebody changed a file since it was installed. Files keep the time of the original, so
    most of them don't have to be read. One with the old time and other contents was damaged, not changed.

    new: the file that will replace it. sent: [size, checksum] of the installed one, or None
    """
    try:
        now, then = os.lstat(old), os.stat(new)
        if now.st_size == then.st_size and abs(now.st_mtime_ns - then.st_mtime_ns) < 2_000_000_000:
            return False
        return not sent or now.st_size != sent[0] or copying.checksum(old) != sent[1]
    except FileNotFoundError:
        return False


def _like_saves(target, exe):
    """Return a test for names in the game folder: does it look like a save, or is it in such a folder?"""
    place = target / exe
    names = packing._suspects(target, place if place.parent.is_dir() else target / "x.exe")
    return lambda name: any(part in names for part in _with_parents(name.casefold()))


def _with_parents(name):
    parts = name.split("/")
    return ["/".join(parts[:number]) for number in range(1, len(parts) + 1)]


def _keep(old, copy):
    """Copy a file to the backup before it is replaced. Never over another copy."""
    first, number = copy, 1
    while os.path.lexists(copy):
        number += 1
        copy = first.with_name("%s.%d" % (first.name, number))
    copy.parent.mkdir(parents=True, exist_ok=True)
    draft = copy.with_name(copy.name + ".draft")
    shutil.copy2(old, draft)
    if copying.checksum(draft) != copying.checksum(old):
        raise LinkError(say("installing.the_backup_of_is_not_right_so", file=old))
    os.replace(draft, copy)


def put_back(package, state=None, progress=None, programs=None, backups=None):
    """Put the files of a repair or a reinstall into the game. Returns what happened.

    Only files that were sent before are replaced. A file that is in the game folder now, but was
    not sent before, stays as it is: it may be something that the game made on this device. So does a
    changed one that looks like a save. backups: the folder for other files that changed.
    """
    purpose, records = package.purpose or {}, Records(state)
    install = next((r for r in records.all() if r["id"] == purpose.get("install")), None)
    if install is None or install.get("kind"):
        raise LinkError(say("installing.the_app_does_not_know_the_install"))
    target = Path(install["target"])
    if not target.is_dir():
        raise LinkError(say("installing.is_not_at_any_more", game=install["title"], folder=target))
    if not packing.is_complete(package):
        raise LinkError(say("installing.the_files_are_still_arriving"))
    open_now = processes.running_in(target, programs)
    if open_now:
        raise LinkError(say("common.close_the_game_first_still_open", programs=commas(open_now)))
    before = {name: item for name, *item in install["files"]}
    wanted, kept, played, changed = [], [], [], 0
    looks_like_save = _like_saves(target, package.exe)
    for name, _, _ in package.files:
        differs = _inside(target, name) and name in before and _changed(
            target / name, packing.file_in(package, name), before[name])
        if not _inside(target, name):
            kept.append(name)
        elif differs and looks_like_save(name):
            played.append(name)
        elif name in before or not os.path.lexists(target / name):
            wanted.append(name)
            changed += os.lstat(target / name).st_size if differs else 0
        else:
            kept.append(name)
    backups = Path(backups or Path(state or state_folder()) / "backups")
    if changed and changed + packing.SPARE > shutil.disk_usage(_there(backups)).free:
        raise LinkError(say("installing.there_is_not_enough_free_space_for_2"))
    waiting = target.parent / WAITING_FOLDER / (DRAFT + uuid.uuid4().hex[:8])
    record = {"id": "%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:6]),
              "kind": REPAIRING, "mode": purpose["mode"], "title": install["title"],
              "install": install["id"], "package": str(package.path), "target": str(target),
              "waiting": str(waiting), "files": wanted, "kept": kept, "saves": played,
              "backup": str(backups / ("%s.replaced-%s" % (target.name, time.strftime("%Y%m%d-%H%M%S"))))}
    with lock("transfer", state, say("installing.another_game_is_being_sent_or_installed")):
        _step(records, record, COPY)
        try:
            _copy_out(package, waiting, progress, set(wanted))
            checkpoint("copied")
        except Exception as error:
            shutil.rmtree(waiting, ignore_errors=True)
            _tidy(waiting)
            _step(records, record, UNDONE)
            if isinstance(error, OSError):
                raise LinkError(say("installing.the_files_could_not_be_copied", problem=error)) from error
            raise
        _step(records, record, PLACE)
        return _finish_repair(record, records)


def _there(folder):
    """The folder itself, or the nearest one above it that exists."""
    return next(place for place in (folder, *folder.parents) if place.is_dir())


def _finish_repair(record, records):
    target, waiting = Path(record["target"]), Path(record["waiting"])
    backup = Path(record.get("backup") or records.folder.parent / "backups" / (target.name + ".replaced"))
    if record["step"] == PLACE:
        install = next((r for r in records.all() if r["id"] == record["install"]), None)
        sent = {name: item for name, *item in install["files"]} if install else {}
        for name in record["files"]:
            new = waiting / name
            if not _inside(target, name):  # linked since an interruption: that must not reach the synced saves
                continue
            if new.exists():  # else it was put in its place before an interruption
                if _changed(target / name, new, sent.get(name)):
                    _keep(target / name, backup / name)
                    checkpoint("kept a file")
                (target / name).parent.mkdir(parents=True, exist_ok=True)
                os.replace(new, target / name)
                checkpoint("put back a file")
        shutil.rmtree(waiting, ignore_errors=True)
        _tidy(waiting)
        package = Path(record["package"])
        found = packing.read(package) if package.is_dir() else None
        if install is not None and found is not None:
            listed = {name: item for name, *item in install["files"]}
            for name, size, digest in found.files:
                if name in record["files"]:
                    listed[name] = [size, digest]
            install["files"] = [[name, *item] for name, item in sorted(listed.items())]
            records.write(install)
        _step(records, record, CHECK)
    if record["step"] == CHECK:
        package = Path(record["package"])
        if package.is_dir():
            _remove_package(package)
        checkpoint("removed")
        _step(records, record, DONE)
    text = say("installing.files_were_put_back", game=record["title"], count=len(record["files"]))
    if record["kept"]:
        text = sentences(text, say("installing.files_were_not_replaced_because_they_were", count=len(record["kept"])))
    if record.get("saves"):
        text = sentences(text, say("installing.files_were_left_alone_because_they_look", count=len(record["saves"])))
    saved = sum(len(files) for _, _, files in os.walk(backup))
    if saved:
        text = sentences(text, say("installing.files_had_changed_here_before_what_they", count=saved, folder=backup))
    return text


def _recover_repair(record, records):
    waiting = Path(record["waiting"])
    if record["step"] == COPY:
        if waiting.name.startswith(DRAFT) and waiting.parent.name == WAITING_FOLDER:
            shutil.rmtree(waiting, ignore_errors=True)
            _tidy(waiting)
        _step(records, record, UNDONE)
        return say("installing.the_repair_of_was_not_done_its", game=record["title"])
    return _finish_repair(record, records)
