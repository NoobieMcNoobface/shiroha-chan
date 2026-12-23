"""Shared notes: what each device tells the other one about its linked games.

Every device writes only its own file inside the synced folder and reads the others, so
the notes can never conflict. Notes from another device are not trusted: names
that could lead outside the expected folders are ignored.
"""

import json
import os
import re
import sys
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Optional

from . import __version__, saves
from .linking import DONE, WAITING_FOLDER, folder_name, game_of, has_saves, plain
from .settings import write_json
from .text import listing, place_name, say

NOTES_FOLDER = "Shiroha-chan notes"
FORMAT = 1
LIST_KEYS = ("title", "steam_id", "exe", "on", "at")  # of one change of the game list
UNSYNCED_KEYS = ("saves_in", "file", "on", "at", "keep")  # of one choice in unsynced.py
_HERE_KEYS = ("saves_in", "file", "at", "done", "version", "digest", "size", "when")


_APP = re.compile("[0-9]{1,4}([.][0-9]{1,4}){2}")
ELSEWHERE = "other folder"  # a place that another device can't work out, so the user chooses it


def _note_path(vnsaves, device_id):
    return Path(vnsaves) / NOTES_FOLDER / (device_id + ".json")


def describe_place(game, source, windows=None, user_folders=None):
    """Say where a save folder is in a way that makes sense on both devices."""
    source = Path(source)
    fitting = [p for p in saves.places(game, windows, user_folders) if p.path in source.parents]
    if not fitting:
        return None
    place = max(fitting, key=lambda p: len(p.path.parts))
    label = "game folder" if place.label == "VirtualStore" else place.label
    return {"place": label, "inside": source.relative_to(place.path).as_posix()}



def shown_place(where):
    """What people see of a place. where: from describe_place, maybe of another device"""
    return say("notes.text", folder=place_name(where["place"]), inside=where["inside"])


def game_folders(vnsaves):
    """Return the folders of games in the synced folder."""
    return [path for path in sorted(Path(vnsaves).iterdir())
            if path.is_dir() and not path.name.startswith(".") and path.name != NOTES_FOLDER]


def entries_in(vnsaves, journal):
    """Return the links that lead into this synced folder."""
    vnsaves = Path(vnsaves).absolute()
    return [e for e in journal.active_links() if Path(e["target"]).parent == vnsaves]


def make_note(device, entries, games, windows=None, user_folders=None, attention=(),
              answers=None, listed=(), unsynced=((), ()), left=False, have=(), shared=()):
    """Build this device's note from the links that the app made here."""
    linked = []
    for entry in entries:
        game = game_of(entry, games)
        if game is None:
            continue
        # Where the saves are stays as it was, even if the game has got an exe in another folder.
        where = entry.get("where") or describe_place(game, entry["source"], windows, user_folders) \
            or {"place": ELSEWHERE, "inside": Path(entry["source"]).name}
        title = entry.get("linked_as") or game.name
        now = {"name": game.name} if title != game.name else {}
        # Only an ID, so that the other devices find their own folder for the same saves.
        old = {"old_folder": entry["old_folder"]} if entry.get("old_folder") else {}
        linked.append(dict(
            where, **old, **now, title=title, steam_id=game.app_id if game.from_steam else None,
            exe=game.exe.name if game.exe else None, saves_in=Path(entry["target"]).name,
            linked=entry["stamp"]))
    windows = sys.platform == "win32" if windows is None else windows
    # Links to the folder that Steam Cloud syncs, see cloudsaves. Only which game, and where its saves are.
    cloud = [dict(entry.get("where") or {"place": ELSEWHERE, "inside": Path(entry["source"]).name},
                  steam_id=entry["app_id"]) for entry in shared]
    return {"format": FORMAT, "device": dict(device, system="Windows" if windows else "SteamOS", app=__version__),
            "written": int(time.time()), "games": linked, "list": list(listed), "left": bool(left),
            "cloud": cloud,
            "have": sorted(have),  # the games on the list that are in Steam here, linked or not
            "unsynced": list(unsynced[0]), "unsynced_here": list(unsynced[1]),
            "attention": [{"game": item.game, "text": item.text, "kind": item.kind,
                           "asked": item.asked, "options": [list(o) for o in item.options],
                           "files": [[title, [list(line) for line in lines]]
                                     for title, lines in item.files]}
                          for item in attention],
            "answers": [{"for": given["for"], "key": key, "option": given["option"]}
                        for key, given in sorted((answers or {}).items())]}


