"""Let the app pair two real Syncthings on this computer and share made-up files between them.

    python -B tools/try_real_syncthing.py PATH_OF_SYNCTHING [--windows]

It copies that program into a new temporary folder and starts it three times from there: a PC, a Deck and an always-on device. All have their own
settings, folders and ports. They only listen on this computer, and internet discovery, relays, updates
and reports are off. The Syncthing that is in use, Steam and saves are never looked at. In the end all
are stopped and the folder is deleted.

Two Syncthings on one computer can't hear each other's announcements, because only one program can listen
on a port. So this script passes the same announcements on to them, in Syncthing's own format.
--windows: open a window for each of the two and try it by hand, instead of the test. It ends when both
windows are closed. A phone can scan the QR code there, but can't connect to it.
"""

import copy
import os
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from base64 import b32decode
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from shiroha import always_on, backend, pairing, saves, startup, steam, syncthing  # noqa: E402

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def free_port(kind):
    with socket.socket(socket.AF_INET, kind) as made:
        made.bind(("127.0.0.1", 0))
        return made.getsockname()[1]


class Real:
    """One separate copy of Syncthing, and the app that belongs to it."""

    def __init__(self, program, base, name, place="syncthing"):
        self.base, self.name, self.program = base / name, name, program
        self.home, self.process = self.base / place, None
        self.home.mkdir(parents=True)
        self.surroundings = dict(os.environ, STNOUPGRADE="1", STNOBROWSER="1", STNORESTART="1")
        subprocess.run([str(program), "generate", "--home", str(self.home), "--no-port-probing"], check=True,
                       env=self.surroundings, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=HIDDEN, timeout=30)
        self.gui, self.tcp = free_port(socket.SOCK_STREAM), free_port(socket.SOCK_STREAM)
        self.udp = free_port(socket.SOCK_DGRAM)
        self._set_up()
        self.client = syncthing.Client(self.home / "config.xml")
        self.app = backend.Backend(base / "no Steam", self.base / "state", connect=lambda: self.client)
        self.app.library = steam.Library(base, [], [], [])  # no games

    def _set_up(self):
        file = self.home / "config.xml"
        tree = ElementTree.parse(file)
        root = tree.getroot()
        root.find("gui/address").text = "127.0.0.1:%d" % self.gui
        for device in root.findall("device"):  # or it would have the name of this computer
            device.set("name", self.name)
        options = root.find("options")
        for name, value in {
                "listenAddress": "tcp://127.0.0.1:%d" % self.tcp, "globalAnnounceEnabled": "false",
                "localAnnounceEnabled": "true", "localAnnouncePort": str(self.udp),
                "localAnnounceMCAddr": "[ff12::8384]:%d" % self.udp, "relaysEnabled": "false",
                "natEnabled": "false", "crashReportingEnabled": "false", "autoUpgradeIntervalH": "0",
                "urAccepted": "-1", "startBrowser": "false", "reconnectionIntervalS": "5",
                "announceLANAddresses": "false"}.items():
            for old in options.findall(name):
                options.remove(old)
            ElementTree.SubElement(options, name).text = value
        tree.write(file, encoding="utf-8")

    def start(self):
        self.process = subprocess.Popen(
            [str(self.program), "serve", "--home", str(self.home), "--no-browser", "--no-restart", "--no-upgrade"],
            env=self.surroundings, stdin=subprocess.DEVNULL, stdout=open(self.base / "log.txt", "wb"),
            stderr=subprocess.STDOUT, creationflags=HIDDEN)

    def answers(self):
        try:
            self.id = self.client.call("/rest/system/status")["myID"]
        except syncthing.SyncthingError:
            return False
        return True

    def stop(self):
        if self.process is None:
            return
        try:
            self.client.call("/rest/system/shutdown", "POST")
            self.process.wait(20)
        except (syncthing.SyncthingError, subprocess.TimeoutExpired):
            if os.name == "nt":  # only this process and what it started
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.process.pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.process.kill()
            self.process.wait(10)

    def hears(self, other):
        """Pass on what the other one announces: its ID and where it listens."""
        def part(number, data):
            return bytes([number << 3 | 2, len(data)]) + data

        key = b32decode("".join(p[:13] for p in [other.id.replace("-", "")[n:n + 14] for n in range(0, 56, 14)])
                        + "====")
        packet = bytes.fromhex("2EA7D90B") + part(1, key) + part(
            2, b"tcp://127.0.0.1:%d" % other.tcp) + bytes([3 << 3, 1])
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
            sender.sendto(packet, ("127.0.0.1", self.udp))


