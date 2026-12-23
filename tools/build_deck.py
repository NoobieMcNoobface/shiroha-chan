"""Pack the app for a Steam Deck: dist/Shiroha-chan-Steam-Deck.tar.gz

It has a file to double-click in Desktop Mode, and the app beside it. A .tar.gz keeps the mark that says the
file may be started, and browsers don't rename it, as some do with a single .desktop file.
"""

import io
import os
import sys
import tarfile
import tempfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from shiroha import builds, startup  # noqa: E402
from shiroha.text import say  # noqa: E402

FOLDER = "Shiroha-chan"
APP = "shiroha.pyz"

# %k is the place of this file. Konsole shows the download, and the questions come in their own windows.
INSTALL = """[Desktop Entry]
Type=Application
Name=%(name)s
Comment=%(about)s
Icon=system-software-install
Terminal=true
Exec=sh -c 'cd "$(dirname "$1")" && if [ -f %(app)s ]; then exec /usr/bin/python3 %(app)s install --ask; \
else kdialog --title "%(title)s" --error "%(missing)s"; fi' sh %%k
"""


def licence():
    """What goes with every copy of the app: whose it is, where its code is, and the whole GPL."""
    return ("Shiroha-chan is free software under the GNU General Public License, version 3, which follows below.\n"
            "It comes without any warranty. Its source code: https://github.com/%s\n"
            "The pictures are not under this license: see PICTURES.md there.\n\n\n%s" % (
                builds.REPOSITORY, (PROJECT / "LICENSE").read_text(encoding="utf-8")))


def install_file():
    return (INSTALL % {"app": APP, "name": say("deck_installer.install_shiroha_chan"),
                       "about": say("deck.syncs_the_saves_of_visual_novels"), "title": say("common.shiroha_chan"),
                       "missing": say("deck_installer.extract_the_whole_folder_first")}).encode()


def build(target=PROJECT / "dist" / "Shiroha-chan-Steam-Deck.tar.gz", modules=None):
    with tempfile.TemporaryDirectory() as folder:
        app = startup.pack(Path(folder) / APP, modules or startup.modules(PROJECT / "shiroha")).read_bytes()
    target.parent.mkdir(parents=True, exist_ok=True)
    draft = target.with_name(target.name + ".draft")
    with tarfile.open(draft, "w:gz") as packed:
        for name, content, mode in (("Install Shiroha-chan.desktop", install_file(), 0o755), (APP, app, 0o644),
                                    ("LICENSE.txt", licence().encode(), 0o644)):
            entry = tarfile.TarInfo("%s/%s" % (FOLDER, name))  # without a user name or a time of this computer
            entry.size, entry.mode, entry.mtime = len(content), mode, 1577836800
            packed.addfile(entry, io.BytesIO(content))
    os.replace(draft, target)
    return target


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(__doc__)
    print(build())