def publish(vnsaves, note, sent=None):
    """Write this device's own note, if it changed. Then also call sent. The draft is not synced."""
    vnsaves = Path(vnsaves)
    draft = vnsaves.resolve().parent / WAITING_FOLDER / (note["device"]["id"] + ".draft")
    path = _note_path(vnsaves, note["device"]["id"])
    try:
        old = json.loads(path.read_text(encoding="utf-8"))
        if dict(old, written=None) == dict(note, written=None):
            return path
    except (OSError, ValueError, TypeError):
        pass
    write_json(path, note, draft)
    if sent:
        sent()
    return path


def signature(vnsaves, own_id):
    """Differs once a note of another device has changed, or it sent a build. Cheap enough for every second."""
    try:
        with os.scandir(Path(vnsaves) / NOTES_FOLDER) as listing:
            return sorted((entry.name, entry.stat().st_mtime_ns, entry.stat().st_size)
                          for entry in listing if entry.name.endswith((".json", ".pyz"))
                          and entry.name != "%s.json" % own_id)
    except OSError:
        return []


# What a note can cause that is damaged or that another program wrote. One such note must not stop the app.
_ODD = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError)


def _plain_text(text):
    """Accept only short, plain texts from another device."""
    return isinstance(text, str) and text.isprintable() and 0 < len(text) <= 500


def _readable(item):
    return isinstance(item, dict) and all(_plain_text(item.get(key)) for key in ("game", "text"))


def _is_id(text):
    return isinstance(text, str) and re.fullmatch("[0-9a-z-]{1,40}", text) is not None


def options_of(item):
    """Return the choices of another device's question, or none if they look wrong."""
    options = item.get("options")
    if not isinstance(options, list) or len(options) > 12 or not all(
            isinstance(o, list) and len(o) == 2 and _is_id(o[0]) and _plain_text(o[1])
            for o in options):
        return ()
    return tuple((name, text) for name, text in options)


def files_of(item):
    """Return the sets of saves to compare, or none if they look wrong."""
    files = item.get("files")
    if not isinstance(files, list) or len(files) != 2 or not all(
            isinstance(part, list) and len(part) == 2 and _plain_text(part[0])
            and isinstance(part[1], list) and len(part[1]) <= 250 and all(
                isinstance(line, list) and len(line) == 2 and _plain_text(line[0])
                and (line[1] == "" or _plain_text(line[1])) for line in part[1]) for part in files):
        return ()
    return tuple((title, tuple((name, when) for name, when in lines)) for title, lines in files)


def _answers_of(note):
    answers = note.get("answers")
    return [answer for answer in (answers if isinstance(answers, list) else [])
            if isinstance(answer, dict) and all(_is_id(answer.get(k)) for k in ("for", "key", "option"))]


def is_listed(entry):
    """Accept only a change of the game list that looks right."""
    return isinstance(entry, dict) and _plain_text(entry.get("title")) \
        and (entry.get("steam_id") is None or type(entry["steam_id"]) is int and entry["steam_id"] > 0) \
        and (entry.get("exe") is None or _plain_text(entry["exe"])) \
        and isinstance(entry.get("on"), bool) \
        and type(entry.get("at")) is int and 0 < entry["at"] < 1 << 50


def _list_of(note):
    values = note.get("list")
    return [{key: entry.get(key) for key in LIST_KEYS}
            for entry in (values[:5000] if isinstance(values, list) else []) if is_listed(entry)]


