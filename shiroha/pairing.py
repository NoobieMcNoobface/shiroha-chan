"""Pair this device with another one, through Syncthing itself.

It works like Syncthing's own page: the same IDs, the same list of nearby devices, the same requests
and the same answers. Syncthing makes the connection and keeps the list of devices.
Pairing shares nothing yet. The app never lets Syncthing accept folders by itself ("autoAcceptFolders"),
and never lets one device add others ("introducer").
"""

import base64
import datetime
import re
import urllib.parse
from dataclasses import dataclass, field

from . import syncthing
from .syncthing import SyncthingError
from .text import say, sentences

_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
COMPARE = 15  # characters of an ID to compare: its first two groups. Fewer could be imitated
NEVER = {"autoAcceptFolders": False, "introducer": False}


# ---------------------------------------------------------------- IDs


def _check_letter(part):
    """The letter that Syncthing adds after every 13 letters, to catch typing mistakes."""
    total = 0
    for place, letter in enumerate(part):
        number = _LETTERS.index(letter) * (1 + place % 2)
        total += number // 32 + number % 32
    return _LETTERS[-total % 32]


def full_id(text):
    """Return a device ID the way Syncthing writes it. Raises an error if it can't be one."""
    plain = re.sub(r"[\s\-\u2010-\u2015=]", "", str(text)).upper()
    plain = plain.translate(str.maketrans("018", "OIB"))  # easy to mix up, and never part of an ID
    if not plain:
        raise SyncthingError(say("pairing.type_or_paste_the_id_of_the"))
    if len(plain) not in (52, 56):
        raise SyncthingError(say("pairing.this_id_has_letters_and_numbers_but", count=len(plain)))
    if set(plain) - set(_LETTERS):
        raise SyncthingError(say("pairing.this_is_not_a_syncthing_id_it"))
    if len(plain) == 56:
        parts = [plain[start:start + 14] for start in range(0, 56, 14)]
        for number, part in enumerate(parts, 1):
            if _check_letter(part[:13]) != part[13]:
                raise SyncthingError(say("pairing.there_is_a_typing_mistake_in_the", number=2 * number - 1,
                                         number2=2 * number))
        plain = "".join(part[:13] for part in parts)
    plain = base64.b32encode(base64.b32decode(plain + "====")).decode("ascii").rstrip("=")
    parts = [plain[start:start + 13] for start in range(0, 52, 13)]
    plain = "".join(part + _check_letter(part) for part in parts)
    return "-".join(plain[start:start + 7] for start in range(0, 56, 7))


def _ids(found):
    """Return {ID: details} with IDs in the usual form, without anything that is not an ID."""
    good = {}
    for key, details in (found or {}).items():
        try:
            good[full_id(key)] = details or {}
        except SyncthingError:
            pass
    return good


# ---------------------------------------------------------------- what there is


@dataclass(frozen=True)
class Request:
    """A device that wants to connect to this one."""
    id: str
    name: str = ""  # it chose the name itself, so it proves nothing
    address: str = ""

    @property
    def text(self):
        return say("pairing.wants_to_connect_to_this_device", device=self.name) if self.name \
            else say("pairing.a_device_without_a_name_wants_to")


@dataclass(frozen=True)
class Offer:
    """The app's folders that a paired device shares with this one, which has not agreed yet."""
    id: str
    name: str
    saves: bool
    games: bool

    @property
    def text(self):
        if self.saves and self.games:
            return say("pairing.wants_to_share_its_saves_and_games", device=self.name)
        return say("pairing.wants_to_share_its_saves_with_this", device=self.name) if self.saves \
            else say("pairing.wants_to_share_games_with_this_device", device=self.name)


@dataclass(frozen=True)
class Waiting:
    """What other devices want from this one."""
    requests: tuple = ()
    offers: tuple = ()


@dataclass(frozen=True)
class Around:
    """What Syncthing knows about devices that are not paired with this one."""
    own_id: str
    own_name: str = ""
    requests: tuple = ()
    nearby: tuple = ()  # IDs. Syncthing does not know their names yet


def _own_id(client):
    return full_id(client.call("/rest/system/status")["myID"])


def _clean(name):
    """The name that a device gave itself, on one line and not too long."""
    name = " ".join("".join(c if c.isprintable() else " " for c in str(name or "")).split())
    return name if len(name) <= 60 else name[:59] + "\u2026"


def around(client):
    """Look for devices that could be paired. Only asks Syncthing, changes nothing."""
    own_id = _own_id(client)
    paired = {full_id(d["deviceID"]): d.get("name") for d in client.call("/rest/config/devices")}
    requests = [Request(key, _clean(details.get("name")), str(details.get("address") or ""))
                for key, details in _ids(client.call("/rest/cluster/pending/devices")).items()
                if key not in paired and key != own_id]
    asking = {request.id for request in requests}
    nearby = [key for key in _ids(client.call("/rest/system/discovery"))
              if key not in paired and key not in asking and key != own_id]
    return Around(own_id, _clean(paired.get(own_id)),
                  tuple(sorted(requests, key=lambda r: (r.name.casefold(), r.id))), tuple(sorted(nearby)))


