"""What the app keeps on this device, so that the user can see it and delete it.

Only what the app made itself is listed: backups of saves, the old versions that Syncthing kept,
backups of Steam's list of games, games in the transfer folder, and leftovers of copies that
were interrupted. Nothing that an unfinished change still needs is ever listed.
"""

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from . import deleting, formats, history, installing, linking, links, notes, packing, resend
from .saves import title as plain  # a name of only signs keeps them
from .text import say, sentences, with_more

BACKUPS, VERSIONS, STEAM, TRANSFER, LEFTOVERS = "backups", "versions", "steam", "transfer", "leftovers"
INSTALLERS = "installers"  # copies that came from another device
NOTES = "notes"  # old versions of the notes that the devices leave for each other
OF_GAMES = (BACKUPS, VERSIONS, TRANSFER, INSTALLERS)  # the kinds that belong to one game
_BACKUP = re.compile(r"(.+)\.backup-(\d{8}-\d{6})(-\d+)?")
_NOT_SYNCED = re.compile(r"(.+)\.not-synced-[0-9a-f]+")
_REPLACED = re.compile(r"(.+)\.replaced-(\d{8}-\d{6})")
_UNINSTALLED = re.compile(r"(.+)\.uninstalled-(\d{8}-\d{6})")


def kinds():
    """{kind: (its name, what it is)}, in the order that the page shows them"""
    return {
        BACKUPS: (say("storage.save_backups"), say("storage.made_before_every_link_restore_settled")),
        VERSIONS: (say("storage.old_versions_of_saves"), say("storage.syncthing_keeps_them_when_a_save_changes")),
        TRANSFER: (say("storage.in_the_transfer_folder"), say("storage.deleting_one_here_deletes_it_on_every")),
        INSTALLERS: (say("storage.installer"), say("storage.copied_here_from_another_device_without_it")),
        STEAM: (say("storage.backups_of_steams_list_of_games"), say("storage.made_before_every_change_to_it")),
        NOTES: (say("storage.old_versions_of_the_apps_notes"), say("storage.syncthing_keeps_them_when_a_note_changes")),
        LEFTOVERS: (say("storage.leftovers"), say("storage.parts_of_copies_that_were_interrupted")),
    }


amount = formats.size


@dataclass(frozen=True)
class Part:
    path: Path
    size: int
    when: float


@dataclass(frozen=True)
class Item:
    kind: str
    title: str
    text: str
    parts: Tuple[Part, ...]
    game: str = ""  # BACKUPS: the folder of the game's saves, if this is a whole set of them
    group: str = ""  # the game that it belongs to. "" for one of the other kinds
    blocked: str = ""  # why it can't be deleted now

    @property
    def key(self):
        return "%s:%s" % (self.kind, self.parts[0].path)

    @property
    def size(self):
        return sum(part.size for part in self.parts)

    @property
    def when(self):
        return max(part.when for part in self.parts)


def _stamp(text, fallback):
    try:
        return time.mktime(time.strptime(text[:15], "%Y%m%d-%H%M%S"))
    except ValueError:
        return fallback


def _mtime(path):
    try:
        return os.lstat(path).st_mtime
    except OSError:
        return 0.0


def _entries(folder):
    try:
        return sorted(Path(folder).iterdir())
    except OSError:
        return []


def _kept(kind):
    """What a backup beside a save folder is. kind: of the change that made it"""
    return say("storage.this_devices_saves_from_before_they_were") if kind == "link" else \
        say("storage.this_devices_saves_from_before_it_took") if kind == "accept" else \
        say("storage.the_saves_of_the_switcheroo_from_before") if kind == "cloud" else \
        say("storage.a_backup_of_saves")


