"""Add games to the contents of a shortcuts.vdf, or change the name, the exe or the Japanese locale of one.
This works on bytes and opens no files.

The entries that are already there are never written again: a new one goes in front of
the end of the list, and every other byte stays as Steam wrote it.
"""

import ntpath
import posixpath
import random
import re
import struct
from dataclasses import dataclass, replace

from . import japanese as japanese_locale
from . import launch, saves, steam, vdf
from .linking import LinkError
from .text import say

EMPTY = b"\0shortcuts\0\x08\x08"  # what Steam writes when there are no games
JAPANESE = "LANG=ja_JP.UTF-8 %command%"  # launch options on the Deck
_LOCALE = re.compile(r"""(?<!\S)(?:LANG|LC_ALL|HOST_LC_ALL)=["']?ja_JP(?:\.UTF-?8)?["']?\s+""", re.I)
_UNCLEAR = re.compile(r"[;|&]|(?<!\S)(?:LANG|LC_ALL|HOST_LC_ALL)=")  # it can't just go in front of these
OLDER = "PROTON_USE_WINED3D=1 "  # the older graphics mode, in front of the command on the Deck
_OLDER = re.compile(r"""(?<!\S)PROTON_USE_WINED3D=["']?(\w*)["']?\s+""")
_FIELDS = (  # in Steam's own order, with its values for a new game
    ("appid", 0), ("AppName", ""), ("Exe", ""), ("StartDir", ""), ("icon", ""),
    ("ShortcutPath", ""), ("LaunchOptions", ""), ("IsHidden", 0), ("AllowDesktopConfig", 1),
    ("AllowOverlay", 1), ("OpenVR", 0), ("Devkit", 0), ("DevkitGameID", ""),
    ("DevkitOverrideAppID", 0), ("LastPlayTime", 0), ("FlatpakAppID", ""), ("sortas", ""),
)


class ShortcutError(LinkError):
    """The game can't be added. The text says why."""


@dataclass(frozen=True)
class Shortcut:
    app_id: int  # unsigned, the same number as the compatdata folder
    name: str
    exe: str  # as Steam stores it, in quotes
    start_in: str
    options: str = ""
    sort_as: str = ""  # Steam sorts by it, but does not show it
    icon: str = ""  # the path of a picture

    @property
    def values(self):
        return {"appid": self.app_id, "appname": self.name, "exe": self.exe,
                "startdir": self.start_in, "launchoptions": self.options, "sortas": self.sort_as,
                "icon": self.icon}


def new_id(taken):
    """Make up an ID. taken: the IDs of other shortcuts, and of every prefix that exists."""
    while True:
        number = random.SystemRandom().randrange(0x80000000, 0x100000000)
        if number not in taken:
            return number


def sort_name(text):
    """Return a sort name as Steam can store it. Empty: Steam sorts by the name of the game."""
    text = text.strip()
    if not text.isprintable():
        raise ShortcutError(say("steam_entries.the_sort_name_has_a_character_that"))
    return text


def make(name, exe, app_id, windows, japanese=False, sort_as="", older=False):
    """Describe a new game: the exe is started directly. With a Japanese locale, a script starts it on
    Windows, and on the Deck it gets launch options. older: the older graphics mode, only on the Deck"""
    path, name, exe = ntpath if windows else posixpath, name.strip(), str(exe)
    sort_as = sort_name(sort_as)
    if not name:
        raise ShortcutError(say("common.the_game_needs_a_name"))
    if not name.isprintable() or not exe.isprintable() or '"' in exe:
        raise ShortcutError(say("steam_entries.the_name_or_the_path_has_a"))
    if not path.isabs(exe) or not exe.lower().endswith(".exe"):
        raise ShortcutError(say("steam_entries.choose_the_games_exe_with_its_full"))
    if not 0x80000000 <= app_id < 0x100000000:
        raise ShortcutError(say("steam_entries.this_id_is_not_one_for_a"))
    exe = path.normpath(exe)
    if japanese and windows:
        script, options = japanese_locale.target(exe)
        return Shortcut(app_id, name, '"%s"' % script, path.join(path.dirname(exe), ""), options, sort_as)
    made = Shortcut(app_id, name, '"%s"' % exe, path.join(path.dirname(exe), ""),
                    JAPANESE if japanese else "", sort_as)
    return with_older(made, True) if older and not windows else made


