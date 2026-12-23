"""Let the other version of a game save into the folder that Steam Cloud syncs. For switcheroos.

Steam only syncs the save folder of its own version. So the save folder of the version that
starts in its place becomes a link to that one, and Steam Cloud syncs the saves of both. These
links have nothing to do with the synced folder of this app, or with Syncthing.

Nothing here deletes a save:

share: if the saves of this version are the ones to keep, copy them > check the copy > rename
       Steam's folder as a backup > move the copy into its place. Then, in any case: rename the
       save folder of this version as a backup > create the link

linking.undo takes such a link away again, and linking.recover finishes or undoes an
interrupted change.
"""

import os
import re
import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import List

from . import cloud, linking, links, notes, saves, vdf
from .linking import DONE, UNDONE, LinkError
from .text import ands, commas, say, sentences

KIND = "cloud"  # in the journal
_MARKER = (cloud.MARKER,)  # Steam's own file, so it is no save
_FIRST_ID = 76561197960265728  # Steam's long number of an account is this plus the short one
_PLACES = {"gameinstall": "game folder", "winmydocuments": "Documents", "winsavedgames": "Saved Games",
           "winappdataroaming": "AppData Roaming", "winappdatalocal": "AppData Local",
           "winappdatalocallow": "AppData LocalLow"}


def played(game, switches):
    """Return the game with the exe that a switcheroo starts, so that its saves are found.

    switches: from SteamChanges.switches
    """
    made = switches.get(game.app_id) if game.from_steam else None
    if not made or not made.get("exe"):
        return game
    return replace(game, folder=Path(made["exe"]).parent, exe=Path(made["exe"]))


# ---------------------------------------------------------------- what Steam syncs


@dataclass(frozen=True)
class Folder:
    """A folder that Steam Cloud syncs for a game."""
    path: Path
    key: str  # how Steam's record names it
    deep: bool  # with the folders inside it


def folders(game, account):
    """Return the folders that Steam syncs for its own version, whether they exist or not.

    game: as Steam knows it. account: the number of the Steam account
    """
    tops, found = {place.label: place.path for place in saves.places(game)}, []
    for root, path, _, deep in cloud.check(game).rules:
        top = tops.get(_PLACES.get(root.lower()))
        path = re.sub("{64BitSteamID}", str(_FIRST_ID + int(account)), path, flags=re.I)
        path = re.sub("{Steam3AccountID}", str(int(account)), path, flags=re.I)
        parts = [part for part in path.replace("\\", "/").split("/") if part not in ("", ".")]
        if top is None or ".." in parts or any(set(part) & set('{}<>:"|?*') for part in parts):
            continue
        for part in parts:
            top = notes._real_child(top, part)
        old = next((n for n, other in enumerate(found) if other.path == top), None)
        if old is None:
            found.append(Folder(top, "/".join(parts), deep))
        elif deep:
            found[old] = replace(found[old], deep=True)
    return found


def _record(game, account):
    return Path(game.steam) / "userdata" / str(account) / str(game.app_id) / "remotecache.vdf"


def recorded(game, account):
    """Return the names of the files in Steam's record of what it synced, or None if it has none yet."""
    try:
        data = vdf.parse_text(_record(game, account).read_text(encoding="utf-8", errors="replace"))
    except FileNotFoundError:
        return None
    except (OSError, vdf.VdfError) as error:
        raise LinkError(say("cloud_saves.steams_record_of_synced_files_could_not",
                            problem=getattr(error, "strerror", None) or error)) from error
    names = set()
    for block in data.values():
        for name, value in block.items() if isinstance(block, dict) else ():
            if isinstance(value, dict):
                names.add(linking.plain(re.sub("^%[^%]*%/?", "", name)))
    return names


def _inside(names, key):
    start = linking.plain(key) + "/" if key else ""
    return {name for name in names if name.startswith(start)}


