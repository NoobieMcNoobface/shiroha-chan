"""Measure how fast saves go between devices when the network of one comes back. Uses real Syncthings.

    python -B tools/try_speed.py PATH_OF_SYNCTHING [SECONDS_OFFLINE ...] [--fetch-at-once]

Like try_real_syncthing.py, it copies that program into a new temporary folder and only uses made-up files. The
Syncthing that is in use, Steam and saves are never looked at. Several pairs of a PC and a Pi run at once.
Between the two of a pair is a network that this script can cut: what is sent then gets lost, and neither side
is told, like when a PC loses its network or sleeps. --fetch-at-once: without Syncthing's wait of a second before
it fetches a file.
"""

import os
import random
import select
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import mock

import try_real_syncthing as real
from shiroha import syncthing

ANNOUNCE = 30  # seconds between two announcements of a Syncthing, and how long they count
COUNTS = 90
GIVE_UP = 400


def next_try(since, now):
    """When TCP sends something again that got no answer. It waits twice as long each time, up to 2 minutes."""
    pause = 0.2
    while since <= now:
        since, pause = since + pause, min(pause * 2, 120)
    return since


class Wire:
    """A port that leads to the one of a device, over a network that can be cut."""

    def __init__(self, network, target, dialer):
        self.network, self.target, self.dialer, self.pairs = network, target, dialer, []
        self.port, self.server = real.free_port(socket.SOCK_STREAM), None
        self.open()
        threading.Thread(target=self.accept, daemon=True).start()

    def open(self):
        server = socket.create_server(("127.0.0.1", self.port))
        server.settimeout(0.2)
        self.server = server

    def accept(self):
        while not self.network.over:
            server = self.server
            if not self.network.up or server is None:
                time.sleep(0.05)
                continue
            try:
                near, _ = server.accept()
                far = socket.create_connection(("127.0.0.1", self.target), 5)
            except OSError:
                continue
            threading.Thread(target=self.carry, args=(near, far), daemon=True).start()

    def carry(self, near, far):
        """near: the side that dialled"""
        cuts, lost = self.network.cuts, {near: None, far: None}
        other, alive = {near: far, far: near}, {near, far}
        sides = {near: self.dialer, far: "Pi" if self.dialer == "PC" else "PC"}
        while alive and not self.network.over:
            now, broken = time.monotonic(), self.network.cuts != cuts
            if broken and self.network.told in [sides[s] for s in alive]:  # its own network card was off
                for side in [s for s in alive if sides[s] == self.network.told]:
                    side.close()
                    alive.discard(side)
                continue
            if broken and self.network.up:
                for side in list(alive):  # the other one knows nothing of this connection any more
                    if lost[side] is not None and now >= next_try(lost[side], self.network.back):
                        side.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, b"\1\0\0\0" if os.name == "nt" else bytes(
                            [1, 0, 0, 0, 0, 0, 0, 0]))
                        side.close()
                        alive.discard(side)
            for side in select.select(list(alive), [], [], 0.05)[0] if alive else ():
                try:
                    data = side.recv(65536)
                except OSError:
                    data = b""
                if not data:
                    side.close()
                    alive.discard(side)
                    if not broken:
                        other[side].close()
                        alive.clear()
                elif broken:
                    lost[side] = now if lost[side] is None else lost[side]
                else:
                    try:
                        other[side].sendall(data)
                    except OSError:
                        pass


class Network:
    def __init__(self, pc, pi):
        self.pc, self.pi, self.up, self.over, self.cuts, self.back, self.told = pc, pi, True, False, 0, 0, None
        self.to_pi, self.to_pc = Wire(self, pi.tcp, "PC"), Wire(self, pc.tcp, "Pi")
        self.heard = {pc.name: -1000.0, pi.name: -1000.0}
        for one in (pc, pi):
            threading.Thread(target=self.announce, args=(one,), daemon=True).start()

    def announce(self, one):
        time.sleep(random.random() * ANNOUNCE if self.cuts else 0)
        while not self.over:
            self.tell(one)
            time.sleep(ANNOUNCE)

    def tell(self, one):
        """one announces itself. The other answers at once if it had not heard of it for a while."""
        other, wire = (self.pi, self.to_pc) if one is self.pc else (self.pc, self.to_pi)
        if not self.up:
            return
        real_port, one.tcp = one.tcp, wire.port
        try:
            other.hears(one)
        finally:
            one.tcp = real_port
        new = time.monotonic() - self.heard[one.name] > COUNTS
        self.heard[one.name] = time.monotonic()
        if new:
            self.tell(other)

    def cut(self, told=None):
        """told: the device whose own network card is off, so that it knows"""
        self.up, self.told = False, told
        self.cuts += 1
        for wire in (self.to_pi, self.to_pc):
            server, wire.server = wire.server, None
            server.close()

    def restore(self):
        for wire in (self.to_pi, self.to_pc):
            wire.open()
        self.back, self.up = time.monotonic(), True


