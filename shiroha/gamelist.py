"""The games that the app looks after. All devices share one list.

Every device only writes down its own changes: this game was added or removed, and
when. The notes carry them to the other devices, and the newest change of any
device counts. A linked game is always on the list of the device that links it.
"""

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import linking, notes, saves
from .settings import write_json
from .steam import Game
from .text import say


def describe(game):
    """Name a game in a way that the other devices understand."""
    return {"title": game.name, "steam_id": game.app_id if game.from_steam else None,
            "exe": game.exe.name if game.exe else None}


def _key(entry):
    """The same for the same game on every device."""
    if entry.get("steam_id"):
        return "steam-%d" % entry["steam_id"]
    return "name-" + (saves.plain(entry["title"]) or entry["title"])


@dataclass
class Item:
    key: str
    entry: dict  # title, steam_id and exe
    game: Optional[Game] = None  # on this device
    why: str = ""  # why there is no game here
    on: bool = False  # it is on the list
    at: int = -1  # when that was decided. 0: only known because another device links it
    linked: bool = False  # on this device
    elsewhere: list = field(default_factory=list)  # the names of the other devices that link it
    holders: dict = field(default_factory=dict)  # {name: ID} of the devices that have it in Steam
    changes: list = field(default_factory=list)  # (when, on)

    @property
    def title(self):
        return self.game.name if self.game else self.entry["title"]


class GameList:
    def __init__(self, settings, journal):
        self.settings, self.journal = settings, journal
        self.path = settings.path.with_name("games.json")

    def own(self):
        """Return the changes that were made on this device."""
        try:
            values = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return []
        return [entry for entry in values if notes.is_listed(entry)] if isinstance(values, list) else []

    def to_share(self):
        """The same, without what only means something on this device."""
        return [{key: entry[key] for key in notes.LIST_KEYS} for entry in self.own()]

    def known(self, games):
        """Return {plain title: game} for games that were put on the list with that title here."""
        by_id = {g.app_id: g for g in games if g.folder and not g.from_steam}
        return {saves.title(e["title"]): by_id[e["app_id"]] for e in self.own()
                if e.get("app_id") in by_id and saves.title(e["title"])}

    def _describe(self, game):
        """Like describe, but with the title that the other devices know already."""
        title = next((e["title"] for e in self.own() if e.get("app_id") == game.app_id), game.name)
        return dict(describe(game), title=title)

    def read(self, games):
        """Return an Item for every game that was ever on the list."""
        vnsaves, found = self.settings.vnsaves, {}
        linked = linking.links_by_game(self.journal.active_links(), games)
        folders = {Path(entry["target"]).name: number for number, entry in linked.items()}
        by_id = {g.app_id: g for g in games if g.folder}
        known = self.known(games)
        others = notes.read_others(vnsaves, self.settings.device_id) if vnsaves else []
        # What every device knows, so that an entry is matched alike wherever it comes from. Not what
        # this device noted about its own games: those are found by their ID.
        everything = [e for e in self.own() if e.get("app_id") not in by_id] + \
            [e for note in others for e in note["list"] + note["games"]]

        def note_change(entry, pool, on, at, device=None, device_id=None):
            game, why = by_id.get(entry.get("app_id")), ""
            if game is None:
                # Its note also says how a game is called now, if it was linked under another name.
                name = next((e["name"] for e in pool if _key(e) == _key(entry) and e.get("name")), None)
                game, why = notes.match(dict(entry, name=name), games, everything, known)
            if game is None:  # it may be linked here under another name
                same = (e.get("saves_in") for e in pool if _key(e) == _key(entry))
                game = next((by_id.get(folders[s]) for s in same if s in folders), None)
            key = "app-%d" % game.app_id if game else _key(entry)
            item = found.setdefault(key, Item(key, entry, game, "" if game else why))
            item.changes.append((at, on))
            if device and device not in item.elsewhere:
                item.elsewhere.append(device)
                item.holders[device] = device_id

        for entry in self.own():
            note_change(entry, [], entry["on"], entry["at"])
        for note in others:
            pool = list({_key(e): e for e in note["list"] + note["games"]}.values())
            for entry in note["list"]:
                note_change(entry, pool, entry["on"], entry["at"])
            for entry in note["games"]:
                note_change(entry, pool, True, 0, note["device"] or say("devices.another"), note["id"])
            have = set() if note.get("left") else set(note.get("have", ()))  # one that left sends nothing
            for item in found.values():  # in Steam there, linked or not, so it can be asked for
                if _key(item.entry) in have:
                    item.holders.setdefault(note["device"] or say("devices.another"), note["id"])
        for game in games:
            if game.folder and game.app_id in linked:
                key = "app-%d" % game.app_id
                found.setdefault(key, Item(key, describe(game), game)).linked = True
        for item in found.values():
            item.at, item.on = max(item.changes, default=(-1, False))
            item.on = item.on or item.linked
        return list(found.values())

    def find(self, key, games):
        """Return the game of this device that the other devices know by this key, or None."""
        return next((item.game for item in self.read(games) if item.game and item.on
                     and _key(item.entry) == key), None)

    def have(self, games):
        """The keys of the games on the list that are in Steam here, for the other devices."""
        return sorted({_key(item.entry) for item in self.read(games)
                       if item.on and item.game and item.game.folder and not item.game.from_steam})

    def here(self, games):
        """Return the games of this device that are on the list."""
        return [item.game for item in self.read(games) if item.on and item.game]

    def _write(self, changes):
        """changes: [(entry, app_id or None, on, when the last change was)]"""
        values = self.own()
        for entry, app_id, on, last in changes:
            values = [old for old in values if _key(old) != _key(entry)
                      and (app_id is None or old.get("app_id") != app_id)]
            # Later than any other change, even if the clock of a device is wrong.
            values.append(dict(entry, on=on, at=max(int(time.time()), last + 1), app_id=app_id))
        write_json(self.path, values)

    def add(self, chosen, games):
        known = {item.key: item for item in self.read(games)}
        changes = []
        for game in chosen:
            item = known.get("app-%d" % game.app_id)
            last = max(item.changes, default=(-1, False)) if item else (-1, False)
            if not (last[1] and last[0] > 0):
                changes.append((self._describe(game), game.app_id, True, last[0]))
        if changes:
            self._write(changes)

    def remove(self, item):
        entry = self._describe(item.game) if item.game else {
            key: item.entry.get(key) for key in ("title", "steam_id", "exe")}
        self._write([(entry, item.game.app_id if item.game else None, False, item.at)])
