"""Find the folder where a game keeps its saves. Reading only.

Looks at names, dates and sizes of folders. It never opens a file.
"""

import functools
import os
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import List, Optional

from . import links
from .syncthing import overlap
from .text import count, say

MARKER = ".stfolder"  # Syncthing puts this in the top of every folder it syncs
MAX_DEPTH = 8
NAME_DEPTH = 4  # how deep to look in AppData for a folder with the game's name
BACKUP_REASON = "looks like a backup copy"

_SAVE_NAMES = re.compile(r"(my)?(save(s|d|data|datas|file|files|game|games|dgames)?\d*|sav"
                         r"|userdata|セーブ|セーブデータ)")
_SAVE_FILES = (".sav", ".save", ".ksd", ".rpgsave", ".rvdata", ".rvdata2")
_BACKUP_NAMES = re.compile(r"backup|バックアップ|\bbak\b|\bold\b|\bcopy\b|コピー", re.I)
_SETTINGS_FILES = (".ini", ".cfg", ".conf", ".config", ".xml", ".json", ".txt")
_NOISE_FILES = (".log", ".tmp", ".dmp", ".dxvk-cache", ".exe", ".dll", ".lnk", ".url", ".pyc")
_NOISE_FILE_NAMES = {"desktop.ini", "thumbs.db", ".ds_store"}
_NOISE_FOLDERS = {
    "log", "logs", "cache", "caches", "temp", "tmp", "crashdumps", "crashes", "crashpad",
    "shadercache", "gpucache", "code cache", "d3dscache", "steam_appid.txt", "node_modules",
    "microsoft", "packages", "google", "mozilla", "nvidia", "nvidia corporation", "amd",
    "openvr", "wine_gecko", "wine_mono", "programs", "steam", "syncthing", "virtualstore", ".stversions", MARKER, ".git",
}
# Too common to say anything about which game a folder belongs to.
COMMON_WORDS = {"game", "games", "data", "start", "launcher", "siglusengine", "bgi", "main", "steam"}
# The same for file names, without any digits at the end.
_COMMON_FILES = {
    "config", "configs", "default", "engine", "global", "install", "launcher", "license", "manual",
    "options", "patch", "profile", "readme", "savedata", "setting", "settings", "setup", "startup",
    "steam_api", "steam_appid", "steam_autocloud", "system", "unins", "update", "version", "voice",
}
_MEDIA_FILES = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tga", ".dds", ".ogg", ".wav",
                ".mp3", ".mp4", ".wmv", ".mpg", ".avi")