def _is_time(value):
    return type(value) is int and 0 <= value < 1 << 50


def _names_a_file(entry):
    """Accept only a file inside the folder of one game in the synced folder."""
    if not isinstance(entry, dict) or not _is_time(entry.get("at")) or not entry["at"]:
        return False
    folder, file = entry.get("saves_in"), entry.get("file")
    if not _plain_text(folder) or not _plain_text(file) \
            or re.search(r'[<>:"\\|?*]', folder + file) or "/" in folder:
        return False
    if folder.startswith(".") or folder.casefold() == NOTES_FOLDER.casefold():
        return False
    return all(part and part == part.strip() and not part.endswith(".")
               and not part.lower().startswith((".st", ".syncthing.", "~syncthing~"))
               for part in [folder] + file.split("/"))


def is_unsynced(entry):
    """Accept only a choice that looks right: leave out this file, or sync it again."""
    return _names_a_file(entry) and isinstance(entry.get("on"), bool) \
        and (entry.get("keep") == "" or _is_id(entry.get("keep")))


def _is_unsynced_here(entry):
    """The same for what a device did about a choice."""
    return _names_a_file(entry) and isinstance(entry.get("done"), bool) \
        and isinstance(entry.get("digest"), str) \
        and re.fullmatch("([0-9a-f]{64})?", entry["digest"]) is not None \
        and _is_time(entry.get("size")) and _is_time(entry.get("when")) \
        and isinstance(entry.get("version"), list) and len(entry["version"]) <= 100 and all(
            isinstance(v, str) and re.fullmatch("[A-Z2-7]{7}:[0-9]{1,19}", v)
            for v in entry["version"])


def _accepted(note, key, accept, keys):
    values = note.get(key)
    return [{k: entry[k] for k in keys}
            for entry in (values[:5000] if isinstance(values, list) else []) if accept(entry)]


def _safe(entry):
    """Accept only a note entry that stays inside the folders it talks about."""
    if not isinstance(entry, dict):
        return False
    name, inside = entry.get("saves_in"), entry.get("inside")
    if not all(isinstance(entry.get(k), str) and entry[k] for k in ("title", "place", "inside",
                                                                   "saves_in")):
        return False
    number = entry.get("steam_id")
    if not (number is None or type(number) is int and number > 0) \
            or not (entry.get("exe") is None or isinstance(entry["exe"], str)):
        return False
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.startswith(".") \
            or name.casefold() == NOTES_FOLDER.casefold():
        return False
    parts = inside.split("/")
    return not (re.search(r'[<>:"\\|?*\x00-\x1f]', inside) or PurePosixPath(inside).is_absolute()
                or any(part in ("", ".", "..") for part in parts))


def _is_shared(entry):
    return isinstance(entry, dict) and type(entry.get("steam_id")) is int \
        and _safe(dict(entry, title="x", saves_in="x"))


def newer(vnsaves, own_id):
    """The names of the devices whose notes this version of the app can't read, because they have a newer one."""
    found = set()
    for path in (Path(vnsaves) / NOTES_FOLDER).glob("*.json"):
        if path.stem == own_id or ".sync-conflict-" in path.name:
            continue
        try:
            note = json.loads(path.read_text(encoding="utf-8"))
            if type(note["format"]) is int and note["format"] > FORMAT:
                device = note.get("device")
                name = device.get("name") if isinstance(device, dict) else None
                found.add(name if _plain_text(name) else "")
        except _ODD:
            continue
    return sorted(found)