def waiting(client):
    """What needs an answer by the user. Only ever fails with a SyncthingError.

    The helper asks this too, and looking after saves must not stop because of an odd answer here.
    """
    try:
        return _waiting(client)
    except (LookupError, TypeError, AttributeError, ValueError):
        raise SyncthingError(say("common.syncthing_gave_an_answer_the_app_does")) from None


def _waiting(client):
    # Without addresses, because they change with every try.
    requests = tuple(Request(request.id, request.name) for request in around(client).requests)
    offered = syncthing.offered_folders(client)
    saves, games = offered[syncthing.FOLDER_ID], offered[syncthing.TRANSFER_ID]
    if not saves and not games:
        return Waiting(requests)
    _, _, others = syncthing.known_devices(client)
    getting = syncthing.game_devices(client)
    offers = [Offer(d["full_id"], d["name"], d["full_id"] in saves and not d["shared"],
                    d["full_id"] in games and d["id"] not in getting) for d in others]
    return Waiting(requests, tuple(offer for offer in offers if offer.saves or offer.games))


def qr_code(client):
    """Return a PNG with this device's ID, for a phone to scan. Empty if there is none.

    Syncthing draws it, the same one as on its own page. That is not part of its documented API, so the page
    has to do without it one day, if need be.
    """
    try:
        data = client.fetch("/qr/?text=" + urllib.parse.quote(_own_id(client), safe=""))
    except SyncthingError:
        return b""
    return data if data.startswith(b"\x89PNG\r\n\x1a\n") else b""


# ---------------------------------------------------------------- adding a device


@dataclass
class Pairing:
    id: str
    name: str = ""
    asked: bool = False  # the other device has added this one already
    problems: list = field(default_factory=list)
    notes: list = field(default_factory=list)


def plan(client, text):
    """Work out how a device would be added. Only asks Syncthing, changes nothing."""
    made = Pairing(full_id(text))
    if made.id == _own_id(client):
        made.problems.append(say("pairing.this_is_the_id_of_this_device"))
        return made
    devices = client.call("/rest/config/devices")
    if any(full_id(d["deviceID"]) == made.id for d in devices):
        made.problems.append(say("pairing.this_device_is_paired_already"))
        return made
    asking = _ids(client.call("/rest/cluster/pending/devices")).get(made.id)
    if asking is not None:
        made.asked, made.name = True, _clean(asking.get("name"))
    if made.name and any(_clean(d.get("name")).casefold() == made.name.casefold() for d in devices):
        made.notes.append(say("pairing.another_device_in_syncthing_is_called_too", device=made.name))
    return made


def _others(client, without):
    """Everything that must not change while a device is added. Syncthing fills in names by itself."""
    devices = {d["deviceID"]: {k: v for k, v in d.items() if k != "name"}
               for d in client.call("/rest/config/devices")}
    devices = {key: value for key, value in devices.items() if full_id(key) != without}
    return devices, {f["id"]: f for f in client.call("/rest/config/folders")}


def add(client, pairing):
    """Add one device to Syncthing, then check that nothing else changed."""
    now = plan(client, pairing.id)
    if now.problems:
        raise SyncthingError(sentences(*now.problems))
    before = _others(client, pairing.id)
    # Like on Syncthing's page: the user's own defaults for new devices, except for what is never on.
    # Without a name, Syncthing takes the one that the device gives itself.
    client.call("/rest/config/devices", "POST", dict(
        client.call("/rest/config/defaults/device") or {}, deviceID=pairing.id, name=pairing.name, **NEVER))
    added = next((d for d in client.call("/rest/config/devices")
                  if full_id(d["deviceID"]) == pairing.id), None)
    if added is None:
        raise SyncthingError(say("pairing.syncthing_did_not_add_the_device"))
    if any(added.get(key) for key in NEVER):
        raise SyncthingError(say("pairing.the_device_was_added_but_syncthing_turned"))
    if _others(client, pairing.id) != before:
        raise SyncthingError(say("pairing.the_device_was_added_but_another_device"))


# ---------------------------------------------------------------- the other two answers


def dismiss(client, device):
    """Forget a request. It comes back if the device asks again."""
    client.call("/rest/cluster/pending/devices?device=" + urllib.parse.quote(full_id(device), safe=""), "DELETE")


def ignore(client, request):
    """Never show requests of this device again, until someone adds it.

    Syncthing can only change this list together with all its other settings, which is also what its own
    page does. So they are read and handed back as they are, and never kept or shown.
    """
    device = full_id(request.id)
    settings = client.call("/rest/config")
    ignored = settings.get("remoteIgnoredDevices") or []
    if any(full_id(d["deviceID"]) == device for d in ignored):
        return
    if any(full_id(d["deviceID"]) == device for d in settings["devices"]):
        raise SyncthingError(say("pairing.this_device_is_paired_already"))
    when = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    client.call("/rest/config", "PUT", dict(settings, remoteIgnoredDevices=[*ignored, {
        "deviceID": device, "name": request.name, "address": request.address, "time": when}]))
    after = client.call("/rest/config")
    if not any(full_id(d["deviceID"]) == device for d in after.get("remoteIgnoredDevices") or []):
        raise SyncthingError(say("pairing.syncthing_did_not_take_over_the_change"))
    if dict(after, remoteIgnoredDevices=[]) != dict(settings, remoteIgnoredDevices=[]):
        raise SyncthingError(say("pairing.the_device_is_ignored_now_but_other"))