def skipped(entry, game):
    """Return the files in the folder that Steam's record does not have, or None without a record."""
    names = recorded(game, entry["account"])
    if names is None:
        return None
    start = entry["cloud_key"] + "/" if entry["cloud_key"] else ""
    return sorted(Path(name).as_posix() for name in linking.list_files(entry["target"], _MARKER)
                  if linking.plain(start + name) not in names)


def synced_since(entry, game, when):
    """True if Steam has written its record after that time."""
    try:
        return _record(game, entry["account"]).stat().st_mtime >= when
    except OSError:
        return False


# ---------------------------------------------------------------- sharing


def _files(folder):
    """Return the saves in a folder: {name: (size, time)}. None if there is no such folder."""
    return linking._stamps(folder, _MARKER) if os.path.lexists(folder) else None


@dataclass
class Plan:
    game: str
    source: Path  # the save folder of the version that starts
    target: Path  # the one of Steam's version
    here: str = ""  # the saves of this version: "missing", "empty", "same" or "different"
    keep: str = ""  # "here" or "steam"
    both: tuple = ()  # if they differ: how many saves each has, and from when
    new: bool = False  # Steam's folder does not exist yet
    problems: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def steps(self):
        steps = []
        if self.keep == "here":
            if not self.new:
                steps.append(say("common.rename_to_backup_date_as_a_backup", folder=self.target,
                                 backup=self.target.name))
            steps.append(say("cloud_saves.put_a_checked_copy_of_there", folder=self.source) if not self.new else
                         say("cloud_saves.put_a_checked_copy_of_in", folder=self.source, folder2=self.target))
        if self.here != "missing":
            steps.append(say("common.rename_to_backup_date_as_a_backup", folder=self.source, backup=self.source.name))
        return steps + [say("common.create_a_link_from_to", folder=self.source, folder2=self.target)]


def make_plan(game, folder, source, account, keep=None, create=False, elsewhere=(), programs=None):
    """Check everything that can be checked without changing anything.

    game: as Steam knows it, for the record. Its folder and exe are those of the version that starts.
    folder: a Folder of Steam's version. keep: whose saves to keep if both have some, "here" or "steam".
    create: the folder may be missing. elsewhere: names of the other devices that share these saves.
    """
    source = Path(os.path.abspath(source))
    plan = Plan(game.name, source, folder.path)
    problems, target = plan.problems, plan.target
    if links.is_link(source):
        problems.append(say("cloud_saves.it_is_already_a_link_to_so", folder=links.link_target(source)))
        return plan
    if links.is_link(target):
        problems.append(say("cloud_saves.steams_save_folder_is_itself_a_link", folder=links.link_target(target)))
        return plan
    linking._check_source(game, source, problems)
    if any(os.path.exists(up / linking.MARKER) for up in [target, *target.parents]):
        problems.append(say("cloud_saves.steams_save_folder_is_in_a_syncthing", folder=target))
    if not folder.key:
        problems.append(say("cloud_saves.steam_syncs_a_whole_folder_that_holds"))
    elif linking._overlap(source, target):
        problems.append(say("cloud_saves.steam_cloud_syncs_this_folder_already") if source == target or folder.deep
                        and target in source.parents else say("cloud_saves.the_two_save_folders_overlap"))
    if problems:
        return plan
    try:
        ours, theirs, names = _files(source), _files(target), recorded(game, account)
        plan.new = theirs is None
        if not theirs:  # are there saves that have to come first?
            if names is None:
                problems.append(say("cloud_saves.steam_has_not_synced_this_game_on"))
            elif _inside(names, folder.key) or elsewhere:
                problems.append(say("cloud_saves.the_saves_from_steam_cloud_are_not", devices=ands(elsewhere))
                    if elsewhere else say("cloud_saves.the_saves_from_steam_cloud_are_not_2"))
            elif not ours:
                problems.append(say("cloud_saves.there_are_no_saves_yet_play_until"))
        plan.here = "missing" if ours is None else "empty" if not ours else "different"
        if ours is None and not create:
            problems.append(say("common.the_save_folder_does_not_exist", folder=source))
        elif ours and theirs and linking._contents(source, _MARKER) == linking._contents(target, _MARKER):
            plan.here = "same"
        plan.keep = "steam"
        if plan.here == "different":
            plan.keep = keep or "steam" if theirs else "here"
            if theirs:
                plan.both = linking._describe(ours), linking._describe(theirs)
                if keep is None:
                    problems.append(say("cloud_saves.both_versions_have_saves_choose_which_ones"))
            size = sum(size for size, _ in ours.values())
            drive = next(up for up in target.parents if up.is_dir())
            if plan.keep == "here" and shutil.disk_usage(drive).free < size * 1.1 + 50e6:
                problems.append(say("cloud_saves.there_is_not_enough_free_space_for"))
    except (LinkError, OSError) as error:
        problems.append(str(error))
    open_now = linking.running(game, source, programs)
    if open_now:
        problems.append(say("common.the_game_is_still_open", programs=commas(open_now)))
    return plan


