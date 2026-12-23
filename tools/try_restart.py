"""Show how games get into Steam: close it, back up, change its list, start it again.

    python -B tools/try_restart.py [COPY]

Everything happens in a new temporary folder, with a pretend Steam. The real Steam is never
looked at. COPY: a copy of shortcuts.vdf to start with. It is only read.
"""

import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pretend_steam import PretendSteam  # noqa: E402
from shiroha import shortcuts, steamchanges  # noqa: E402
from try_shortcut import in_steam  # noqa: E402

NAME = "A new test game"


class PowerCut(BaseException):
    pass


def story(title, games, prepare=lambda steam: None, stop="", later=False):
    print("\n== %s ==" % title)
    with tempfile.TemporaryDirectory() as folder:
        steam = PretendSteam(Path(folder) / "Steam", games=games)
        steam.say = lambda text: print("  " + text + ".")
        steam._open()
        before = steam.memory
        prepare(steam)

        def changes():
            return steamchanges.SteamChanges(steam.root, Path(folder) / "state", steam)

        windows = sys.platform == "win32"
        exe = "D:\\Example\\New Game\\game.exe" if windows else "/example/New Game/game.exe"
        number = shortcuts.new_id(())
        changes().add(steam.account, shortcuts.make(NAME, exe, number, windows))
        if later:
            print("  You press Later. Some time after that, you close Steam yourself.")
            steam._close()
        else:
            print("  You press Restart now.")
            changes().ask()

        def checkpoint(name):
            if name == stop:
                print("  THE APP IS STOPPED right here, and starts again.")
                raise PowerCut

        try:
            with mock.patch.object(steamchanges, "checkpoint", checkpoint):
                changes().work()
        except PowerCut:
            changes().work()
        record, data = changes().read(), steam.file.read_bytes()
        print("  The app says: " + record["message"])
        old = before[:-2]
        good = data.startswith(old) and shortcuts.names(data).count(NAME) == len(record["new"])
        print("  Games in the file: %d. Still waiting: %d. Backups: %d." % (
            len(shortcuts.names(data)), len(record["games"]), len(changes().backups())))
        print("  All games from before are unchanged: %s" % ("yes" if good else "NO"))
        return good


def main(arguments):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    games = shortcuts.EMPTY
    if arguments:
        if in_steam(arguments[0]):
            print("Not done. This is one of Steam's own folders. Use a copy somewhere else.")
            return 1
        games = Path(arguments[0]).read_bytes()

    def playing(steam):
        steam.busy_text = "A game is running."

    def broken(steam):
        steam.bad_starts = 1

    with mock.patch.multiple(steamchanges, SETTLE=0.2, STEADY=0.1, START_WAIT=1, CLOSE_WAIT=1, LOOK=0.01):
        good = [story("Restart now", games), story("Later", games, later=True),
                story("A game is running", games, playing),
                story("Steam does not start after the change", games, broken),
                story("Interrupted while Steam is closed", games, stop="closed"),
                story("Interrupted right after the change", games, stop="written")]
    print("\n%s The real Steam was not touched." % ("All good." if all(good) else "SOMETHING IS WRONG."))
    return 0 if all(good) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
