"""Move a save folder into the synced folder and leave a link in its place, or undo that.

Nothing here deletes a save. The order of the steps is what keeps saves safe:

link:  copy to a waiting folder > check the copy > move the copy into the synced folder
       > rename the original as a backup > create the link
undo:  copy back beside the link > check the copy > remove the link
       > rename the copy into place
accept, on the second device: rename the local folder as a backup > create the
       link. If the local saves are the ones to keep, they first take the place
       of the ones in the synced folder, which are kept in the backups folder beside it.
replace_saves, for conflicts and older saves: copy the synced saves > change the
       copy > move the synced saves to the backups folder beside it > move the copy into place
file, to sync a file again that was left out: move it to the backups folder beside it > let
       Syncthing go on. If it is the version to keep, put a copy of it back

Each step is written to a journal first, so an interrupted change is finished
or undone by recover().
"""

import hashlib
import json
import os
import re
import shutil
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from . import cloud, formats, links, processes
from .saves import MARKER, beside_the_exe
from .settings import state_folder, write_json
from .text import commas, listing, say, sentences

WAITING_FOLDER = ".shiroha-waiting"  # beside the synced folder, so never synced
# What Syncthing itself keeps at the top of a folder. In an older folder of the user, these
# are no saves.
SYNCTHINGS_OWN = (MARKER, ".stversions", ".stignore")
PAUSES = (0.1, 0.2, 0.4, 0.8, 1.6, 2)  # seconds between tries, while another program has a file open
OPEN, DONE, UNDONE, STUCK = "open", "done", "undone", "stuck"


class LinkError(Exception):
    """The change was not made. The message says why, in plain words."""


def checkpoint(name):
    """Does nothing. Tests replace it to stop the work at any point."""



# ---------------------------------------------------------------- journal


class Journal:
    def __init__(self, folder=None):
        self.folder = Path(folder or state_folder()) / "journal"
        self.names = {}  # {app ID: what the game is called now}

    def write(self, entry):
        write_json(self.folder / (entry["id"] + ".json"), entry)

    def know(self, games):
        """A link belongs to the entry of its game in Steam. From now on, "game" is its name there."""
        self.names = {game.app_id: game.name for game in games if game.folder and game.name}

    def entries(self, as_stored=False):
        """Return all entries, oldest first."""
        if not self.folder.is_dir():
            return []
        try:
            found = [json.loads(path.read_text(encoding="utf-8"))
                     for path in sorted(self.folder.glob("*.json"))]
        except ValueError as error:
            raise LinkError(say("common.the_apps_own_records_in_are_damaged", folder=self.folder)) from error
        for entry in found if not as_stored else ():
            name = self.names.get(entry.get("app_id"), entry["game"])
            if name != entry["game"]:
                # The other devices know the game by the name that it had when it was linked.
                entry.update(game=name, linked_as=entry.get("linked_as") or entry["game"])
        return found

    def unfinished(self):
        return [entry for entry in self.entries() if entry["state"] in (OPEN, STUCK)]

    def active_links(self, kinds=("link", "accept")):
        """Return the links that were made and not undone since. Without those of cloudsaves."""
        active = {}
        for entry in self.entries():
            if entry["state"] == DONE:
                if entry["kind"] in kinds:
                    active.pop(entry.get("replaces"), None)
                    active[entry["source"]] = entry
                elif entry["kind"] in ("undo", "release"):
                    active.pop(entry["source"], None)
        return list(active.values())

    def cloud_links(self):
        """Return the links to a folder that Steam Cloud syncs. See cloudsaves."""
        return self.active_links(("cloud",))


def links_by_game(entries, games):
    """Return {app ID: link} for the games in Steam that these links belong to.

    The ID in the record counts, because two games can have the same name. Only if that ID is not in Steam,
    such as after a game was added there again, the name is enough, as long as it can mean just one game:
    the only one with that name, or the only one of them whose folder holds the saves.
    """
    here = [game for game in games if game.folder]
    ids = {game.app_id for game in here}
    found = {entry["app_id"]: entry for entry in entries if entry.get("app_id") in ids}
    for entry in entries:
        if entry.get("app_id") in ids:
            continue
        fits = [game for game in here if game.name == entry["game"]]
        if len(fits) > 1:
            fits = [game for game in fits if Path(game.folder) in Path(entry["source"]).parents]
        if len(fits) == 1:
            found.setdefault(fits[0].app_id, entry)
    return found


def game_of(entry, games):
    """Return the game in Steam that a link belongs to, or None if there is none or it is not clear."""
    number = next(iter(links_by_game([entry], games)), None)
    return next((game for game in games if game.folder and game.app_id == number), None)


def lost(entry, game):
    """True if the link of this game is surely gone, such as after a reinstall.

    A drive that is not connected is no reason to tell the user so.
    """
    return bool(game and game.folder and Path(game.folder).is_dir()) and gone(entry)


def _folder_above(source):
    return next((up for up in source.parents if up.is_dir()), None)


