"""Move saves that someone synced with an own Syncthing folder into the app.

The order keeps the saves safe:

1. Check that every device has the same saves, and look up which files the old
   folder leaves out.
2. Write down what is being done, and pause the old folder on this device.
3. Link the folder like any other save folder, with the same journal and backup.
   Syncthing's own files in it are not copied. They stay with the backup.

If step 3 fails or is interrupted, the old folder is started again. Nothing else
about it is ever changed. The other devices do the same once the user confirms it
there. The old folder then has no marker any more, so even if someone starts it by
mistake, Syncthing refuses to use it.
"""

import functools
import json
import os
import time
import unicodedata
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from . import history, linking, notes, saves, syncthing
from .gamelist import GameList
from .linking import LinkError, checkpoint
from .settings import state_folder, write_json
from .syncthing import SyncthingError, overlap, same_path
from .text import commas, say, sentences

WAIT_SECONDS = 30  # for Syncthing to have looked at everything
MOST_FILES = 5000  # Syncthing is asked about each one


@dataclass(frozen=True)
class Old:
    """A Syncthing folder that the user set up for the saves of one game."""
    id: str
    name: str
    path: Path
    game: object = None
    problem: str = ""  # why it can't be moved


@dataclass
class Check:
    """What a move needs besides the normal link."""
    left_out: List[str] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


def _path(folder):
    return Path(os.path.expanduser(folder["path"]))


def _name(folder):
    return folder.get("label") or folder["id"]


def _quoted(text):
    return urllib.parse.quote(unicodedata.normalize("NFC", text), safe="")


# ---------------------------------------------------------------- which folder is for which game


def _real(path):
    return Path(os.path.normcase(os.path.realpath(path)))


def _holds(outer, inner):
    """True if inner is the same folder as outer, or somewhere in it. Both are from _real()."""
    return inner == outer or outer in inner.parents


def _names(games):
    return commas(sorted({g.name for g in games}))


class Matcher:
    """Finds the game that a folder belongs to. Only looks at names, places and dates."""

    def __init__(self, games, listed=()):
        self.games = [g for g in games if g.folder]
        self.listed = {g.app_id for g in listed}
        self._folders = {g.app_id: _real(g.folder) for g in self.games}
        real = functools.lru_cache(maxsize=None)(_real)  # most games share the same few places
        self._places = {g.app_id: [(real(p.path), p.own) for p in saves.places(g)]
                        for g in self.games}
        self._links = None

    def _linked_to(self, path):
        """Return {app ID: link} of the games that reach a folder through a link."""
        if self._links is None:
            seen = {}
            self._links = [(g.app_id, link, _real(link)) for g in self.games
                           for link in saves.linked_folders(
                               g, [o for o in self.games if o is not g], seen)]
        return {app_id: link for app_id, link, target in self._links
                if _holds(path, target) or _holds(target, path)}

    def match(self, path):
        """Return (game, problem). Both are empty if no known game has saves there."""
        real, through = _real(path), {}
        whole = [g for g in self.games if _holds(real, self._folders[g.app_id])]
        if len(whole) > 1:
            return None, say("older_folders.it_holds_several_games", games=_names(whole))
        if whole:
            return whole[0], say("older_folders.it_holds_the_whole_game_not_only")
        if any(_holds(real, place) for found in self._places.values() for place, _ in found):
            return None, say("older_folders.it_holds_far_more_than_the_saves")
        fits = [g for g in self.games
                if any(own and _holds(place, real) for place, own in self._places[g.app_id])]
        if len(fits) > 1:  # several entries in Steam for one game
            fits = [g for g in fits if g.app_id in self.listed] or fits
        if not fits:
            through = self._linked_to(real)
            found = set(saves.owners(path, self.games)) | set(through)
            fits = [g for g in self.games if g.app_id in found]
        if not fits:
            return None, ""
        if len(fits) > 1:
            return None, say("older_folders.it_holds_the_saves_of_several_games", games=_names(fits))
        if through:
            return fits[0], say("older_folders.the_game_reaches_it_through_a_link", folder=through[fits[0].app_id])
        return fits[0], ""


def find(client, games, listed, journal, offered=()):
    """Return (the older folders that hold saves of a known game, how many others there are)."""
    linked = linking.links_by_game(journal.active_links(), games)
    shared = {offer.game.app_id: offer.device for offer in offered if offer.game}
    matcher, found, unknown = Matcher(games, listed), [], 0
    for folder in syncthing.older_folders(client):
        game, problem = matcher.match(_path(folder))
        if game is None and not problem:
            unknown += 1
            continue
        if game and not problem:
            if game.app_id in linked:
                problem = say("older_folders.the_saves_of_this_game_are_linked")
            elif game.app_id in shared:
                problem = say("older_folders.shares_the_saves_of_this_game_already", device=shared[game.app_id])
        found.append(Old(folder["id"], _name(folder), _path(folder), game, problem))
    return sorted(found, key=lambda old: (bool(old.problem), old.name.casefold())), unknown