def save_backups(vnsaves, names, entries=()):
    """names: {folder in the synced folder: game}. entries: the app's journal, for the backups
    that linking leaves beside the save folder of a game."""
    found, seen = [], set()
    for entry in entries:
        for key in ("backup", "aside"):
            path = Path(entry.get(key) or "")
            if entry.get("state") != linking.DONE or not entry.get(key) or links.is_link(path) \
                    or not os.path.lexists(path):
                continue
            if path.parent.name == linking.backups_folder(Path(vnsaves) / "x").name:
                continue  # listed below
            seen.add(os.path.normcase(str(path)))
            text = say("storage.the_saves_of_steams_version_from_before") \
                if key == "aside" and entry["kind"] == "cloud" else \
                say("storage.the_synced_saves_from_before_they_were") if key == "aside" else \
                _kept(entry["kind"])
            found.append(Item(BACKUPS, entry["game"], text, (Part(path, deleting.size(path), _stamp(
                entry.get("stamp", ""), _mtime(path))),), Path(entry["target"]).name, entry["game"]))
    for path in _entries(linking.backups_folder(Path(vnsaves) / "x")):
        if links_or_hidden(path):
            continue
        whole, single = _BACKUP.fullmatch(path.name), _NOT_SYNCED.fullmatch(path.name)
        folder = (whole or single).group(1) if whole or single else ""
        title = names.get(folder, folder) or path.name
        if whole:
            when = _stamp(whole.group(2), _mtime(path))
            text, game = say("storage.all_saves_as_they_were_before_a"), folder
        elif _UNINSTALLED.fullmatch(path.name):
            when, game = _stamp(_UNINSTALLED.fullmatch(path.name).group(2), _mtime(path)), ""
            title, text = _UNINSTALLED.fullmatch(path.name).group(1), say("storage.what_looked_like_saves_when_it_was")
        elif _REPLACED.fullmatch(path.name):
            when, game = _stamp(_REPLACED.fullmatch(path.name).group(2), _mtime(path)), ""
            title, text = _REPLACED.fullmatch(path.name).group(1), say("storage.files_that_changed_here_from_before_a")
        else:
            when, game = _mtime(path), ""
            text = say("storage.files_that_are_not_synced_any_more") if single \
                else say("storage.something_else_in_the_backups_folder")
        found.append(Item(BACKUPS, title, text, (Part(path, deleting.size(path), when),), game, title))
    return found


def links_or_hidden(path):
    return links.is_link(path) or path.name.startswith(".")


def versions(vnsaves, names):
    found = []
    for top in _entries(Path(vnsaves) / history.VERSIONS_FOLDER):
        if links_or_hidden(top) or not top.is_dir():
            continue
        parts = []
        for folder, _, files in os.walk(top):
            for name in files:
                path = Path(folder) / name
                match = history._VERSION.fullmatch(name)
                when = _stamp(match.group(2), _mtime(path)) if match else _mtime(path)
                try:
                    parts.append(Part(path, os.lstat(path).st_size, when))
                except OSError:
                    continue
        if parts and top.name == notes.NOTES_FOLDER:
            found.append(Item(NOTES, kinds()[NOTES][0], say("storage.old_versions", count=len(parts)),
                tuple(sorted(parts, key=lambda p: p.when))))
        elif parts:
            title = names.get(top.name, top.name)
            found.append(Item(VERSIONS, title,
                              say("storage.old_versions", count=len(parts)),
                              tuple(sorted(parts, key=lambda p: p.when)), group=title))
    return found


def steam_backups(folder, needed):
    """needed: the backups that a change to Steam still uses."""
    found = []
    for path in _entries(folder):
        if path.name in needed or links_or_hidden(path) or not path.is_dir():
            continue
        found.append(Item(STEAM, say("storage.steams_list_of_games"), say("storage.as_it_was_before_a_change"),
                          (Part(path, deleting.size(path), _stamp(path.name, _mtime(path))),)))
    return found


def transfer_games(transfer, own_id, senders, busy):
    """busy: the packages that an unfinished install uses."""
    found = []
    for path in _entries(transfer):
        if links_or_hidden(path) or not path.is_dir() or path.name == resend.ASKED or str(path) in busy:
            continue
        try:
            package = packing.read(path)
        except linking.LinkError:
            package = None
        if package is None:
            found.append(Item(TRANSFER, path.name, say("storage.incomplete_or_still_arriving"),
                              (Part(path, deleting.size(path), _mtime(path)),)))
            continue
        text = say("storage.sent_from_this_device") if package.device == own_id else \
            say("storage.sent_from_and_not_installed_here", device=senders[package.device]) \
            if package.device in senders else say("storage.sent_from_another_device_and_not_installed")
        found.append(Item(TRANSFER, package.title, text, (Part(path, deleting.size(path), package.sent),),
                          group=package.title))
    return found


def installers(copies, show=str):
    """copies: [(installing.InstallerCopy, name of the game now, why it can't be deleted or "")]. show: how to
    write a path"""
    found = []
    for copy, name, why in copies:
        text = sentences(say("storage.in", folder=show(copy.folder)),
                         say("common.other_files_in_that_folder_stay") if copy.others else "")
        found.append(Item(INSTALLERS, name, text, (Part(copy.folder, copy.size, copy.when),), group=name,
                          blocked=why))
    return found


