"""Find out if a game uses Steam Cloud. Reading only.

Steam keeps a catalogue with facts about each game in its appcache folder. Up to
layout 41 it is one file, appinfo.vdf. Since layout 42 it is 256 small files, in
the folder appinfo. Both are described at github.com/SteamDatabase/SteamAppInfo.

If anything is not as expected, the answer is "can't tell", never "no". The
catalogue also holds access tokens for game data. They are skipped.
"""

import hashlib
import os
import struct
import sys
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Tuple

from . import vdf
from .text import commas, count, place_name, say, sentences, with_more
from .vdf import VdfError

MARKER = "steam_autocloud.vdf"  # Steam puts this into folders that it syncs by itself
_ONE_FILE, _SHARDS = 0x07564429, 0x0756442A  # the first bytes of layouts 41 and 42
_LARGEST = 64 << 20  # no game has this much data, so the file must be damaged
_NO_INFO = 1  # Steam knows the game, but has no facts about it
_IN_STORE = "category_23"  # the store page lists Steam Cloud
_ROOTS = {
    "gameinstall": "game folder", "winmydocuments": "Documents", "winsavedgames": "Saved Games",
    "winappdataroaming": "AppData Roaming", "winappdatalocal": "AppData Local",
    "winappdatalocallow": "AppData LocalLow",
}
_cache = {}


@dataclass(frozen=True)
class Cloud:
    uses: Optional[bool]  # None: can't tell
    synced: Tuple[str, ...] = ()  # what Steam syncs on this kind of device, if the catalogue says so
    problem: str = ""  # why the app can't tell
    rules: tuple = field(default=(), compare=False)  # the same as synced: (root, path, pattern, deep)


def _take(handle, size):
    data = handle.read(size)
    if len(data) != size:
        raise VdfError(say("steam_cloud.the_file_ends_too_early"))
    return data


def _parse(blob, digest, strings):
    if hashlib.sha1(blob).digest() != digest:
        raise VdfError(say("steam_cloud.the_data_is_damaged"))
    return vdf.parse_binary(blob, strings)


def _texts(data):
    return [text.decode("utf-8", "replace") for text in data.split(b"\0")[:-1]]


def _index(handle, path):
    """Return ({game: (position, size)}, texts) of layout 41. Remembered, as it takes long."""
    now = os.fstat(handle.fileno())
    key = (str(path), now.st_mtime_ns, now.st_size, None)
    if key in _cache:
        return _cache[key]
    magic, _, table = struct.unpack("<IIq", _take(handle, 16))
    if magic != _ONE_FILE:
        raise VdfError(say("steam_cloud.its_layout_is_not_known"))
    places = {}
    while True:
        found, = struct.unpack("<I", _take(handle, 4))
        if not found:
            break
        size, = struct.unpack("<I", _take(handle, 4))
        places.setdefault(found, (handle.tell(), size))
        handle.seek(size, os.SEEK_CUR)
    handle.seek(table)
    count, = struct.unpack("<I", _take(handle, 4))
    strings = _texts(handle.read())
    if len(strings) < count:
        raise VdfError(say("steam_cloud.the_file_ends_too_early"))
    _cache[key] = places, strings[:count]
    return _cache[key]


def _read_one_file(path, app_id):
    """Return the facts about one game, or None. Layout 41."""
    with open(path, "rb") as handle:
        places, strings = _index(handle, path)
        if app_id not in places:
            return None
        position, size = places[app_id]
        handle.seek(position)
        if not 60 < size < _LARGEST:
            raise VdfError(say("steam_cloud.the_data_is_damaged"))
        state, _, _, _, _, digest = struct.unpack("<II8s20sI20s", _take(handle, 60))
        blob = _take(handle, size - 60)
        if state == _NO_INFO:
            return None
    return _parse(blob, digest, strings)


def _shard(app_id):
    """Return the number of the small file that holds a game."""
    h = app_id
    h ^= h >> 16
    h = h * 0x85EBCA6B & 0xFFFFFFFF
    h ^= h >> 13
    h = h * 0xC2B2AE35 & 0xFFFFFFFF
    h ^= h >> 16
    return h & 0xFF


def _read_shard(path, app_id):
    """Return the facts about one game, or None. Layout 42."""
    with open(path, "rb") as handle:
        header = _take(handle, 44)
        (magic, _, number, shards, games, index_size, count, table_size, _, index_crc,
         header_crc) = struct.unpack("<11I", header)
        if magic != _SHARDS or shards != 256:
            raise VdfError(say("steam_cloud.its_layout_is_not_known"))
        if zlib.crc32(header[:40]) != header_crc or number != _shard(app_id) \
                or index_size + table_size > _LARGEST:
            raise VdfError(say("steam_cloud.the_data_is_damaged"))
        tables = _take(handle, index_size + table_size)
        if zlib.crc32(tables) != index_crc:
            raise VdfError(say("steam_cloud.the_data_is_damaged"))
        position = 0
        for _ in range(games):
            found, offset, size, rest = struct.unpack_from("<4I", tables, position)
            if found == app_id:
                break
            position += 16 + rest
        else:
            return None
        if tables[position + 32]:  # after the change number, the time and the token
            return None
        if not 20 < size < _LARGEST:
            raise VdfError(say("steam_cloud.the_data_is_damaged"))
        handle.seek(44 + len(tables) + offset)
        data = _take(handle, size)
        strings = _texts(tables[index_size:])
        if len(strings) != count:
            raise VdfError(say("steam_cloud.the_data_is_damaged"))
    return _parse(data[20:], data[:20], strings)