def until(look, seconds):
    began = time.monotonic()
    while time.monotonic() - began < seconds:
        try:
            if look():
                return time.monotonic() - began
        except syncthing.SyncthingError:
            pass
        time.sleep(0.05)
    return None


def linked(one, other):
    """How many connections it believes to have. Syncthing makes 3, one after the other."""
    found = one.client.call("/rest/system/connections")["connections"].get(other.id, {})
    return len(found.get("secondary") or ()) + 1 if found.get("connected") else 0


def pair(program, base, number, offline, pending, told, results):
    base = base / str(number)
    base.mkdir()
    pc, pi = (real.Real(program, base, name) for name in ("PC", "Pi"))
    network = None
    try:
        for one in (pc, pi):
            one.start()
            if until(one.answers, 40) is None:
                raise AssertionError("%s does not answer" % one.name)
            one.client.call("/rest/config/options", "PATCH", {"reconnectionIntervalS": 20})  # what users have
        network, more = Network(pc, pi), {"pullerDelayS": 0.01} if "--fetch-at-once" in sys.argv else {}
        for one, other in ((pc, pi), (pi, pc)):
            one.client.call("/rest/config/devices", "POST", dict(
                one.client.call("/rest/config/defaults/device"), deviceID=other.id, name=other.name))
            (one.base / "saves").mkdir()
            one.client.call("/rest/config/folders", "POST", dict(
                one.client.call("/rest/config/defaults/folder"), id=syncthing.FOLDER_ID, label="saves",
                path=str(one.base / "saves"), devices=[{"deviceID": one.id}, {"deviceID": other.id}], **more))
        if until(lambda: linked(pc, pi) and linked(pi, pc), 90) is None:
            raise AssertionError("not connected in the beginning")
        game = "Novel/1.sav"
        (pi.base / "saves/Novel").mkdir()

        def save(text):
            (pi.base / "saves" / game).write_bytes(text)
            syncthing.scan(pi.client, "Novel")
            return lambda: (pc.base / "saves" / game).read_bytes() == text if (pc.base / "saves" / game).exists() else False

        direct = until(save(b"first" * 1000), 60)
        full = until(lambda: linked(pc, pi) == linked(pi, pc) == 3, 150) is not None
        network.cut("PC" if told else None)
        time.sleep(offline / 12)
        there = save(b"second" * 1000) if pending else None
        time.sleep(offline * 11 / 12)
        believed = linked(pi, pc)
        network.restore()
        there = there or save(b"second" * 1000)
        results[number] = (offline, pending, told, direct, until(there, GIVE_UP), full, believed)
    except (AssertionError, syncthing.SyncthingError, OSError) as error:
        results[number] = "FAILED: %s" % str(error).replace(str(base), "")
    finally:
        if network:
            network.over = True
        for one in (pc, pi):
            one.stop()


def main():
    words = [w for w in sys.argv[1:] if not w.startswith("--")]
    if not words or not Path(words[0]).is_file():
        sys.exit(__doc__)
    lengths = [float(word) for word in words[1:]] or [20, 240]
    base, results = Path(os.path.realpath(tempfile.mkdtemp(prefix="shiroha-speed-"))), {}
    with mock.patch.object(syncthing, "connect", side_effect=syncthing.SyncthingError("Not in this test.")), \
            mock.patch.object(syncthing, "find_config", return_value=None):
        try:
            program = base / Path(words[0]).name
            shutil.copy2(words[0], program)
            cases = [(length, pending, told) for length in lengths for pending in (True, False)
                     for told in (True, False)]
            threads = [threading.Thread(target=pair, args=(program, base, n, *case, results))
                       for n, case in enumerate(cases)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        finally:
            for _ in range(20):
                shutil.rmtree(base, ignore_errors=True)
                if not base.exists():
                    break
                time.sleep(0.5)
    print("offline | save made while offline | the PC knew it was offline | while connected | after coming back | connections the Pi still believed in")
    for number in sorted(results):
        found = results[number]
        if isinstance(found, str):
            print(found)
            continue
        print("%5d s | %-23s | %-26s | %13.1f s | %-17s | %s" % (
            found[0], "yes" if found[1] else "no, right after", "yes" if found[2] else "no (sleep)", found[3] or -1,
            "%.1f s" % found[4] if found[4] is not None else "NOT within %d s" % GIVE_UP,
            "%d%s" % (found[6], "" if found[5] else " (never had 3)")))
    print("All copies are stopped, and their folder is %s." % ("still there" if base.exists() else "deleted"))
    return any(isinstance(one, str) for one in results.values())


if __name__ == "__main__":
    sys.exit(main())
