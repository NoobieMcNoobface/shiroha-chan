"""Rename the synced folder on the disk, on devices where it still has the old name.

Syncthing, the links in the game folders, and the app's own records all know its place. So:
pause it in Syncthing > rename it, and the backups folder beside it > point the links to the new
place > change the records and the settings > tell Syncthing the new place, and start it again

No save is copied, changed or deleted. It is one entry in the journal. If it is interrupted before
the folder has its new name, everything stays as it was. After that, it is finished.
"""

import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from . import linking, links, migrate, processes, syncthing
from .linking import (DONE, STUCK, UNDONE, LinkError, _new_entry, _sentence, _set, backups_folder,
                      checkpoint)
from .settings import Settings
from .syncthing import LABEL, SyncthingError
from .text import commas, say, sentences

OLD_NAME = "VNSaves"
KIND = "relocate"
WAIT_SECONDS = 20  # for Syncthing to let go of the folder, or to use it again


@dataclass
class Plan:
    old: Optional[Path] = None
    new: Optional[Path] = None
    folder_id: str = ""
    backups: bool = False  # there is a folder with backups beside it
    steps: List[str] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)


def _backups(folder):
    return backups_folder(folder / "game")


def make_plan(client, settings, journal, games=(), programs=None):
    """Check everything that can be checked without changing anything. No steps: nothing to do."""
    plan, old = Plan(), settings.vnsaves
    if old is None or old.name.casefold() != OLD_NAME.casefold():
        return plan
    old = Path(os.path.abspath(old))
    plan.old, plan.new = old, old.with_name(LABEL)
    plan.backups = _backups(old).is_dir()
    problems = plan.problems
    if journal.unfinished() or migrate.interrupted(journal.folder.parent):
        problems.append(say("move_folder.an_earlier_change_is_unfinished_run"))
        return plan
    if links.is_link(old) or not old.is_dir():
        problems.append(say("move_folder.this_is_not_a_normal_folder", folder=old))
        return plan
    for place in [plan.new] + ([_backups(plan.new)] if plan.backups else []):
        if os.path.lexists(place):
            problems.append(say("move_folder.there_is_already_something_at", folder=place))

    folder = syncthing.known_devices(client)[1]
    if folder is None or not syncthing.same_path(folder["path"], old):
        problems.append(say("move_folder.syncthing_does_not_use_this_folder", folder=old))
    elif folder.get("paused"):
        problems.append(say("common.the_folder_is_paused_in_syncthing"))
    else:
        plan.folder_id = folder["id"]
        problems += syncthing.not_ready(client, folder, others=False)

    linked = [e for e in journal.active_links() if _inside(e["target"], old) is not None]
    programs = processes.list_programs() if programs is None else programs
    for entry in linked:
        if not links.points_to(entry["source"], entry["target"]):
            problems.append(say("common.is_no_longer_the_link_that_the", folder=entry["source"]))
        game = linking.game_of(entry, games)
        running = linking.running(game, entry["source"], programs) if game else []
        if running:
            problems.append(say("common.the_game_is_still_open", programs=commas(running)))
    plan.steps = [say("move_folder.pause_the_folder_in_syncthing"),
                  say("move_folder.rename_to", folder=old, name=LABEL)]
    if plan.backups:
        plan.steps.append(say("move_folder.rename_to_2", folder=_backups(old).name, folder2=_backups(plan.new).name))
    if linked:
        plan.steps.append(say("move_folder.point_the_links_of_your_games_to", count=len(linked)))
    plan.steps.append(say("move_folder.give_syncthing_and_the_app_the_new"))
    return plan


def apply(client, settings, journal, games=(), programs=None):
    """Rename the folder. Either all of it happens, or everything stays as it was."""
    end = time.monotonic() + WAIT_SECONDS
    while True:
        plan = make_plan(client, settings, journal, games, programs)
        if not plan.problems or time.monotonic() > end:
            break
        time.sleep(0.5)  # Syncthing may still be looking through the folder
    if plan.problems:
        raise LinkError(sentences(*plan.problems))
    if not plan.steps:
        return None
    entry = _new_entry(KIND, LABEL, plan.old, plan.new)
    entry["folder_id"] = plan.folder_id
    try:
        _set(journal, entry, step="pause")
        _change(client, plan.folder_id, paused=True)
        checkpoint("paused")
        _set(journal, entry, step="rename")
        _rename(plan.old, plan.new)
        checkpoint("renamed")
        entry["state"], _ = finish(entry, journal, client)
        _set(journal, entry, step="finished")
    except (LinkError, SyncthingError, OSError) as error:
        try:
            entry["state"], outcome = finish(entry, journal, client)
        except (LinkError, OSError) as second:
            entry["state"], outcome = STUCK, say("move_folder.it_could_not_be_repaired_yet", problem=_sentence(second))
        journal.write(entry)
        if entry["state"] != DONE:
            raise LinkError(sentences(_sentence(error), outcome)) from error
    return entry


