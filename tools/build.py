"""Pack the app into one file, dist/shiroha.pyz, which Python can run directly.

Only Python files and the texts (strings/*.toml) from the shiroha folder go in, so nothing private can.

With the word steam-check or steam-close-test it packs that tool for the Deck instead, such as
tools/steam_check.py into dist/steam-check.pyz.
"""

import os
import sys
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from shiroha import startup  # noqa: E402


def build(target=PROJECT / "dist" / "shiroha.pyz"):
    return startup.pack(target, startup.modules(PROJECT / "shiroha"))


TOOLS = ("steam-check", "steam-close-test")


def build_tool(name, target=None):
    """Pack a tool for the Deck, with the parts of the app that it uses."""
    target = target or PROJECT / "dist" / (name + ".pyz")
    files = startup.modules(PROJECT / "shiroha")
    files["__main__.py"] = (
        PROJECT / "tools" / (name.replace("-", "_") + ".py")).read_bytes()
    target.parent.mkdir(parents=True, exist_ok=True)
    draft = target.with_suffix(".draft")
    with zipfile.ZipFile(draft, "w") as packed:
        for name, content in sorted(files.items()):
            packed.writestr(zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0)), content, zipfile.ZIP_DEFLATED)
    os.replace(draft, target)
    return target


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1] in TOOLS:
        print(build_tool(sys.argv[1]))
        sys.exit()
    if len(sys.argv) > 1:  # don't replace a build by accident
        sys.exit(__doc__)
    print(build())
