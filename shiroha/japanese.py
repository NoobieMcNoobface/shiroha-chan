"""Start a game that is not from Steam with a Japanese locale on Windows, through Locale Emulator.

Steam can't start Locale Emulator directly for such a game. So these are put beside the game's exe:

steam-launch.bat         starts the game through Locale Emulator, and stays open until the game
                         closes, so Steam goes on counting. Steam gives it the name of the exe
steam_appid.txt          an empty folder. Without it, Steam stops noticing after the first launch
                         that the game is running
<name of the exe>.le.config   the profile. Without it, Locale Emulator opens its settings instead

Nothing that is there already is ever replaced.
"""

import ntpath
import os
import re
import sys
import tempfile
import uuid
from pathlib import Path
from xml.sax.saxutils import quoteattr

from . import launch
from .linking import LinkError
from .text import say

SCRIPT, MARKER, PROFILE = "steam-launch.bat", "steam_appid.txt", ".le.config"
PROGRAM = "LEProc.exe"
_IN_SCRIPT = re.compile(r"""[A-Za-z]:\\[^'"<>|*?\r\n]*?\\LEProc\.exe""", re.I)
_MENU = r"CLSID\{C52B9871-E5E9-41FD-B84D-C5ACADBEC7AE}\InprocServer32"  # its entry in the right-click menu
_LARGEST = 1 << 16  # bytes. No script that starts one game is this long

# The script that works on the PC it was made on, letter for letter. Only LEProc.exe can be elsewhere.
_SCRIPT = r"""@echo off
powershell -NoProfile -WindowStyle Hidden -Command "$d='%~dp0'; function GameProcs { @(Get-CimInstance Win32_Process | ?{ $_.ExecutablePath -and $_.ExecutablePath.StartsWith($d,'OrdinalIgnoreCase') }) }; $old=GameProcs; if($old){ Stop-Process -Id $old.ProcessId -Force -EA 0; sleep 2 }; & 'LEPROC' -run ($d+'%~1'); $seen=$false; $miss=0; while($true){ $p=GameProcs; if($p){ $seen=$true; $miss=0; Wait-Process -Id $p.ProcessId -EA 0 } else { $miss++; if(($seen -and $miss -ge 3) -or $miss -ge 30){break}; sleep 2 } }"
""".rstrip()
_APOSTROPHES = re.compile("['\u2018-\u201b]")  # PowerShell ends the text at each of these
_PROFILE = """<?xml version="1.0" encoding="utf-8"?>
<LEConfig>
  <Profiles>
    <Profile Name=%(name)s Guid="%(guid)s" MainMenu="false">
      <Parameter></Parameter>
      <Location>ja-JP</Location>
      <Timezone>Tokyo Standard Time</Timezone>
      <RunAsAdmin>false</RunAsAdmin>
      <RedirectRegistry>true</RedirectRegistry>
      <IsAdvancedRedirection>false</IsAdvancedRedirection>
      <RunWithSuspend>false</RunWithSuspend>
    </Profile>
  </Profiles>
</LEConfig>"""


# ---------------------------------------------------------------- finding Locale Emulator


def is_program(path):
    return bool(path) and Path(path).name.lower() == PROGRAM.lower() and Path(path).is_file()


def _read(path):
    """Return the text of a script, or nothing if it can't be read."""
    try:
        with open(path, "rb") as handle:
            data = handle.read(_LARGEST + 1)
    except OSError:
        return ""
    if len(data) > _LARGEST:
        return ""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("mbcs" if sys.platform == "win32" else "latin-1", "replace")


def in_scripts(targets):
    """Return the LEProc.exe that games in Steam start with already. targets: their Target fields"""
    for target in targets:
        program = launch.split_target(target)[0]
        texts = [program]
        if program.lower().endswith((".bat", ".cmd")):
            texts = _IN_SCRIPT.findall(_read(program))
        for text in texts:
            if is_program(text.replace("%%", "%")):
                return text.replace("%%", "%")
    return ""


def in_registry():
    """Return the LEProc.exe that the right-click menu of Windows uses."""
    if sys.platform != "win32":
        return ""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, _MENU) as key:
            place = winreg.QueryValueEx(key, "CodeBase")[0]
        from urllib.request import url2pathname
        beside = Path(url2pathname(re.sub("^file:", "", str(place), flags=re.I))).with_name(PROGRAM)
    except (OSError, ValueError):
        return ""
    return str(beside) if is_program(beside) else ""