def finish(entry, journal, client=None):
    """Decide by what is really on the disk. Returns (state, what was done). Can be repeated."""
    try:
        return _finish(entry, journal, client)
    except SyncthingError as error:
        raise LinkError(str(error)) from error


def _finish(entry, journal, client):
    old, new = Path(entry["source"]), Path(entry["target"])
    if old.is_dir() and not os.path.lexists(new):
        _start(client or syncthing.connect(), entry["folder_id"], old)
        return UNDONE, say("move_folder.the_synced_folder_keeps_its_old_name")
    if os.path.lexists(old) or not new.is_dir():
        return STUCK, say("common.the_folders_are_not_as_expected_so", folder=old, folder2=new)

    if _backups(old).is_dir() and not os.path.lexists(_backups(new)):
        _rename(_backups(old), _backups(new))
        checkpoint("backups renamed")
    pairs = [(old, new), (_backups(old), _backups(new))]
    for linked in journal.active_links():
        target = _moved(linked["target"], pairs[:1])
        if _inside(target, new) is not None:
            _point(Path(linked["source"]), old / _inside(target, new), Path(target))
    for other in journal.entries():
        changed = {key: _moved(value, pairs) if isinstance(value, str) else value
                   for key, value in other.items()}
        if other["id"] != entry["id"] and changed != other:
            journal.write(changed)
            checkpoint("record changed")
    settings = Settings(journal.folder.parent)
    if settings.vnsaves != new:
        settings.vnsaves = new
    checkpoint("settings changed")
    _start(client or syncthing.connect(), entry["folder_id"], new)
    return DONE, say("move_folder.the_synced_folder_has_its_new_name")


def _inside(path, folder):
    """Return the part of a path below a folder, or None if it is somewhere else."""
    path, folder = Path(path), Path(folder)
    start = Path(*path.parts[:len(folder.parts)]) if path.parts else path
    if len(path.parts) < len(folder.parts) \
            or os.path.normcase(str(start)) != os.path.normcase(str(folder)):
        return None
    return Path(*path.parts[len(folder.parts):])


def _moved(text, pairs):
    for old, new in pairs:
        inside = _inside(text, old) if text else None
        if inside is not None:
            return str(new / inside)
    return text


def _point(source, before, target):
    """Let a link lead to the new place. Anything that is not the app's own link stays."""
    if links.points_to(source, target):
        return
    if links.points_to(source, before):
        links.remove_link(source)
        checkpoint("link removed")
    elif os.path.lexists(source):
        raise LinkError(say("common.is_no_longer_the_link_that_the", folder=source))
    links.make_link(source, target)
    checkpoint("link made")


def _rename(old, new):
    """Windows refuses this for a moment, while a program still has the folder open."""
    end = time.monotonic() + WAIT_SECONDS
    while True:
        try:
            os.rename(old, new)
            return
        except PermissionError:
            if time.monotonic() > end:
                raise LinkError(say("move_folder.cant_be_renamed_because_a_program_is", folder=old)) from None
            time.sleep(0.3)


def _change(client, folder_id, **values):
    """Change the synced folder in Syncthing, and make sure that nothing else changed."""
    before = {f["id"]: f for f in client.call("/rest/config/folders")}
    if folder_id not in before:
        raise SyncthingError(say("move_folder.the_synced_folder_is_not_set_up"))
    client.call("/rest/config/folders/" + folder_id, "PATCH", values)
    after = {f["id"]: f for f in client.call("/rest/config/folders")}
    if after != dict(before, **{folder_id: dict(before[folder_id], **values)}):
        raise SyncthingError(say("move_folder.syncthing_did_not_take_over_the_change"))


def _start(client, folder_id, place):
    """Tell Syncthing where the folder is, start it, and wait until it really works."""
    folder = next((f for f in client.call("/rest/config/folders") if f["id"] == folder_id), {})
    if not syncthing.same_path(folder.get("path", ""), place):
        _change(client, folder_id, path=str(place), paused=True)
        checkpoint("place changed")
        folder["paused"] = True
    (place / ".stfolder").mkdir(exist_ok=True)
    if folder.get("paused"):
        _change(client, folder_id, paused=False)
        checkpoint("started")
    end = time.monotonic() + WAIT_SECONDS
    while True:
        status = client.call("/rest/db/status?folder=" + folder_id) or {}
        if status.get("state") and status["state"] != "error" and not status.get("error"):
            return
        if time.monotonic() > end:
            raise SyncthingError(say("move_folder.syncthing_cant_use_the_folder", problem=status["error"])
                                 if status.get("error") else
                                 say("move_folder.syncthing_cant_use_the_folder_no_reason"))
        time.sleep(0.3)
