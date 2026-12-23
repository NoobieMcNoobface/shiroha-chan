"""Uninstalling a game that is not from Steam: its entry in Steam, and if wanted its folder and
its Proton prefix.

A save folder that is linked to the synced folder is never followed. Files that look like saves
are copied to a backup first. A folder that another game starts from, or a folder that is no
game folder at all, such as a whole drive, is never deleted.

A folder is first moved aside in one go, under another name beside its place. That fails while something in it is
open, so it is tried before anything else is changed. What is moved aside is written down, and finish() deletes the
rest after an interruption.
"""

import json
import os
import shutil
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from . import deleting, installing, linking, links, saves
from .linking import LinkError
from .settings import state_folder, write_json
from .text import commas, say, sentences

PENDING = "deletions.json"  # in the app's own folder: what is moved aside
ASIDE = ".shiroha-deleted-"  # start of the names of folders that are moved aside


@dataclass
class Plan:
    title: str
    app_id: int
    folder: Optional[Path]  # the game folder, if it is deleted
    prefix: Optional[Path]  # the folder of its Proton prefix in compatdata, if it is deleted
    sizes: dict = field(default_factory=dict)  # {folder: bytes}
    saves: List[Path] = field(default_factory=list)  # what is copied to the backup first
    backup: Optional[Path] = None  # where they go
    link: Optional[dict] = None  # the link of its saves on this device
    installer: Optional[object] = None  # its installing.InstallerCopy, if that is deleted
    installer_why: str = ""  # why it can't be
    problems: List[str] = field(default_factory=list)
    kept: str = ""  # the first of the problems that says why a folder is not deleted

    @property
    def deleted(self):
        return [place for place in (self.folder, self.prefix) if place]


def _same_or_below(inner, outer):
    inner, outer = (os.path.normcase(os.path.abspath(str(p))) for p in (inner, outer))
    return inner == outer or inner.startswith(outer.rstrip("\\/") + os.sep)


def _reaches(inner, outer):
    """Like _same_or_below, but it also notices the same place under another path, through a link."""
    return _same_or_below(inner, outer) or _same_or_below(os.path.realpath(inner), os.path.realpath(outer))


def protected(roots, extra=()):
    """Folders that are never deleted and never contain a deleted folder: they hold much more than
    one game. roots: Steam's own library folders."""
    found = [Path.home(), *extra]
    for root in roots:
        found += [root, root / "steamapps", root / "steamapps" / "common", root / "steamapps" / "compatdata"]
    if sys.platform == "win32":
        for name in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData", "SystemRoot",
                     "APPDATA", "LOCALAPPDATA", "PUBLIC", "USERPROFILE"):
            if os.environ.get(name):
                found.append(Path(os.environ[name]))
        found += [place for place in saves.windows_user_folders().values() if place]
    found += [Path.home() / name for name in ("Desktop", "Documents", "Downloads", "Games")]
    return found


SYNCED_MARK = ".stfolder"  # Syncthing keeps this in the top of each folder that it syncs


def synced(folder):
    """The Syncthing folder that this folder is in, or that is inside it, or None. Deleting there
    would delete on the other devices too. Works also while Syncthing is off."""
    folder = Path(folder)
    for place in (folder, *folder.parents):
        if os.path.lexists(place / SYNCED_MARK):
            return place
    for top, names, _ in os.walk(folder):  # links are not followed
        if SYNCED_MARK in names:
            return Path(top)
        names[:] = [name for name in names if not links.is_link(os.path.join(top, name))]
    return None


def folder_problem(folder, game, games, never):
    """Why this game folder can't be deleted, or "". never: from protected()."""
    folder = Path(folder)
    if folder.parent == folder or not folder.is_absolute():
        return say("uninstalling.is_a_whole_drive", folder=folder)
    if links.is_link(folder):
        return say("uninstalling.is_a_link_to_another_folder", folder=folder)
    for place in never:
        if _reaches(place, folder):
            return say("uninstalling.holds_more_than_this_game_such_as", folder=folder, folder2=place)
    shared = synced(folder)
    if shared:
        return say("uninstalling.is_synced_by_syncthing_so_deleting_it", folder=folder, folder2=shared)
    if game.exe is None or not _same_or_below(game.exe, folder):
        return say("uninstalling.the_exe_of_the_game_is_not", folder=folder)
    for other in games:
        if other.app_id == game.app_id or other.folder is None:
            continue
        if _reaches(other.folder, folder) or _reaches(folder, other.folder) \
                or (other.exe and _reaches(other.exe, folder)):
            return say("uninstalling.also_starts_from_this_folder", game=other.name)
    return ""