def encode(number, values):
    """Return the bytes of one entry, as Steam writes it. values: like those of parse_binary."""
    def text(key, value):
        return b"\1" + key.encode() + b"\0" + value.encode("utf-8", "surrogateescape") + b"\0"

    parts = [b"\0" + str(number).encode() + b"\0"]
    for key, usual in _FIELDS:
        value = values.get(key.lower(), usual)
        parts.append(text(key, value) if isinstance(usual, str) else
                     b"\2" + key.encode() + b"\0" + struct.pack("<I", value & 0xFFFFFFFF))
    parts.append(b"\0tags\0")
    parts += [text(key, value) for key, value in values.get("tags", {}).items()]
    return b"".join(parts) + b"\x08\x08"


def _list_of(data):
    root = vdf.parse_binary(data)
    entries = root.get("shortcuts")
    if list(root) != ["shortcuts"] or not isinstance(entries, dict) \
            or not all(key.isdecimal() and isinstance(entry, dict) for key, entry in entries.items()):
        raise vdf.VdfError(say("steam_entries.this_is_not_a_list_of_games"))
    return entries


def _exe_of(entry, windows):
    found = launch.resolve(entry.get("exe", ""), entry.get("startdir", ""),
                           entry.get("launchoptions", ""), windows).exe
    return found and (ntpath.normcase(found) if windows else found)


def names(data):
    """Return the names of all games in the list."""
    return [entry.get("appname", "") for entry in _list_of(data).values()]


def sort_names(data):
    """Return {app ID: what Steam sorts it by} of the games that have one."""
    return {entry.get("appid", 0) & 0xffffffff: entry["sortas"] for entry in _list_of(data or EMPTY).values()
            if entry.get("sortas")}


def targets(data):
    """Return the Target field of all games in the list."""
    return [entry.get("exe", "") for entry in _list_of(data or EMPTY).values()]


def starts(data, exe, name):
    """True if the list has an entry with that exe or name. exe: a path on the Deck"""
    return any(exe in (_exe_of(entry, False), launch.split_target(entry.get("exe", ""))[0]) or saves.title(entry.get("appname", "")) == saves.title(name)
               for entry in _list_of(data or EMPTY).values())


def started_by(data, exe):
    """Return the IDs of the entries that start this file. exe: a path on the Deck"""
    return [steam.shortcut_id(entry) for entry in _list_of(data or EMPTY).values()
            if exe in (_exe_of(entry, False), launch.split_target(entry.get("exe", ""))[0])]


def has(data, shortcut, windows, named=False, sorted_too=False, optioned=False):
    """True if exactly this game is in the list already. named, sorted_too, optioned: its name, its sort
    name or its launch options have to be the same too"""
    return any(steam.shortcut_id(entry) == shortcut.app_id
               and (entry.get("exe") == shortcut.exe
                    or _exe_of(entry, windows) == _exe_of(shortcut.values, windows))
               and (not named or entry.get("appname") == shortcut.name)
               and (not sorted_too or entry.get("sortas", "") == shortcut.sort_as)
               and (not optioned or entry.get("launchoptions", "") == shortcut.options)
               for entry in _list_of(data or EMPTY).values())


def find(data, app_id):
    """Return the Shortcut with this ID as it is in the list now, or None."""
    for entry in _list_of(data or EMPTY).values():
        if steam.shortcut_id(entry) == app_id:
            return Shortcut(app_id, *(entry.get(key, "") for key in (
                "appname", "exe", "startdir", "launchoptions", "sortas")))
    return None


def program(shortcut, windows):
    """Return the exe that a game really runs, or None if the app can't tell."""
    return launch.resolve(shortcut.exe, shortcut.start_in, shortcut.options, windows).exe


def is_japanese(shortcut, windows):
    """True if a game starts with a Japanese locale, in the way that the app sets it."""
    if not windows:
        before, command, _ = shortcut.options.partition("%command%")
        return bool(command and _LOCALE.search(before))
    exe = program(shortcut, windows)
    if not exe:
        return False
    script, arguments = launch.split_target(shortcut.exe)
    ours, _ = japanese_locale.target(exe)
    return not arguments and ntpath.normcase(ntpath.normpath(script)) == ntpath.normcase(ours) \
        and shortcut.options.strip().strip('"').lower() == ntpath.basename(exe).lower()