def offers(settings, games, connect, journal):
    """Like notes.offers, but knows if this device has an older folder for the same saves."""
    found = notes.offers(settings.vnsaves, settings.device_id, games,
                         known=GameList(settings, journal).known(games))
    linked = linking.links_by_game(journal.active_links(), games)
    waiting = [o for o in found if o.game and o.game.app_id not in linked]
    if not waiting:
        return found
    try:
        folders = syncthing.older_folders(connect())
    except SyncthingError:
        return found  # it is asked again before anything is linked
    for offer in waiting:
        fits = [f for f in folders if f["id"] == offer.entry.get("old_folder")] \
            or [f for f in folders if offer.source and same_path(f["path"], offer.source)]
        if fits:
            offer.source, offer.problem = _path(fits[0]), ""
            offer.old = Old(fits[0]["id"], _name(fits[0]), _path(fits[0]), offer.game)
    return found


# ---------------------------------------------------------------- checks


def _left_out(client, old, names):
    """Return the files that Syncthing does not sync on this device."""
    found = []
    for name in names:
        try:
            facts = client.call("/rest/db/file?folder=%s&file=%s" % (
                _quoted(old.id), _quoted(name))) or {}
        except SyncthingError as error:
            if error.code != 404:
                raise
            facts = {}
        local = facts.get("local") or {}
        if not local.get("version") or any(local.get(k) for k in ("deleted", "ignored", "invalid")):
            found.append(name)
    return found


def check(client, old, saves_in, first=True):
    """Look at everything without changing anything.

    saves_in: name of the game's folder in the synced folder. first: no other device has moved
    this game yet, so all of them have to be up to date.
    """
    result = Check()
    folders = syncthing.older_folders(client)
    folder = next((f for f in folders if f["id"] == old.id), None)
    other = next((_name(f) for f in folders
                  if f["id"] != old.id and overlap(f["path"], old.path)), None)
    if folder is None:
        result.problems.append(say("older_folders.this_folder_is_not_in_syncthing_any"))
    elif folder.get("paused"):
        result.problems.append(say("older_folders.the_folder_is_paused_in_syncthing_start", folder=old.name))
    elif folder.get("type") == "receiveencrypted":
        result.problems.append(say("older_folders.the_folder_is_encrypted_on_this_device", folder=old.name))
    elif other:
        result.problems.append(say("common.it_overlaps_with_the_syncthing_folder", folder=other))
    if result.problems:
        return result
    result.problems += syncthing.not_ready(client, folder, others=first)
    try:
        names = sorted(Path(name).as_posix() for name in linking.stamps(old.path))
    except (LinkError, OSError) as error:
        result.problems.append(str(error))
        return result
    if len(names) > MOST_FILES:
        result.problems.append(say("older_folders.it_has_more_than_files_so_it", number=MOST_FILES))
        return result
    conflicts = [name for name in names if history.is_conflict_copy(name)]
    if first and conflicts:
        result.problems.append(say("older_folders.it_has_conflict_copies_such_as_settle", count=len(conflicts),
                                   file=conflicts[0]))
    result.left_out = _left_out(client, old, names)
    strange = [name for name in result.left_out if not notes.is_unsynced(
        {"saves_in": saves_in, "file": name, "on": True, "at": 1, "keep": ""})]
    if strange:
        result.problems.append(say("common.the_app_cant_leave_out_a_file", file=strange[0]))
    if result.left_out:
        result.notes.append(
            say("older_folders.the_old_folder_does_not_sync_files", count=len(result.left_out),
                files=commas(result.left_out[:5])) if len(result.left_out) > 5 else
            say("older_folders.the_old_folder_does_not_sync_files_2", count=len(result.left_out),
                files=commas(result.left_out)))
    if first:
        had = {d["deviceID"][:7] for d in folder["devices"]}
        missing = [o["name"] for o in syncthing.known_devices(client)[2]
                   if o["id"] in had and not o["shared"]]
        if missing:
            result.notes.append(say("older_folders.had_the_old_folder_but_does_not", devices=commas(missing),
                                    folder=syncthing.LABEL))
    result.notes.append(say("older_folders.the_old_folder_stays_in_syncthing_paused"))
    return result


def accept_problem(old, games, listed):
    """The other device only names the old folder. Check here whose saves it really holds."""
    game, problem = Matcher(games, listed).match(old.path)
    if problem:
        return problem
    if game is None or game.app_id != old.game.app_id:
        return say("older_folders.the_syncthing_folder_does_not_seem_to", folder=old.name)
    return ""


# ---------------------------------------------------------------- the move


class _Record:
    """Which old folder was paused, until it is sure that its saves are linked."""

    def __init__(self, state):
        self.path = Path(state or state_folder()) / "moving.json"

    def read(self):
        try:
            found = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None
        return found if isinstance(found, dict) and isinstance(found.get("id"), str) else None

    def write(self, old):
        write_json(self.path, {"id": old.id, "name": old.name, "source": str(old.path)})

    def clear(self):
        self.path.unlink(missing_ok=True)