def share(game, folder, source, account, journal, keep=None, create=False, elsewhere=(), programs=None):
    """Turn the save folder of this version into a link to Steam's. See make_plan."""
    if journal.unfinished():
        raise LinkError(say("common.an_earlier_change_is_unfinished_it_has"))
    plan = make_plan(game, folder, source, account, keep, create, elsewhere, programs)
    if plan.problems:
        raise LinkError(sentences(*plan.problems))
    source, target, swap = plan.source, plan.target, plan.keep == "here"
    entry = linking._new_entry(KIND, game.name, source, target)
    ending = ".backup-" + entry["stamp"]
    backup, aside = source.with_name(source.name + ending), target.with_name(target.name + ending)
    waiting = target.with_name("%s.copy-%s" % (target.name, entry["id"]))
    if any(os.path.lexists(path) for path in (backup, aside, waiting)):
        raise LinkError(say("common.a_backup_with_this_name_already_exists"))
    where = notes.describe_place(game, source)
    entry.update(app_id=game.app_id, account=str(account), cloud_key=folder.key, waiting=str(waiting),
                 backup="" if plan.here == "missing" else str(backup),
                 aside=str(aside) if swap and not plan.new else "", new=swap and plan.new,
                 **({"where": where} if where else {}))
    try:
        before, there = _files(source), _files(target)
        if swap:
            linking._set(journal, entry, step="copy")
            linking._copy_checked(source, waiting, _MARKER)
            linking._set(journal, entry, step="swap")
            if _files(target) != there:
                raise LinkError(say("cloud_saves.steams_save_folder_changed_just_now_try"))
            if entry["aside"]:
                os.rename(target, aside)
                linking.checkpoint("set aside")
            os.rename(waiting, target)
            linking.checkpoint("published")
        linking._set(journal, entry, step="backup")
        if _files(source) != before:
            raise LinkError(say("common.the_saves_changed_just_now_is_the"))
        if entry["backup"]:
            os.rename(source, backup)
            linking.checkpoint("backed up")
        else:
            source.parent.mkdir(parents=True, exist_ok=True)
        linking._set(journal, entry, step="link")
        links.make_link(source, target)
        linking.checkpoint("linked")
        if not links.points_to(source, target):
            raise LinkError(say("common.the_new_link_does_not_work"))
        linking._set(journal, entry, step="finished", state=DONE)
    except (LinkError, OSError, shutil.Error) as error:
        outcome = linking.recover_entry(entry, journal)
        if entry["state"] != DONE:
            raise LinkError(sentences(linking._sentence(error), outcome)) from error
    return entry


def recover(entry):
    """Finish or undo an interrupted change. The same as for accepting synced saves, except for a folder
    of Steam's version that did not exist before."""
    state, outcome = linking._recover_accept(entry)
    target, waiting = Path(entry["target"]), Path(entry["waiting"])
    if state == UNDONE and entry["new"] and entry["step"] in ("swap", "backup") and target.is_dir() \
            and not os.path.lexists(waiting):
        os.rename(target, waiting)  # else Steam would sync it
    return state, outcome
