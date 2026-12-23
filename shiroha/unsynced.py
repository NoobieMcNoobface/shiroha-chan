"""Files that are left out of syncing, such as window settings. All devices share the choice.

Every device writes down its own choices, and the newest one of any device counts.
Each device then applies it to its own Syncthing, which never syncs that list.

To sync a file again is the delicate part. If two devices simply stopped ignoring
it, Syncthing would pick one version by itself. So there is an order:

1. The device whose version was chosen moves its file aside, stops ignoring it, and
   waits until it has whatever Syncthing still knew. Then it puts its own file back,
   which is now a normal, newer change.
2. The other devices wait until Syncthing offers them that change. Then each moves
   its own version to the backups, and stops ignoring the file.
"""

import json
import shutil
import time
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import linking, links, notes, processes, saves, syncthing
from .linking import LinkError, plain
from .settings import write_json
from .syncthing import SyncthingError
from .text import say

WAIT_SECONDS = 30  # for Syncthing to catch up
_hashes = {}


class NotYet(Exception):
    """The file can't be synced again yet. It is as it was. The message says why."""


def key_of(entry):
    return plain("%s/%s" % (entry["saves_in"], entry["file"]))


@dataclass(frozen=True)
class Choice:
    saves_in: str  # the game's folder in the synced folder
    file: str  # inside that folder, with /
    on: bool  # it is left out
    at: int
    keep: str  # if it is synced again: id of the device whose version counts
    done: bool = False  # this device has applied it

    @property
    def key(self):
        return key_of({"saves_in": self.saves_in, "file": self.file})

    @property
    def name(self):
        """As Syncthing calls it."""
        return "%s/%s" % (self.saves_in, self.file)


@dataclass(frozen=True)
class Version:
    """A file that is left out, as one device has it."""
    device: str  # id
    name: str  # of the device, empty for this one
    digest: str  # empty if the device does not have the file
    size: int
    when: int


def _describe(path):
    """Return what the other devices should know about this device's own version."""
    try:
        info = path.stat()
        key = (str(path), info.st_mtime_ns, info.st_size)
        if key not in _hashes:
            _hashes[key] = linking.file_hash(path)
        return {"digest": _hashes[key], "size": info.st_size, "when": max(0, int(info.st_mtime))}
    except OSError:
        return {"digest": "", "size": 0, "when": 0}


def _told(note, choice):
    """Return what another device says it did about a choice, or None."""
    return next((entry for entry in note["unsynced_here"] if key_of(entry) == choice.key
                 and entry["at"] == choice.at and entry["done"]), None)


def pair_of(name, names):
    """Return the other half of a numbered save and its picture, or None."""
    path = PurePosixPath(name)
    if not any(c.isdigit() for c in path.stem):
        return None
    fits = [other for other in names if plain(other) != plain(name)
            and plain(PurePosixPath(other).with_suffix("")) == plain(path.with_suffix(""))
            and saves.is_picture(other) != saves.is_picture(name)]
    return fits[0] if len(fits) == 1 else None


