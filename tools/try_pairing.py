"""Open two windows, a pretend PC and a pretend Deck, to try the first run: pairing them and choosing what each gets.

    python -B tools/try_pairing.py [--hidden] [--new]

Everything happens in a new temporary folder, which is deleted afterwards. No files travel between the two.
Keep the suggested folders: another place that you choose would really be created. Both windows use a pretend
Syncthing that only exists in memory. The real Syncthing, Steam and saves are never looked at.
--hidden: the two can't find each other, like with a VPN, so one ID has to be pasted.
--new: neither has Syncthing. It is "installed" by itself after half a minute.
"""

import sys
import tempfile
import time
from functools import partial
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from PySide6 import QtWidgets  # noqa: E402
from pretend_steam import PretendSteam  # noqa: E402
from pretend_syncthing import Network, PretendSyncthing  # noqa: E402
from shiroha import backend, saves, startup, syncthing, window  # noqa: E402


INSTALLING = 30  # seconds with --new


def open_windows(folder, clients, installed_at=0.0):
    """clients: {name: what stands for its Syncthing}. installed_at: until then there is no Syncthing"""
    def connect(client):
        if time.monotonic() < installed_at:
            raise syncthing.NotInstalled("There is no Syncthing yet in this try-out.")
        return client

    made = []
    for number, (name, client) in enumerate(clients.items()):
        steam = PretendSteam(folder / name / "Steam")
        work = backend.Backend(steam.root, folder / name / "state", connect=partial(connect, client),
                               client=steam)
        deck = "Deck" in name
        work.system = lambda deck=deck: "linux" if deck else "win32"
        work.syncthing_in_game_mode = lambda: False
        work.suggested_place = lambda name=name: folder / name / syncthing.LABEL
        work.suggested_transfer = lambda saves=None, name=name: folder / name / syncthing.TRANSFER_LABEL
        one = window.Window(work)
        one.setWindowTitle("Shiroha-chan: %s (try-out)" % name)
        one.resize(1000, 760)
        one.move(40 + 480 * number, 40 + 60 * number)
        one.show()
        made.append(one)
    return made


def main():
    with tempfile.TemporaryDirectory() as folder, \
            mock.patch.object(syncthing, "connect", side_effect=syncthing.SyncthingError(
                "This is only a try-out, without Syncthing.")), \
            mock.patch.object(startup, "supported", return_value=False), \
            mock.patch.object(saves, "windows_user_folders", return_value={}):
        app = QtWidgets.QApplication(sys.argv[:1])
        network = Network()
        windows = open_windows(Path(folder), {name: PretendSyncthing(
            name, network, visible="--hidden" not in sys.argv[1:]) for name in ("Pretend PC", "Pretend Deck")},
            time.monotonic() + INSTALLING if "--new" in sys.argv[1:] else 0.0)
        code = app.exec()
        for one, member in zip(windows, network.members):
            one.pool.waitForDone()
            print("%s knows: %s" % (member.name, ", ".join(
                d["name"] or "(no name yet)" for key, d in member.known().items() if key != member.id)
                or "no other device"))
            for folder in member.settings["folders"]:
                print("    shares %s with: %s" % (folder["label"], ", ".join(
                    m.name for m in network.members if m is not member and member.shares(folder["id"], m))
                    or "nobody"))
        return code


if __name__ == "__main__":
    sys.exit(main())
