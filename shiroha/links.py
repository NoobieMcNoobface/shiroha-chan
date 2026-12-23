"""Folder links: junctions on Windows, symlinks on the Deck."""

import os
import stat
import sys

from .text import say


def is_link(path):
    """True for a symlink or a junction. Cloud placeholders are not links."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    tag = getattr(info, "st_reparse_tag", 0)
    return tag != 0 and tag == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)


def link_target(path):
    """Return where a link points, as text."""
    try:
        target = os.readlink(path)
    except OSError:
        return say("links.an_unknown_place")
    return target[4:] if target.startswith("\\\\?\\") else target


def points_to(path, target):
    return is_link(path) and (os.path.normcase(os.path.normpath(link_target(path)))
                              == os.path.normcase(os.path.normpath(str(target))))


def make_link(path, target):
    """Create a link at path. Fails if anything is already there."""
    if os.path.lexists(path):
        raise FileExistsError(say("links.something_is_already_at", folder=path))
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(path))  # needs no admin rights
    else:
        os.symlink(str(target), str(path), target_is_directory=True)


def remove_link(path):
    """Remove only the link. The folder it points to is not touched."""
    if not is_link(path):
        raise OSError(say("links.is_not_a_link", folder=path))
    if sys.platform == "win32":
        os.rmdir(path)
    else:
        os.unlink(path)