_ROMAN = {"II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10}


@dataclass(frozen=True)
class Place:
    """Somewhere to look. Own places belong to this one game."""
    path: Path
    label: str
    own: bool


@dataclass
class Candidate:
    path: Path
    place: str
    score: int = 0
    files: int = 0
    newest: float = 0.0
    reasons: List[str] = field(default_factory=list)
    blocked: Optional[str] = None  # why it must be left alone
    link_inside: bool = False  # it is blocked for a link inside it, so the rest of it can still hold saves


def shown_reason(reason):
    """What people see of a reason. The reasons themselves are the same in every language."""
    return say("reasons." + re.sub("[^a-z]+", "_", reason))


@dataclass
class Result:
    candidates: List[Candidate] = field(default_factory=list)
    loose: List[Path] = field(default_factory=list)  # saves beside the exe
    searched: List[Place] = field(default_factory=list)
    sure: Optional[Candidate] = None  # set only when one folder is clearly right
    widened: bool = False  # nothing in the likely places, so it looked everywhere


def _tidy(text):
    return unicodedata.normalize("NFKC", re.sub(r"[™®©]|\((?:tm|r|c)\)", " ", text, flags=re.I))


def plain(text):
    """Letters and digits only, in one form, so that names can be compared."""
    return "".join(c for c in _tidy(text).casefold() if c.isalnum())


def title(text):
    """Like plain, but a name of only signs keeps them. So "!!!" and "???" are different games."""
    return plain(text) or "".join(_tidy(text).casefold().split())


def numbers(text):
    """Return the sequel numbers in a name: "Novel II" and "novel2" both give {2}."""
    text = re.sub(r"(?<![^\W_])v?\d+(?:\.\d+)+|(?<![^\W_])v\d+", " ", _tidy(text))  # versions
    found = set()
    for word in re.findall(r"[^\W_]+", text):
        digits = re.search(r"(?<!\d)\d{1,2}$", word)
        if word in _ROMAN:
            found.add(_ROMAN[word])
        elif digits and int(digits.group()) > 1:
            found.add(int(digits.group()))
    return frozenset(found)


def _known_folder(guid):
    """Ask Windows where a user folder is, because it can be moved."""
    import ctypes
    import uuid

    pointer = ctypes.c_wchar_p()
    raw = (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(guid).bytes_le)
    shell = ctypes.windll.shell32
    failed = shell.SHGetKnownFolderPath(ctypes.byref(raw), 0, None, ctypes.byref(pointer))
    value = pointer.value
    ctypes.windll.ole32.CoTaskMemFree(pointer)
    return None if failed or not value else Path(value)


def windows_user_folders():
    return {
        "Documents": _known_folder("FDD39AD0-238F-46AF-ADB4-6C85480369C7"),
        "Saved Games": _known_folder("4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4"),
        "AppData Roaming": _known_folder("3EB685DB-65F9-4CF6-A03A-E3EF65729F3D"),
        "AppData Local": _known_folder("F1B32785-6FBA-4FCF-9D55-7B8E7F157091"),
        "AppData LocalLow": _known_folder("A520A1A4-1780-4FF6-BD18-167343C5AF16"),
    }


def places(game, windows=None, user_folders=None):
    """Return every place where this game may keep saves."""
    windows = sys.platform == "win32" if windows is None else windows
    found = []
    if game.folder:
        found.append(Place(game.folder, "game folder", True))
    if windows:
        user_folders = windows_user_folders() if user_folders is None else user_folders
        local = user_folders.get("AppData Local")
        if game.folder and local:
            inside = game.folder.relative_to(game.folder.anchor)
            if inside.parts and inside.parts[0].lower().startswith("program files"):
                found.append(Place(local / "VirtualStore" / inside, "VirtualStore", True))
        found += [Place(path, label, False) for label, path in user_folders.items() if path]
    elif game.prefix:
        user = game.prefix / "drive_c" / "users" / "steamuser"
        for label, inside in (
            ("Documents", "Documents"),
            ("Saved Games", "Saved Games"),
            ("AppData Roaming", "AppData/Roaming"),
            ("AppData Local", "AppData/Local"),
            ("AppData LocalLow", "AppData/LocalLow"),
        ):
            path = user / inside
            # A link out of the prefix leads to a folder shared with other games.
            real, prefix = os.path.realpath(path), os.path.realpath(game.prefix)
            found.append(Place(path, label, real.startswith(prefix + os.sep)))
    return [place for place in found if os.path.isdir(place.path)]


def _game_words(game):
    """Return the game's names, each as (plain name, sequel numbers)."""
    names = [game.name]
    if game.folder:
        names.append(game.folder.name)
    if game.exe:
        names.append(game.exe.stem)
    words = {(plain(name), numbers(name)) for name in names}
    return {word for word in words if len(word[0]) >= 2 and word[0] not in COMMON_WORDS}


def _distinct(text):
    """Long enough to search for inside other names. "ONE" or "AIR" are not."""
    return len(text) >= (5 if text.isascii() else 3)


@functools.lru_cache(maxsize=100000)
def _alike(name, word):
    """True if most of both names is the same run of characters.

    "Color" is inside "What color is your attribute", but is little of it.
    """
    shorter, longer = sorted((len(name), len(word)))
    if shorter * 2 < longer:
        return False
    match = SequenceMatcher(None, name, word, autojunk=False).find_longest_match(
        0, len(name), 0, len(word))
    same = name[match.a:match.a + match.size]
    return (len(same) >= (8 if same.isascii() else 4)
            and len(same) * 4 >= shorter * 3 and len(same) * 2 >= longer)


def _names_game(name, words, other_words=frozenset()):
    """True if a folder name points to this game, and not better to another one."""
    sequel = numbers(name)
    name = plain(name)
    if not name or name in COMMON_WORDS:
        return False
    if any(name == word for word, _ in words):
        return True
    if any(name == word for word, _ in other_words):
        return False
    inside = [len(word) for word, number in words
              if sequel == number and _distinct(word) and word in name]
    if inside:  # "Blade" is in "Mount&Blade Saves", but a game called Mount & Blade fits better
        return not any(sequel == number and len(word) > max(inside) and word in name
                       for word, number in other_words)
    return any(sequel == number and _alike(name, word) for word, number in words)


def _other_words(words, others):
    """Return the names of the other games, without those that this game has as well."""
    known = {word for word, _ in words}
    return frozenset(word for other in others for word in _game_words(other)
                     if word[0] not in known)


def _file_key(name):
    """Return the part of a file name that can tie it to a game, or None.

    "engineA.rio" in the game's folder and "engineA.rio.ici" next to the saves
    both give "enginea.rio".
    """
    parts = name.lower().split(".")
    if len(parts) < 2 or name.lower().endswith(_NOISE_FILES + _SETTINGS_FILES + _MEDIA_FILES):
        return None
    if len(parts[0]) < 5 or parts[0].rstrip("0123456789") in _COMMON_FILES:
        return None
    return ".".join(parts[:2])


def _game_files(game):
    keys = set()
    for folder in {game.folder, game.exe.parent if game.exe else None} - {None}:
        try:
            keys |= {_file_key(entry.name) for entry in os.scandir(folder) if entry.is_file()}
        except OSError:
            continue
    return keys - {None}


def _look_like_saves(names):
    """True for names such as save01.dat, or a numbered row of one unusual type."""
    rows = {}
    for name in names:
        name = name.lower()
        if name.endswith(_SAVE_FILES) or name.startswith(("save", "セーブ")):
            return True
        match = re.fullmatch(r"(.*?)\d{2,}(\.[^.]+)", name)
        if match and not name.endswith(_MEDIA_FILES):
            rows[match.groups()] = rows.get(match.groups(), 0) + 1
    return any(count >= 3 for count in rows.values())


def is_picture(name):
    return name.lower().endswith(_MEDIA_FILES)


def like_a_save(name):
    """True if a single file looks like a save, and not like settings."""
    name = name.lower().rpartition("/")[2]
    if name.endswith(_SETTINGS_FILES):
        return False
    return name.endswith(_SAVE_FILES) or name.startswith(("save", "セーブ")) \
        or re.search(r"\d{2,}$", name.rpartition(".")[0] or name) is not None


def _is_save_name(name):
    return _SAVE_NAMES.fullmatch(plain(name)) is not None


def _related(path, near):
    """True if one of two folders is inside the other, or they are the same."""
    path, near = (os.path.normcase(str(p)).rstrip(os.sep) + os.sep for p in (path, near))
    return path.startswith(near) or near.startswith(path)


def _walk(top, wanted=None, near=None):
    """Yield (folder, files, linked folders, has marker) without following links.

    With wanted, only folder names are looked at until wanted(folder) is true. With near, only
    the folders on the way to that one, and those in it.
    """
    waiting = [(Path(top), 0, wanted is None)]
    while waiting:
        folder, depth, full = waiting.pop()
        full = full or wanted(folder)
        if not full and depth > NAME_DEPTH:
            continue
        files, linked, marker = [], [], False
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            continue
        for entry in entries:
            name = entry.name.lower()
            if name == MARKER:
                marker = True
            try:
                is_folder = entry.is_dir(follow_symlinks=False)
                if entry.is_symlink() or (is_folder and links.is_link(entry.path)):
                    linked.append(Path(entry.path))
                elif is_folder:
                    if name not in _NOISE_FOLDERS and depth < MAX_DEPTH \
                            and (near is None or _related(entry.path, near)):
                        waiting.append((Path(entry.path), depth + 1, full))
                elif full and name not in _NOISE_FILE_NAMES and not name.endswith(_NOISE_FILES):
                    files.append((entry.name, entry.stat(follow_symlinks=False).st_mtime))
            except OSError:
                continue
        yield folder, files, linked, marker


def _save_folder(folder, top):
    """Return the folder to link: the highest one with a save-like name, or itself."""
    best = folder
    for parent in [folder] + list(folder.parents):
        if parent == top or top not in parent.parents:
            break
        if _is_save_name(parent.name):
            best = parent
    return best


def _same_or_below(inner, outer):
    return inner == outer or outer in inner.parents


def _in_backup(path, searched):
    """True if this is inside a folder named like a backup, below a searched place."""
    return any(_BACKUP_NAMES.search(part)
               for place in searched if place.path in path.parents
               for part in path.relative_to(place.path).parts)


def _synced_above(path):
    """Return the Syncthing folder that holds this path, if there is one."""
    for folder in [path] + list(path.parents):
        if os.path.exists(folder / MARKER):
            return folder
    return None


def beside_the_exe(game, source):
    """Return files next to the exe that changed around the last save.

    Such a file may hold settings, read text or a gallery. It is not synced.
    """
    saved = [time for _, files, _, _ in _walk(source) for _, time in files]
    found = set()
    for folder in {game.folder, game.exe.parent if game.exe else None} - {None}:
        files = next((files for _, files, _, _ in _walk(folder)), [])
        found |= {name for name, time in files
                  if saved and time >= max(saved) - 12 * 3600
                  and not name.lower().endswith(_SETTINGS_FILES)}
    return sorted(found)


def owners(path, games):
    """Return {app ID: the folder that would be linked} for the games with saves in or around a
    folder that is in a place shared by many programs, such as Documents.

    Looks into that one folder only once. To search for each game instead takes minutes.
    """
    shared = {}
    for game in games:
        for place in places(game):
            if not place.own:
                shared.setdefault(place.path, []).append(game)
    found = {}
    for top, here in shared.items():
        real, real_top = os.path.realpath(path), os.path.realpath(top)
        if real == real_top or not _related(real, real_top) or len(real) < len(real_top):
            continue
        near = top / os.path.relpath(real, real_top)
        names, keys = set(near.relative_to(top).parts), set()
        for folder, files, linked, _ in _walk(near):
            names |= {folder.name} | {link.name for link in linked}
            keys |= {_file_key(name) for name, _ in files} - {None}
        for game in here:
            words = _game_words(game)
            if any(_names_game(name, words) for name in names) or keys and keys & _game_files(game):
                # It may fit. Only now look closely, with the same rules as everywhere.
                others = [g for g in games if g is not game]
                fits = [c.path for c in _find(game, None, None, None, others, False, (), near).candidates
                        if BACKUP_REASON not in c.reasons and _related(c.path, near)]
                if fits:
                    found[game.app_id] = fits[0]
    return found


def _links_in(top):
    """Return (links to folders, folders with a save-like name) directly in a folder."""
    linked, inside = [], []
    try:
        for entry in os.scandir(top):
            if entry.is_dir():
                path = Path(entry.path)
                if links.is_link(path):
                    linked.append(path)
                elif _is_save_name(path.name):
                    inside.append(path)
    except OSError:
        pass
    return linked, inside


def linked_folders(game, others, seen):
    """Return the links that this game may use for its saves. Looks only where they usually are.

    seen: a dict to pass along for all games, so that shared places are looked at once.
    """
    words, found = _game_words(game), []
    other_words = _other_words(words, others)
    tops = [(place.path, place.own) for place in places(game)]
    if game.exe and game.exe.parent != game.folder:
        tops.append((game.exe.parent, True))
    while tops:
        top, own = tops.pop()
        if top not in seen:
            seen[top] = _links_in(top)
        linked, inside = seen[top]
        found += [path for path in linked
                  if own and _is_save_name(path.name)
                  or _names_game(path.name, words, other_words)]
        if own:
            tops += [(path, True) for path in inside]
    return found


def find(game, since=None, windows=None, user_folders=None, others=(), everywhere=False,
         folders=()):
    """Look for save folders. With since, only files changed after that time count.

    The likely places come first: the game's own folders, and folders that are
    tied to the game by name or by a file. Only if they give nothing, everything
    that changed since then is looked at.

    others are the other games on this computer. A folder with exactly the name
    of another game is not offered for this one, and a shared file name does not count in a
    folder that is named after another game. folders are the ones in Syncthing,
    as [(path, name)]. They are left alone.
    """
    result = _find(game, since, windows, user_folders, others, everywhere, folders)
    if since is None or everywhere or any(
            not c.blocked and BACKUP_REASON not in c.reasons for c in result.candidates):
        return result
    if any(c.blocked and BACKUP_REASON not in c.reasons for c in result.candidates):
        return result  # its saves were found, and have to be left alone
    result = _find(game, since, windows, user_folders, others, True, folders)
    result.widened = True
    return result


def _find(game, since, windows, user_folders, others, everywhere, folders, near=None):
    words = _game_words(game)
    other_words = _other_words(words, others)
    game_files = _game_files(game)
    result = Result(searched=places(game, windows, user_folders))
    found, synced, empty, tied_folders = {}, [], [], []

    for place in result.searched:
        top = place.path
        if near is not None and not _related(top, near):
            continue
        nested = [p.path for p in result.searched if p is not place and top in p.path.parents]
        in_appdata = place.label.startswith("AppData") and not place.own
        wanted = None
        if in_appdata and not everywhere:
            def wanted(folder, top=top):
                return folder != top and _names_game(folder.name, words, other_words)
        for folder, files, linked, marker in _walk(top, wanted, near):
            if marker:
                synced.append(folder)
            if any(_same_or_below(folder, other) for other in nested):
                continue
            target = folder if folder == top else _save_folder(folder, top)
            # Only the part that would be linked counts, not folders deeper inside.
            named = any(_names_game(part, words, other_words)
                        for part in target.relative_to(top).parts)

            for path in linked:
                if os.path.isdir(path) and (named or _names_game(path.name, words, other_words)
                                            or (place.own and _is_save_name(path.name))):
                    found[path] = Candidate(path, place.label, reasons=["is a link"],
                                            blocked=say("saves.already_a_link_to", folder=links.link_target(path)))

            # AppData is left out: programs built on the same engine share file names there.
            if folder != top and place.label in ("Documents", "Saved Games"):
                shared = {n for n, _ in files if _file_key(n) in game_files}
                if shared and (named or not any(_names_game(part, other_words, words)
                                                for part in folder.relative_to(top).parts)):
                    tied_folders.append(folder)  # seen before the folders inside it
                    files = [(n, t) for n, t in files if n not in shared]
            tied = any(_same_or_below(folder, other) for other in tied_folders)

            changed = [(n, t) for n, t in files if since is None or t >= since]
            if not changed:
                if since is None and not files and folder != top and place.own \
                        and _is_save_name(folder.name):
                    empty.append((folder, place))
                continue
            if folder == top:
                if place.own:
                    result.loose += [folder / n for n, _ in changed
                                     if n.lower().endswith(_SAVE_FILES)
                                     or (since is not None
                                         and not n.lower().endswith(_SETTINGS_FILES))]
                continue
            save_name = _is_save_name(target.name)
            save_files = _look_like_saves(n for n, _ in files)
            unnamed = not place.own and not named and not tied
            if unnamed and (since is None or not everywhere):
                continue  # most likely another program's folder
            if unnamed and in_appdata and (
                    target.name.lower() == "user data"  # a browser's profile
                    or not (save_name or any(n.lower().endswith(_SAVE_FILES) for n, _ in files))):
                continue
            if since is None and place.label == "game folder" and not save_name \
                    and not any(n.lower().endswith(_SAVE_FILES) for n, _ in files):
                continue  # the game's own data
            item = found.setdefault(target, Candidate(target, place.label))
            item.files += len(changed)
            item.newest = max(item.newest, max(t for _, t in changed))
            for points, reason, applies in (
                (1 if unnamed else 4, "save-like name", save_name),  # unnamed ones stay last
                (3, "named after the game", named),
                (3, "shares a file name with the game", tied and not named),
                (2, "belongs to this game only", place.own),
                (0 if unnamed else 1, "files named like saves", save_files),
                (1, "changed while you played", unnamed),
                (-3, BACKUP_REASON, _in_backup(target, [place])),
            ):
                if applies and reason not in item.reasons:
                    item.reasons.append(reason)
                    item.score += points

    # Keep the outer folder when one candidate is inside another.
    for path in list(found):
        outer = next((p for p in path.parents if p in found), None)
        if outer and not found[path].blocked:
            inner = found.pop(path)
            found[outer].files += inner.files
            found[outer].newest = max(found[outer].newest, inner.newest)
        elif outer and not found[outer].blocked:
            found[outer].blocked = say("saves.has_a_link_inside_it", file=path.name)
            found[outer].link_inside = True

    for path, place in empty:
        if not any(_same_or_below(path, p) or _same_or_below(p, path) for p in found):
            found[path] = Candidate(path, place.label, 3, reasons=["save-like name", "still empty"])

    for item in found.values():
        if item.blocked:
            continue
        name = next((name for path, name in folders if overlap(path, item.path)), None)
        if name is not None:
            item.blocked = say("saves.belongs_to_the_syncthing_folder", folder=name)
            continue
        holder = _synced_above(item.path)
        holder = holder or next((s for s in synced if _same_or_below(s, item.path)), None)
        if holder and _in_backup(holder, result.searched):
            # Syncthing removes its marker when a folder is taken out of it, but
            # not from copies that were made while the folder was still synced.
            item.blocked = say("saves.a_backup_copy_with_a_syncthing_marker")
        elif holder:
            item.blocked = say("saves.in_a_syncthing_folder", folder=holder)

    result.candidates = sorted(found.values(), key=lambda c: (-c.score, -c.newest, str(c.path)))
    result.sure = _clear_winner(result, since)
    return result


def _clear_winner(result, since):
    """One folder is clearly right only after a play session, and with no doubts."""
    if since is None or result.loose or not result.candidates:
        return None
    if any(item.blocked and BACKUP_REASON not in item.reasons for item in result.candidates):
        return None
    best = result.candidates[0]
    if best.score < 6 or best.blocked or "changed while you played" in best.reasons:
        return None
    if len(result.candidates) > 1 and best.score - result.candidates[1].score < 2:
        return None
    return best
