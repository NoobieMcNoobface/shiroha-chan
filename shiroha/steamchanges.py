"""Changes to Steam's list of games: they wait until Steam is closed, and can be taken back.

Steam keeps its list in memory and writes it back later, so the file is only changed while
Steam is closed:

now:    check that Steam is not busy > close it > back up > change > start it again
later:  once Steam is closed anyway: back up > change

The pictures of a new game are put into Steam's folder for them just before its list is changed.

Every step is written down first. The file is replaced in one go, so it is always either the old
or the new one. If a step fails, or Steam does not come back after a change, the backup is put back.
A change that did not work is held: it waits until the user asks for it again.

A game can start with its installer. Then the app remembers that, until the user has chosen the
exe of the installed game. That changes the entry in Steam in the same way as adding one does.

A game that is in Steam already can be edited: its name, sort name, exe, Japanese locale and pictures.
That waits in the same way. Nothing else in its entry changes.

A switcheroo lets a game from Steam start another exe. That is in the launch options of the game, in
localconfig.vdf. That file is only opened when the user sets up, changes or removes a switcheroo.
"""

import contextlib
import json
import os
import re
import shutil
import sys
import time
from dataclasses import replace
from pathlib import Path

from . import formats, japanese, launch, localconfig, pictures, shortcuts, steam, steamclient, vdf
from .linking import LinkError
from .localconfig import ConfigError
from .settings import IGNORE, LINK, state_folder, write_json
from .shortcuts import Shortcut, ShortcutError
from .text import commas, say, sentences

CLOSE_WAIT = 60  # seconds for Steam to close
STEADY = 2  # seconds that it has to stay closed. A part of it can come up again for a moment
AGAIN = 10  # seconds until a Steam that is still open is asked again
START_WAIT = 120  # seconds for Steam to come back. It may update itself first
SETTLE = 8  # seconds that it has to stay open
LOOK = 0.1  # seconds between two looks
FRESH = 300  # seconds. After an older interruption Steam is not started any more

_FIELDS = ("app_id", "name", "exe", "start_in", "options", "sort_as")  # of a Shortcut

CONFIGS = 3  # so many backups of localconfig.vdf are kept, because it holds private things

CLOSING, WRITING, STARTING = "closing", "writing", "starting"
_NOTHING = {
    "account": "",  # the number of the folder in userdata
    # that wait: the fields of a Shortcut, "art", "sync", "held", "installer" if the exe is one,
    # "leproc" if it starts through Locale Emulator: the path of that, and
    # "was" if the game is in Steam already: its exe until now.
    # "was_options": its launch options until now, if they change
    # If the user edits such a game, also "edit", "was_name" and "was_sort" if it gets a new name or
    # sort name, and "no_art": the pictures that go away
    # A switcheroo has "switch", "exe" (empty if it is removed), "options", "was_options", "japanese" and
    # "script" if it starts through the script. On the Deck also "older": the older graphics mode
    # "app" if it is this app itself. That one is not a game. Then also "icon". With "edit", a newer
    # version of the app brings a new picture for it
    "games": [],
    "now": False,  # the user wants Steam to be restarted for this
    "restore": "",  # the backup that the user wants back
    "step": "", "at": 0,  # what is being done right now, and since when, or when the user asked
    "added": [], "backup": "",  # what this change did
    "new": [],  # IDs of games that are in Steam now, and that the app has to note down
    "no_sync": [],  # those of them whose saves the user does not want to sync
    # Games in Steam whose exe is still their installer: the fields of a Shortcut, "account", "sync",
    # "leproc" and "closed" if the installer was used
    "installers": [],
    "mine": [],  # IDs of all games that the app has put into Steam on this device
    # {ID of a game from Steam: "name", "account", "exe", "japanese", "script", "options" and "before": the launch
    # options that it had first}
    "switches": {},
    "message": "",  # how the last change ended, for the window
}
COVER_BYTES = 20000000  # a bigger picture is not worth the wait
IMAGES = (".png", ".jpg", ".jpeg", ".webp")  # the kinds of pictures that Steam can have for a game


def checkpoint(name):
    """Does nothing. Tests replace it to stop the work at any point."""


class SteamOpened(LinkError):
    """Steam was started by someone else in the middle of the change."""


class HalfDone(LinkError):
    """A part of the change was made, and it could not be taken back."""


def accounts(root):
    """Return the numbers of the Steam accounts that were used on this device."""
    return sorted(place.parent.name for place in (Path(root) / "userdata").glob("*/config")
                  if place.parent.name.isdecimal() and int(place.parent.name) and place.is_dir())


