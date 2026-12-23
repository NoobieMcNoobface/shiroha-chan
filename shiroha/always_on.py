"""Make the one command that sets up an always-on device. The script itself is in always_on_script.py."""

import ast
import base64
import pkgutil
import re
import zlib

from . import syncthing
from .text import area, say

SCRIPT = "always_on_script.py"


def texts():
    """What the script says, for its TEXTS."""
    return dict(area("always_on_device"), **{"and": say("joins.and")})


def script():
    """The script with its texts, but without comments and descriptions, because the whole of it is pasted."""
    tree = ast.parse(pkgutil.get_data(__package__, SCRIPT).decode("utf-8").replace(
        "\nTEXTS = {}", "\nTEXTS = %r" % texts(), 1))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef)) and ast.get_docstring(node) is not None:
            node.body = node.body[1:] or [ast.Pass()]
    return ast.unparse(tree)


def _word(text):
    """One word for a shell, whatever is in it. A device chooses its name itself."""
    text = "".join(c for c in text if c.isprintable())
    return text if re.fullmatch(r"[\w.,=-]+", text, re.ASCII) else "'%s'" % text.replace("'", "'\"'\"'")


def command(devices, saves_id, games=True, old_versions=True):
    """devices: [(ID, name)] of the devices that it connects to. saves_id: the ID of the synced folder here"""
    packed = base64.b64encode(zlib.compress(script().encode("utf-8"), 9)).decode("ascii")
    words = [_word("%s=%s" % device) for device in devices] + ["--games"] * games \
        + ["--no-old-versions"] * (not old_versions) \
        + ["--saves-id", _word(saves_id)] * (saves_id != syncthing.FOLDER_ID)
    return "python3 -c 'import base64,zlib;exec(zlib.decompress(base64.b64decode(\"%s\")))' %s" % (
        packed, " ".join(words))