def gone(entry):
    """Like lost, for a game that is not in Steam any more. Its folder can be gone, too."""
    source, target = Path(entry["source"]), Path(entry["target"])
    if links.points_to(source, target) or not target.parent.is_dir():
        return False
    above = _folder_above(source)
    # A memory card of the Deck is at /run/media/<name>, or one folder deeper.
    return above is not None and above != Path("/") and not (
        above.parts[1:2] in (("mnt",), ("media",)) and len(above.parts) == 2
        or above.parts[1:3] == ("run", "media") and len(above.parts) <= 4)


def forget(entry, journal):
    """Stop looking after a link that is gone. Only the record changes, no saves are touched."""
    if journal.unfinished():
        raise LinkError(say("common.an_earlier_change_is_unfinished_it_has"))
    if links.points_to(entry["source"], entry["target"]):
        raise LinkError(say("linking.the_link_is_there_again", folder=entry["source"]))
    change = _new_entry("release", entry["game"], entry["source"], entry["target"])
    _set(journal, change, step="finished", state=DONE)
    return change


def _new_entry(kind, name, source, target):
    now = time.time_ns()  # read once: the records are sorted by their ID
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now // 10**9))
    return {
        "id": "%s-%06d-%s" % (stamp, now // 1000 % 1000000, uuid.uuid4().hex[:6]),
        "stamp": stamp, "kind": kind, "game": name, "state": OPEN, "step": "start",
        "source": str(source), "target": str(target),
    }


# ---------------------------------------------------------------- files


def list_files(folder, skip=()):
    """Return {relative path: full path}. Refuses folders with links inside.

    skip: names at the top of the folder to leave out.
    """
    found, waiting = {}, [Path(folder)]
    while waiting:
        with os.scandir(waiting.pop()) as listing:
            entries = list(listing)
        for entry in entries:
            if entry.name in skip and Path(entry.path).parent == Path(folder):
                continue
            if links.is_link(entry.path):
                raise LinkError(say("common.there_is_a_link_inside_the_save", file=entry.name))
            if entry.is_dir():
                waiting.append(Path(entry.path))
            else:
                found[str(Path(entry.path).relative_to(folder))] = Path(entry.path)
    return found


def _stamps(folder, skip=()):
    return {name: (path.stat().st_size, path.stat().st_mtime_ns)
            for name, path in list_files(folder, skip).items()}


def stamps(folder):
    """Return size and time of every save in an older Syncthing folder, to notice changes."""
    return _stamps(folder, SYNCTHINGS_OWN)


def file_hash(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _contents(folder, skip=()):
    return {name: file_hash(path) for name, path in list_files(folder, skip).items()}


def _copy_checked(source, copy, skip=()):
    """Copy a folder and make sure that the copy is the same."""
    before = _stamps(source, skip)
    copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, copy, ignore=lambda folder, names: [
        name for name in names if name in skip and Path(folder) == Path(source)])
    checkpoint("copied")
    if _contents(source, skip) != _contents(copy):
        raise LinkError(say("linking.the_copy_does_not_match_the_original"))
    if _stamps(source, skip) != before:
        raise LinkError(say("linking.the_saves_changed_while_they_were_copied"))


def _into_place(new, place, folder, before, clear, put_back):
    """Move a finished copy to where the saves were. clear() makes room, and put_back() undoes that.

    Windows refuses to move a folder while a virus scanner looks at a file in it. Then the old state comes
    back at once, and it is tried again a little later, so that the saves are never missing meanwhile.
    folder: the saves that were copied. before: their stamps then, because they may change while it waits.
    """
    for pause in (0, *PAUSES):
        time.sleep(pause) if pause else None
        if _stamps(folder) != before:
            raise LinkError(say("common.the_saves_changed_just_now_is_the"))
        try:
            clear()
        except PermissionError:
            continue  # nothing was moved
        checkpoint("cleared")
        try:
            os.rename(new, place)
        except PermissionError:
            put_back()
            continue
        return
    raise LinkError(say("linking.some_files_are_in_use_by_another"))


def folder_name(title):
    """Turn a title into a folder name that works on both devices."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title)
    name = re.sub(r"\s+", " ", name).strip(" .")[:80].strip(" .")
    if not name or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", name):
        name = "Game " + name  # a real folder that all devices share, so never in another language
    return name.strip()


# ---------------------------------------------------------------- plan


@dataclass
class Plan:
    game: str
    source: Path
    target: Path
    files: int = 0
    size: int = 0
    problems: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    warning: str = ""  # about Steam Cloud. The user has to see it first. Also one of the notes
    empty: bool = False  # its folder in the synced folder is there already, without any saves

    def steps(self):
        return ([say("linking.move_aside_because_it_has_no_saves", folder=self.target)] if self.empty else []) + [
            say("linking.copy_files_from", count=self.files, size=formats.size(self.size), folder=self.source),
            say("linking.check_that_the_copy_is_identical"),
            say("linking.put_the_copy_in", folder=self.target),
            say("linking.rename_the_original_to_backup_date_as", backup=self.source.name),
            say("linking.create_a_link_from_to_the_copy", folder=self.source),
        ]


def _overlap(one, other):
    one, other = Path(os.path.realpath(one)), Path(os.path.realpath(other))
    return one == other or one in other.parents or other in one.parents


def has_saves(folder, left_out=()):
    """True unless this is surely a folder without any saves. left_out: files that each device keeps for itself"""
    try:
        return links.is_link(folder) or not Path(folder).is_dir() or bool(_without(_stamps(folder), left_out))
    except (LinkError, OSError):
        return True


def make_plan(game, source, vnsaves, programs=None, old="", left_out=None):
    """Check everything that can be checked without changing anything.

    old: ID of the Syncthing folder that the user set up for exactly this folder, if it is moved.
    left_out: the files that each device keeps for itself. If this is given, the game's folder in the synced
    folder may be there already, as long as it has nothing else in it.
    """
    skip = SYNCTHINGS_OWN if old else ()
    source, vnsaves = Path(os.path.abspath(source)), Path(os.path.abspath(vnsaves))
    plan = Plan(game.name, source, vnsaves / folder_name(game.name))
    problems = plan.problems

    if links.is_link(source):
        problems.append(say("linking.it_is_already_a_link_to", folder=links.link_target(source)))
        return plan
    if not source.is_dir():
        problems.append(say("common.the_save_folder_does_not_exist", folder=source))
        return plan
    _check_source(game, source, problems, old)
    _check_cloud(game, source, plan)
    if vnsaves.parent == vnsaves:
        problems.append(say("common.the_synced_folder_cant_be_a_whole"))
    elif _overlap(source, vnsaves):
        problems.append(say("linking.the_save_folder_and_the_synced_folder"))
    elif os.path.lexists(plan.target):
        plan.empty = left_out is not None and not has_saves(plan.target, left_out)
        if not plan.empty:
            problems.append(say("linking.the_synced_folder_already_has_saves_for"))
    if problems:
        return plan  # a folder that is wrong is not searched any further
    if not vnsaves.is_dir():
        problems.append(say("linking.the_synced_folder_does_not_exist_yet", folder=vnsaves))
    elif not os.path.exists(vnsaves / MARKER):
        problems.append(say("linking.syncthing_does_not_use_this_synced_folder"))

    try:
        found = _stamps(source, skip)
        if any(MARKER in names + files for top, names, files in os.walk(source)
               if not old or Path(top) != source):
            problems.append(say("linking.there_is_a_syncthing_folder_inside_it"))
        _check_cloud(game, source, plan, found)
        plan.files, plan.size = len(found), sum(size for size, _ in found.values())
        if not plan.files:
            problems.append(say("linking.the_folder_is_empty_linking_waits_until"))
        drive = next((p for p in [vnsaves] + list(vnsaves.parents) if p.is_dir()), None)
        if drive is None or shutil.disk_usage(drive).free < plan.size * 1.1 + 50e6:
            problems.append(say("linking.there_is_not_enough_free_space_for"))
    except (LinkError, OSError) as error:
        problems.append(str(error))
    if game.folder:
        open_now = running(game, source, programs)
        if open_now:
            problems.append(say("common.the_game_is_still_open", programs=commas(open_now)))
        beside = beside_the_exe(game, source)
        if beside:
            plan.notes.append(say("linking.files_beside_the_exe_changed_too_and", files=commas(beside[:5])))
    return plan


def _program_in(folder, deep=False):
    """Return a program in this folder, or also in the folders inside it. None if there is none."""
    for top, folders, names in os.walk(folder):
        found = sorted(name for name in names if name.lower().endswith(".exe"))
        if found:
            return Path(top) / found[0]
        if not deep:
            return None
        folders.sort()
    return None


def save_folder_in(folder, inside):
    """Return the save folder, if the user may have picked the folder of the game around it.

    inside: where the saves are on the other device, like "Game/save".
    """
    program = _program_in(folder, deep=True)
    if program is None:
        return folder
    parts = inside.split("/")
    for number in range(len(parts)):
        place = folder.joinpath(*parts[number:])
        if place.is_dir():
            return place
    return program.parent / parts[-1]


def program_folders(game_folder, source):
    """Return the folders that the game may run from.

    A game from Steam can start a program that is somewhere else. The saves are often beside that
    program. Folders like Documents hold programs that have nothing to do with the game.
    """
    folders, source, home = [Path(game_folder)] if game_folder else [], Path(source), Path.home()
    if folders and plain(folders[0]) in {plain(up) for up in source.parents}:
        return folders
    for up in list(source.parents)[:2]:
        if up.parent == up or up == home or up in home.parents \
                or up.parent in (home, home / "AppData"):
            break
        if _program_in(up):
            return folders + [up]
    return folders


def running(game, source, programs=None):
    """Return the names of the game's programs that are open now.

    Steam also knows games that start a program in another folder. The folders also tell about
    games that were not started from Steam.
    """
    programs = processes.list_programs() if programs is None else programs
    names = sorted({name for folder in program_folders(game.folder, source)
                    for name in processes.running_in(folder, programs)})
    return names or ([say("linking.it_is_running_in_steam")] if game.app_id in getattr(programs, "games", ())
                     else [])


def _check_source(game, source, problems, old=""):
    """Problems with the folder itself, the same on both devices."""
    if not game.folder:
        problems.append(say("linking.the_games_own_folder_is_not_known"))
    elif source == game.folder or source in game.folder.parents:
        problems.append(say("linking.this_is_the_whole_game_folder_not"))
    if source == Path.home() or source in Path.home().parents or source.parent == source:
        problems.append(say("common.this_folder_holds_far_more_than_saves"))
    for folder in ([] if old else [source]) + list(source.parents):
        if os.path.exists(folder / MARKER):
            problems.append(say("linking.it_is_in_a_syncthing_folder", folder=folder))
            break
    if not problems and not old:
        program = _program_in(source, deep=True)
        if program:
            problems.append(say("linking.there_is_a_program_in_this_folder", program=program.name))


def _check_cloud(game, source, plan, names=()):
    if plan.warning:
        return
    plan.warning, problem = cloud.warning(game, source, names)
    if plan.warning:
        plan.notes.append(plan.warning)
    elif problem and problem not in plan.problems:
        plan.problems.append(problem)


# ---------------------------------------------------------------- link and undo


def _set(journal, entry, **values):
    entry.update(values)
    journal.write(entry)
    checkpoint("journal " + entry["step"])


def link(game, source, vnsaves, journal, programs=None, cloud_ok=False, old="", left_out=None):
    """Link a save folder. Either all of it happens, or the saves stay as they were.

    cloud_ok: the user saw the warning about Steam Cloud, and wants to go on.
    old, left_out: see make_plan. The old folder has to be paused already.
    """
    skip = SYNCTHINGS_OWN if old else ()
    if journal.unfinished():
        raise LinkError(say("common.an_earlier_change_is_unfinished_it_has"))
    plan = make_plan(game, source, vnsaves, programs, old, left_out)
    if plan.problems:
        raise LinkError(sentences(*plan.problems))
    if plan.warning and not cloud_ok:
        raise LinkError(plan.warning)

    entry = _new_entry("link", game.name, plan.source, plan.target)
    waiting = Path(vnsaves).resolve().parent / WAITING_FOLDER / entry["id"]
    backup = plan.source.with_name("%s.backup-%s" % (plan.source.name, entry["stamp"]))
    aside = backups_folder(plan.target) / ("%s.backup-%s" % (plan.target.name, entry["stamp"]))
    if os.path.lexists(backup) or plan.empty and os.path.lexists(aside):
        raise LinkError(say("common.a_backup_with_this_name_already_exists"))
    entry.update(app_id=game.app_id, waiting=str(waiting), backup=str(backup),
                 **({"old_folder": old} if old else {}), **({"aside": str(aside)} if plan.empty else {}))
    try:
        _set(journal, entry, step="copy")
        _copy_checked(plan.source, waiting, skip)
        before = _stamps(plan.source, skip)
        _set(journal, entry, step="publish")
        if plan.empty:  # moved and not deleted, in case something came just now
            aside.parent.mkdir(exist_ok=True)
            os.rename(plan.target, aside)
            checkpoint("set aside")
        os.rename(waiting, plan.target)
        checkpoint("published")
        _set(journal, entry, step="backup")
        if _stamps(plan.source, skip) != before:
            raise LinkError(say("common.the_saves_changed_just_now_is_the"))
        os.rename(plan.source, backup)
        checkpoint("backed up")
        _set(journal, entry, step="link")
        links.make_link(plan.source, plan.target)
        checkpoint("linked")
        if not links.points_to(plan.source, plan.target) \
                or _stamps(plan.target) != _stamps(plan.source):
            raise LinkError(say("common.the_new_link_does_not_work"))
        _set(journal, entry, step="finished", state=DONE)
    except (LinkError, OSError, shutil.Error) as error:
        outcome = recover_entry(entry, journal)
        if entry["state"] != DONE:
            raise LinkError(sentences(_sentence(error), outcome)) from error
    return entry


def undo(entry, journal, game=None, programs=None):
    """Put the current saves back as a normal folder. The synced folder and the backup stay."""
    if journal.unfinished():
        raise LinkError(say("common.an_earlier_change_is_unfinished_it_has"))
    source, target = Path(entry["source"]), Path(entry["target"])
    if not links.points_to(source, target):
        raise LinkError(say("linking.is_no_longer_the_link_that_the", folder=source))
    if not target.is_dir():
        raise LinkError(say("linking.the_saves_in_the_synced_folder_are", folder=target))
    open_now = running(game, source, programs) if game else []
    if open_now:
        raise LinkError(say("common.the_game_is_still_open", programs=commas(open_now)))

    change = _new_entry("undo", entry["game"], source, target)
    waiting = source.with_name("%s.returning-%s" % (source.name, change["id"]))
    change.update(waiting=str(waiting), backup=entry.get("backup", ""))
    try:
        _set(journal, change, step="copy")
        before = _stamps(target)
        _copy_checked(target, waiting, (cloud.MARKER,) if entry["kind"] == "cloud" else ())
        _set(journal, change, step="unlink")
        _into_place(waiting, source, target, before, lambda: links.remove_link(source),
                    lambda: links.make_link(source, target))
        checkpoint("returned")
        _set(journal, change, step="finished", state=DONE)
    except (LinkError, OSError, shutil.Error) as error:
        outcome = recover_entry(change, journal)
        if change["state"] != DONE:
            raise LinkError(sentences(_sentence(error), outcome)) from error
    return change


def release(entry, journal):
    """Only remove the link, because the folder it is in is deleted next. The synced saves stay."""
    if journal.unfinished():
        raise LinkError(say("common.an_earlier_change_is_unfinished_it_has"))
    source, target = Path(entry["source"]), Path(entry["target"])
    if not links.points_to(source, target):
        raise LinkError(say("linking.is_no_longer_the_link_that_the", folder=source))
    change = _new_entry("release", entry["game"], source, target)
    _set(journal, change, step="unlink")
    links.remove_link(source)
    checkpoint("unlinked")
    _set(journal, change, step="finished", state=DONE)
    return change


def _recover_release(entry):
    if links.points_to(entry["source"], entry["target"]):
        return UNDONE, say("linking.the_link_is_unchanged")
    return DONE, say("linking.the_link_was_removed")


# ---------------------------------------------------------------- second device


@dataclass
class AcceptPlan(Plan):
    here: str = ""  # "missing", "empty", "same" or "different"
    keep: str = ""  # "here" or "synced"
    both: tuple = ()  # if they differ: how many saves are here and synced, and from when
    own: tuple = ()  # files that are not synced, so this device keeps its own

    def steps(self):
        steps = []
        if self.here == "different" and self.keep == "here":
            steps += [say("linking.keep_the_synced_saves_in", folder=backups_folder(self.target)),
                      say("linking.put_the_saves_of_this_device_in", folder=self.target)]
        elif self.own:
            steps.append(say("linking.keep_this_devices_own_version_of", files=commas(self.own)))
        if self.here != "missing":
            steps.append(say("common.rename_to_backup_date_as_a_backup", folder=self.source, backup=self.source.name))
        return steps + [say("common.create_a_link_from_to", folder=self.source, folder2=self.target)]


def backups_folder(target):
    return target.parent.parent / (target.parent.name + " backups")


def plain(name):
    """The same for names that Windows or Syncthing see as the same."""
    return unicodedata.normalize("NFC", str(name)).replace("\\", "/").casefold()


def _without(values, names):
    """Leave out the files that each device keeps for itself."""
    names = {plain(name) for name in names}
    return {name: value for name, value in values.items() if plain(name) not in names}


def _describe(stamps):
    newest = max(time for _, time in stamps.values()) / 1e9
    return say("common.files_newest", count=len(stamps), time=formats.full(newest))


def make_accept_plan(game, source, target, keep=None, create=False, programs=None, unsynced=(),
                     old=""):
    """Check whether this device can use saves that are already in the synced folder.

    unsynced: the files that each device keeps for itself. They do not count.
    old: see make_plan.
    """
    skip = SYNCTHINGS_OWN if old else ()
    source, target = Path(os.path.abspath(source)), Path(os.path.abspath(target))
    plan = AcceptPlan(game.name, source, target, keep=keep or "synced")
    problems = plan.problems
    if links.is_link(source):
        problems.append(say("linking.it_is_already_a_link_to", folder=links.link_target(source)))
        return plan
    _check_source(game, source, problems, old)
    _check_cloud(game, source, plan)
    if _overlap(source, target.parent):
        problems.append(say("linking.the_save_folder_and_the_synced_folder"))
    if not os.path.exists(target.parent / MARKER):
        problems.append(say("linking.syncthing_does_not_use_this_synced_folder"))
    if problems:
        return plan
    try:
        synced = _without(_stamps(target), unsynced) \
            if target.is_dir() and not links.is_link(target) else {}
        if not synced:
            problems.append(say("common.the_saves_have_not_arrived_on_this"))
            return plan
        plan.files, plan.size = len(synced), sum(size for size, _ in synced.values())
        if not os.path.lexists(source):
            plan.here = "missing"
            if not create:
                problems.append(say("linking.this_folder_does_not_exist_here_if", folder=source))
        elif not source.is_dir():
            problems.append(say("linking.there_is_a_file_where_the_save", folder=source))
        else:
            everything = _stamps(source, skip)
            _check_cloud(game, source, plan, everything)
            local = _without(everything, unsynced)
            plan.own = tuple(sorted(Path(name).as_posix() for name in set(everything) - set(local)))
            sizes = [{name: size for name, (size, _) in s.items()} for s in (local, synced)]
            if not local:
                plan.here = "empty"
            elif sizes[0] == sizes[1] and _without(_contents(source, skip), unsynced) \
                    == _without(_contents(target), unsynced):
                plan.here = "same"
            else:
                plan.here = "different"
                plan.both = (_describe(local), _describe(synced))
                plan.notes.append(say("linking.this_device", details=plan.both[0]))
                plan.notes.append(say("linking.synced", details=plan.both[1]))
                if keep is None:
                    problems.append(say("linking.both_have_saves_choose_with_keep_here"))
    except (LinkError, OSError) as error:
        problems.append(str(error))
    open_now = running(game, source, programs)
    if open_now:
        problems.append(say("common.the_game_is_still_open", programs=commas(open_now)))
    return plan


def accept(game, source, target, journal, keep=None, create=False, programs=None, cloud_ok=False,
           unsynced=(), old="", again=None):
    """Link this device's save folder to saves that came from the other device.

    again: the link of this game that is gone or was undone. The new one takes its place.

    Syncthing has to ignore the unsynced files already. old: see make_plan. That folder has
    to be paused already.
    """
    skip = SYNCTHINGS_OWN if old else ()
    if journal.unfinished():
        raise LinkError(say("common.an_earlier_change_is_unfinished_it_has"))
    plan = make_accept_plan(game, source, target, keep, create, programs, unsynced, old)
    if plan.problems:
        raise LinkError(sentences(*plan.problems))
    if plan.warning and not cloud_ok:
        raise LinkError(plan.warning)
    source, target = plan.source, plan.target
    if any(plain(e["target"]) == plain(target) and links.points_to(e["source"], e["target"])
           for e in journal.active_links()):
        raise LinkError(say("linking.a_game_on_this_device_is_linked"))
    entry = _new_entry("accept", game.name, source, target)
    backup = source.with_name("%s.backup-%s" % (source.name, entry["stamp"]))
    waiting = target.parent.resolve().parent / WAITING_FOLDER / entry["id"]
    aside = backups_folder(target) / ("%s.backup-%s" % (target.name, entry["stamp"]))
    use_own = plan.here == "different" and plan.keep == "here"
    swap = use_own or bool(plan.own)
    if os.path.lexists(backup) or os.path.lexists(aside):
        raise LinkError(say("common.a_backup_with_this_name_already_exists"))
    entry.update(app_id=game.app_id, waiting=str(waiting),
                 backup="" if plan.here == "missing" else str(backup),
                 aside=str(aside) if swap else "", **({"old_folder": old} if old else {}))
    if again:  # the other devices know the game by what the old record says
        entry.update({key: again[key] for key in ("linked_as", "old_folder", "where") if again.get(key)
                      and (key != "where" or again["source"] == str(source))})
        if any(link["id"] == again["id"] for link in journal.active_links()):
            entry["replaces"] = again["source"]
    try:
        before = None
        if swap:
            _set(journal, entry, step="copy")
            before = _stamps(source, skip)
            if use_own:
                _copy_checked(source, waiting, skip)
            else:
                there = _stamps(target)
                _copy_checked(target, waiting)
                for name in plan.own:
                    _replace_file(source / name, waiting / name)
                checkpoint("own files added")
                if _stamps(target) != there:
                    raise LinkError(say("linking.the_synced_saves_changed_just_now_try"))
            aside.parent.mkdir(exist_ok=True)
            _set(journal, entry, step="swap")
            os.rename(target, aside)
            checkpoint("set aside")
            os.rename(waiting, target)
            checkpoint("published")
        _set(journal, entry, step="backup")
        if before is not None and _stamps(source, skip) != before:
            raise LinkError(say("common.the_saves_changed_just_now_is_the"))
        if entry["backup"]:
            os.rename(source, backup)
            checkpoint("backed up")
        else:
            source.parent.mkdir(parents=True, exist_ok=True)
        _set(journal, entry, step="link")
        links.make_link(source, target)
        checkpoint("linked")
        if not links.points_to(source, target):
            raise LinkError(say("common.the_new_link_does_not_work"))
        _set(journal, entry, step="finished", state=DONE)
    except (LinkError, OSError, shutil.Error) as error:
        outcome = recover_entry(entry, journal)
        if entry["state"] != DONE:
            raise LinkError(sentences(_sentence(error), outcome)) from error
    return entry


# ---------------------------------------------------------------- changing synced saves


def change_problems(entry, game, programs=None):
    """Say why the synced saves of a linked game can't be changed now."""
    source, target = Path(entry["source"]), Path(entry["target"])
    if not links.points_to(source, target) or not target.is_dir():
        return [say("common.is_no_longer_the_link_that_the", folder=source)]
    problems = []
    if any(re.fullmatch(r"(\.syncthing\.|~syncthing~).*\.tmp", path.name)
           for path in list_files(target).values()):
        problems.append(say("linking.syncthing_is_still_receiving_saves_for"))
    open_now = running(game, source, programs)
    if open_now:
        problems.append(say("common.the_game_is_still_open", programs=commas(open_now)))
    return problems


def replace_saves(kind, link_entry, build, journal, game, programs=None):
    """Change synced saves. build(folder) gets a checked copy of them to work on."""
    if journal.unfinished():
        raise LinkError(say("common.an_earlier_change_is_unfinished_it_has"))
    problems = change_problems(link_entry, game, programs)
    if problems:
        raise LinkError(sentences(*problems))
    target = Path(link_entry["target"])
    entry = _new_entry(kind, link_entry["game"], link_entry["source"], target)
    waiting = target.parent.resolve().parent / WAITING_FOLDER / entry["id"]
    start = "%s.backup-%s" % (target.name, entry["stamp"])
    backup, number = backups_folder(target) / start, 1
    while os.path.lexists(backup):
        number += 1
        backup = backup.with_name("%s-%d" % (start, number))
    entry.update(waiting=str(waiting), backup=str(backup))
    try:
        _set(journal, entry, step="copy")
        before = _stamps(target)
        _copy_checked(target, waiting)
        build(waiting)
        checkpoint("built")
        backup.parent.mkdir(exist_ok=True)
        _set(journal, entry, step="swap")
        _into_place(waiting, target, target, before, lambda: os.rename(target, backup),
                    lambda: os.rename(backup, target))
        checkpoint("published")
        _set(journal, entry, step="finished", state=DONE)
    except (LinkError, OSError, shutil.Error) as error:
        outcome = recover_entry(entry, journal)
        if entry["state"] != DONE:
            raise LinkError(sentences(_sentence(error), outcome)) from error
    return entry


def _sentence(error):
    text = str(error).strip()
    return text if text.endswith((".", "?", "!", "。", "？", "！")) else say("joins.full_stop", text=text)


def _replace_file(source, place):
    """Copy one file into a folder that is only a copy itself, and check it."""
    place.parent.mkdir(parents=True, exist_ok=True)
    for old in list(place.parent.iterdir()):
        if plain(old.name) == plain(place.name):
            old.unlink()
    shutil.copy2(source, place)
    if file_hash(source) != file_hash(place):
        raise LinkError(say("linking.could_not_be_copied_correctly", file=place.name))


# ---------------------------------------------------------------- one file


def new_file_entry(game, path, name, keep):
    """name: the path inside the synced folder. keep: this version is the one that will be synced."""
    vnsaves = path
    for _ in name.parts:
        vnsaves = vnsaves.parent
    entry = _new_entry("file", game, path, path)
    # Not named like the other backups, because it is no complete set of saves.
    top = backups_folder(vnsaves / name.parts[0]) / (
        "%s.not-synced-%s" % (name.parts[0], entry["id"]))
    inside = Path(*name.parts[1:])
    entry.update(keep=keep, backup=str(top / inside), came=str(top / "from other devices" / inside),
                 waiting=str(vnsaves.resolve().parent / WAITING_FOLDER / entry["id"] / path.name))
    return entry


def step(entry, journal, name):
    _set(journal, entry, step=name)


def finish(entry, journal):
    _set(journal, entry, step="finished", state=DONE)


def set_file_aside(entry, journal):
    backup = Path(entry["backup"])
    _set(journal, entry, step="aside")
    backup.parent.mkdir(parents=True, exist_ok=True)
    os.rename(entry["target"], backup)
    checkpoint("set aside")


def put_file_back(entry, journal):
    """Put a copy of the backup in place. What came in the meantime is kept too."""
    target, backup, came, waiting = (Path(entry[k]) for k in ("target", "backup", "came", "waiting"))
    _set(journal, entry, step="return")
    waiting.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(backup, waiting)
    if file_hash(waiting) != file_hash(backup):
        raise LinkError(say("linking.the_file_could_not_be_copied_correctly"))
    if os.path.lexists(target):
        number = 1
        while os.path.lexists(came):
            number += 1
            came = Path(entry["came"]).with_name("%d-%s" % (number, target.name))
        came.parent.mkdir(parents=True, exist_ok=True)
        os.rename(target, came)
        checkpoint("moved what came")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.rename(waiting, target)
    checkpoint("returned")


# ---------------------------------------------------------------- recovery


def recover(journal):
    """Finish or undo every interrupted change. Returns what was done, in words."""
    return [recover_entry(entry, journal) for entry in journal.unfinished()]


def recover_entry(entry, journal):
    """Decide by what is really on the disk, not only by the journal."""
    try:
        repair = {"link": _recover_link, "undo": _recover_undo, "accept": _recover_accept,
                  "release": _recover_release, "cloud": _recover_cloud,
                  "resolve": _recover_replace, "restore": _recover_replace,
                  "file": lambda e: _recover_file(e, journal),
                  "relocate": lambda e: _recover_relocate(e, journal)}
        state, outcome = repair[entry["kind"]](entry)
    except (LinkError, OSError) as error:
        state, outcome = STUCK, say("linking.it_could_not_be_repaired_nothing_more", problem=_sentence(error))
    entry["state"] = state
    journal.write(entry)
    return outcome


def _recover_cloud(entry):
    from . import cloudsaves  # it builds on this module

    return cloudsaves.recover(entry)


def _recover_relocate(entry, journal):
    from . import relocate  # it builds on this module

    return relocate.finish(entry, journal)


def _recover_link(entry):
    source, target = Path(entry["source"]), Path(entry["target"])
    backup, waiting = Path(entry["backup"]), Path(entry["waiting"])

    if links.points_to(source, target) and target.is_dir() and backup.is_dir():
        return DONE, say("linking.the_link_was_already_complete")

    if backup.is_dir() and not os.path.lexists(source):
        # Only the link is missing. Finish if the copy is good, else go back.
        skip = SYNCTHINGS_OWN if entry.get("old_folder") else ()
        if target.is_dir() and not set(_contents(backup, skip).items()) \
                - set(_contents(target).items()):
            links.make_link(source, target)
            return DONE, say("linking.the_link_was_finished")
        os.rename(backup, source)
        return UNDONE, say("linking.the_original_save_folder_was_put_back")

    if source.is_dir() and not links.is_link(source) and not os.path.lexists(backup):
        # The original was never moved. Take our copy out of the synced folder again.
        if entry["step"] in ("publish", "backup") and target.is_dir() \
                and not os.path.lexists(waiting):
            waiting.parent.mkdir(parents=True, exist_ok=True)
            os.rename(target, waiting)
        if entry.get("aside") and Path(entry["aside"]).is_dir() and not os.path.lexists(target):
            os.rename(entry["aside"], target)
        return UNDONE, say("linking.the_save_folder_is_unchanged")

    return STUCK, say("common.the_folders_are_not_as_expected_so", folder=source, folder2=backup)


def _recover_accept(entry):
    source, target, waiting = (Path(entry[k]) for k in ("source", "target", "waiting"))
    backup = Path(entry["backup"]) if entry["backup"] else None
    aside = Path(entry["aside"]) if entry["aside"] else None
    stuck = STUCK, say("common.the_folders_are_not_as_expected_so", folder=source, folder2=target)

    if links.points_to(source, target) and target.is_dir():
        return DONE, say("linking.the_link_was_already_complete")
    if not os.path.lexists(source):
        if entry["step"] == "link" or (backup and backup.is_dir()):
            if target.is_dir():
                links.make_link(source, target)
                return DONE, say("linking.the_link_was_finished")
            if not backup or not backup.is_dir():
                return stuck
            os.rename(backup, source)
        elif backup is None:
            return UNDONE, say("common.nothing_was_changed")
        else:
            return stuck
    if links.is_link(source) or not source.is_dir() or (backup and os.path.lexists(backup)):
        return stuck
    if aside and aside.is_dir():  # put the synced saves back where they were
        if os.path.lexists(target):
            if os.path.lexists(waiting):
                return stuck
            os.rename(target, waiting)
        os.rename(aside, target)
    return UNDONE, say("linking.the_saves_are_as_they_were")


def _recover_replace(entry):
    target, waiting, backup = (Path(entry[k]) for k in ("target", "waiting", "backup"))
    if not os.path.lexists(backup):
        if target.is_dir():
            return UNDONE, say("linking.the_saves_are_unchanged")
    elif target.is_dir() and not os.path.lexists(waiting):
        return DONE, say("linking.the_change_was_already_complete")
    elif not os.path.lexists(target):
        if waiting.is_dir():  # it was complete before this step
            try:
                os.rename(waiting, target)
                return DONE, say("linking.the_change_was_finished")
            except PermissionError:
                pass  # in use, and the saves must not be missing until it is free
        os.rename(backup, target)
        return UNDONE, say("linking.the_saves_were_put_back")
    return STUCK, say("common.the_folders_are_not_as_expected_so", folder=target, folder2=backup)


def _recover_file(entry, journal):
    target, backup = Path(entry["target"]), Path(entry["backup"])
    if not backup.is_file():
        if target.is_file():
            return UNDONE, say("linking.the_file_is_unchanged")
        return STUCK, say("linking.the_file_is_missing_look_at", folder=target)
    if not entry["keep"] and entry["step"] in ("released", "finished"):
        return DONE, say("linking.the_other_version_is_synced_this_devices", folder=backup)
    if target.is_file() and file_hash(target) == file_hash(backup):
        return UNDONE, say("linking.the_file_is_unchanged")
    put_file_back(entry, journal)
    return UNDONE, say("linking.the_file_was_put_back")


def _recover_undo(entry):
    source, target, waiting = (Path(entry[k]) for k in ("source", "target", "waiting"))
    if links.points_to(source, target):
        return UNDONE, say("linking.the_link_is_unchanged")
    if not os.path.lexists(source):
        if entry["step"] == "unlink" and waiting.is_dir():  # the copy was checked before this step
            try:
                os.rename(waiting, source)
                return DONE, say("linking.the_saves_were_put_back")
            except PermissionError:
                pass  # in use, and the game must not be without its saves until it is free
        links.make_link(source, target)
        return UNDONE, say("linking.the_link_was_put_back")
    if source.is_dir() and not os.path.lexists(waiting):
        return DONE, say("linking.the_saves_were_already_put_back")
    return STUCK, say("linking.the_folders_are_not_as_expected_so", folder=source)