def _contents(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""


def _replace(path, data):
    """Write a file of Steam so that a power cut leaves either the old or the new one."""
    path = Path(os.path.realpath(path))
    draft = path.with_name(path.name + ".shiroha")
    try:
        with open(draft, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if path.exists():
            shutil.copymode(path, draft)
        end = time.monotonic() + 2
        while True:
            try:
                os.replace(draft, path)
                return
            except PermissionError:  # on Windows, while another program reads it
                if time.monotonic() > end:
                    raise
                time.sleep(0.02)
    except OSError:
        with contextlib.suppress(OSError):
            draft.unlink()  # it can hold private things
        raise


def _shortcut(game):
    return Shortcut(game["app_id"], game["name"], game["exe"], game["start_in"], game["options"],
                    game.get("sort_as", ""),  # older versions of the app did not write that down
                    game.get("icon", ""))


def planned(now, waiting):
    """Return the Shortcut of a game with the changes that wait for it. waiting: or None"""
    if waiting and waiting["exe"] != waiting["was"]:
        now = replace(now, exe=waiting["exe"], start_in=waiting["start_in"])
    if waiting and "was_name" in waiting:
        now = replace(now, name=waiting["name"])
    if waiting and "was_sort" in waiting:
        now = replace(now, sort_as=waiting["sort_as"])
    if waiting and "was_options" in waiting:
        now = replace(now, options=waiting["options"])
    return now


def _names(games):
    return commas(game["name"] for game in games)


def _what(games, windows):
    """Say what happens to these games, as [(what to do, what was done), ...]."""
    new = [game for game in games if not game.get("was")]
    texts = [(say("steam_changes.add_to_steam", games=_names(new)),
              say("steam_changes.added_to_steam", games=_names(new)))] \
        if new else []
    for game in games:
        name = game["name"]
        if game.get("switch"):
            words = {"game": name, "program": exe_name('"%s"' % game["exe"])}
            texts.append((say("steam_changes.remove_the_switcheroo_of", game=name),
                          say("steam_changes.starts_without_the_switcheroo_again", game=name)) if not game["exe"] else
                         (say("steam_changes.let_start_with_a_japanese_locale", **words),
                          say("steam_changes.now_starts_with_a_japanese_locale", **words)) if game["japanese"] else
                         (say("steam_changes.let_start", **words), say("steam_changes.now_starts", **words)))
            continue
        if game.get("remove"):
            texts.append((say("steam_changes.remove_from_steam", game=name),
                          say("steam_changes.removed_from_steam", game=name)))
            continue
        if game.get("was_name"):
            words = {"game": game["was_name"], "name": name}
            texts.append((say("steam_changes.rename_to", **words), say("steam_changes.is_now_called", **words)))
        if "was_sort" in game:
            words = {"game": name, "name": game["sort_as"]}
            texts.append((say("steam_changes.sort_by", **words), say("steam_changes.is_now_sorted_by", **words))
                         if game["sort_as"] else
                         (say("steam_changes.sort_by_its_name", game=name),
                          say("steam_changes.is_now_sorted_by_its_name", game=name)))
        if game.get("was"):
            now = _shortcut(game)
            was = replace(now, exe=game["was"], options=game.get("was_options", game["options"]))
            new, old = (shortcuts.program(entry, windows) or entry.exe for entry in (now, was))
            if new != old:
                words = {"game": name, "program": exe_name(new)}
                texts.append((say("steam_changes.let_start_with", **words),
                              say("steam_changes.now_starts_with", **words)))
            japanese_now = shortcuts.is_japanese(now, windows)
            if japanese_now != shortcuts.is_japanese(was, windows):
                texts.append((say("steam_changes.let_start_with_a_japanese_locale_2", game=name),
                              say("steam_changes.now_starts_with_a_japanese_locale_2", game=name)) if japanese_now else
                             (say("steam_changes.let_start_without_a_japanese_locale", game=name),
                              say("steam_changes.now_starts_without_a_japanese_locale", game=name)))
            older = shortcuts.is_older(now)
            if not windows and older != shortcuts.is_older(was):
                texts.append((say("steam_changes.let_start_with_the_older_graphics_mode", game=name),
                              say("steam_changes.now_starts_with_the_older_graphics_mode", game=name)) if older else
                             (say("steam_changes.let_start_without_the_older_graphics_mode", game=name),
                              say("steam_changes.now_starts_without_the_older_graphics_mode", game=name)))
        if game.get("edit") and (game["art"] or game["no_art"]):
            texts.append((say("steam_changes.change_the_pictures_of", game=name),
                          say("steam_changes.the_pictures_of_were_changed", game=name)))
    return texts


def exe_name(target):
    return re.split(r"[\\/]", launch.split_target(target)[0])[-1]


def _program(entry, windows):
    """Return the exe that an entry of the record really runs."""
    return shortcuts.program(_shortcut(entry), windows) or launch.split_target(entry["exe"])[0]


class SteamChanges:
    def __init__(self, root, state=None, client=None, windows=None):
        self.root = Path(root)
        self.windows = sys.platform == "win32" if windows is None else windows
        self.client = client or steamclient.Client(root, self.windows)
        folder = Path(state or state_folder())
        self.path, self.backups_folder = folder / "steam-changes.json", folder / "steam-backups"
        self.art_folder = folder / "steam-art"  # /<ID of the game>/<slot>.png, kept for later

    # ------------------------------------------------------------ what waits

    def read(self):
        try:
            values = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            values = {}
        except ValueError:
            values = None
        if not isinstance(values, dict):
            raise LinkError(say("steam_changes.the_apps_own_record_of_changes_to"))
        return dict(_NOTHING, **values)

    def _write(self, record, **values):
        record.update(values)
        write_json(self.path, record)

    def locale_emulator(self):
        """Return the LEProc.exe that games in Steam start with already, or the installed one."""
        targets = []
        for account in accounts(self.root):
            try:
                targets += shortcuts.targets(_contents(self.file(account)))
            except vdf.VdfError:
                continue
        return japanese.in_scripts(targets) or japanese.in_registry()

    def file(self, account):
        if not re.fullmatch("[0-9]+", account) or account not in accounts(self.root):
            raise LinkError(say("common.this_steam_account_was_not_found_on"))
        return self.root / "userdata" / account / "config" / "shortcuts.vdf"

    def starts(self, account, exe, name):
        """True if a game in Steam has that exe or name. Only for the Deck."""
        return shortcuts.starts(_contents(self.file(account)), exe, name)

    def _apply(self, data, game):
        """Return Steam's list with the change for one game, if it is not there yet."""
        if game.get("switch"):  # that is in another file
            return data
        if game.get("remove"):
            return shortcuts.remove(data, game["app_id"])
        if game.get("edit"):
            return shortcuts.change(data, _shortcut(game), game["was"], self.windows, game.get("was_name"),
                                    game.get("was_sort"), game.get("was_options"))
        if shortcuts.has(data, _shortcut(game), self.windows):
            return data
        if game.get("was"):
            return shortcuts.change(data, _shortcut(game), game["was"], self.windows,
                                    was_options=game.get("was_options"))
        return shortcuts.add(data, _shortcut(game), self.windows)

    def add(self, account, shortcut, art=(), sync=True, installer=False, leproc="", app=False):
        """Let a game wait. art: (slot, contents of a PNG) for each picture. sync: its saves

        leproc: the path of LEProc.exe, if the game starts through a script with it.
        app: it is this app itself, see app_in_steam.py
        """
        record = self.check(account, shortcut)
        game = {key: getattr(shortcut, key) for key in _FIELDS}
        game.update(art=[slot for slot, _ in art if slot in pictures.SLOT], sync=bool(sync))
        if installer:
            game["installer"] = True
        if leproc:
            game["leproc"] = str(leproc)
        if app:
            game.update(app=True, icon=shortcut.icon)
        self.put_art(game, art)
        self._write(record, account=account, games=record["games"] + [game], message="")

    def put_art(self, game, art):
        """Keep the pictures of a game that waits."""
        for slot, data in art:
            if data is not None:
                place = self._art(game, slot)
                place.parent.mkdir(parents=True, exist_ok=True)
                _replace(place, data)

    def check(self, account, shortcut):
        """Say at once if Steam's list has no place for a game. Returns the record."""
        record = self.read()
        if record["games"] and record["account"] != account:
            raise LinkError(say("steam_changes.games_for_another_steam_account_are_still"))
        data = _contents(self.file(account))
        for game in record["games"]:
            data = self._apply(data, game)
        shortcuts.add(data, shortcut, self.windows)
        return record

    # ------------------------------------------------------------ installers

    def scan(self):
        """Return all games in Steam, like steam.scan. One that still starts with its installer has
        no folder, because nothing may look for its saves there."""
        library = steam.scan(self.root, self.windows)
        try:
            waiting = {entry["app_id"] for entry in self.installers(library.games, True)}
        except LinkError:
            return library
        library.games = [replace(game, folder=None) if game.app_id in waiting else game
                         for game in library.games]
        return library

    def installers(self, games, chosen=False):
        """Return the games in Steam whose exe is still their installer, each with that as "program".

        chosen: also those whose exe was chosen, and that wait for a restart of Steam.
        """
        record = self.read()
        exes = {game.app_id: game.exe and os.path.normcase(game.exe) for game in games}
        waiting = set() if chosen else {game["app_id"] for game in record["games"]}
        found = [dict(entry, program=_program(entry, self.windows)) for entry in record["installers"]]
        return [entry for entry in found if entry["app_id"] not in waiting
                # Else the user has changed or removed it in Steam.
                and exes.get(entry["app_id"]) == os.path.normcase(entry["program"])]

    def _installer(self, record, app_id):
        found = next((e for e in record["installers"] if e["app_id"] == app_id), None)
        if found is None:
            raise LinkError(say("common.the_app_does_not_wait_for_the"))
        return found

    def installer_closed(self, app_id, closed=True):
        """The installer was used, so the exe can be chosen. closed: False if it has to run again"""
        record = self.read()
        for entry in record["installers"]:
            if entry["app_id"] == app_id:
                entry["closed"] = closed
        self._write(record)

    def installed_as(self, app_id, exe):
        """Return (account, the Shortcut with the exe of the installed game, its record until now).
        Fails if Steam's list has no place for it."""
        record = self.read()
        entry = self._installer(record, app_id)
        through = self.windows and shortcuts.is_japanese(_shortcut(entry), True)  # Locale Emulator
        made = shortcuts.make(entry["name"], exe, app_id, self.windows, through, entry.get("sort_as", ""))
        if not through:
            made = replace(made, options=entry["options"])
        others = [game for game in record["games"] if game["app_id"] != app_id]
        if others and record["account"] != entry["account"]:
            raise LinkError(say("steam_changes.games_for_another_steam_account_are_still"))
        data = _contents(self.file(entry["account"]))
        for game in others:
            data = self._apply(data, game)
        shortcuts.change(data, made, entry["exe"], self.windows, was_options=entry["options"])
        if through:
            entry["leproc"] = entry.get("leproc") or self.locale_emulator()
            japanese.plan(exe, entry["leproc"])  # fails if something is in the way
        return entry["account"], made, entry

    def choose_exe(self, app_id, exe):
        """Let the entry of an installed game wait for its new exe."""
        account, made, was = self.installed_as(app_id, exe)
        record = self.read()
        game = {key: getattr(made, key) for key in _FIELDS}
        game.update(art=[], sync=was["sync"], was=was["exe"])
        if made.options != was["options"]:
            game["was_options"] = was["options"]
        if self.windows and shortcuts.is_japanese(made, True):
            game["leproc"] = was["leproc"]
        self._write(record, account=account, message="",
                    games=[g for g in record["games"] if g["app_id"] != app_id] + [game])

    def keep_installer(self, app_id):
        """The installer also starts the game, so nothing has to change in Steam."""
        record = self.read()
        entry = self._installer(record, app_id)
        self._write(record, games=[g for g in record["games"] if g["app_id"] != app_id],
                    **self._settled(record, [entry]))

    @staticmethod
    def _settled(record, games):
        """Return the parts of the record that say: the exe of these games is the right one."""
        ids = [game["app_id"] for game in games]
        return {"installers": [e for e in record["installers"] if e["app_id"] not in ids],
                "new": record["new"] + ids,
                "no_sync": record["no_sync"] + [g["app_id"] for g in games if not g.get("sync", True)]}

    # ------------------------------------------------------------ editing a game

    def mine(self):
        """Return the IDs of the games that the app has put into Steam here."""
        # Older versions did not write them down, but they kept the pictures.
        return set(self.read()["mine"]) | {
            int(place.name) for place in self.art_folder.glob("*") if place.name.isdecimal()} - {
            game["app_id"] for game in self.read()["games"] if not game.get("was")}

    def in_steam(self, app_id):
        """Return (account, the Shortcut of a game as it is in Steam now)."""
        numbers = accounts(self.root)
        likely = self.client.active_account()
        for account in sorted(numbers, key=lambda number: number != likely):
            found = shortcuts.find(_contents(self.file(account)), app_id)
            if found:
                return account, found
        raise LinkError(say("common.this_game_is_not_in_steam_any"))

    def edited(self, app_id):
        """Return (account, its Shortcut in Steam now, what waits for it or None)."""
        account, now = self.in_steam(app_id)
        record = self.read()
        if any(entry["app_id"] == app_id for entry in record["installers"]):
            raise LinkError(say("steam_changes.this_game_still_starts_with_its_installer"))
        waiting = next((g for g in record["games"] if g["app_id"] == app_id), None)
        if waiting and waiting.get("remove"):
            raise LinkError(say("steam_changes.this_game_is_removed_from_steam_when"))
        return account, now, waiting

    def sort_name(self, app_id):
        """Return the sort name of a game, to send with it. Empty without one, or if unreadable."""
        try:
            _, now = self.in_steam(app_id)
            waiting = next((g for g in self.read()["games"] if g["app_id"] == app_id), None)
            return planned(now, waiting).sort_as
        except (LinkError, OSError, vdf.VdfError):
            return ""

    def sort_names(self):
        """Return {app ID: sort name} of the games on this device that have one."""
        found = {}
        for account in accounts(self.root):
            try:
                found.update(shortcuts.sort_names(_contents(self.file(account))))
            except (LinkError, OSError, vdf.VdfError):
                pass  # the overview says what is wrong
        return found

    def cover(self, app_id, from_steam):
        """Return the contents of the cover that Steam shows for a game, or nothing. Fast: it only looks at names."""
        places = [place for account in accounts(self.root)
                  for place in self._pictures(self.file(account).with_name("grid"), app_id, "cover")]
        if from_steam:  # Steam keeps its own ones in a cache, whose layout has changed over the years
            cache = self.root / "appcache" / "librarycache"
            places += [cache / str(app_id) / "library_600x900.jpg", cache / ("%d_library_600x900.jpg" % app_id),
                       *sorted((cache / str(app_id)).glob("*/library_600x900.jpg"))]
        for place in places:
            try:
                if place.is_file() and place.stat().st_size < COVER_BYTES:
                    return place.read_bytes()
            except OSError:
                pass  # Steam is just replacing it
        return b""

    def _starts(self, shortcut):
        """Return what a game starts with, to compare it."""
        exe = shortcuts.program(shortcut, self.windows)
        return exe and os.path.normcase(exe), shortcuts.is_japanese(shortcut, self.windows), \
            not self.windows and shortcuts.is_older(shortcut)

    def plan_edit(self, app_id, name=None, exe=None, art=(), sort_as=None, japanese_locale=None, leproc="",
                  older=None):
        """Return (account, what has to wait for this game, all games that wait then).

        What waits already stays. art: (slot, contents of a PNG, or None to take the picture away)
        japanese_locale: True or False to change it. leproc: LEProc.exe, which it needs for that on Windows
        older: True or False to change the older graphics mode, only on the Deck
        Fails if Steam's list has no place for it.
        """
        account, now, waiting = self.edited(app_id)
        made = planned(now, waiting)
        if exe is not None:
            made = shortcuts.with_exe(made, exe, self.windows)
        if japanese_locale is not None:
            made = shortcuts.with_locale(made, japanese_locale, self.windows)
        if older is not None and not self.windows:
            made = shortcuts.with_older(made, older)
        if (exe, japanese_locale, older) != (None, None, None) and self._starts(made) == self._starts(now):
            made = replace(made, exe=now.exe, start_in=now.start_in, options=now.options)  # as it was
        if name is not None:
            name = name.strip()
            if not name or not name.isprintable():
                raise ShortcutError(say("steam_changes.the_game_needs_a_name_without_odd"))
            made = replace(made, name=name)
        if sort_as is not None:
            made = replace(made, sort_as=shortcuts.sort_name(sort_as))
        game = {key: getattr(made, key) for key in _FIELDS}
        game.update(edit=True, was=now.exe, art=list(waiting["art"]) if waiting else [],
                    no_art=list(waiting["no_art"]) if waiting else [])
        if made.name != now.name:
            game["was_name"] = now.name
        if made.sort_as != now.sort_as:
            game["was_sort"] = now.sort_as
        if made.options != now.options:
            game["was_options"] = now.options
        if self.windows and self._starts(made) != self._starts(now) and shortcuts.is_japanese(made, True):
            game["leproc"] = str(leproc or (waiting or {}).get("leproc", ""))
            japanese.plan(shortcuts.program(made, True), game["leproc"])  # fails if something is in the way
        for slot, data in art:
            game["art"] = [s for s in game["art"] if s != slot] + [slot] * (data is not None)
            game["no_art"] = [s for s in game["no_art"] if s != slot] + [slot] * (data is None)
        record = self.read()
        others = [g for g in record["games"] if g["app_id"] != app_id]
        if others and record["account"] != account:
            raise LinkError(say("steam_changes.games_for_another_steam_account_are_still"))
        data = _contents(self.file(account))
        for other in others:
            data = self._apply(data, other)
        self._apply(data, game)
        same = made == now and not game["art"] and not game["no_art"]
        return account, game, others + ([] if same else [game])

    def edit(self, app_id, name=None, exe=None, art=(), sort_as=None, japanese_locale=None, leproc="",
             older=None, app=False):
        """Let changes of a game that is in Steam wait. app: it is this app itself"""
        account, game, games = self.plan_edit(app_id, name, exe, art, sort_as, japanese_locale, leproc, older)
        if app:
            game["app"] = True
        self.put_art(game, art)
        self._write(self.read(), account=account, games=games, message="")

    def check_remove(self, app_id):
        """Fail if the game can't be removed from Steam now. True if its removal waits already."""
        if any(game["app_id"] == app_id and game.get("remove") for game in self.read()["games"]):
            return True
        self._removal(app_id)
        return False

    def remove(self, app_id):
        """Let the removal of a game wait. Its pictures in Steam's folder go too."""
        account, record, game = self._removal(app_id)
        self._write(record, account=account, games=record["games"] + [game], message="")

    def _removal(self, app_id):
        account, now = self.in_steam(app_id)
        record = self.read()
        if any(g["app_id"] == app_id for g in record["games"]):
            raise LinkError(say("steam_changes.changes_to_this_game_wait_already_let"))
        if record["games"] and record["account"] != account:
            raise LinkError(say("steam_changes.games_for_another_steam_account_are_still"))
        game = {key: getattr(now, key) for key in _FIELDS}
        game.update(remove=True, was=now.exe, art=[], no_art=list(pictures.SLOT))
        data = _contents(self.file(account))
        for other in record["games"]:
            data = self._apply(data, other)
        self._apply(data, game)
        return account, record, game

    # ------------------------------------------------------------ switcheroos

    def _config(self, account):
        return self.file(account).with_name("localconfig.vdf")

    def _playing(self):
        """Return the account that a switcheroo is for."""
        numbers, likely = accounts(self.root), self.client.active_account()
        if likely in numbers:
            return likely
        if len(numbers) != 1:
            raise LinkError((say("steam_changes.the_app_cant_tell_which_steam_account")
                             if self.windows else say("steam_changes.several_steam_accounts_were_used_on_this"))
                            if numbers else say("common.no_steam_account_was_used_on_this"))
        return numbers[0]

    def switch(self, app_id):
        """Return (launch options of a game from Steam, what the app has set up for it or None, what waits
        or None)."""
        record, account = self.read(), self._playing()
        made = record["switches"].get(str(app_id))
        waiting = next((g for g in record["games"] if g["app_id"] == app_id), None)
        return localconfig.options(_contents(self._config(account)), app_id), \
            made if made and made["account"] == account else None, waiting

    def switches(self):
        """Return {ID: what the app has set up}. Opens no file of Steam."""
        return {int(number): made for number, made in self.read()["switches"].items()}

    def plan_switch(self, app_id, name, exe="", leproc="", script=False, locale=False, older=False):
        """Return (what has to wait for this switcheroo, all games that wait then).

        exe: what the game should start. Empty: remove the switcheroo. leproc: LEProc.exe, for a Japanese
        locale. script: start it through the script, which needs that too. Only on the Deck: locale, for a
        Japanese locale, and older, for the older graphics mode. Fails if the launch options can't be changed.
        """
        now, made, _ = self.switch(app_id)
        if not exe and not made:
            raise LinkError(say("common.the_app_has_not_set_up_a"))
        if not exe:
            options = made["before"]
        elif not self.windows:
            options = launch.swapped_by_bash(exe, now, locale, older)
        else:
            options = japanese.swapped(exe) if script else launch.swapped(exe, leproc)
        account, record = self._playing(), self.read()
        others = [g for g in record["games"] if g["app_id"] != app_id]
        if others and record["account"] != account:
            raise LinkError(say("steam_changes.games_for_another_steam_account_are_still"))
        localconfig.change(_contents(self._config(account)), app_id, options, now)
        if leproc or script:
            japanese.plan(exe, leproc, script)
        game = {"app_id": app_id, "name": name, "switch": True, "was": "steam", "exe": exe,
                "options": options, "was_options": now, "japanese": bool(leproc or locale),
                "leproc": leproc, "script": script, "older": older}
        same = now == options and (not made if not exe else bool(made) and made["options"] == options)
        return game, others + ([] if same else [game])

    def let_switch(self, app_id, name, exe="", leproc="", script=False, locale=False, older=False):
        """Let a switcheroo wait, or its removal."""
        _, games = self.plan_switch(app_id, name, exe, leproc, script, locale, older)
        self._write(self.read(), account=self._playing(), games=games, message="")

    def _pictures(self, folder, app_id, slot):
        """Return the files that Steam has for one picture of a game."""
        stem = "%d%s" % (app_id, pictures.SLOT[slot].ending)
        return [place for place in (folder / (stem + ending) for ending in IMAGES) if place.is_file()]

    def art(self, app_id):
        """Return {slot: contents} of the pictures that Steam shows, or will show after a restart."""
        account, _, waiting = self.edited(app_id)
        folder, found = self.file(account).with_name("grid"), {}
        for slot in pictures.SLOT:
            if waiting and slot in waiting["no_art"]:
                continue
            places = [self._art(waiting, slot)] if waiting and slot in waiting["art"] \
                else self._pictures(folder, app_id, slot)
            if places and _contents(places[0]):
                found[slot] = _contents(places[0])
        return found

    def has_own_picture(self, account, app_id, slot):
        """True if Steam has exactly the picture of a game that the app put there, so not one that the user chose."""
        there = self._pictures(self.file(account).with_name("grid"), app_id, slot)
        # The second one is there while a change waits, or after an interrupted one.
        ours = [_contents(self._art({"app_id": app_id, "edit": edit}, slot)) for edit in (False, True)]
        return len(there) == 1 and _contents(there[0]) in [data for data in ours if data]

    def _leave_chosen_pictures(self, record):
        """The user may have chosen a picture for the app itself while a new one waited. Then that one stays."""
        for game in record["games"]:
            if game.get("app") and game.get("edit"):
                game["art"] = [slot for slot in game["art"] if self.has_own_picture(
                    record["account"], game["app_id"], slot)]

    def _keep_edited_art(self, game):
        """Once an edit is done, the app's own copies of the pictures of a game follow."""
        folder, edited = self.art_folder / str(int(game["app_id"])), self._art(game, "cover").parent
        if folder.is_dir():  # only for a game that the app has put into Steam
            for slot in game["art"]:
                data = _contents(self._art(game, slot))
                if data:
                    _replace(folder / (slot + ".png"), data)
            for slot in game["no_art"]:
                (folder / (slot + ".png")).unlink(missing_ok=True)
        shutil.rmtree(edited, ignore_errors=True)

    # ------------------------------------------------------------ what else can be asked for

    def new_id(self):
        """Make up an ID that no game and no prefix on this device has."""
        library = steam.scan(self.root, self.windows)
        taken = {game.app_id for game in library.games} | {g["app_id"] for g in self.read()["games"]}
        for folder in library.folders:
            taken |= {int(place.name) for place in (folder / "steamapps" / "compatdata").glob("*")
                      if place.name.isdecimal()}
        return shortcuts.new_id(taken)

    def drop(self, app_id):
        """Forget a game that waits."""
        record = self.read()
        game = next((g for g in record["games"] if g["app_id"] == app_id), None)
        self._write(record, games=[g for g in record["games"] if g["app_id"] != app_id], message="")
        if game and (game.get("edit") or not game.get("was")):  # else the game stays in Steam with them
            shutil.rmtree(self._art(game, "cover").parent, ignore_errors=True)  # the app's own copies

    def _art(self, game, slot):
        folder = ("edit-%d" if game.get("edit") else "%d") % game["app_id"]
        return self.art_folder / folder / (pictures.SLOT[slot].key + ".png")

    def ask(self, restore=""):
        """The user wants Steam to be restarted now. restore: to put this backup back."""
        record = self.read()
        if restore:
            self.backup(restore)  # it has to be there
        elif not record["games"]:
            return
        else:
            for game in record["games"]:
                game.pop("held", None)
        self._write(record, now=True, at=time.time(), restore=restore, message="")

    def seen(self):
        """The user has read how the last change ended."""
        self._write(self.read(), message="")

    def steps(self):
        """Say in words what would be done. Nothing, if nothing waits."""
        record = self.read()
        if not record["restore"] and not record["games"]:
            return []
        what = [say("steam_changes.put_back_the_list_of_games_from", time=self.backup(record["restore"])["when"])] \
            if record["restore"] else [todo for todo, _ in _what(record["games"], self.windows)]
        save = [say("steam_changes.back_up_steams_list_of_games")] + [say("steam_changes.back_up_its_file_with_the_launch")] * (
            not record["restore"] and any(game.get("switch") for game in record["games"]))
        if not record["now"]:
            return [say("steam_changes.wait_until_steam_is_closed"), *save, *what]
        return [say("common.close_steam"), *save, *what, say("common.start_steam_again")]

    def has_work(self):
        """True if something can be done now. Cheap if nothing waits."""
        if not self.path.exists():
            return False
        record = self.read()
        return bool(record["now"] or record["step"] or record["new"]
                    or self._ready(record) and not self.client.is_open())

    def adopted(self):
        """The new games are noted down."""
        self._write(self.read(), new=[], no_sync=[])

    def work_and_adopt(self, game_list, settings):
        """Like work(), and put the new games on the app's list if their saves should sync.
        Returns how it went."""
        self.work()
        record = self.read()
        if record["new"]:
            games = self.scan().games
            new = [game for game in games if game.app_id in record["new"]]
            wanted = [game for game in new if game.app_id not in record["no_sync"]]
            game_list.add(wanted, games)
            for game in new:  # the user was asked about the saves already
                settings.choose(game, LINK if game in wanted else IGNORE)
            self.adopted()
        return record["message"]

    @staticmethod
    def _ready(record):
        return [game for game in record["games"] if not game.get("held")]

    # ------------------------------------------------------------ backups

    def _back_up(self, account, data, config=None):
        """config: the contents of localconfig.vdf, if that changes too"""
        now = time.time()  # with its fraction, so that backups of one second stay in order
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + "-%06d" % (now % 1 * 1000000)
        folder = self.backups_folder / stamp
        folder.mkdir(parents=True)
        with open(folder / "shortcuts.vdf", "xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if _contents(folder / "shortcuts.vdf") != data:
            raise LinkError(say("steam_changes.the_backup_of_steams_list_is_not"))
        if config is not None:
            _replace(folder / "localconfig.vdf", config)
            if _contents(folder / "localconfig.vdf") != config:
                raise LinkError(say("steam_changes.the_backup_of_the_launch_options_is"))
            for old in sorted(self.backups_folder.glob("*/localconfig.vdf"), reverse=True)[CONFIGS:]:
                old.unlink()
        write_json(folder / "about.json", {"account": account})  # last: it makes the backup count
        return stamp

    def backup(self, stamp):
        """Return one backup: its account, when it was made, its contents and its games."""
        if not re.fullmatch("[0-9]{8}-[0-9]{6}-[0-9]{6}", stamp):
            raise LinkError(say("steam_changes.this_backup_was_not_found"))
        folder = self.backups_folder / stamp
        try:
            account = json.loads((folder / "about.json").read_text(encoding="utf-8"))["account"]
            data = (folder / "shortcuts.vdf").read_bytes() or shortcuts.EMPTY
            names = shortcuts.names(data)
        except (OSError, ValueError, KeyError, TypeError):
            raise LinkError(say("steam_changes.this_backup_was_not_found_or_is")) from None
        when = formats.full(time.mktime(time.strptime(stamp[:15], "%Y%m%d-%H%M%S")))
        return {"id": stamp, "account": account, "when": when, "data": data, "names": names}

    def backups(self):
        """Return all good backups, newest first."""
        found = []
        for place in sorted(self.backups_folder.glob("*"), reverse=True):
            try:
                found.append(self.backup(place.name))
            except LinkError:
                continue
        return found

    def lost_by_restoring(self, stamp):
        """Return the names of the games that are in Steam now, but not in the backup."""
        backup = self.backup(stamp)
        now = shortcuts.names(_contents(self.file(backup["account"])) or shortcuts.EMPTY)
        return [name for name in now if name not in backup["names"]]

    # ------------------------------------------------------------ the change itself

    def _beside(self, game):
        """Return what japanese.prepare needs to create the files beside the exe, or None if it needs none."""
        if not game.get("leproc"):
            return None
        if game.get("switch"):
            return game["exe"], game["leproc"], game.get("script", False)
        exe = launch.resolve(game["exe"], game["start_in"], game["options"], self.windows).exe
        return exe, game["leproc"], True

    def _planned(self, record, start=None):
        """Return (file, its contents, new contents, games that will be in it, games that can't, None or
        the same first three things for localconfig.vdf).

        start: the contents of both files to begin with, instead of what is there now
        """
        if record["restore"]:
            backup = self.backup(record["restore"])
            path = self.file(backup["account"])
            return path, _contents(path), backup["data"], [], [], None
        path = self.file(record["account"])
        before = after = _contents(path) if start is None else start[0]
        fits, refused, config = [], [], None
        if any(game.get("switch") for game in self._ready(record)):
            place = self._config(record["account"])
            config = [place, *[_contents(place) if start is None else start[1]] * 2]
        for game in self._ready(record):
            try:
                beside = self._beside(game)
                if beside and japanese.plan(*beside):
                    japanese.check_writable(beside[0])
                if game.get("switch"):
                    config[2] = localconfig.change(config[2], game["app_id"], game["options"], game["was_options"])
                after = self._apply(after, game)
                fits.append(game)
            except (LinkError, ShortcutError, ConfigError) as error:
                refused.append((game, str(error)))
        return path, before, after, fits, refused, config

    def _plan_art(self, games, folder):
        """Return ([(file in Steam's folder, its new contents, or None if it goes away)], problems)."""
        wanted, problems = [], []
        for game in games:
            for slot in game.get("art", []):
                data = _contents(self._art(game, slot))
                if not data:
                    problems.append(say("steam_changes.the_of_is_missing", picture=pictures.SLOT[slot].in_text,
                                        game=game["name"]))
                    continue
                place = folder / ("%d%s.png" % (game["app_id"], pictures.SLOT[slot].ending))
                wanted += [(old, None) for old in self._pictures(folder, game["app_id"], slot)
                           if old != place]  # else Steam could go on showing the old one
                if _contents(place) != data:
                    wanted.append((place, data))
            for slot in game.get("no_art", []):
                wanted += [(old, None) for old in self._pictures(folder, game["app_id"], slot)]
        return wanted, problems

    def _put_art(self, wanted, stamp):
        """Change the pictures in Steam's folder. The old ones go to the backup first."""
        if not wanted:
            return
        kept = self.backups_folder / stamp / "grid"
        kept.mkdir(exist_ok=True)
        new = self._new_pictures(stamp)  # not empty if an interrupted change goes on
        complete = kept.with_name("new-pictures.json").is_file()
        for place, _ in wanted:
            if complete and (place.name in new or (kept / place.name).is_file()):
                continue  # it may be changed already
            there = _contents(place)
            if not there:
                new.append(place.name)
            else:
                (kept / place.name).write_bytes(there)
                if _contents(kept / place.name) != there:
                    raise LinkError(say("steam_changes.the_backup_of_a_picture_is_not"))
        write_json(kept.with_name("new-pictures.json"), new)
        checkpoint("art backed up")
        for place, data in wanted:
            place.parent.mkdir(exist_ok=True)
            if data is None:
                place.unlink()
            else:
                _replace(place, data)

    def _new_pictures(self, stamp):
        """Return the names of the pictures that were not there before a change."""
        try:
            return json.loads((self.backups_folder / stamp / "new-pictures.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []

    def _put_back(self, stamp):
        """Undo a change: the list, the launch options and the pictures. Steam has to be closed.

        If something can't be written, the rest is put back all the same, and then it fails.
        """
        backup, folder = self.backup(stamp), self.backups_folder / stamp
        path, failed = self.file(backup["account"]), None
        grid, wanted = path.with_name("grid"), []
        if (_contents(path) or shortcuts.EMPTY) != backup["data"]:
            wanted.append((path, backup["data"]))
        options = _contents(folder / "localconfig.vdf")
        if options:
            wanted.append((self._config(backup["account"]), options))
        if (folder / "new-pictures.json").is_file():  # else none was changed yet
            wanted += [(grid / name, None) for name in self._new_pictures(stamp)]
            wanted += [(grid / place.name, place.read_bytes()) for place in (folder / "grid").iterdir()]
        for place, data in wanted:
            try:
                if data is None:
                    place.unlink(missing_ok=True)
                elif _contents(place) != data:
                    _replace(place, data)
            except OSError as error:
                failed = failed or error
        if failed:
            raise failed

    def _first_backup(self, record):
        """Return the backup of an interrupted change, if that change can go on. Else an empty text.

        A new backup would hold the half-changed files. But if somebody else has changed them since, the
        old backup must not come back.
        """
        if record["step"] != WRITING or not record["backup"]:
            return ""
        try:
            backup = self.backup(record["backup"])
        except LinkError:
            return ""
        options = _contents(self.backups_folder / record["backup"] / "localconfig.vdf")
        path, before, after, _, _, config = self._planned(record, (backup["data"], options))
        if record["restore"]:
            before = backup["data"]
        if path != self.file(backup["account"]) or (_contents(path) or shortcuts.EMPTY) not in (before, after):
            return ""
        if config and not options:
            return ""  # the launch options were not a part of it
        if options and _contents(self._config(backup["account"])) not in (options, config and config[2]):
            return ""
        return record["backup"]

    def _put(self, path, before, after, fits, wanted, config, stamp):
        """Write everything that changes. Steam has to be closed, and the backup has to be there."""
        for game in fits:
            beside = self._beside(game)
            if beside:  # what Steam starts has to be there before Steam knows it
                japanese.prepare(*beside)
        checkpoint("prepared")
        self._put_art(wanted, stamp)
        checkpoint("art")
        if self.client.is_open():
            raise SteamOpened(say("steam_changes.steam_was_opened_in_the_meantime"))
        if after != before:
            _replace(path, after)
        checkpoint("list written")
        if config:
            _replace(config[0], config[2])
        checkpoint("written")
        if _contents(path) != after or config and _contents(config[0]) != config[2]:
            raise LinkError(say("steam_changes.steams_list_is_not_as_the_app"))
        if self.client.is_open():  # it may have read the old list just before
            raise SteamOpened(say("steam_changes.steam_was_opened_in_the_meantime"))

    def _take_back(self, record, error):
        """A step failed, so bring back what was there before."""
        text = say("steam_changes.something_went_wrong_in_the_middle_of", problem=error)
        if self.client.is_open():
            raise HalfDone(text) from None
        try:
            self._put_back(record["backup"])
        except (LinkError, OSError):
            raise HalfDone(text) from None
        self._write(record, backup="")

    def _change(self, record):
        """Change the file. Steam has to be closed. Returns what went wrong with single games."""
        if self.client.is_open():
            raise SteamOpened(say("steam_changes.steam_is_open"))
        self._leave_chosen_pictures(record)
        path, before, after, fits, refused, config = self._planned(record)
        if config and config[1] == config[2]:
            config = None  # nothing changes there
        wanted, problems = self._plan_art(fits, path.with_name("grid"))
        record["backup"] = self._first_backup(record)
        if after != before or wanted or config:
            stamp = record["backup"] or self._back_up(path.parent.parent.name, before, config and config[1])
            self._write(record, step=WRITING, backup=stamp)
            checkpoint("backed up")
            if self.client.is_open() or _contents(path) != before \
                    or config and _contents(config[0]) != config[1]:
                raise SteamOpened(say("steam_changes.steam_was_opened_in_the_meantime"))
            try:
                self._put(path, before, after, fits, wanted, config, stamp)
            except SteamOpened:
                raise
            except (LinkError, vdf.VdfError, OSError) as error:
                self._take_back(record, error)
                raise
        ids = {game["app_id"] for game in fits}
        for game, _ in refused:
            game["held"] = True
        self._write(record, step=STARTING, added=fits,
                    games=[game for game in record["games"] if game["app_id"] not in ids])
        checkpoint("changed")
        return problems + self._reasons(refused)

    @staticmethod
    def _reasons(refused):
        return [sentences(say("steam_changes.was_not_removed", game=game["name"]) if game.get("remove") else
                          say("steam_changes.was_not_changed", game=game["name"]) if game.get("was") else
                          say("steam_changes.was_not_added", game=game["name"]), str(why)) for game, why in refused]

    def _wait(self, done, seconds):
        end = time.monotonic() + seconds
        while not done():
            if time.monotonic() > end:
                return False
            time.sleep(LOOK)
        return True

    def _closes(self):
        """Wait until Steam is closed, and stays closed."""
        since, again = [None], [time.monotonic() + AGAIN]

        def closed():
            now = time.monotonic()
            if not self.client.is_open():
                since[0] = now if since[0] is None else since[0]
                return now - since[0] >= STEADY
            since[0] = None
            if now >= again[0] and not self.windows and not self.client.game_mode():
                again[0] = now + AGAIN  # in Game Mode the system has started a new one
                try:
                    if not self.client.busy():
                        self.client.close()
                except (LinkError, vdf.VdfError, OSError):
                    pass  # then it stays open
            return False

        return self._wait(closed, CLOSE_WAIT)

    def _comes_back(self):
        """Wait until Steam is open, and stays open."""
        since = [None]

        def settled():
            if not self.client.is_open():
                since[0] = None
                return False
            since[0] = since[0] or time.monotonic()
            return time.monotonic() - since[0] >= SETTLE

        return self._wait(settled, START_WAIT) or self.client.is_open()

    def _start(self, record):
        """Start Steam. If it does not come back, undo the change. Returns what went wrong."""
        if self.client.is_open() and not self._wait(lambda: not self.client.is_open(), SETTLE):
            return []  # it is open already, and a second one would get in its way
        self._try_to_start()
        if self._comes_back():
            return []
        problem = say("steam_changes.steam_did_not_start_again")
        if record["backup"]:
            self._put_back(record["backup"])
            self._hold(record, record["added"])
            self._write(record, added=[], backup="", restore="")
            checkpoint("put back")
            problem = sentences(problem, say("steam_changes.the_app_put_its_list_of_games"))
            self._try_to_start()
            if self._comes_back():
                return [sentences(problem, say("steam_changes.then_it_started"))]
        return [sentences(problem, say("steam_changes.please_start_it_yourself"))]

    def _try_to_start(self):
        try:
            self.client.start()
        except OSError:
            pass  # it is noticed by looking for it

    @staticmethod
    def _hold(record, games):
        known = {game["app_id"] for game in record["games"]}
        record["games"] += [game for game in games if game["app_id"] not in known]
        for game in record["games"]:
            game["held"] = True

    def _finish(self, record, problems):
        """Check what Steam made of the list, and write down how it went."""
        texts, added = list(problems), record["added"]
        if added:
            data = _contents(self.file(record["account"])) or shortcuts.EMPTY
            kept = [g for g in added if self._has_options(record["account"], g) if g.get("switch") or (
                shortcuts.find(data, g["app_id"]) is None if g.get("remove") else shortcuts.has(
                    data, _shortcut(g), self.windows, "was_name" in g, "was_sort" in g, "was_options" in g))]
            lost = [g for g in added if g not in kept]
            texts = [done for _, done in _what(kept, self.windows)] + texts
            if lost:
                self._hold(record, lost)
                back = [g for g in lost if g.get("remove")]
                if len(back) < len(lost):
                    texts.append(say("steam_changes.steam_did_not_keep",
                                     games=_names([g for g in lost if g not in back])))
                if back:
                    texts.append(say("steam_changes.steam_put_back", games=_names(back)))
            added = kept
        elif record["restore"] and record["step"] == STARTING:
            texts.insert(0, say("steam_changes.steams_list_of_games_is_back_as",
                                time=self.backup(record["restore"])["when"]))
        # A game that starts with its installer is not ready yet. Nothing looks after it until then.
        switches = dict(record["switches"])
        for game in added:
            if game.get("switch"):
                old = switches.pop(str(game["app_id"]), None)
                if game["exe"]:
                    old = old if old and old["account"] == record["account"] else {"before": game["was_options"]}
                    switches[str(game["app_id"])] = {
                        "name": game["name"], "account": record["account"], "exe": game["exe"],
                        "japanese": game["japanese"], "script": game.get("script", False),
                        "older": game.get("older", False),
                        "options": game["options"], "before": old["before"]}
        added = [game for game in added if not game.get("switch")]
        edits = [game for game in added if game.get("edit")]  # the app knows these games already
        gone = {game["app_id"] for game in added if game.get("remove")}
        added = [game for game in added if not any(game.get(key) for key in ("edit", "remove", "app"))]
        parts = self._settled(record, [game for game in added if not game.get("installer")])
        parts["mine"] = [n for n in record["mine"] if n not in gone] + [
            game["app_id"] for game in added if game["app_id"] not in record["mine"]]
        parts["installers"] = [entry for entry in parts["installers"] if entry["app_id"] not in gone]
        known = {entry["app_id"] for entry in parts["installers"]}
        parts["installers"] += [
            dict({key: game[key] for key in _FIELDS}, account=record["account"],
                 sync=game.get("sync", True), leproc=game.get("leproc", ""), closed=False)
            for game in added if game.get("installer") and game["app_id"] not in known]
        self._write(record, now=False, restore="", step="", at=0, added=[], backup="", switches=switches,
                    message=sentences(*texts), **parts)
        for game in edits:
            self._keep_edited_art(game)
        for number in gone:  # the app's own copies of its pictures
            shutil.rmtree(self.art_folder / str(int(number)), ignore_errors=True)

    def _has_options(self, account, game):
        """True if the launch options of a switcheroo are in Steam's file. True for all other games too."""
        try:
            return not game.get("switch") or game["options"] == localconfig.options(
                _contents(self._config(account)), game["app_id"])
        except ConfigError:
            return False

    @staticmethod
    def _unchanged(record):
        """Nothing is wrong with the change, but it was not the time for it."""
        return say("steam_changes.nothing_was_changed_try_it_again_later") if record["restore"] \
            else say("steam_changes.nothing_was_changed_the_new_games_wait") \
            if not any(game.get("was") for game in record["games"]) \
            else say("steam_changes.nothing_was_changed_it_is_done_once")

    # ------------------------------------------------------------ what the helper calls

    def work(self):
        """Do what can be done now. The caller holds the lock for changes.

        How it went is in the message of the record, and the games to note down are in "new".
        """
        record = self.read()
        if record["step"]:
            self._recover(record)
        elif record["now"]:
            self._restart(record)
        elif self._ready(record) and not self.client.is_open():
            self._finish(record, self._try(record))

    def _try(self, record):
        """Change the file, and put what goes wrong into words."""
        try:
            return self._change(record)
        except SteamOpened as error:
            return [sentences(str(error), self._unchanged(record))]
        except HalfDone as error:
            self._hold(record, [])
            return [str(error)]
        except (LinkError, ShortcutError, vdf.VdfError, OSError) as error:
            self._hold(record, [])
            return [say("steam_changes.steams_list_of_games_was_not_changed", problem=error)]

    def _restart(self, record):
        if not 0 <= time.time() - record["at"] < FRESH:  # nobody was there to do it at that time
            return self._finish(record, [sentences(say("steam_changes.steam_was_not_restarted_in_time"),
                                                   self._unchanged(record))])
        if not self.client.is_open():
            record["at"] = 0  # so it is not started either
            return self._finish(record, self._try(record))
        try:
            refused = self._planned(record)[4]  # find problems before Steam is closed
            if refused and len(refused) == len(self._ready(record)):
                raise LinkError(refused[0][1] if len(refused) == 1 else sentences(*self._reasons(refused)))
            busy = self.client.busy() or self.client.hold()
        except (LinkError, ShortcutError, vdf.VdfError, OSError) as error:
            self._hold(record, [])
            return self._finish(record, [say("steam_changes.steam_was_not_closed_and_nothing_was", problem=error)])
        if busy:
            return self._finish(record, [sentences(str(busy), say("steam_changes.so_steam_was_not_closed"),
                                                   self._unchanged(record))])
        try:
            self._close_and_start(record)
        finally:
            self.client.release()

    def _close_and_start(self, record):
        # From here on an interruption can't lead to a second restart.
        self._write(record, now=False, step=CLOSING, at=time.time())
        checkpoint("closing")
        try:
            self.client.close()
        except OSError:
            pass  # then it stays open
        if not self._closes():
            return self._finish(record, [sentences(say("steam_changes.steam_did_not_close"), self._unchanged(record)
                                                   if record["restore"]
                                                   else say("steam_changes.nothing_was_changed_close_steam_yourself"))])
        checkpoint("closed")
        problems = self._try(record)
        checkpoint("starting")
        return self._finish(record, problems + self._start(record))

    def _recover(self, record):
        """Finish a change that was interrupted. The file is either the old or the new one."""
        problems, fresh = [], 0 <= time.time() - record["at"] < FRESH
        if record["step"] != STARTING and not self.client.is_open():
            problems = self._try(record)
        if record["at"] and fresh and not self.client.is_open():
            problems += self._start(record)
        self.client.release()
        return self._finish(record, problems)
