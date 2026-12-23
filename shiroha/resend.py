"""Ask the device that sent a game for some of its files again, or for all of them. Or ask
another device for a game that this device does not have.

The asking device leaves a small request in the transfer folder. The device that sent the game
reads it, packs the files again from its own copy of the game, which it only reads, and removes the
request. If it can't, it leaves an answer that says why. The files then arrive like any game, and
installing.put_back() puts them into the game.

While it works on a request, the device that answers keeps a status beside it: received, waiting and
why, or packing and how far. So both devices can show that something is happening.
"""

import json
import re
import time
import uuid
from pathlib import Path

from . import links, packing
from .linking import LinkError
from .settings import write_json
from .text import say, sentences

ASKED = ".shiroha-asked"  # in the transfer folder. Syncthing sends it, the app never lists it as a game
FORMAT = 1
STATUS = ".status.json"  # beside a request: how far the device that answers it is
RECEIVED, WAITING, PACKING = STATES = ("received", "waiting", "packing")
TELL_EVERY = 5  # seconds between two statuses while packing, so Syncthing is not kept busy
_ID = re.compile("[0-9a-f]{12}")


def _folder(transfer):
    return Path(transfer) / ASKED


def _write(transfer, name, value):
    """Write a file into the transfer folder. Its draft is outside, so Syncthing never sees one."""
    folder = _folder(transfer)
    if links.is_link(folder):
        raise LinkError(say("send_again.the_folder_for_requests_in_the_transfer"))
    folder.mkdir(exist_ok=True)
    write_json(folder / name, value, packing._waiting_folder(transfer) / (name + ".draft"))


def ask(transfer, own_id, install, mode, names=()):
    """Ask for the files of an installed game again. install: its record. Returns the request."""
    if mode not in (packing.REPAIR, packing.REINSTALL):
        raise ValueError(mode)
    request = {"format": FORMAT, "id": uuid.uuid4().hex[:12], "device": own_id,
               "to": install["sender"], "package": install["number"], "install": install["id"],
               "title": install["title"], "mode": mode,
               "files": sorted(names) if mode == packing.REPAIR else [], "asked": int(time.time())}
    _write(transfer, request["id"] + ".json", request)
    return request


def ask_for_game(transfer, own_id, to, key, title, installer=False):
    """Ask another device for a whole game. key: how the game list knows it. installer: its installer,
    in place of the installed game. Returns the request."""
    request = {"format": FORMAT, "id": uuid.uuid4().hex[:12], "device": own_id, "to": to,
               "package": "", "install": "", "game": key, "title": title, "mode": packing.GET,
               "files": [], "asked": int(time.time()), "installer": bool(installer)}
    _write(transfer, request["id"] + ".json", request)
    return request


def _read(path):
    try:
        if path.stat().st_size > 50_000_000 or links.is_link(path):
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None


def _good_request(value, path):
    try:
        if value["mode"] == packing.GET:
            return value["format"] == FORMAT and value["id"] == path.stem and _ID.fullmatch(value["id"]) \
                and _ID.fullmatch(value["device"]) and _ID.fullmatch(value["to"]) \
                and isinstance(value["game"], str) and value["game"].isprintable() \
                and 0 < len(value["game"]) <= 500 \
                and isinstance(value["title"], str) and value["title"].isprintable() \
                and 0 < len(value["title"]) <= 500 and isinstance(value["asked"], int) \
                and isinstance(value.get("installer", False), bool)
        return value["format"] == FORMAT and value["id"] == path.stem and _ID.fullmatch(value["id"]) \
            and _ID.fullmatch(value["device"]) and _ID.fullmatch(value["to"]) \
            and re.fullmatch("[0-9a-f]{8}", value["package"]) \
            and re.fullmatch("[0-9a-zA-Z-]{1,80}", value["install"]) \
            and value["mode"] in (packing.REPAIR, packing.REINSTALL) \
            and isinstance(value["title"], str) and value["title"].isprintable() \
            and len(value["title"]) <= 500 and isinstance(value["asked"], int) \
            and isinstance(value["files"], list) and len(value["files"]) <= packing.MOST_FILES \
            and all(isinstance(name, str) and packing._safe(name) for name in value["files"]) \
            and (value["mode"] == packing.REINSTALL or value["files"])
    except (KeyError, TypeError):
        return False


