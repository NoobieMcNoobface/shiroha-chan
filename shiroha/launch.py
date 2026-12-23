"""Work out which exe a Steam entry really runs.

The exe in a Steam entry is not always the game. It can be a launch script, or
Locale Emulator, or be swapped for another exe in the launch options.
"""

import ntpath
import posixpath
import re
from dataclasses import dataclass
from typing import Optional

from .linking import LinkError
from .text import say

_PROGRAM = re.compile(r"^(.+?\.(?:exe|bat|cmd|sh))(?=\s|$)", re.I)
_TOKEN = re.compile(r'"([^"]*)"|(\S+)')
# Deck: bash replaces the part of Proton's command that ends in .exe
_BASH_SWAP = re.compile(r"\$\{@/\*\.exe/(.+?\.exe)\}", re.I)
_SCRIPTS = (".bat", ".cmd", ".sh")
_LOCALE_EMULATOR = "leproc.exe"
# Deck: a setting in front of the command, such as NAME=value or NAME="two words"
_SETTING = re.compile(r"""\s*(([A-Za-z_]\w*)=((?:"[^"]*"|'[^']*'|[^\s"'`;&|<>()\\])*))(?=\s)""")
_LOCALES = ("LANG", "LC_ALL", "HOST_LC_ALL")
_OLDER = "PROTON_USE_WINED3D"  # the older graphics mode
_BREAKS_BASH = "'\"`$\\&}"  # in the path of the new exe


@dataclass(frozen=True)
class Launch:
    exe: Optional[str]  # full path, or None when it can't be worked out
    folder: Optional[str]  # the game's own folder
    how: str  # "exe", "script", "locale emulator", "swapped" or "other program"


def swapped(exe, leproc=""):
    """Return launch options that let a game from Steam start another exe on Windows.

    leproc: LEProc.exe, to start it with a Japanese locale."""
    if not ntpath.isabs(exe) or not exe.lower().endswith(".exe") or '"' in exe or "%command%" in exe.lower() \
            or not exe.isprintable():
        raise LinkError(say("launch.steam_cant_start_this_exe_through_launch", program=exe))
    return '%s"%s" %%command%%' % ('"%s" -run ' % leproc if leproc else "", exe)


def settings(options):
    """Return (settings in front of the command, Japanese locale, older graphics mode) for launch options on
    the Deck. The settings are without the other two."""
    before, has_command, _ = options.partition("%command%")
    found, japanese, older, place = [], False, False, 0
    while has_command:
        match = _SETTING.match(before, place)
        if not match:
            break
        text, name, value = match.groups()
        place, value = match.end(), value.strip("\"'")
        if name in _LOCALES and value.lower().startswith("ja_jp"):
            japanese = True
        elif name == _OLDER:
            older = value not in ("", "0")
        else:
            found.append(text)
    return found, japanese, older


def swapped_by_bash(exe, options="", japanese=False, older=False):
    """Return launch options that let a game from Steam start another exe on the Deck.

    options: the ones until now. Their settings are kept. older: use the older graphics mode"""
    if not posixpath.isabs(exe) or not exe.lower().endswith(".exe") or "%command%" in exe.lower() \
            or not exe.isprintable():
        raise LinkError(say("launch.steam_cant_start_this_exe_through_launch", program=exe))
    wrong = next((character for character in exe if character in _BREAKS_BASH), "")
    if wrong:
        raise LinkError(say("launch.the_path_of_this_exe_has_the", character=wrong, program=exe))
    parts = [text for text in settings(options)[0] if not (japanese and text.partition("=")[0] in _LOCALES)]
    parts += [_OLDER + "=1"] if older else []
    parts += ["HOST_LC_ALL=ja_JP.UTF-8", "LANG=ja_JP.UTF-8"] if japanese else []
    return " ".join(parts + ["bash -c 'exec \"${@/*.exe/%s}\"' -- %%command%%" % exe])


def split_target(target):
    """Split a Target field into the program and the rest."""
    target = target.strip()
    if target.startswith('"'):
        program, _, rest = target[1:].partition('"')
        return program, rest.strip()
    match = _PROGRAM.match(target)
    if match:
        return match.group(1), target[match.end():].strip()
    return target, ""


def _tokens(text):
    return [quoted or bare for quoted, bare in _TOKEN.findall(text)]


def _first_exe(text, path):
    for token in _tokens(text):
        if token.lower().endswith(".exe") and path.basename(token).lower() != _LOCALE_EMULATOR:
            return token
    return None


def _inside(path, inner, outer):
    """True if inner is outer, or is somewhere below it."""
    inner = path.normcase(path.normpath(inner))
    outer = path.normcase(path.normpath(outer))
    return inner == outer or inner.startswith(outer.rstrip(path.sep) + path.sep)


def _is_system_program(exe, windows):
    if windows:
        return exe[1:].lower().startswith(":\\windows\\")
    return exe.startswith(("/usr/", "/bin/", "/sbin/", "/opt/", "/app/", "/var/lib/"))


def contains(outer, inner, windows):
    """True if inner is strictly below outer."""
    path = ntpath if windows else posixpath
    return _inside(path, inner, outer) and not _inside(path, outer, inner)


def resolve(target, start_in="", options="", windows=True):
    """Return the Launch for one Steam entry. Touches no files."""
    path = ntpath if windows else posixpath
    program, arguments = split_target(target)
    start_in = start_in.strip().strip('"')
    before, has_command, _ = options.partition("%command%")
    exe, how = program, "exe"
    base = start_in or path.dirname(program)

    swap = _BASH_SWAP.search(options)
    replacement = _first_exe(before, path) if has_command else None
    if swap:
        exe, how = swap.group(1), "swapped"
    elif replacement:
        exe, how = replacement, "swapped"
        first = _tokens(before)[0]
        if first.lower().endswith(_SCRIPTS):  # the script looks beside itself
            base = path.dirname(first) or base
    elif path.basename(program).lower() == _LOCALE_EMULATOR:
        exe, how = _first_exe(arguments + " " + options, path), "locale emulator"
    elif program.lower().endswith(_SCRIPTS):
        exe, how = _first_exe(arguments + " " + options, path), "script"
        base = path.dirname(program) or base  # the script looks beside itself

    if not exe:
        return Launch(None, None, how)
    if not path.isabs(exe):
        exe = path.join(base, exe)
    exe = path.normpath(exe)
    if _is_system_program(exe, windows):  # such as /usr/bin/flatpak
        return Launch(None, None, "other program")
    folder = path.dirname(exe)
    # An exe can sit deep inside its game. Start In then shows the real top.
    if start_in and path.isabs(start_in) and _inside(path, folder, start_in):
        top = path.normpath(start_in)
        if path.dirname(top) != top:  # never a whole drive
            folder = top
    return Launch(exe, folder, how)
