"""Deleting files and folders, for good or into the Recycle Bin or the Trash.

Links are removed as links and never followed, so a link to the synced saves can never
take them along.
"""

import os
import stat
import sys
import time
import urllib.parse
from pathlib import Path

from . import links
from .text import say



def bin_name():
    return say("deleting.recycle_bin") if sys.platform == "win32" else say("deleting.trash")


def size(path):
    """The bytes in a file or a folder. Links are not followed, and count as nothing."""
    try:
        info = os.lstat(path)
    except OSError:
        return 0
    if links.is_link(path):
        return 0
    if not stat.S_ISDIR(info.st_mode):
        return info.st_size
    total, folders = 0, [str(path)]
    while folders:
        try:
            entries = list(os.scandir(folders.pop()))
        except OSError:
            continue
        for entry in entries:
            try:
                if links.is_link(entry.path):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    folders.append(entry.path)
                else:
                    total += entry.stat(follow_symlinks=False).st_size
            except OSError:
                continue
    return total


def delete(path, for_good=True):
    """Delete a file or a folder. for_good=False: into the Recycle Bin or the Trash."""
    path = Path(os.path.abspath(path))
    if not os.path.lexists(path):
        return
    if for_good:
        _for_good(path)
    elif sys.platform == "win32":
        _recycle(path)
    else:
        _trash(path)


def _remove_link(path):
    if sys.platform == "win32":
        try:
            os.rmdir(path)  # a junction, or a link to a folder
            return
        except NotADirectoryError:
            pass
    os.unlink(path)


def _for_good(path):
    if links.is_link(path):
        _remove_link(path)
        return
    if not stat.S_ISDIR(os.lstat(path).st_mode):
        try:
            os.unlink(path)
        except PermissionError:  # read-only on Windows
            os.chmod(path, stat.S_IWRITE)
            os.unlink(path)
        return
    if sys.platform != "win32" and not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        os.chmod(path, stat.S_IRWXU)  # else nothing in it can be deleted
    for entry in list(os.scandir(path)):
        _for_good(Path(entry.path))
    try:
        os.rmdir(path)
    except PermissionError:  # read-only on Windows
        os.chmod(path, stat.S_IRWXU)
        os.rmdir(path)


def _recycle(path):
    import ctypes
    from ctypes import wintypes

    class Operation(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_uint16),
                    ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR)]

    delete_it, silent, no_question, undo, warn_if_for_good = 3, 0x4, 0x10, 0x40, 0x4000
    # Windows asks before it deletes something for good because it does not fit into the Recycle Bin.
    operation = Operation(None, delete_it, str(path) + "\0", None,
                          silent | no_question | undo | warn_if_for_good, False, None, None)
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
    if result or operation.fAnyOperationsAborted or os.path.lexists(path):
        raise OSError(say("deleting.could_not_be_moved_to_the_recycle", folder=path))


def _nearest(path):
    while not os.path.lexists(path) and path.parent != path:
        path = path.parent
    return path


def _trash_of(path):
    """Return (the Trash folder, the path to write into its note)."""
    home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "Trash"
    device = os.lstat(path).st_dev
    if os.stat(_nearest(home)).st_dev == device:
        return home, str(path)
    top = path.parent
    while top.parent != top and os.lstat(top.parent).st_dev == device:
        top = top.parent
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return top / (".Trash-%d" % uid), path.relative_to(top).as_posix()


def _trash(path):
    """Like a file manager does it, so it shows in the Trash and can be put back from there."""
    trash, shown = _trash_of(path)
    for part in ("files", "info"):
        (trash / part).mkdir(mode=0o700, parents=True, exist_ok=True)
    name, number = path.name, 1
    while True:
        note = trash / "info" / (name + ".trashinfo")
        try:
            handle = os.open(note, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            number += 1
            name = "%s.%d" % (path.name, number)
            continue
        if os.path.lexists(trash / "files" / name):
            os.close(handle)
            os.unlink(note)
            number += 1
            name = "%s.%d" % (path.name, number)
            continue
        break
    with os.fdopen(handle, "w", encoding="utf-8") as text:
        text.write("[Trash Info]\nPath=%s\nDeletionDate=%s\n"
                   % (urllib.parse.quote(shown), time.strftime("%Y-%m-%dT%H:%M:%S")))
    try:
        os.rename(path, trash / "files" / name)
    except OSError:
        os.unlink(note)
        raise