def with_locale(shortcut, japanese, windows):
    """Return the Shortcut with or without a Japanese locale. It starts the same exe."""
    if is_japanese(shortcut, windows) == japanese:
        return shortcut
    now = launch.resolve(shortcut.exe, shortcut.start_in, shortcut.options, windows)
    if windows:
        if japanese and now.how != "exe":
            raise ShortcutError(say("steam_entries.this_game_starts_through_a_script_another"))
        if japanese and (shortcut.options.strip() or launch.split_target(shortcut.exe)[1]):
            raise ShortcutError(say("steam_entries.this_game_has_launch_options_of_its"))
        made = make("x", now.exe, 0x80000000, True, japanese)
        # Start In stays, because it can be the top folder of the game.
        return replace(shortcut, exe=made.exe, start_in=shortcut.start_in or made.start_in,
                       options=made.options)
    before, command, after = shortcut.options.partition("%command%")
    if not japanese:
        options = _LOCALE.sub("", before) + command + after
        return replace(shortcut, options="" if options.strip() == "%command%" else options)
    if now.how != "exe" or command and _UNCLEAR.search(before):
        raise ShortcutError(say("steam_entries.this_game_has_special_launch_options_so"))
    language = JAPANESE[:-len("%command%")]
    return replace(shortcut, options=language + shortcut.options if command
                   else " ".join(filter(None, (JAPANESE, shortcut.options))))


def is_older(shortcut):
    """True if a game on the Deck starts with the older graphics mode."""
    before, command, _ = shortcut.options.partition("%command%")
    values = _OLDER.findall(before) if command else []
    return bool(values) and values[-1] not in ("", "0")


def with_older(shortcut, older):
    """Return the Shortcut with or without the older graphics mode. Everything else stays."""
    if is_older(shortcut) == older:
        return shortcut
    before, command, after = shortcut.options.partition("%command%")
    if not command:
        return replace(shortcut, options=" ".join(filter(None, (OLDER + "%command%", shortcut.options))))
    if older and re.search("[;|&]", before):
        raise ShortcutError(say("steam_entries.this_game_has_special_launch_options_so_2"))
    options = OLDER * older + _OLDER.sub("", before) + command + after
    return replace(shortcut, options="" if options.strip() == "%command%" else options)


def with_exe(shortcut, exe, windows):
    """Return the Shortcut with another exe. Its name, launch options, arguments and locale stay."""
    path = ntpath if windows else posixpath
    now = launch.resolve(shortcut.exe, shortcut.start_in, shortcut.options, windows)
    through = windows and is_japanese(shortcut, windows)  # Locale Emulator
    if now.how != "exe" and not through:
        raise ShortcutError(say("steam_entries.this_game_starts_through_a_script_another_2"))
    arguments = launch.split_target(shortcut.exe)[1]
    if path.normcase(now.exe if through else path.normpath(launch.split_target(shortcut.exe)[0])) \
            == path.normcase(path.normpath(str(exe))):
        return shortcut
    made = make("x", exe, 0x80000000, windows, through)
    start_in = made.start_in
    if now.folder and path.normcase(now.folder) != path.normcase(path.dirname(now.exe)) \
            and launch.contains(now.folder, path.dirname(start_in), windows):
        start_in = shortcut.start_in  # it is the top folder of the game, so it still fits
    return replace(shortcut, exe=" ".join(filter(None, (made.exe, arguments))), start_in=start_in,
                   options=made.options if through else shortcut.options)


def add(data, shortcut, windows):
    """Return the contents of shortcuts.vdf with one more game."""
    data = data or EMPTY
    before = _list_of(data)
    for entry in before.values():
        name = entry.get("appname", "")
        if steam.shortcut_id(entry) == shortcut.app_id:
            raise ShortcutError(say("steam_entries.the_id_is_already_used_by", game=name))
        if _exe_of(entry, windows) == _exe_of(shortcut.values, windows):
            raise ShortcutError(say("steam_entries.this_exe_is_already_in_steam_as", game=name))
        # Links and notes tell games apart by name.
        if saves.title(name) == saves.title(shortcut.name) or name == shortcut.name:
            raise ShortcutError(say("steam_entries.there_is_already_a_game_called_in", game=name))
    number = max(map(int, before), default=-1) + 1
    # The last two bytes end the list and the file. Some versions of Steam add zeros.
    end = len(data.rstrip(b"\0")) - 2
    result = data[:end] + encode(number, shortcut.values) + data[end:]

    after = _list_of(result)
    added = after.pop(str(number), {})
    if after != before or steam.shortcut_id(added) != shortcut.app_id \
            or any(added[key] != value for key, value in shortcut.values.items() if key != "appid"):
        raise vdf.VdfError(say("steam_entries.the_new_list_is_not_right_so"))
    return result