def read_others(vnsaves, own_id):
    """Return the notes of the other devices."""
    found = []
    for path in sorted((Path(vnsaves) / NOTES_FOLDER).glob("*.json")):
        if path.stem == own_id or ".sync-conflict-" in path.name:
            continue
        try:
            note = json.loads(path.read_text(encoding="utf-8"))
            if note["format"] != FORMAT:
                continue
            games = [entry for entry in note["games"] if _safe(entry)]
            waiting = [item for item in note.get("attention", []) if _readable(item)]
            keeps, app = note["device"].get("keeps_versions"), note["device"].get("app")
            found.append({"id": path.stem, "answers": _answers_of(note), "list": _list_of(note),
                          "unsynced": _accepted(note, "unsynced", is_unsynced, UNSYNCED_KEYS),
                          "unsynced_here": _accepted(note, "unsynced_here", _is_unsynced_here,
                                                     _HERE_KEYS),
                          "device": str(note["device"]["name"]), "games": games,
                          "attention": waiting, "syncthing": str(note["device"].get("syncthing")),
                          "keeps_versions": keeps if isinstance(keeps, bool) else None,
                          "left": note.get("left") is True, "system": str(note["device"].get("system")),
                          # The version of the app. Those before 0.2.0 don't tell it.
                          "app": app if isinstance(app, str) and _APP.fullmatch(app) else "",
                          "cloud": _accepted(note, "cloud", _is_shared, ("steam_id", "place", "inside")),
                          "have": [key for key in (note.get("have") or [])[:5000]
                                   if isinstance(key, str) and 0 < len(key) <= 600]})
        except _ODD:
            continue
    return found


# ---------------------------------------------------------------- matching


def follow(journal, games, own=(), write=True):
    """Write down for each link which entry in Steam it belongs to, how that is called now, and where
    the saves are. So a game can get another name or exe. Returns True if there was something to do.

    own: this device's entries of the game list. They know the ID of a game that was renamed before.
    """
    journal.know(games)
    stored = {entry["id"]: entry for entry in journal.entries(as_stored=True)}
    by_id, changed = {game.app_id: game for game in games if game.folder}, False
    for entry in journal.active_links():
        game = by_id.get(entry.get("app_id"))
        if "app_id" not in entry:
            fits = [g for g in by_id.values() if g.name == entry["game"]] or [
                by_id[e["app_id"]] for e in own if e["title"] == entry["game"] and e.get("app_id") in by_id]
            if len(fits) != 1:
                continue  # not clear, or not in Steam right now
            game = fits[0]
            entry["app_id"] = game.app_id
            if game.name != entry["game"]:
                entry.update(game=game.name, linked_as=entry["game"])
        if game and "where" not in entry:
            where = describe_place(game, entry["source"])
            entry.update({"where": where} if where else {})
        if entry != stored[entry["id"]]:
            changed = True
            if write:
                journal.write(entry)
    return changed


def match(entry, games, noted=(), known=None):
    """Find the same game on this device. Returns (game, how), or (None, why not).

    known: {plain title: game} for games that had this title on this device before
    """
    if entry.get("steam_id"):
        fits = [g for g in games if g.from_steam and g.app_id == entry["steam_id"]]
        return (fits[0], say("notes.steam_id")) if fits else (None, say("notes.not_installed_here"))
    own = [g for g in games if not g.from_steam and g.folder]
    titles = [saves.title(title) for title in (entry["title"], entry.get("name"))
              if isinstance(title, str) and title]
    for title in titles:
        fits = [g for g in own if saves.title(g.name) == title]
        if not fits and title in (known or {}):
            fits = [known[title]]
        if fits:
            break
    if len(fits) == 1:
        return fits[0], say("notes.name")
    if fits:
        return None, say("notes.several_games_here_have_this_name")
    exe = (entry.get("exe") or "").casefold()
    if exe and saves.plain(Path(exe).stem) not in saves.COMMON_WORDS:
        fits = [g for g in own if g.exe and g.exe.name.casefold() == exe]
        # Only if one title starts it, so that every device decides alike.
        same_exe = {saves.title(e.get("title") or "") for e in noted if (e.get("exe") or "").casefold() == exe}
        if len(fits) == 1 and len(same_exe) <= 1:
            return fits[0], say("notes.exe_name")
    return None, say("notes.no_game_here_has_this_name")