def requests(transfer):
    """Return every request that is in the transfer folder, from any device."""
    folder = _folder(transfer)
    if not folder.is_dir() or links.is_link(folder):
        return []
    found = []
    for path in sorted(folder.glob("*.json")):
        if path.name.endswith((".answer.json", STATUS)):
            continue
        value = _read(path)
        if isinstance(value, dict) and _good_request(value, path):
            found.append(value)
    return found


def answers(transfer, own_id):
    """Return the answers to this device's requests: {request id: (its install, why it can't be done)}."""
    folder, found = _folder(transfer), {}
    if not folder.is_dir() or links.is_link(folder):
        return found
    for path in folder.glob("*.answer.json"):
        value = _read(path)
        if isinstance(value, dict) and value.get("for") == own_id and isinstance(value.get("problem"), str) \
                and _ID.fullmatch(str(value.get("id"))):
            found[value["id"]] = (str(value.get("install")), value["problem"][:1000])
    return found


def _remove(transfer, name):
    try:
        (_folder(transfer) / name).unlink()
    except FileNotFoundError:
        pass


def forget(transfer, request_id):
    """Remove a request and its answer. Only for the device that asked."""
    if _ID.fullmatch(request_id):
        _remove(transfer, request_id + ".json")
        _remove(transfer, request_id + ".answer.json")
        _remove(transfer, request_id + STATUS)


def _refuse(transfer, request, own_id, problem):
    _write(transfer, request["id"] + ".answer.json",
           {"format": FORMAT, "id": request["id"], "for": request["device"], "from": own_id,
            "install": request["install"], "problem": problem})
    _remove(transfer, request["id"] + ".json")
    _remove(transfer, request["id"] + STATUS)


def _done(transfer, request):
    _remove(transfer, request["id"] + ".json")
    _remove(transfer, request["id"] + STATUS)


def _tell(transfer, request, own_id, state, done=0, size=0, text=""):
    """Leave the status of a request. Only a help to the user, so a problem with it stops nothing."""
    now = status(transfer, request["id"])
    if now and (now["state"], now["done"], now["size"], now["text"]) == (state, int(done), int(size), text):
        return  # the same again would only keep Syncthing busy
    try:
        _write(transfer, request["id"] + STATUS, {
            "format": FORMAT, "id": request["id"], "for": request["device"], "from": own_id,
            "state": state, "done": int(done), "size": int(size), "text": text[:1000],
            "at": int(time.time())})
    except (LinkError, OSError):
        pass


def _telling(transfer, request, own_id, progress):
    """Return a progress(done, size) that also leaves the status now and then."""
    last = [0.0]

    def follow(done, size):
        if progress:
            progress(done, size)
        if time.monotonic() - last[0] >= TELL_EVERY:
            last[0] = time.monotonic()
            _tell(transfer, request, own_id, PACKING, done, size)

    return follow


def status(transfer, request_id):
    """Return how far the device that answers a request is, or None if it has not seen it yet."""
    if not _ID.fullmatch(str(request_id)):
        return None
    folder = _folder(transfer)
    if links.is_link(folder):
        return None
    value = _read(folder / (request_id + STATUS))
    try:
        good = value["id"] == request_id and value["state"] in STATES \
            and all(type(value[key]) is int and 0 <= value[key] < 1 << 60 for key in ("done", "size", "at")) \
            and isinstance(value["text"], str) and _ID.fullmatch(value["from"])
    except (TypeError, KeyError):
        return None
    return value if good else None


def for_me(transfer, own_id, state=None):
    """The requests that this device can answer: for games that it sent itself, or games that it
    was asked for."""
    return [r for r in requests(transfer) if r["to"] == own_id
            and (r["mode"] == packing.GET or packing.sent(state, r["package"]))]


class Wait(LinkError):
    """The request can't be answered now, such as while the game is open. It stays."""


def needs_installer():
    return say("send_again.choose_its_installer_on_that_device_under")


class NeedsInstaller(Wait):
    """The request is for the installer, and this device does not know where it is. The user chooses it."""


def wants_installer(request, state, find):
    """True if the request is for an installer that this device does not know."""
    game = find(request["game"]) if find and request.get("mode") == packing.GET else None
    return bool(request.get("installer")) and game is not None and packing.known_installer(state, game) is None