class Unsynced:
    def __init__(self, settings, journal):
        self.settings, self.journal = settings, journal
        self.path = settings.path.with_name("unsynced.json")

    # ------------------------------------------------------------ the choices

    def _read(self):
        try:
            values = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            values = {}
        values = values if isinstance(values, dict) else {}
        own = [entry for entry in values.get("own") or [] if notes.is_unsynced(entry)]
        return own, dict(values.get("done") or {})

    def _others(self):
        vnsaves = self.settings.vnsaves
        return notes.read_others(vnsaves, self.settings.device_id) if vnsaves else []

    def read(self):
        """Return {key: Choice}, the newest one for every file."""
        own, done = self._read()
        newest = {}
        for entry in own + [entry for note in self._others() for entry in note["unsynced"]]:
            key = key_of(entry)
            old = newest.get(key)
            if old is None or (entry["at"], entry["on"], entry["keep"]) > (
                    old["at"], old["on"], old["keep"]):
                newest[key] = entry
        return {key: Choice(*(entry[k] for k in notes.UNSYNCED_KEYS),
                            done=done.get(key, {}).get("at") == entry["at"])
                for key, entry in newest.items()}

    def in_folder(self, folder):
        """Return the choices for one game that still matter here."""
        return sorted((c for c in self.read().values() if plain(c.saves_in) == plain(folder)
                       and (c.on or not c.done)), key=lambda c: c.key)

    def names(self, folder):
        """Return the files of one game that each device keeps for itself."""
        return {c.file for c in self.in_folder(folder)}

    def choose(self, folder, files, on, keep=""):
        """Write down a choice that the user made here. Returns the keys."""
        (own, done), known, keys = self._read(), self.read(), set()
        for file in files:
            entry = {"saves_in": folder, "file": file, "on": on, "keep": keep}
            if not notes.is_unsynced(dict(entry, at=1)):
                raise LinkError(say("common.the_app_cant_leave_out_a_file", file=file))
            key = key_of(entry)
            last = known.get(key)
            if last:  # keep the spelling that the other devices know
                entry.update(saves_in=last.saves_in, file=last.file)
            # Later than any other choice, even if the clock of a device is wrong.
            entry["at"] = max(int(time.time()), last.at + 1 if last else 0)
            own = [old for old in own if key_of(old) != key] + [entry]
            keys.add(key)
        write_json(self.path, {"own": own, "done": done})
        return keys

    def snapshot(self):
        """Return this device's own records, for put_back()."""
        return self._read()

    def put_back(self, client, folder, before):
        """Take back the choices for one game that were made here since the snapshot."""
        own, done = before
        kept = {key_of(entry) for entry in own}
        new = ["%s/%s" % (entry["saves_in"], entry["file"]) for entry in self._read()[0]
               if plain(entry["saves_in"]) == plain(folder) and key_of(entry) not in kept]
        if new:
            write_json(self.path, {"own": own, "done": done})
            syncthing.change_ignores(client, [], new)

    def _set_done(self, choice, version=()):
        own, done = self._read()
        done[choice.key] = {"at": choice.at, "version": list(version)}
        write_json(self.path, {"own": own, "done": done})

    # ------------------------------------------------------------ for the notes

    def to_share(self):
        """Return (own choices, what this device did about all of them, and its versions)."""
        own, done = self._read()
        here = []
        for key, choice in sorted(self.read().items()):
            entry = {"saves_in": choice.saves_in, "file": choice.file, "at": choice.at,
                     "done": choice.done, "version": [], "digest": "", "size": 0, "when": 0}
            if choice.on:
                entry.update(_describe(self._place(choice)))
            elif choice.done:
                entry["version"] = done[key].get("version") or []
            here.append(entry)
        return own, here

    def versions(self, choice):
        """Return (the versions that are known, names of devices that did not tell theirs)."""
        found, silent = [Version(self.settings.device_id or "", "",
                                 **_describe(self._place(choice)))], []
        for note in self._others():
            told = _told(note, choice)
            if told is None:
                silent.append(note["device"])
            else:
                found.append(Version(note["id"], note["device"], told["digest"], told["size"],
                                     told["when"]))
        return found, silent

    # ------------------------------------------------------------ applying them here

    def _place(self, choice):
        return Path(self.settings.vnsaves) / choice.saves_in / choice.file

    def apply(self, connect, games, programs=None, only=None):
        """Bring this device in line with the choices. Returns [(choice, why it has to wait)].

        only: the keys to look at, else all of them.
        """
        choices = [c for c in self.read().values() if only is None or c.key in only]
        left_out = [c for c in choices if c.on]
        again = [c for c in choices if not c.on and not c.done]
        if not left_out and not again:
            return []
        client = connect()
        self._leave_out(client, left_out)
        waiting = []
        for choice in again:
            try:
                self._sync_again(client, choice, games, programs)
            except (NotYet, LinkError, SyncthingError, OSError) as error:
                waiting.append((choice, str(error)))
        return waiting

    def _leave_out(self, client, choices):
        if choices:
            syncthing.change_ignores(client, [c.name for c in choices], [])
        for choice in choices:
            if choice.on and not choice.done:
                self._set_done(choice)

    def prepare(self, connect, folder):
        """Make sure that Syncthing ignores the files of one game that are left out.

        Returns them. After this, a device can put its own versions into the synced folder.
        """
        choices = self.in_folder(folder)
        if choices:
            self._leave_out(connect(), choices)
        return {c.file for c in choices}

    def _check_closed(self, choice, games, programs):
        for entry in self.journal.active_links():
            if plain(Path(entry["target"]).name) != plain(choice.saves_in):
                continue
            game = linking.game_of(entry, games)
            if game is None:
                raise NotYet(say("unsynced.the_game_is_not_in_steam_so"))
            if linking.running(game, entry["source"], programs):
                raise NotYet(say("unsynced.the_game_is_still_open"))

    def _check_place(self, path):
        top = Path(self.settings.vnsaves)
        for place in [path] + [p for p in path.parents if top in p.parents]:
            if links.is_link(place):
                raise NotYet(say("common.there_is_a_link_inside_the_save", file=place.name))

    def _sync_again(self, client, choice, games, programs):
        mine = choice.keep == self.settings.device_id
        path = self._place(choice)
        ignored = syncthing.is_ignored(client, choice.name)
        if not mine:
            keeper = next((note for note in self._others() if note["id"] == choice.keep), None)
            told = keeper and _told(keeper, choice)
            if not told:
                raise NotYet(say("unsynced.waiting_for", device=keeper["device"]) if keeper
                             else say("unsynced.waiting_for_another_device"))
            if ignored and told["version"] \
                    and not syncthing.offers(client, choice.name, told["version"]):
                raise NotYet(say("unsynced.waiting_for_the_file_from", device=keeper["device"]))
            keep_own = not told["version"]  # the chosen version is gone, so nothing would come
            if not ignored:  # it was never left out here, so it syncs like any other file
                self._set_done(choice)
                return
        self._check_place(path)
        if not path.is_file() or not mine and keep_own:
            syncthing.change_ignores(client, [], [choice.name])
            self._set_done(choice)
            return
        if not ignored:
            self._set_done(choice, self._sent(client, choice, path))
            return
        if mine and not syncthing.can_catch_up(client, choice.name):
            raise NotYet(say("unsynced.another_device_still_has_an_older_version"))
        self._check_closed(choice, games, programs)
        self._set_done(choice, self._swap(client, choice, path, mine))

    def _swap(self, client, choice, path, mine):
        """Move this device's file to the backups. If it is the one to keep, put it back after."""
        if self.journal.unfinished():
            raise NotYet(say("common.an_earlier_change_is_unfinished_it_has"))
        game = next((e["game"] for e in self.journal.active_links()
                     if plain(Path(e["target"]).name) == plain(choice.saves_in)), choice.saves_in)
        entry = linking.new_file_entry(game, path, path.relative_to(self.settings.vnsaves), mine)
        version = []
        try:
            linking.set_file_aside(entry, self.journal)
            syncthing.change_ignores(client, [], [choice.name])
            linking.step(entry, self.journal, "released")
            if mine:
                syncthing.scan(client, choice.name)
                _wait(lambda: syncthing.caught_up(client, choice.name),
                      say("unsynced.syncthing_cant_get_the_version_that"))
                linking.put_file_back(entry, self.journal)
                version = self._sent(client, choice, path)
            linking.finish(entry, self.journal)
        except (NotYet, LinkError, SyncthingError, OSError, shutil.Error) as error:
            if mine:  # leave it out again first, so that nothing replaces it
                try:
                    syncthing.change_ignores(client, [choice.name], [])
                except SyncthingError:
                    pass
            linking.recover_entry(entry, self.journal)
            raise NotYet(str(error)) from error
        return version

    @staticmethod
    def _sent(client, choice, path):
        """Return Syncthing's number for this device's version, once it has noticed the file."""
        version, size = [], path.stat().st_size
        syncthing.scan(client, choice.name)

        def noticed():
            version[:] = syncthing.local_version(client, choice.name, size)
            return version

        _wait(noticed, say("unsynced.syncthing_did_not_notice_the_file_yet"))
        return version


def _wait(test, why):
    end = time.monotonic() + WAIT_SECONDS
    while not test():
        if time.monotonic() > end:
            raise NotYet(why)
        time.sleep(0.2)
