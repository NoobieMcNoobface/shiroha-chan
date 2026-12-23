"""Conflict copies and older saves of a linked game.

Both work on the game's folder in the synced folder. Every change goes through
linking.replace_saves, which keeps the complete old set of saves as a backup.
"""

import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Dict, List, Optional, Tuple

from . import linking
from .linking import LinkError
from .text import say

# Syncthing's names: "a.sync-conflict-20261219-120000-ABCDEFG.sav", "a~20261219-120000.sav"
_CONFLICT = re.compile(r"(.+)\.sync-conflict-(\d{8}-\d{6})-([A-Z2-7]{7})(\.[^.]*)?")
_VERSION = re.compile(r"(.+)~(\d{8}-\d{6})(\.[^.]*)?")
VERSIONS_FOLDER = ".stversions"
SAME_SYNC_SECONDS = 120  # files replaced this close together belong to one sync


def _files(folder, skip=()):
    """Return {path with /: full path}."""
    return {Path(name).as_posix(): path for name, path in linking.list_files(folder, skip).items()}


def size_and_time(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime


def listing(folder, limit=200, skip=()):
    """Return ((name, date and time), ...) of the files in a save folder, newest first."""
    found = []
    for name, path in _files(folder, skip).items():
        if PurePosixPath(name).name.startswith((".syncthing.", "~syncthing~")):
            continue  # still arriving
        try:
            found.append((-path.stat().st_mtime, name))
        except OSError:
            continue  # gone since
    lines = [(name, time.strftime("%Y-%m-%d %H:%M", time.localtime(-when)))
             for when, name in sorted(found)]
    if limit and len(lines) > limit:
        lines[limit:] = [(say("common.and_more", count=len(lines) - limit), "")]
    return tuple(lines)


# ---------------------------------------------------------------- conflicts


@dataclass
class Conflict:
    original: str  # the name that the game uses
    copy: str  # the name that Syncthing gave to the other one
    device: str  # the Syncthing ID in its name. Not where it is from, see syncthing.conflict_owners
    current: Optional[Tuple[int, float]]  # size and time, None if it was deleted
    other: Tuple[int, float]


def _original_name(name):
    """Return (name for the game, device) of a conflict copy, or (None, None)."""
    device = None
    while True:
        match = _CONFLICT.fullmatch(name)
        if not match:
            return (name, device) if device else (None, None)
        device = device or match.group(3)
        name = match.group(1) + (match.group(4) or "")


def is_conflict_copy(name):
    return _original_name(PurePosixPath(name).name)[0] is not None


def conflicts(folder):
    """List the conflict copies in one game's folder."""
    found, files = [], _files(folder)
    for copy, path in sorted(files.items()):
        name, device = _original_name(PurePosixPath(copy).name)
        if name:
            original = PurePosixPath(copy).with_name(name).as_posix()
            current = size_and_time(files[original]) if original in files else None
            found.append(Conflict(original, copy, device, current, size_and_time(path)))
    return found


def choose(found, file=None):
    """Pick the conflicts that a file name means. Without a name, all of them."""
    if file is None:
        return found
    wanted = file.replace("\\", "/")
    for key in (lambda c: c.copy, lambda c: PurePosixPath(c.copy).name,
                lambda c: c.original, lambda c: PurePosixPath(c.original).name):
        fits = [c for c in found if key(c) == wanted]
        if fits:
            return fits
    return []


def resolve_problem(picks):
    """picks: [(Conflict, "copy" or "current"), ...]"""
    if not picks:
        return say("history.there_is_no_conflict_with_that_name")
    chosen = [conflict.original for conflict, keep in picks if keep == "copy"]
    if len(set(chosen)) < len(chosen):  # one copy of a file can replace it, the others are removed
        return say("history.there_are_several_copies_of_one_file")
    return None


def resolve(entry, picks, journal, game, programs=None):
    """Keep the current file or the copy of each. The whole old set stays as a backup."""
    problem = resolve_problem(picks)
    if problem:
        raise LinkError(problem)

    def build(folder):  # a checked copy of the saves, so nothing real is removed here
        # The copies that are not kept go first, also if one of a file is kept.
        for conflict, keep in sorted(picks, key=lambda pick: pick[1] == "copy"):
            if keep == "copy":
                os.replace(folder / conflict.copy, folder / conflict.original)
            else:
                (folder / conflict.copy).unlink()

    return linking.replace_saves("resolve", entry, build, journal, game, programs)


# ---------------------------------------------------------------- older saves


@dataclass
class Moment:
    """The saves as they were at one time, as far as this device kept them."""
    id: str
    when: float
    whole: bool  # True for a backup by the app, which is the complete folder
    files: Dict[str, Path] = field(default_factory=dict)

    @property
    def newest(self):
        return max(path.stat().st_mtime for path in self.files.values())


def _seconds(stamp):
    return time.mktime(time.strptime(stamp, "%Y%m%d-%H%M%S"))


def moments(target) -> List[Moment]:
    """List what can be restored, newest first."""
    target = Path(target)
    kept = []
    versions = target.parent / VERSIONS_FOLDER / target.name
    for name, path in (_files(versions) if versions.is_dir() else {}).items():
        match = _VERSION.fullmatch(PurePosixPath(name).name)
        if not match:
            continue
        original = match.group(1) + (match.group(3) or "")
        if _original_name(original)[0]:
            continue  # an old conflict copy
        try:
            when = _seconds(match.group(2))
        except ValueError:
            continue
        kept.append((when, match.group(2), PurePosixPath(name).with_name(original).as_posix(), path))
    kept.sort(key=lambda item: item[0])

    found, last = [], None
    for index, (when, stamp, _, _) in enumerate(kept):
        if last is None or when - last > SAME_SYNC_SECONDS:
            moment = Moment(stamp, when, False)
            for _, _, original, path in kept[index:]:
                moment.files.setdefault(original, path)  # the first one replaced after this time
            found.append(moment)
        last = when

    backups, start = linking.backups_folder(target), target.name + ".backup-"
    for path in sorted(backups.iterdir()) if backups.is_dir() else ():
        stamp = path.name[len(start):]
        if path.name.startswith(start) and re.fullmatch(r"\d{8}-\d{6}(-\d+)?", stamp):
            files = _files(path)
            if files:
                found.append(Moment("backup-" + stamp, _seconds(stamp[:15]), True, files))
    return sorted(found, key=lambda moment: (moment.when, moment.id), reverse=True)


def changes(target, moment, unsynced=()):
    """Return (files that would be put back, files that would go to the backup only).

    unsynced: files that each device keeps for itself. They stay as they are.
    """
    leave = {linking.plain(name) for name in unsynced}
    current = _files(target)
    back = [name for name, path in sorted(moment.files.items())
            if linking.plain(name) not in leave and (
                name not in current or linking.file_hash(path) != linking.file_hash(current[name]))]
    away = [name for name in sorted(set(current) - set(moment.files))
            if linking.plain(name) not in leave] if moment.whole else []
    return back, away


def restore(entry, moment, journal, game, programs=None, unsynced=()):
    """Put older saves back. The whole current set stays as a backup."""
    back, away = changes(entry["target"], moment, unsynced)
    if not back and not away:
        raise LinkError(say("common.the_saves_are_already_the_same_as"))

    def build(folder):
        for name in away:
            (folder / name).unlink()
        for name in back:
            place = folder / name
            place.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(moment.files[name], place)
            if linking.file_hash(place) != linking.file_hash(moment.files[name]):
                raise LinkError(say("history.the_older_save_could_not_be_copied"))

    return linking.replace_saves("restore", entry, build, journal, game, programs)
