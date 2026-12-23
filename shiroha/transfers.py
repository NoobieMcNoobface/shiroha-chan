"""What the window shows about games on their way between devices. No Qt in it.

Outgoing: games that this device sent, and how far each is on each device that gets games.
Incoming: games that other devices sent, and how much of each is here.
"""

import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import formats, packing, syncthing
from .linking import LinkError
from .text import commas, count, say


class Stopped(LinkError):
    """The user stopped the copy. Nothing was sent or installed."""


@dataclass(frozen=True)
class Travel:
    """One game on its way to one device."""
    device: str
    done: int  # bytes that the device has, as far as this device knows
    size: int
    connected: bool = False
    text: str = ""
    accepted: bool = True  # the device has accepted the transfer folder

    @property
    def safe(self):
        return self.accepted and self.done >= self.size


_READ = set()  # names of packages that Syncthing on this device has read completely. That stays true


@dataclass(frozen=True)
class Outgoing:
    path: str  # of the package in the transfer folder
    title: str
    installer: bool
    size: int
    sent: int
    devices: tuple = ()  # Travel for each device that gets games
    problem: str = ""  # Syncthing could not tell
    mode: str = ""  # packing.REPAIR or REINSTALL, if it was sent again


@dataclass(frozen=True)
class Incoming:
    path: str
    title: str  # empty while its list of files is not here yet
    sender: str
    installer: bool = False
    there: int = 0
    size: int = 0  # 0: not known yet
    problem: str = ""  # it is damaged, or of a newer app
    mode: str = ""  # packing.REPAIR or REINSTALL, if these are files of a game that is here already

    @property
    def complete(self):
        return bool(self.title) and not self.problem and self.size > 0 and self.there >= self.size


when = formats.when


def _travel_text(device, done, size):
    if not device["accepted"]:
        return say("transfers.has_not_accepted_the_transfer_folder_yet", device=device["name"])
    if done >= size:
        return say("transfers.safely_on", device=device["name"])
    if device["connected"]:
        return say("transfers.on_its_way_to", device=device["name"])
    seen = say("common.last_seen", time=when(device["last_seen"])) if device["last_seen"] else say("common.never_seen")
    return say("transfers.waits_for_which_is_off_it_goes", device=device["name"], seen=seen)


def _reading(client, package):
    """Say how far Syncthing on this device is with a game, or nothing once it has read all of it. Until then
    it can't tell that another device misses something. A long answer, so only ask if it matters."""
    if package.path.name in _READ:
        return ""
    known, files = syncthing.files_known(client, package.path.name), len(package.files) + len(package.art) + 1
    if known >= files:
        _READ.add(package.path.name)
        return ""
    return say("transfers.syncthing_on_this_device_is_still_reading", known=known, count=files)


def outgoing(transfer, own_id, connect):
    """The games that this device sent and that are still in the transfer folder."""
    found = []
    for path in packing.packages(transfer):
        try:
            package = packing.read(path)
        except LinkError:
            continue
        if package is not None and package.device == own_id:
            found.append(package)
    if not found:
        return []
    problem, devices, reading = "", [], {}
    try:
        client = connect()
        devices = syncthing.transfer_progress(client, [p.path.name for p in found])
        for package in found:
            name = syncthing._plain_name(package.path.name)
            if any(device["accepted"] and not device["need"].get(name, (0, 0))[0] for device in devices):
                reading[package.path.name] = _reading(client, package)
    except syncthing.SyncthingError as error:
        problem, devices = say("transfers.the_app_cant_tell_how_far_it", problem=error), []
    result = []
    for package in found:
        travels = []
        for device in devices:
            files, needed = device["need"].get(syncthing._plain_name(package.path.name), (0, 0))
            wait = reading.get(package.path.name, "") if device["accepted"] and not files else ""
            # Something is missing as long as any file is, also an empty one or the list.
            done = 0 if wait else package.size if not files else max(min(package.size - needed, package.size - 1), 0)
            travels.append(Travel(device["name"], done, package.size, device["connected"],
                                  wait or _travel_text(device, done, package.size),
                                  device["accepted"]))
        result.append(Outgoing(str(package.path), package.title, package.kind == packing.INSTALLER,
                               package.size, package.sent, tuple(travels), problem,
                               _mode(package)))
    return result


def _bytes_here(path):
    """Add up the files that are here. Syncthing's half arrived ones are left out."""
    total = 0
    for folder, _, files in os.walk(packing._reach(path)):
        for name in files:
            if not name.startswith(".syncthing.") and name != packing.NOTE:
                try:
                    total += os.lstat(os.path.join(folder, name)).st_size
                except OSError:
                    pass
    return total


def incoming(transfer, own_id, senders, connect=None):
    """The games that other devices sent. senders: {device ID: its name}.

    connect: to ask Syncthing how much is still to come of a game whose list is not here yet.
    """
    found, unknown = [], []
    for path in packing.packages(transfer):
        try:
            package = packing.read(path)
        except LinkError as error:
            found.append(Incoming(str(path), path.name, say("devices.another"), problem=str(error)))
            continue
        if package is None:
            unknown.append(path)
            continue
        if package.device == own_id or package.purpose and package.purpose["device"] != own_id:
            continue  # files sent again are only for the device that asked for them
        there, size = packing.arrived(package)
        found.append(Incoming(str(path), package.title, senders.get(package.device, say("devices.another")),
                              package.kind == packing.INSTALLER, there, size,
                              mode=_mode(package)))
    if unknown:
        need = {}
        if connect:
            try:
                need = syncthing.still_to_get(connect(), [p.name for p in unknown])
            except syncthing.SyncthingError:
                pass
        for path in unknown:
            there = _bytes_here(path)
            files, size = need.get(syncthing._plain_name(path.name), (0, 0))
            found.append(Incoming(str(path), "", say("devices.another"), there=there,
                                  size=there + size if files else 0))
    return found


def stopper():
    """Return (stop, check): stop() makes the next check() raise Stopped."""
    event = threading.Event()

    def check(text):
        if event.is_set():
            raise Stopped(text)
    return event.set, check


def _mode(package):
    """REPAIR or REINSTALL for files that are sent again. "" for a game to install."""
    mode = package.purpose["mode"] if package.purpose else ""
    return "" if mode == packing.GET else mode


gb = formats.size


def summary(plan):
    """A few words on what would be sent."""
    return commas((count(len(plan.files), "files"), gb(plan.size)))


def is_own_package(path, transfer):
    path, transfer = Path(path), Path(transfer)
    return path.parent == transfer and not path.name.startswith(".")