def _real_child(folder, name):
    """Find a folder by name, ignoring capitals and the form of Japanese letters."""
    def same(text):
        return unicodedata.normalize("NFC", text).casefold()

    if os.path.lexists(folder / name):
        return folder / name
    try:
        fits = [entry for entry in os.listdir(folder) if same(entry) == same(name)]
    except OSError:
        fits = []
    return folder / (fits[0] if len(fits) == 1 else name)


def local_folder(entry, game, windows=None, user_folders=None):
    """Turn the other device's place into a path here, or None if it can't be."""
    top = next((p.path for p in saves.places(game, windows, user_folders)
                if p.label == entry["place"]), None)
    if top is None:
        return None
    path = top
    for part in entry["inside"].split("/"):
        path = _real_child(path, part)
    return path


@dataclass
class Offer:
    device: str
    title: str
    target: Path  # in the synced folder
    entry: dict  # from the other device's note
    game: object = None
    source: Optional[Path] = None  # the save folder on this device
    how: str = ""
    problem: str = ""
    old: object = None  # migrate.Old, if this device syncs these saves with an older folder
    before: bool = False  # no other device shares them: they are from when they were entrusted here before
    record: Optional[dict] = None  # the link that they had then, if this device still knows it


def offers(vnsaves, own_id, games, windows=None, user_folders=None, known=None):
    """List what the other devices share, and where it would go here. known: see match"""
    found = []
    notes = read_others(vnsaves, own_id)
    noted = [entry for note in notes for entry in note["games"]]
    for note in notes:
        for entry in note["games"]:
            offer = Offer(note["device"], entry["title"], Path(vnsaves) / entry["saves_in"], entry)
            offer.game, offer.how = match(entry, games, noted, known)
            if offer.game is None:
                offer.problem, offer.how = offer.how, ""
            else:
                offer.source = local_folder(entry, offer.game, windows, user_folders)
                if entry["place"] == ELSEWHERE:
                    offer.problem = say("notes.choose_its_save_folder_on_this_device", device=note["device"])
                elif offer.source is None:
                    offer.problem = say("notes.its_is_not_there_yet_start_the", folder=place_name(entry["place"]))
            found.append(offer)
    known = {id(o.game) for o in found if o.source}  # another device told where it is
    return [o for o in found if o.entry["place"] != ELSEWHERE or id(o.game) not in known]


def left_behind(vnsaves, own_id, game, games, journal, left_out=lambda folder: ()):
    """Return an Offer for the saves of this game that stayed in the synced folder, or None.

    They stay there when the user stops entrusting them, or uninstalls the app. This device's records say which
    folder it was. If they are gone too, only the name of the folder can tell.
    left_out: tells which files in a folder each device keeps for itself
    """
    vnsaves, last = Path(vnsaves), {}
    if newer(vnsaves, own_id):
        return None  # that device may use the folder, and this version can't read what it says
    for entry in journal.entries():
        if entry["state"] == DONE and entry["kind"] in ("link", "accept"):
            last[plain(Path(entry["target"]).name)] = entry  # by name, because the synced folder can be moved
    owners = {name: getattr(game_of(entry, games), "app_id", None) for name, entry in last.items()}
    mine = sorted((last[name] for name, owner in owners.items() if owner == game.app_id),
                  key=lambda entry: entry["id"], reverse=True)
    found = [(vnsaves / Path(entry["target"]).name, entry) for entry in mine]
    if owners.get(plain(folder_name(game.name))) is None:  # else it is known whose it is
        found.append((_real_child(vnsaves, folder_name(game.name)), None))
    used = {plain(entry["saves_in"]) for note in read_others(vnsaves, own_id) for entry in note["games"]}
    used |= {plain(Path(entry["target"]).name) for entry in journal.active_links()}
    for target, entry in found:
        if plain(target.name) not in used and target.is_dir() and has_saves(target, left_out(target.name)):
            return Offer("", game.name, target, {}, game, Path(entry["source"]) if entry else None,
                         before=True, record=entry)
    return None