def answer(request, transfer, own_id, state=None, vnsaves=None, others=(), progress=None,
           programs=None, find=None, installer=None, art=None, sort_name=None):
    """Pack the files that another device asked for. Removes the request. Returns the package.

    Raises Wait if it can only be done later. Any other problem is answered to the other device.
    find(key): the game of this device that the game list knows by this key, or None.
    installer: the one that the user chose, for a request for an installer.
    art(app_id): {slot: contents} of a game's pictures in Steam, to send them with a whole game.
    sort_name(app_id): its sort name in Steam, for the same.
    """
    if request["mode"] == packing.GET:
        return _send_game(request, transfer, own_id, state, vnsaves, others, progress, programs, find,
                          installer, art, sort_name)
    sent = packing.sent(state, request["package"])
    if sent is None or request["to"] != own_id:
        raise LinkError(say("send_again.this_device_did_not_send_that_game"))
    _tell(transfer, request, own_id, RECEIVED)
    source = Path(sent["source"])
    plan = packing.make_plan(sent["title"], source, source / sent["exe"], transfer, vnsaves,
                             installer=sent["kind"] == packing.INSTALLER, name=sent["folder"],
                             send=sent["include"], others=others, programs=programs)
    waiting = plan.waiting
    if waiting:
        _tell(transfer, request, own_id, WAITING, text=sentences(*waiting))
        raise Wait(sentences(*waiting))
    if plan.problems:
        _refuse(transfer, request, own_id, sentences(*plan.problems))
        raise LinkError(sentences(*plan.problems))
    if request["mode"] == packing.REPAIR:
        wanted = set(request["files"])
        plan.files = [item for item in plan.files if item[0] in wanted]
        if not plan.files:
            problem = say("send_again.none_of_these_files_are_in_the")
            _refuse(transfer, request, own_id, problem)
            raise LinkError(problem)
    _tell(transfer, request, own_id, PACKING, 0, plan.size)
    path = packing.pack(plan, transfer, own_id, state, _telling(transfer, request, own_id, progress), purpose={
        "mode": request["mode"], "install": request["install"], "request": request["id"],
        "device": request["device"]})
    _done(transfer, request)
    return path


def _send_game(request, transfer, own_id, state, vnsaves, others, progress, programs, find, installer=None,
               art=None, sort_name=None):
    if request["to"] != own_id:
        raise LinkError(say("send_again.that_request_is_for_another_device"))
    _tell(transfer, request, own_id, RECEIVED)
    game = find(request["game"]) if find else None
    if game is None or game.from_steam or not game.folder or not game.exe:
        problem = say("send_again.this_game_is_not_on_the_other")
        _refuse(transfer, request, own_id, problem)
        raise LinkError(problem)
    if request.get("installer"):
        known = (Path(installer).parent, Path(installer).name, "", frozenset()) if installer \
            else packing.known_installer(state, game)
        if known is None:
            now = status(transfer, request["id"])
            if not (now and now["state"] == PACKING and time.time() - now["at"] < 60):  # being sent
                _tell(transfer, request, own_id, WAITING, text=needs_installer())
            raise NeedsInstaller(needs_installer())
        folder, exe, name, include = known
        plan = packing.make_plan(request["title"], folder, folder / exe, transfer, vnsaves, installer=True,
                                 name=name, send=include, others=others, programs=programs)
    else:
        plan = packing.make_plan(request["title"], game.folder, game.exe, transfer, vnsaves, others=others,
                                 programs=programs)
    plan.art = art(game.app_id) if art else {}
    plan.sort_as = sort_name(game.app_id) if sort_name else ""
    waiting = plan.waiting
    if waiting:
        _tell(transfer, request, own_id, WAITING, text=sentences(*waiting))
        raise Wait(sentences(*waiting))
    if plan.problems:
        _refuse(transfer, request, own_id, sentences(*plan.problems))
        raise LinkError(sentences(*plan.problems))
    _tell(transfer, request, own_id, PACKING, 0, plan.size)
    path = packing.pack(plan, transfer, own_id, state, _telling(transfer, request, own_id, progress), purpose={
        "mode": packing.GET, "install": request["id"], "request": request["id"],
        "device": request["device"]})
    _done(transfer, request)
    return path