def make_plan(game, games, journal, backups, never, folder=True, prefix=True, user_folders=None,
              installer=None, installer_why=""):
    """Work out what would be done. Reads sizes, and changes nothing.

    backups: the folder for the backup of the saves. user_folders: like saves.find
    installer: the installing.InstallerCopy that came with it, to delete that too. installer_why: why not
    """
    plan = Plan(game.name, game.app_id, None, None)
    if game.from_steam:
        plan.problems.append(say("uninstalling.this_game_is_from_steam_uninstall_it"))
        return plan
    if folder:
        if game.folder is None or not game.folder.is_dir():
            plan.problems.append(say("uninstalling.the_folder_of_the_game_is_missing"))
            plan.kept = plan.kept or plan.problems[-1]
        else:
            problem = folder_problem(game.folder, game, games, never)
            if problem:
                plan.problems.append(sentences(problem, say("uninstalling.so_the_app_does_not_delete_it")))
                plan.kept = plan.kept or plan.problems[-1]
            else:
                plan.folder = game.folder
    compat = game.prefix.parent if game.prefix else None
    if prefix and compat and compat.is_dir() and compat.name == str(game.app_id) \
            and compat.parent.name == "compatdata" and not links.is_link(compat):
        shared = synced(compat)
        if shared:
            plan.problems.append(say("uninstalling.its_proton_prefix_is_synced_by_syncthing", folder=shared))
            plan.kept = plan.kept or plan.problems[-1]
        else:
            plan.prefix = compat
    for place in plan.deleted:
        plan.sizes[place] = deleting.size(place)
    # If the installer also starts the game, that is the game's own folder, which has its own choice.
    if installer and not (game.folder and _same_or_below(installer.folder, game.folder)):
        plan.installer, plan.installer_why = None if installer_why else installer, installer_why
        if plan.installer:
            plan.sizes[installer.folder] = installer.size
    plan.link = linking.links_by_game(journal.active_links(), games).get(game.app_id)
    # Without its link, the game has saved into a folder of its own. Those saves are nowhere else.
    alone = [Path(plan.link["source"])] if plan.link and linking.lost(plan.link, game) else []
    plan.saves = save_like(game, games, plan.deleted, journal, user_folders, alone)
    if plan.saves:
        plan.backup = Path(backups) / ("%s.uninstalled-%s" % (game.folder.name if game.folder else game.app_id,
                                                              time.strftime("%Y%m%d-%H%M%S")))
    return plan


def save_like(game, games, deleted, journal, user_folders=None, known=()):
    """known: surely saves. Files and folders inside what is deleted that look like saves, or are backups of saves."""
    if not deleted:
        return []
    found = list(known)
    result = saves.find(game, others=[g for g in games if g is not game], user_folders=user_folders)
    found += [c.path for c in result.candidates if not c.blocked or c.link_inside]
    found += list(result.loose)
    for entry in journal.entries():
        for key in ("backup", "aside"):
            if entry.get(key) and entry.get("game") == game.name:
                found.append(Path(entry[key]))
    kept, seen = [], set()
    for path in found:
        key = os.path.normcase(str(path))
        if key in seen or links.is_link(path) or not os.path.lexists(path):
            continue
        if any(_same_or_below(path, place) for place in deleted) and not any(
                _same_or_below(path, other) for other in kept):
            seen.add(key)
            kept = [k for k in kept if not _same_or_below(k, path)] + [path]
    return kept


def _junctions(folder, names):
    """Links that Python would follow in a copy. The other ones are copied as links."""
    return [name for name in names if links.is_link(os.path.join(folder, name))
            and not os.path.islink(os.path.join(folder, name))]


def back_up(plan):
    """Copy the files that look like saves. Links inside are copied as links or left out, never followed."""
    for path in plan.saves:
        if links.is_link(path) or not os.path.lexists(path):
            continue
        top = next(place for place in plan.deleted if _same_or_below(path, place))
        copy = plan.backup / ("game" if top == plan.folder else "prefix") / Path(path).relative_to(top)
        copy.parent.mkdir(parents=True, exist_ok=True)
        if Path(path).is_dir():
            shutil.copytree(path, copy, symlinks=True, ignore=_junctions)
        else:
            shutil.copy2(path, copy)
        if deleting.size(path) != deleting.size(copy):
            raise LinkError(say("uninstalling.the_backup_of_is_not_complete_so", folder=path))


# ---------------------------------------------------------------- moving aside


def _read_pending(state):
    """Return [(the folder that was moved aside, its place before, True if it goes back there)]."""
    try:
        values = json.loads((Path(state or state_folder()) / PENDING).read_text(encoding="utf-8"))
        found = [(Path(entry["path"]), Path(entry["was"]), entry["back"] is not False) for entry in values
                 if isinstance(entry, dict) and isinstance(entry.get("path"), str)]
    except (OSError, ValueError, KeyError, TypeError):
        return []
    # Nothing else is ever deleted, whatever the file says.
    return [(path, was, back) for path, was, back in found
            if path.is_absolute() and path.name.startswith(ASIDE) and path.parent == was.parent]