# ---------------------------------------------------------------- the files beside the exe


def target(exe):
    """Return (the script that Steam starts, the launch options) for a game."""
    folder, name = ntpath.split(str(exe))
    return ntpath.join(folder, SCRIPT), name if re.fullmatch(r"[\w.\-]+", name) else '"%s"' % name


def swapped(exe):
    """Return launch options that let a game from Steam start another exe through the script. That one does
    not get the path of the original exe then, which some games can't handle."""
    launch.swapped(str(exe))  # fails if Steam can't start it
    return '"%s" %s %%command%%' % target(exe)


def script(program):
    """Return the script. program: LEProc.exe, with its path"""
    program = str(program)
    # Windows reads scripts in an old encoding, unless told otherwise.
    text = _SCRIPT if program.isascii() else _SCRIPT.replace("\n", "\nchcp 65001 >nul\n", 1)
    return text.replace("LEPROC", program.replace("%", "%%")).replace("\n", "\r\n").encode("utf-8")


def profile(name, guid=None):
    """Return a profile as Locale Emulator saves it. name: of the exe"""
    text = _PROFILE % {"name": quoteattr(name + PROFILE), "guid": guid or uuid.uuid4()}
    return b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8")


def _fits(path):
    """True if a script that is there already can start any game in its folder like ours."""
    text = _read(path)
    return "%~1" in text and any(map(is_program, _IN_SCRIPT.findall(text.replace("%%", "%"))))


def _plan_script(exe, program):
    """The part of plan() that only a game which is not from Steam needs."""
    missing = []
    place = exe.with_name(SCRIPT)
    if not os.path.lexists(place):
        missing.append((place, script(program)))
    elif not (place.is_file() and _fits(place)):
        raise LinkError(say("locale.there_is_already_another_in_the_folder", file=SCRIPT))
    place = exe.with_name(MARKER)
    if not os.path.lexists(place):
        missing.append((place, None))
    elif not place.is_dir():
        raise LinkError(say("locale.the_game_has_a_file_called_steam", file=MARKER))
    return missing


def plan(exe, program, script_too=True):
    """Return [(place, contents, or None for a folder)]: what is missing beside the exe.

    script_too: False for a game from Steam. That one can start Locale Emulator directly.
    Changes nothing. Fails if something else is there, because the app never replaces it.
    """
    exe = Path(exe)
    if not is_program(program):
        raise LinkError(say("locale.locale_emulator_was_not_found", program=program or PROGRAM))
    if exe.name.count("%") > 1:
        raise LinkError(say("locale.the_name_of_the_exe_has_several"))
    if script_too and _APOSTROPHES.search(str(exe)):
        raise LinkError(say("locale.the_path_of_the_game_has_an", program=exe))
    if script_too and _APOSTROPHES.search(str(program)):
        raise LinkError(say("locale.the_path_of_locale_emulator_has_an", program=program))
    missing = _plan_script(exe, program) if script_too else []
    place = exe.with_name(exe.name + PROFILE)
    if not os.path.lexists(place):
        missing.append((place, profile(exe.name)))
    elif not place.is_file():
        raise LinkError(say("locale.is_not_a_file_so_locale_emulator", file=place.name))
    return missing


def check_writable(exe):
    """Say early if the app may not create files beside the exe, as in Program Files."""
    try:
        with tempfile.TemporaryFile(dir=Path(exe).parent):
            pass
    except OSError:
        raise LinkError(say("locale.the_app_may_not_create_files_in")) from None


def prepare(exe, program, script_too=True):
    """Create what is missing beside the exe. Doing it again changes nothing."""
    for place, contents in plan(exe, program, script_too):
        try:
            if contents is None:
                place.mkdir()
                continue
            # First under another name, so an interruption can't leave half a file.
            draft = place.with_name("%s.%s.shiroha" % (place.name, uuid.uuid4().hex[:8]))
            try:
                with open(draft, "xb") as handle:
                    handle.write(contents)
                    handle.flush()
                    os.fsync(handle.fileno())
                if os.path.lexists(place):
                    raise LinkError(say("locale.was_created_by_another_program_just_now", file=place.name))
                os.rename(draft, place)
            finally:
                draft.unlink(missing_ok=True)
        except OSError as error:
            raise LinkError(say("locale.could_not_be_created", file=place.name, problem=error.strerror
                                or error)) from None