def interrupted(state):
    """Return the name of an old folder that still has to be put right, or nothing."""
    found = _Record(state).read()
    return found["name"] if found else ""


def recover(connect, state, journal):
    """Start an old folder again if its saves were not linked after all. Returns what was done."""
    record = _Record(state)
    found = record.read()
    if found is None or journal.unfinished():
        return ""  # the journal comes first, because it decides if the saves are linked
    if any(entry.get("old_folder") == found["id"] for entry in journal.active_links()):
        record.clear()
        return ""
    client = connect()
    if any(f["id"] == found["id"] and f.get("paused") for f in client.call("/rest/config/folders")):
        _pause(client, found["id"], False)
    record.clear()
    return say("older_folders.the_old_folder_syncs_again", folder=found["name"])


def _pause(client, folder_id, paused):
    """Pause or start one folder, and make sure that nothing else about the folders changed."""
    before = {f["id"]: f for f in client.call("/rest/config/folders")}
    client.call("/rest/config/folders/" + _quoted(folder_id), "PATCH", {"paused": paused})
    after = {f["id"]: f for f in client.call("/rest/config/folders")}
    if (after.get(folder_id) or {}).get("paused") != paused:
        raise SyncthingError(say("older_folders.syncthing_did_not_pause_the_old_folder") if paused
                             else say("older_folders.syncthing_did_not_start_the_old_folder"))
    if after != dict(before, **{folder_id: dict(before[folder_id], paused=paused)}):
        raise SyncthingError(say("common.another_syncthing_folder_changed_at_the"))


def _settled(client, old, saves_in, first):
    """Let Syncthing look at the old folder, and wait until everything has arrived."""
    client.call("/rest/db/scan?folder=" + _quoted(old.id), "POST")
    end = time.monotonic() + WAIT_SECONDS
    while True:
        result = check(client, old, saves_in, first)
        if not result.problems:
            return result
        if time.monotonic() > end:
            raise LinkError(sentences(*result.problems))
        time.sleep(0.5)


def _carry_out(connect, state, journal, unsynced, old, saves_in, expected, change, first):
    """Pause the old folder and link its saves with change(files that are left out).

    expected: the left out files that the user saw and confirmed.
    """
    if journal.unfinished() or interrupted(state):
        raise LinkError(say("common.an_earlier_change_is_unfinished_it_has"))
    client = connect()
    problems = check(client, old, saves_in, first).problems
    if problems:  # don't make the user wait for nothing
        raise LinkError(sentences(*problems))
    before = linking.stamps(old.path)
    result = _settled(client, old, saves_in, first)
    if result.left_out != list(expected):
        raise LinkError(say("older_folders.the_files_that_the_old_folder_leaves"))
    record, choices = _Record(state), unsynced.snapshot()
    record.write(old)
    checkpoint("recorded")
    try:
        _pause(client, old.id, True)
        checkpoint("paused")
        if linking.stamps(old.path) != before:
            raise LinkError(say("common.the_saves_changed_just_now_is_the"))
        known = {linking.plain(name) for name in unsynced.names(saves_in)}
        new = [name for name in result.left_out if linking.plain(name) not in known]
        if new:
            unsynced.choose(saves_in, new, True)
        entry = change(unsynced.prepare(connect, saves_in))
        checkpoint("moved")
    except Exception as error:
        outcome = ""
        if not journal.unfinished():  # else the saves may be linked after all
            try:
                unsynced.put_back(client, saves_in, choices)
                outcome = recover(connect, state, journal)
            except SyncthingError:
                outcome = say("older_folders.the_old_folder_is_still_paused_the", folder=old.name)
        raise LinkError(sentences(str(error), outcome)) from error
    recover(connect, state, journal)
    return entry


def link(connect, state, journal, unsynced, old, vnsaves, expected, programs=None, cloud_ok=False):
    """Move the saves of an old folder into the synced folder, on the first device."""
    plan = linking.make_plan(old.game, old.path, vnsaves, programs, old.id)
    if plan.problems or plan.warning and not cloud_ok:
        raise LinkError(sentences(*plan.problems) or plan.warning)
    return _carry_out(connect, state, journal, unsynced, old, plan.target.name, expected,
                      lambda names: linking.link(old.game, old.path, vnsaves, journal, programs,
                                                 cloud_ok, old.id), True)


def accept(connect, state, journal, unsynced, offer, expected, **choices):
    """The same on every other device. choices: what linking.accept needs to know."""
    return _carry_out(connect, state, journal, unsynced, offer.old, offer.target.name, expected,
                      lambda names: linking.accept(
                          offer.game, offer.old.path, offer.target, journal, unsynced=names,
                          old=offer.old.id, **choices), False)