def _write_pending(state, entries):
    place = Path(state or state_folder()) / PENDING
    if entries:
        write_json(place, [{"path": str(path), "was": str(was), "back": back} for path, was, back in entries])
    else:
        place.unlink(missing_ok=True)


def _rename(source, target):
    end = time.monotonic() + 2
    while True:
        try:
            os.rename(source, target)
            return
        except PermissionError:  # on Windows, also while a virus scanner looks at it
            if time.monotonic() > end:
                raise
            time.sleep(0.05)


def _move_aside(place, state, back=False):
    """Move a folder aside in one go. back: only to see if it works, so finish() would bring it back."""
    aside = place.with_name(ASIDE + uuid.uuid4().hex[:8])
    _write_pending(state, _read_pending(state) + [(aside, place, back)])
    try:
        _rename(place, aside)
    except OSError:
        _write_pending(state, [entry for entry in _read_pending(state) if entry[0] != aside])
        raise LinkError(say("uninstalling.cant_be_deleted_now_something_in_it", folder=place)) from None
    return aside


def unfinished(state=None):
    """Return the folders that are moved aside, and still have to be deleted."""
    return [path for path, _, back in _read_pending(state) if not back and os.path.lexists(path)]


def finish(state=None):
    """Delete what is still moved aside, or bring it back if it was only tried. The caller holds the lock
    for changes."""
    pending = _read_pending(state)
    left = []
    for path, was, back in pending:
        try:
            if os.path.lexists(path) and not links.is_link(path):
                if not back:
                    deleting.delete(path)
                elif os.path.lexists(was):
                    left.append((path, was, back))  # something else has its place now, so it waits
                else:
                    _rename(path, was)
        except OSError:
            left.append((path, was, back))  # tried again later
    if left != pending or not pending:
        _write_pending(state, left)


def uninstall(plan, game, journal, changes, for_good=True, programs=None, state=None):
    """Do it. The caller holds the lock for changes. state: the app's own folder"""
    state = state or journal.folder.parent
    if plan.problems:
        raise LinkError(sentences(*plan.problems))
    if journal.unfinished():
        raise LinkError(say("common.an_earlier_change_is_unfinished_it_has"))
    open_now = linking.running(game, game.folder, programs) if game.folder else []
    if plan.installer:
        open_now += linking.running(game, plan.installer.folder, programs)
    if open_now:
        raise LinkError(say("uninstalling.close_the_game_first", programs=commas(open_now)))
    finish(state)
    waits = changes.check_remove(plan.app_id)
    for place in plan.deleted:  # before anything is changed, see if it can be deleted
        _move_aside(place, state, back=True)
        finish(state)
        if not os.path.lexists(place):
            raise LinkError(say("uninstalling.was_moved_for_a_moment_and_could", folder=place))
    done = []
    if plan.link:
        source = Path(plan.link["source"])
        if linking.lost(plan.link, game):
            linking.forget(plan.link, journal)
            done.append(say("uninstalling.the_saves_are_no_longer_synced_the"))
        elif any(_same_or_below(source, place) for place in plan.deleted):
            linking.release(plan.link, journal)
            done.append(say("uninstalling.the_link_to_the_synced_saves_was"))
        else:
            linking.undo(plan.link, journal, game, programs)
            done.append(say("uninstalling.the_saves_are_no_longer_synced_a"))
    if plan.saves:
        back_up(plan)
        done.append(say("uninstalling.what_looked_like_saves_was_kept_in", folder=plan.backup))
    if not waits:
        changes.remove(plan.app_id)
    for place in plan.deleted:
        if links.is_link(place):  # it changed meanwhile
            raise LinkError(say("uninstalling.is_a_link_now_so_it_was", folder=place))
        if not for_good:
            deleting.delete(place, False)  # under its own name, so that it can be put back
            continue
        _move_aside(place, state)
    if plan.deleted and for_good:
        finish(state)
        if unfinished(state):
            done.append(say("uninstalling.a_part_of_it_could_not_be"))
    if plan.folder:
        done.append(say("uninstalling.the_games_folder_was_deleted") if for_good else
                    say("uninstalling.the_games_folder_is_in_the", bin=deleting.bin_name()))
    if plan.prefix:
        done.append(say("uninstalling.its_proton_prefix_was_deleted") if for_good else
                    say("uninstalling.its_proton_prefix_is_in_the", bin=deleting.bin_name()))
    if plan.installer:
        gone = installing.delete_installer(state, plan.installer.folder, for_good)
        if gone:
            done.append(sentences(say("uninstalling.its_installer_was_deleted") if for_good else
                                  say("uninstalling.its_installer_is_in_the", bin=deleting.bin_name()),
                                  say("common.other_files_in_that_folder_stay") if gone.others else ""))
    return done
