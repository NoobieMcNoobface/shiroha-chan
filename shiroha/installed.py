"""Find the programs of a game: in its Proton prefix, or in its own folder. Reading only."""

import os
import re
from pathlib import Path

from .text import say

MOST = 30  # programs to show
DEEP = 3  # levels of folders to look at, in the folder of a game
FOLDERS = 2000  # to look at there. It could be a folder with much more than the game
# Folders that are in every prefix, or that installers only use while they run.
_SYSTEM = {"windows", "programdata", "common files", "internet explorer", "windows media player",
           "windows nt", "temp", "microsoft", "microsoft.net"}
_PROTON = {("program files (x86)", "steam"), ("program files", "steam")}  # it puts a steam.exe there
# Programs that come with a game, but do not start it.
_HELPERS = re.compile(r"unins|setup|install|redist|dxweb|crash|report|config|setting|patch|update"
                      r"|^7z|^oalinst|^dotnet|^cefprocess", re.IGNORECASE)


def beside(top):
    """Return [(exe, where it is in the folder of a game)], the likely ones first."""
    found, looked = [], 0
    for folder, inside, files in os.walk(top):
        depth, looked = len(Path(folder).relative_to(top).parts), looked + 1
        inside[:] = sorted(inside) if depth < DEEP and looked < FOLDERS else []
        for name in files:
            if name.lower().endswith(".exe"):
                path = Path(folder) / name
                found.append((bool(_HELPERS.search(path.stem)), depth, name.casefold(), str(path)))
    inside = [(Path(path), Path(path).parent.relative_to(top)) for *_, path in sorted(found)[:MOST]]
    return [(path, say("installed.in_the_folder", folder=place) if place.parts
             else say("installed.in_the_games_folder"))
            for path, place in inside]


def programs(prefix):
    """Return [(exe, its folder as Windows shows it)], the likely ones first."""
    if prefix is None:
        return []
    found, drive = [], Path(prefix) / "drive_c"
    for folder, inside, files in os.walk(drive):  # it does not follow links out of the prefix
        above = tuple(part.lower() for part in Path(folder).relative_to(drive).parts)
        inside[:] = [name for name in inside if name.lower() not in _SYSTEM
                     and (*above, name.lower()) not in _PROTON]
        for name in files:
            if name.lower().endswith(".exe"):
                path = Path(folder) / name
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                parts = path.parent.relative_to(drive).parts
                found.append((bool(_HELPERS.search(path.stem)), len(parts), -size, str(path),
                              path, "C:\\" + "\\".join(parts)))
    return [(path, place) for *_, path, place in sorted(found)[:MOST]]
