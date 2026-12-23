"""Find out whether a game is running, and wait until it closes. Reading only."""

import os
import re
import sys
import time
from pathlib import Path

from .text import listing, say


def _windows_kernel():
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    return kernel


def _windows_programs():
    import ctypes
    from ctypes import wintypes

    kernel = _windows_kernel()
    kernel.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    listing = kernel.K32EnumProcesses
    listing.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD,
                        ctypes.POINTER(wintypes.DWORD)]
    room = 4096
    while True:
        ids, used = (wintypes.DWORD * room)(), wintypes.DWORD()
        if not listing(ids, ctypes.sizeof(ids), ctypes.byref(used)):
            raise OSError(say("processes.could_not_list_the_running_programs"))
        if used.value < ctypes.sizeof(ids):
            break
        room *= 2
    for number in ids[:used.value // ctypes.sizeof(wintypes.DWORD)]:
        handle = kernel.OpenProcess(0x1000, False, number)  # limited information only
        if not handle:
            continue
        try:
            text, size = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
            if kernel.QueryFullProcessImageNameW(handle, 0, text, ctypes.byref(size)):
                yield number, text.value
        finally:
            kernel.CloseHandle(handle)


def _linux_programs(proc=Path("/proc")):
    """Yield the paths in each command line, with Wine's Z: drive taken off."""
    for folder in proc.iterdir():
        if not folder.name.isdigit():
            continue
        try:
            words = (folder / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        for word in words:
            text = os.fsdecode(word)
            if text[:3].lower() == "z:\\":
                text = text[2:].replace("\\", "/")
            if text.startswith("/"):
                yield int(folder.name), text


def _windows_games():
    """Yield (None, app ID) of the games that Steam says are running, from its marks."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\Apps") as apps:
            for place in range(winreg.QueryInfoKey(apps)[0]):
                try:
                    name = winreg.EnumKey(apps, place)
                    with winreg.OpenKey(apps, name) as app:
                        if winreg.QueryValueEx(app, "Running")[0] and name.isdigit():
                            yield None, int(name)
                except OSError:
                    continue  # this game has no mark
    except OSError:
        return


THIS_APP = re.compile(rb"/(shiroha-chan|shiroha-[0-9a-f]{12}\.pyz)$")


def _linux_games(proc=Path("/proc")):
    """Yield (process number, app ID): Steam starts each game through a program that gets its ID."""
    for folder in proc.iterdir():
        if not folder.name.isdigit():
            continue
        try:
            words = (folder / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        # This app can be in Steam too. It is not a game that has to be closed first.
        if b"SteamLaunch" in words and not any(THIS_APP.search(word) for word in words):
            for word in words:
                if re.fullmatch(rb"AppId=\d+", word):
                    yield int(folder.name), int(word[6:])


class Programs(dict):
    """{path: process numbers} of all running programs, and what Steam says about games."""

    def __init__(self):
        super().__init__()
        self.games = {}  # {app ID: process numbers, if they are known}


def list_programs():
    """Return all running programs, and the games that Steam says are running."""
    found, windows = Programs(), sys.platform == "win32"
    for number, path in _windows_programs() if windows else _linux_programs():
        found.setdefault(path, set()).add(number)
    # A mark can be left behind if Steam was stopped the hard way. Without Steam it means nothing.
    if not windows or any(path.lower().endswith("\\steam.exe") for path in found):
        for number, app_id in _windows_games() if windows else _linux_games():
            found.games.setdefault(app_id, set()).update({number} - {None})
    return found


def wait_for_exit(numbers, seconds, news=None):
    """Sleep, but stop as soon as all these processes have ended.

    The system does the waiting, so this costs next to nothing. A process that
    can't be waited for is left out. Always takes a second, to never run in circles.
    Without any process, news() is called every second, and ends the sleep if it is true.
    """
    end = time.monotonic() + seconds
    least = min(time.monotonic() + 1, end)
    if numbers:
        (_wait_windows if sys.platform == "win32" else _wait_linux)(numbers, end)
        end = least
    while time.monotonic() < end:
        time.sleep(max(0, min(1, end - time.monotonic())))
        if news and not numbers and news():
            return


def _wait_windows(numbers, end):
    import ctypes
    from ctypes import wintypes

    kernel = _windows_kernel()
    handles = [kernel.OpenProcess(0x100000, False, n) for n in sorted(numbers)]  # only to wait
    handles = [handle for handle in handles if handle]
    try:
        some = (wintypes.HANDLE * 64)(*handles[:64])  # Windows can't wait for more at once
        while handles and time.monotonic() < end:
            # One second at a time, or Ctrl+C would have to wait too.
            rest = max(1, int(min(1, end - time.monotonic()) * 1000))
            if kernel.WaitForMultipleObjects(min(len(handles), 64), some, True, rest) != 0x102:
                return
        time.sleep(max(0, end - time.monotonic()))
    finally:
        for handle in handles:
            kernel.CloseHandle(handle)


def _wait_linux(numbers, end):
    import select

    poll, handles = select.poll(), set()
    try:
        for number in numbers:
            try:
                handle = os.pidfd_open(number)
            except (AttributeError, OSError):
                continue
            handles.add(handle)
            poll.register(handle, select.POLLIN)
        open_ones = set(handles)
        while open_ones and time.monotonic() < end:
            for handle, _ in poll.poll(max(1, (end - time.monotonic()) * 1000)):
                poll.unregister(handle)
                open_ones.discard(handle)
        if not handles:
            time.sleep(max(0, end - time.monotonic()))
    finally:
        for handle in handles:
            os.close(handle)


def running_in(folder, programs=None):
    """Return the names of programs that run from this folder."""
    if programs is None:
        programs = list_programs()
    top = os.path.normcase(os.path.realpath(folder)).rstrip(os.sep) + os.sep
    plain_top = os.path.normcase(os.path.normpath(folder)).rstrip(os.sep) + os.sep
    found = set()
    for program in programs:
        path = os.path.normcase(os.path.normpath(program))
        if path.startswith((top, plain_top)):
            found.add(os.path.basename(program))
    return sorted(found)
