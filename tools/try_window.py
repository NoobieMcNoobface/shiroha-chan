"""Open the window on mock folders with a pretend Steam, to try putting a new game into it.

    python -B tools/try_window.py [COPY]

Everything happens in a new temporary folder, which is deleted afterwards. The real Steam, saves
and Syncthing are never looked at. Only the search for titles and pictures is real: it asks
VNDB, Steam's shop and, if you enter a key for it, SteamGridDB. The key is deleted with the folder.
There are also two pretend games from Steam, to try a switcheroo. You can pick any exe. It is not started or changed, and nothing is created beside it. A pretend Locale
Emulator is always found.
COPY: a copy of shortcuts.vdf to start with. It is only read.
"""

import os
import sys
import tempfile
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from PySide6 import QtWidgets  # noqa: E402
from pretend_steam import PretendSteam, add_steam_game, localconfig  # noqa: E402
from shiroha import (backend, japanese, saves, shortcuts, startup, steamchanges, syncthing,  # noqa: E402
                     window)


def main():
    games = Path(sys.argv[1]).read_bytes() if len(sys.argv) > 1 else shortcuts.EMPTY
    sys.stdout.reconfigure(errors="replace")  # not every console can show Japanese
    back = os.getcwd()
    with tempfile.TemporaryDirectory() as folder, \
            mock.patch.object(syncthing, "connect", side_effect=syncthing.SyncthingError(
                "This is only a try-out, without Syncthing.")), \
            mock.patch.object(startup, "supported", return_value=False), \
            mock.patch.object(saves, "windows_user_folders", return_value={}), \
            mock.patch.object(steamchanges.SteamChanges, "locale_emulator",
                              return_value=str(Path(folder) / "LEProc.exe")), \
            mock.patch.object(japanese, "check_writable"), \
            mock.patch.object(japanese, "prepare", side_effect=lambda exe, program, *more: print(
                "Not created in this try-out: %s" % ", ".join(
                    place.name for place, _ in japanese.plan(exe, program, *more)), flush=True)), \
            mock.patch.object(steamchanges, "SETTLE", 2):
        exe = Path(folder) / "Games" / "Steins Gate" / "game.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
        (Path(folder) / "LEProc.exe").touch()
        steam = PretendSteam(Path(folder) / "Steam", games=games)
        for number, name in ((100, "Pretend Novel"), (200, "Pretend Novel with options")):
            (add_steam_game(steam.root, number, name, name) / "game.exe").touch()
        steam.config.write_bytes(localconfig({100: None, 200: "-windowed"}))
        steam.say = lambda text: print("Pretend Steam: %s." % text, flush=True)
        steam._open()
        app = QtWidgets.QApplication(sys.argv[:1])
        made = window.Window(backend.Backend(steam.root, Path(folder) / "state", client=steam))
        made.setWindowTitle("Shiroha-chan: try-out with a pretend Steam")
        os.chdir(exe.parent.parent)  # where the file dialog opens
        made.show()
        try:
            return app.exec()
        finally:
            os.chdir(back)  # first, or the folder can't be deleted
            art = sorted(p.name for p in steam.file.parent.glob("grid/*"))
            print("Launch options in the pretend Steam: %s" % [
                options for options in steam.config.read_text(encoding="utf-8").splitlines()
                if "LaunchOptions" in options and "not this one" not in options])
            print("Pictures in the pretend Steam: %s" % (", ".join(art) or "none"))
            print("The last games in the pretend Steam's list: %s" % ", ".join(
                shortcuts.names(steam.file.read_bytes())[-3:]))


if __name__ == "__main__":
    sys.exit(main())