def read_qr(png):
    """Read the text in a QR code of the size that an ID needs: version 4 with error correction M."""
    from PySide6.QtGui import QImage
    image = QImage.fromData(png)
    dark = [[image.pixelColor(x, y).lightness() < 128 for x in range(image.width())] for y in range(image.height())]
    top = next(y for y, line in enumerate(dark) if any(line))
    left = dark[top].index(True)
    step = dark[top][left:].index(False) // 7  # the corner is 7 modules wide
    size = (image.width() - 2 * left) // step
    grid = [[dark[top + step * y + step // 2][left + step * x + step // 2] for x in range(size)] for y in range(size)]
    bits = [grid[8][x] for x in (0, 1, 2, 3, 4, 5, 7, 8)] + [grid[y][8] for y in (7, 5, 4, 3, 2, 1, 0)]
    form = int("".join(str(int(b)) for b in bits), 2) ^ 0x5412
    if size != 33 or form >> 13 != 0:
        raise AssertionError("The QR code has another size than expected.")
    mask = (lambda y, x: (y + x) % 2, lambda y, x: y % 2, lambda y, x: x % 3, lambda y, x: (y + x) % 3,
            lambda y, x: (y // 2 + x // 3) % 2, lambda y, x: y * x % 2 + y * x % 3,
            lambda y, x: (y * x % 2 + y * x % 3) % 2, lambda y, x: ((y + x) % 2 + y * x % 3) % 2)[form >> 10 & 7]

    def fixed(y, x):
        return y < 9 and (x < 9 or x >= size - 8) or y >= size - 8 and x < 9 or 6 in (y, x) \
            or abs(y - size + 7) < 3 and abs(x - size + 7) < 3

    found, up = [], True
    for right in [x for x in range(size - 1, 0, -2) if x > 6] + [5, 3, 1]:
        for y in range(size - 1, -1, -1) if up else range(size):
            found += [grid[y][x] ^ (mask(y, x) == 0) for x in (right, right - 1) if not fixed(y, x)]
        up = not up
    words = [found[n:n + 8] for n in range(0, 512, 8)]  # two blocks of 32, one word of each in turn
    data = "".join(str(int(b)) for word in words[0::2] + words[1::2] for b in word)
    letters = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ $%*+-./:"
    if data[:4] != "0010":
        raise AssertionError("The QR code holds its text in another way than expected.")
    count, place, text = int(data[4:13], 2), 13, ""
    while len(text) < count:
        long = 11 if count - len(text) > 1 else 6
        number = int(data[place:place + long], 2)
        text += (letters[number // 45] if long == 11 else "") + letters[number % 45]
        place += long
    return text


def wait(what, look, seconds=30, between=lambda: None):
    """Wait until look() returns something true, and return that."""
    began = time.monotonic()
    while True:
        between()
        found = look()
        if found:
            print("ok   %-62s %4.1f s" % (what, time.monotonic() - began), flush=True)
            return found
        if time.monotonic() - began > seconds:
            raise AssertionError("%s: not after %d seconds" % (what, seconds))
        time.sleep(0.3)


def check(what, good):
    if not good:
        raise AssertionError(what)
    print("ok   " + what, flush=True)


def carry_out(app, change):
    if change.problems:
        raise AssertionError(" ".join(change.problems))
    app.do(change)


def quiet(settings):
    """All settings without the lists that pairing changes."""
    return {key: value for key, value in settings.items() if key not in ("devices", "remoteIgnoredDevices")}


def try_it(pc, deck):
    for one in (pc, deck):
        one.start()
    for one in (pc, deck):
        wait("%s: Syncthing answers" % one.name, one.answers)
    check("the real Syncthing accepts the IDs as the app writes them",
          all(pairing.full_id(one.id) == one.id for one in (pc, deck)))
    check("the QR code for a phone holds exactly the ID", read_qr(pc.app.qr_code()) == pc.id)
    before = {one.name: quiet(copy.deepcopy(one.client.call("/rest/config"))) for one in (pc, deck)}

    def announce():
        pc.hears(deck)
        deck.hears(pc)

    for one in (pc, deck):
        check("%s: the first-run screen sees that Syncthing runs" % one.name,
              list(one.app.first_steps().done) == ["syncthing"])

    wait("PC: finds the Deck nearby", lambda: deck.id in pc.app.around().nearby, between=announce)
    carry_out(pc.app, pc.app.pair(deck.id))
    asked = wait("Deck: shows the request, with the name", lambda: [
        r for r in deck.app.around().requests if (r.id, r.name) == (pc.id, pc.name)], between=announce)
    check("Deck: the request is under Needs attention too",
          [r.text for r in deck.app.first_steps().waiting.requests] == ["PC wants to connect to this device."])
    check("Deck: is not paired by itself", all(d.id != pc.id for d in deck.app.devices().others))

    deck.app.dismiss_device(asked[0])
    asked = wait("Deck: a dismissed request comes back", lambda: deck.app.around().requests, 90, announce)
    carry_out(deck.app, deck.app.ignore_device(asked[0]))
    check("Deck: an ignored request is gone", not deck.app.around().requests)
    check("Deck: ignoring changed no other setting", quiet(deck.client.call("/rest/config")) == before["Deck"])

    carry_out(deck.app, deck.app.pair(pc.id))
    check("Deck: adding it takes it off the ignored ones", not deck.client.call("/rest/config")["remoteIgnoredDevices"])
    for one, other in ((pc, deck), (deck, pc)):
        wait("%s: is connected and knows the name" % one.name, lambda: any(
            d.name == other.name for d in one.app.devices().others) and one.client.call(
            "/rest/system/connections")["connections"][other.id]["connected"], 90, announce)
        made = next(d for d in one.client.call("/rest/config/devices") if d["deviceID"] == other.id)
        check("%s: accepts no folders and no devices by itself" % one.name,
              not made["autoAcceptFolders"] and not made["introducer"])
        check("%s: pairing changed no other setting" % one.name,
              quiet(one.client.call("/rest/config")) == before[one.name])

    carry_out(pc.app, pc.app.share(deck.id, True, True, pc.base / "saves", pc.base / "transfer"))
    offer = wait("Deck: sees what the PC offers", lambda: [
        d for d in deck.app.devices().others if d.offers_saves and d.offers_games], 60)
    check("Deck: the offer is under Needs attention too",
          [o.text for o in deck.app.first_steps().waiting.offers] == [
              "PC wants to share its saves and games with this device."])
    check("Deck: has no folder by itself", not deck.client.call("/rest/config/folders"))
    carry_out(deck.app, deck.app.share(offer[0].id, True, True, deck.base / "saves", deck.base / "transfer"))
    for one, other, name in ((pc, deck, "from the PC"), (deck, pc, "from the Deck")):
        for folder, start_scan in (("saves", syncthing.scan), ("transfer", syncthing.scan_transfer)):
            place = one.base / folder / ("made up セーブ " + name) / "1.sav"
            place.parent.mkdir()
            place.write_bytes(name.encode() * 1000)
            start_scan(one.client)
            there = other.base / place.relative_to(one.base)
            wait("a file %s arrives in %s" % (name, folder), lambda: there.is_file()
                 and there.read_bytes() == place.read_bytes(), 90)
    for one in (pc, deck):
        others = one.app.devices().others
        check("%s: both folders are shared, and nothing is offered any more" % one.name, len(others) == 1 and
              others[0].shared and others[0].games and not others[0].offers_saves and not others[0].offers_games)
        check("%s: the first-run screen knows that too" % one.name, "pairing" in one.app.first_steps().done)


def try_always_on(pc, deck, pi):
    """The command runs against a Syncthing that is there already. Installing one is not tried."""
    pi.start()
    wait("Pi: Syncthing answers", pi.answers)
    own, others, saves_id = pc.app.always_on()
    words = shlex.split(always_on.command([own] + others, saves_id))
    check("the command connects to the PC and the Deck", [w.partition("=")[2] for w in words[3:5]] == ["PC", "Deck"])

    def paste(*more):
        done = subprocess.run([sys.executable, *words[1:], *more], capture_output=True, creationflags=HIDDEN,
                              timeout=60, env=dict(os.environ, HOME=str(pi.base), USERPROFILE=str(pi.base)))
        return done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")

    def facts():
        return {key: value for key, value in pi.client.call("/rest/config").items()}

    before = facts()
    code, text = paste("--preview")
    check("Pi: a preview changes nothing", code == 0 and "nothing was changed" in text and facts() == before)
    code, text = paste()
    check("Pi: the command works, and shows the ID", code == 0 and pi.id[:15] in text)
    once = facts()
    code, text = paste()
    check("Pi: running it again changes nothing", code == 0 and facts() == once)
    folders = {f["id"]: f for f in once["folders"]}
    saves = folders[saves_id]
    check("Pi: keeps old versions and every conflict copy of saves, and no old versions of games",
          saves["versioning"]["type"] == "staggered" and saves["versioning"]["params"] == {"maxAge": "0"}
          and saves["maxConflicts"] == -1 and not folders[syncthing.TRANSFER_ID]["versioning"]["type"])
    check("Pi: games leave room for saves", not syncthing.leaves_too_little(folders[syncthing.TRANSFER_ID]))
    check("Pi: accepts nothing by itself", not any(
        d["autoAcceptFolders"] or d["introducer"] for d in once["devices"]))

    def announce():
        for one in (pc, deck):
            pi.hears(one)
            one.hears(pi)

    for one in (pc, deck):
        asked = wait("%s: shows the request of the Pi" % one.name, lambda: [
            r for r in one.app.around().requests if r.id == pi.id], 90, announce)
        carry_out(one.app, one.app.pair(asked[0].id))
        offer = wait("%s: sees what the Pi offers" % one.name, lambda: [
            d for d in one.app.devices().others if d.id == pi.id and d.offers_saves and d.offers_games],
            90, announce)
        carry_out(one.app, one.app.share(offer[0].id, True, True))
    old = [p.relative_to(pc.base) for p in (pc.base / "saves").rglob("1.sav")]
    there = [pi.base / "Shiroha-chan saves" / p.relative_to("saves") for p in old]
    wait("Pi: gets the saves that were there before", lambda: len(there) == 2 and all(p.is_file() for p in there), 90)
    pc.stop()
    place = deck.base / "saves" / "while the PC is off" / "1.sav"
    place.parent.mkdir()
    place.write_bytes(b"deck" * 1000)
    syncthing.scan(deck.client)
    copy_there = pi.base / "Shiroha-chan saves" / "while the PC is off" / "1.sav"
    wait("Pi: gets a save of the Deck while the PC is off", copy_there.is_file, 60)
    deck.stop()
    pc.start()
    wait("PC: Syncthing answers again, with the Deck off", pc.answers)
    wait("PC: gets that save from the Pi", (pc.base / "saves" / "while the PC is off" / "1.sav").is_file, 90,
         announce)


def by_hand(pc, deck):
    """Open a window for each of the two."""
    from PySide6 import QtCore, QtWidgets
    from try_pairing import open_windows
    for one in (pc, deck):
        one.start()
        wait("%s: Syncthing answers" % one.name, one.answers)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    windows = open_windows(pc.base.parent, {"Separate %s" % one.name: one.client for one in (pc, deck)})
    timer = QtCore.QTimer(interval=5000)
    timer.timeout.connect(lambda: (pc.hears(deck), deck.hears(pc)))
    timer.start()
    app.exec()
    for made in windows:
        made.pool.waitForDone()


def main():
    if len(sys.argv) not in (2, 3) or not Path(sys.argv[1]).is_file() or sys.argv[2:] not in ([], ["--windows"]):
        sys.exit(__doc__)
    base, failed = Path(os.path.realpath(tempfile.mkdtemp(prefix="shiroha-try-"))), False
    pair = []
    with mock.patch.object(syncthing, "connect", side_effect=syncthing.SyncthingError("Not in this test.")), \
            mock.patch.object(syncthing, "find_config", return_value=None), \
            mock.patch.object(startup, "supported", return_value=False), \
            mock.patch.object(saves, "windows_user_folders", return_value={}):
        try:
            program = base / Path(sys.argv[1]).name
            shutil.copy2(sys.argv[1], program)
            for name in ("PC", "Deck") + ("Pi",) * (not sys.argv[2:]):
                pair.append(Real(program, base, name, ".local/state/syncthing" if name == "Pi" else "syncthing"))
            if sys.argv[2:]:
                by_hand(*pair)
            else:
                try_it(*pair[:2])
                try_always_on(*pair)
                print("Everything worked.")
        except (AssertionError, syncthing.SyncthingError, OSError) as error:
            failed = True
            print("FAILED: %s" % str(error).replace(str(base), "(the folder of this test)"))
        finally:
            for one in pair:
                one.stop()
            for _ in range(20):  # Windows lets go of the files a moment later
                shutil.rmtree(base, ignore_errors=True)
                if not base.exists():
                    break
                time.sleep(0.5)
            print("All copies are stopped. %s" % (
                "Their folder is still there: %s" % base if base.exists() else "Their folder is deleted."))
    return failed


if __name__ == "__main__":
    sys.exit(main())