def leftovers(folders, deleted=()):
    """folders: the waiting folders. Only call this while nothing is unfinished. deleted: what an uninstall
    has moved aside, but could not delete yet"""
    found = [Item(LEFTOVERS, path.name, say("storage.the_rest_of_a_game_that_was", folder=path.parent),
                  (Part(path, deleting.size(path), _mtime(path)),)) for path in deleted]
    for folder in folders:
        for path in _entries(folder):
            if path.name.endswith(".draft") or links_or_hidden(path):
                continue  # a note that is being written
            found.append(Item(LEFTOVERS, path.name, say("storage.in", folder=folder),
                              (Part(path, deleting.size(path), _mtime(path)),)))
    return found


def waiting_folders(vnsaves, transfer, state):
    places = []
    if vnsaves:
        places.append(Path(vnsaves).resolve().parent / linking.WAITING_FOLDER)
    if transfer:
        places.append(Path(transfer).resolve().parent / linking.WAITING_FOLDER)
    try:
        records = installing.Records(state).all()
    except linking.LinkError:
        records = []
    for record in records:
        if record.get("target"):
            places.append(Path(record["target"]).parent / linking.WAITING_FOLDER)
    unique = {}
    for place in places:
        unique.setdefault(os.path.normcase(str(place)), place)
    return [place for place in unique.values() if place.is_dir()]


@dataclass
class Group:
    """What one game takes on this device."""
    title: str
    app_id: int = 0  # a game here that is not from Steam, so it can be uninstalled
    from_steam: bool = False
    folder: Optional[Path] = None
    files: int = 0  # the bytes of the game itself
    note: str = ""  # why they are not counted
    saves: int = 0  # the bytes of its synced saves
    linked: bool = False
    items: List[Item] = field(default_factory=list)
    key: str = ""  # tells two games with the same name apart
    label: str = ""  # its name, with its folder if another game has the same name

    @property
    def size(self):
        return self.files + self.saves + sum(item.size for item in self.items)


def group(items, games, linked, sizes):
    """Return ([Group] of games, biggest first, [Item] that belong to no game).

    games: [steam.Game] that the app looks after here. linked: [(game, its synced save folder, its ID or 0)].
    sizes: {app_id: (bytes, why they are not counted)} of the games' own folders.
    Items only know the name of their game. If two have the same one, they belong to the linked one.
    """
    owners = {number for _, _, number in linked}
    groups, every, numbers = {}, [], {}  # groups: {name: the Group that gets the items}
    for game in sorted(games, key=lambda game: game.app_id not in owners):
        if game.app_id in numbers:
            continue
        files, note = sizes.get(game.app_id, (0, ""))
        made = Group(game.name, 0 if game.from_steam else game.app_id, game.from_steam, game.folder, files, note,
                     key=str(game.app_id))
        numbers[game.app_id] = made
        every.append(made)
        groups.setdefault(plain(game.name), made)
    folders = {plain(game.folder.name): plain(game.name) for game in games if game.folder}

    def named(key, name):
        if key not in groups:
            groups[key] = Group(name, key="name " + key)
            every.append(groups[key])
        return groups[key]

    for name, target, number in linked:
        made = numbers.get(number) or named(plain(name), name)
        made.linked, made.saves = True, made.saves + deleting.size(target)
    others = []
    for item in items:
        if not item.group:
            others.append(item)
            continue
        key = plain(item.group)
        key = key if key in groups else folders.get(key, key)
        named(key, item.group).items.append(item)
    titles = [plain(made.title) for made in every]
    for made in every:
        made.label = with_more(made.title, made.folder.name if made.folder else say("storage.no_folder")) \
            if titles.count(plain(made.title)) > 1 else made.title
    labels = [made.label for made in every]
    for made in every:
        if labels.count(made.label) > 1 and made.folder:  # the folders have the same name too
            made.label = with_more(made.title, made.folder)
    return sorted(every, key=lambda g: (-g.size, g.title.casefold())), others


def last_backups(items, chosen):
    """The games whose last backup of all saves is among the chosen items."""
    left, gone = {}, set()
    for item in items:
        if item.kind == BACKUPS and item.game:
            if item.key in chosen:
                gone.add(item.game)
            else:
                left[item.game] = True
    return sorted({next(i.title for i in items if i.game == game) for game in gone if game not in left})
