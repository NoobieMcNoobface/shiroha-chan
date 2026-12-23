"""Find Steam and list its games. Reading only.

Opens libraryfolders.vdf, appmanifest_*.acf and shortcuts.vdf. It never opens
config.vdf or localconfig.vdf, so launch options of real Steam games (used by
switcheroos) are not known here.
"""

import os
import re
import sys
import zlib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import List, Optional, Set

from . import launch, vdf
from .text import say

_REDISTRIBUTABLES = 228980
_THIS_APP = re.compile(r"[\\/](app/shiroha-chan|shiroha(-[0-9a-f]{12})?\.pyz)(?=[\"\s]|$)", re.I)
_TOOL_NAMES = ("proton ", "steam linux runtime", "steamworks common")


@dataclass(frozen=True)
class Game:
    app_id: int  # unsigned, the same number as the compatdata folder
    name: str
    from_steam: bool  # False for games added to Steam by hand
    folder: Optional[Path]
    exe: Optional[Path]  # not known for games from Steam
    how: str
    prefix: Optional[Path]  # Proton prefix, Deck only
    steam: Optional[Path] = None  # Steam's own folder, for games from Steam


@dataclass
class Library:
    root: Path
    folders: List[Path] = field(default_factory=list)
    games: List[Game] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)
    this_app: Set[int] = field(default_factory=set)  # IDs of entries that start this app, which is not a game

    @property
    def unread(self):
        """Why games that were added to Steam by hand can be missing here. Empty if none are."""
        return next((problem for problem in self.problems if "shortcuts.vdf" in problem), "")


def find_steam(home=None):
    """Return the Steam folder of this computer, or None."""
    if sys.platform == "win32":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                found = Path(winreg.QueryValueEx(key, "SteamPath")[0])
        except OSError:
            return None
        return Path(os.path.realpath(found)) if found.is_dir() else None
    home = Path(home or Path.home())
    for place in (".local/share/Steam", ".steam/steam", ".steam/root"):
        if (home / place).is_dir():
            return Path(os.path.realpath(home / place))
    return None


def _read_text_vdf(path, problems):
    try:
        return vdf.parse_text(path.read_text(encoding="utf-8", errors="replace"))
    except FileNotFoundError:
        return {}
    except (OSError, vdf.VdfError) as error:
        problems.append(say("steam.could_not_read", file=path.name, problem=error))
        return {}


def _library_folders(root, problems):
    data = _read_text_vdf(root / "steamapps" / "libraryfolders.vdf", problems)
    folders = [root]
    for entry in data.get("libraryfolders", {}).values():
        place = entry.get("path") if isinstance(entry, dict) else None
        if place:
            real = Path(os.path.realpath(place))
            if all(os.path.normcase(real) != os.path.normcase(f) for f in folders):
                folders.append(real)
    return folders


def _prefix(folders, app_id):
    for folder in folders:
        place = folder / "steamapps" / "compatdata" / str(app_id) / "pfx"
        if place.is_dir():
            return place
    return None


def _steam_games(folders, windows, problems):
    for folder in folders:
        for manifest in sorted((folder / "steamapps").glob("appmanifest_*.acf")):
            state = _read_text_vdf(manifest, problems).get("appstate", {})
            name, place = state.get("name", ""), state.get("installdir", "")
            if not place or not state.get("appid", "").isdigit():
                continue
            app_id = int(state["appid"])
            if app_id == _REDISTRIBUTABLES or (name.lower() + " ").startswith(_TOOL_NAMES):
                continue
            yield Game(app_id, name, True, folder / "steamapps" / "common" / place, None,
                       "steam", None if windows else _prefix(folders, app_id), folders[0])


def shortcut_id(entry):
    """Return the unsigned ID of a shortcut. Very old entries have none stored."""
    stored = entry.get("appid", 0) & 0xFFFFFFFF
    if stored:
        return stored
    text = entry.get("exe", "") + entry.get("appname", "")
    return zlib.crc32(text.encode("utf-8", "surrogateescape")) | 0x80000000


def is_this_app(entry):
    """True if an entry in Steam's list starts this app."""
    return any(_THIS_APP.search(entry.get(key, "").replace("\\", "/")) for key in ("exe", "launchoptions"))


def own_entries(data):
    """Return the IDs of the entries that start this app."""
    return {shortcut_id(entry) for entry in vdf.parse_binary(data).get("shortcuts", {}).values()
            if isinstance(entry, dict) and is_this_app(entry)}


def read_shortcuts(data, windows, folders=()):
    """Turn the bytes of a shortcuts.vdf into Games."""
    games = []
    for entry in vdf.parse_binary(data).get("shortcuts", {}).values():
        if not isinstance(entry, dict):
            continue
        found = launch.resolve(entry.get("exe", ""), entry.get("startdir", ""),
                               entry.get("launchoptions", ""), windows)
        app_id = shortcut_id(entry)
        if is_this_app(entry):
            continue  # it is not a game
        games.append(Game(
            app_id, entry.get("appname", ""), False,
            Path(found.folder) if found.folder else None,
            Path(found.exe) if found.exe else None,
            found.how, None if windows else _prefix(folders, app_id)))
    return games


def _narrow(games, windows):
    """If Start In is a folder that holds several games, use the exe's folder."""
    result = []
    for game in games:
        if not game.from_steam and game.folder and any(
                other is not game and other.folder
                and launch.contains(str(game.folder), str(other.folder), windows)
                for other in games):
            game = replace(game, folder=game.exe.parent)
        result.append(game)
    return result


def not_found(home=None):
    """Say why there is no Steam folder to work with."""
    if sys.platform != "win32" and (Path(home or Path.home()) / ".var/app/com.valvesoftware.Steam").is_dir():
        return say("steam.steam_is_installed_as_a_flatpak_here")
    return say("steam.steam_was_not_found")


def scan(root, windows=None):
    """List every game Steam knows about on this computer."""
    windows = sys.platform == "win32" if windows is None else windows
    library = Library(Path(os.path.realpath(root)))
    library.folders = _library_folders(library.root, library.problems)
    games = list(_steam_games(library.folders, windows, library.problems))
    seen = {game.app_id for game in games}
    for path in sorted((library.root / "userdata").glob("*/config/shortcuts.vdf")):
        try:
            data = path.read_bytes()
            shortcuts = read_shortcuts(data, windows, library.folders)
            library.this_app |= own_entries(data)
        except (OSError, vdf.VdfError) as error:
            library.problems.append(say("steam.could_not_read", file="shortcuts.vdf", problem=error))
            continue
        for game in shortcuts:
            if game.app_id not in seen:
                seen.add(game.app_id)
                games.append(game)
    library.games = sorted(_narrow(games, windows), key=lambda g: (g.from_steam, g.name.lower()))
    return library