def _file_for(root, app_id):
    """Return (file that holds this game, function that reads it)."""
    folder = Path(root) / "appcache"
    wanted = "appinfo_%02x.vdf" % _shard(app_id)
    try:
        name = next((n for n in os.listdir(folder / "appinfo") if n.lower() == wanted), None)
    except OSError:
        name = None
    if name:
        return folder / "appinfo" / name, _read_shard
    return folder / "appinfo.vdf", _read_one_file


def _any_value(value):
    """True if there is anything in it except zeros and empty texts."""
    if isinstance(value, dict):
        return any(_any_value(inner) for inner in value.values())
    return value not in (0, "", "0")


def _matters(rule):
    """False if a rule is only for another system. On the Deck, games for Windows run too."""
    here = {"windows"} if sys.platform == "win32" else {"windows", "linux"}
    platforms = rule.get("platforms")
    named = {str(name).lower() for name in platforms.values()} if isinstance(platforms, dict) else set()
    if named and "all" not in named and not named & here:
        return False
    root = str(rule.get("root", "")).lower()
    system = next((name for start, name in (("win", "windows"), ("mac", "macos"), ("linux", "linux"))
                   if root.startswith(start)), None)
    return system is None or system in here


def _describe(rule):
    """Turn one rule into a text such as "Documents/Maker/Game (*.sav)"."""
    root, path, pattern = (str(rule.get(key, "")) for key in ("root", "path", "pattern"))
    inside = [p for p in path.replace("\\", "/").split("/") if p not in ("", ".")]
    text = "/".join([place_name(_ROOTS.get(root.lower(), root))] + inside)
    if pattern not in ("", "*"):
        text = with_more(text, pattern)
    text = text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    return "".join(c if c.isprintable() else "?" for c in text)


def _not_for_players(info):
    """True if Steam has rules for the saves, but hides Steam Cloud, and the store doesn't list it either.

    An example is DARK SOULS III. What hidecloudui means is not documented, so it is not enough on its own.
    """
    settings, listed = info["ufs"], info["common"].get("category")
    return isinstance(settings, dict) and _any_value(settings.get("hidecloudui", 0)) \
        and isinstance(listed, dict) and bool(listed) and not _any_value(listed.get(_IN_STORE, 0))


def _judge(facts):
    info = facts.get("appinfo") if facts else None
    if not isinstance(info, dict) or not isinstance(info.get("common"), dict):
        return Cloud(None, problem=say("steam_cloud.steams_catalogue_on_this_device_has_no"))
    settings = info.get("ufs", {})
    if not _any_value(settings) or _not_for_players(info):
        return Cloud(False)
    rules = settings.get("savefiles") if isinstance(settings, dict) else None
    rules = [r for r in (rules.values() if isinstance(rules, dict) else ())
             if isinstance(r, dict) and _matters(r)]
    return Cloud(True, tuple(dict.fromkeys(_describe(r) for r in rules)), rules=tuple(
        (*(str(r.get(key, "")) for key in ("root", "path", "pattern")), _any_value(r.get("recursive", 0)))
        for r in rules))


def lookup(root, app_id):
    """Ask Steam's catalogue about one game from Steam."""
    try:
        path, read = _file_for(root, app_id)
        now = path.stat()
        key = (str(path), now.st_mtime_ns, now.st_size, app_id)
        if key not in _cache:
            if len(_cache) > 2000:
                _cache.clear()
            _cache[key] = _judge(read(path, app_id))
        return _cache[key]
    except FileNotFoundError:
        return Cloud(None, problem=say("steam_cloud.steams_catalogue_was_not_found_on_this"))
    except (OSError, VdfError, struct.error, IndexError) as error:
        return Cloud(None, problem=say("steam_cloud.steams_catalogue_could_not_be_read",
                                       problem=getattr(error, "strerror", None) or error))


def check(game):
    """Say if a game uses Steam Cloud. Games that were added by hand never do."""
    if not game.from_steam:
        return Cloud(False)
    if game.steam is None:
        return Cloud(None, problem=say("steam_cloud.steams_folder_is_not_known"))
    return lookup(game.steam, game.app_id)


def warning(game, source, names=()):
    """Return (warning, problem) about linking this save folder. Both can be empty.

    names are the files in the folder, if they are known.
    """
    cloud, source = check(game), Path(source)
    marked = any(os.path.exists(folder / MARKER) for folder in (source, source.parent)) \
        or any(os.path.basename(name).lower() == MARKER for name in names)
    if not cloud.uses and not marked:
        return "", "" if cloud.uses is False else \
            say("common.the_app_cant_tell_if_this_game", problem=cloud.problem)
    text = say("steam_cloud.this_game_uses_steam_cloud")
    if marked:
        text = say("steam_cloud.steam_cloud_already_syncs_this_save_folder")
    elif cloud.synced:
        listed = commas(cloud.synced[:3])
        listed = listed if len(listed) <= 200 else listed[:200] + "..."
        more = len(cloud.synced) - 3
        text = sentences(text, say("steam_cloud.steam_syncs_and_more", files=listed, count=more) if more > 0
                         else say("steam_cloud.steam_syncs", files=listed))
    return sentences(text, say("steam_cloud.if_you_link_the_saves_too_steam")), ""