def remove(data, app_id):
    """Return the contents of shortcuts.vdf without one game. The games after it move up one,
    because Steam numbers them without gaps."""
    places, before = {}, _list_of(data or EMPTY)
    vdf.parse_binary(data or EMPTY, places=places)
    number = next((number for number, entry in before.items() if steam.shortcut_id(entry) == app_id), None)
    if number is None:
        return data
    if any(("shortcuts", key) not in places for key in before):
        raise vdf.VdfError(say("steam_entries.the_list_is_not_as_steam_writes"))
    start, end = places[("shortcuts", number)]
    cuts = [(start, end, b"")]
    for key in before:
        if int(key) > int(number):
            at = places[("shortcuts", key)][0] + 1  # the name of the entry follows its type byte
            cuts.append((at, at + len(key.encode()), str(int(key) - 1).encode()))
    result = data
    for first, last, new in sorted(cuts, reverse=True):  # from the back, so the places stay right
        result = result[:first] + new + result[last:]

    wanted = {str(int(key) - 1) if int(key) > int(number) else key: entry
              for key, entry in before.items() if key != number}
    if _list_of(result) != wanted:
        raise vdf.VdfError(say("steam_entries.the_new_list_is_not_right_so"))
    return result


def change(data, shortcut, was, windows, was_name=None, was_sort=None, was_options=None):
    """Return the contents of shortcuts.vdf with another exe, name, sort name or launch options for a
    game in it.

    was: the exe that it has now. If that is another one, only Target and Start In change.
    was_name, was_sort, was_options: the name, the sort name and the launch options that it has now, if
    that has to change too.
    """
    places, before = {}, _list_of(data or EMPTY)
    vdf.parse_binary(data or EMPTY, places=places)
    number = next((number for number, entry in before.items()
                   if steam.shortcut_id(entry) == shortcut.app_id), None)
    if number is None:
        raise ShortcutError(say("steam_entries.is_not_in_steam_any_more", game=shortcut.name))
    wanted, result, now = {}, data, before[number]
    others = [entry for other, entry in before.items() if other != number]
    if shortcut.exe not in (was, now.get("exe")):
        old = _exe_of(now, windows)
        if now.get("exe") != was and (old is None or old != _exe_of({"exe": was}, windows)):
            raise ShortcutError(say("steam_entries.its_exe_was_already_changed_in_steam"))
        wanted.update(exe=shortcut.exe, startdir=shortcut.start_in)
    if was_options is not None and now.get("launchoptions", "") != shortcut.options:
        if now.get("launchoptions", "") != was_options:
            raise ShortcutError(say("steam_entries.its_launch_options_were_already_changed_in"))
        wanted["launchoptions"] = shortcut.options
    runs = _exe_of(dict(now, **wanted), windows)
    if wanted and runs != _exe_of(now, windows):
        for entry in others:
            if _exe_of(entry, windows) == runs:
                raise ShortcutError(say("steam_entries.this_exe_is_already_in_steam_as", game=entry.get("appname", "")))
    if was_name is not None and now.get("appname") != shortcut.name:
        if now.get("appname") != was_name:
            raise ShortcutError(say("steam_entries.its_name_was_already_changed_in_steam"))
        for entry in others:
            if saves.title(entry.get("appname", "")) == saves.title(shortcut.name):
                raise ShortcutError(say("steam_entries.there_is_already_a_game_called_in", game=entry["appname"]))
        wanted["appname"] = shortcut.name
    if was_sort is not None and now.get("sortas", "") != shortcut.sort_as:
        if now.get("sortas", "") != was_sort:
            raise ShortcutError(say("steam_entries.its_sort_name_was_already_changed_in"))
        wanted["sortas"] = shortcut.sort_as
    if not wanted:
        return data
    if not now.get("appid"):  # Steam makes its ID from the name and the exe, so that would change too
        raise ShortcutError(say("steam_entries.steam_has_not_given_this_old_entry"))
    spots = []
    for key, value in wanted.items():
        spot, value = places.get(("shortcuts", number, key)), value.encode("utf-8", "surrogateescape")
        if spot is None and key == "sortas":  # an older version of Steam wrote this entry
            end = places.get(("shortcuts", number), (0, 0))[1] - 1  # its end byte
            at = places.get(("shortcuts", number, "tags"), (end, end))[0]
            spot, value = (at, at) if at > 0 else None, b"\1sortas\0" + value + b"\0"
        if spot is None:
            raise vdf.VdfError(say("steam_entries.the_entry_of_this_game_is_not"))
        spots.append((spot, value))
    for (start, end), value in sorted(spots, reverse=True):  # from the back, so the places stay right
        result = result[:start] + value + result[end:]

    before[number] = dict(before[number], **wanted)
    if _list_of(result) != before or steam.shortcut_id(before[number]) != shortcut.app_id:
        raise vdf.VdfError(say("steam_entries.the_new_list_is_not_right_so"))
    return result
