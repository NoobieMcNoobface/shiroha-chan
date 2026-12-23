"""Talk to the Syncthing on this device, and set up the app's two folders in it.

The API key is read from Syncthing's own settings file. It is only ever sent to
this device, and never printed, logged or stored. Only the synced folder for saves and the
transfer folder for games are created or changed. Every other folder and setting is left alone.
"""

import datetime
import http.client
import ipaddress
import json
import math
import os
import re
import shutil
import ssl
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from .text import commas, say, sentences

FOLDER_ID = "shiroha-chan-saves"
OLD_ID = "vnsaves"  # until rename.py has run on a device that was set up before the new name
LABEL = "Shiroha-chan saves"
TRANSFER_ID = "shiroha-chan-transfer"
TRANSFER_LABEL = "Shiroha-chan transfer"
WAIT_SECONDS = 15
SAVES_DELAY = 2  # seconds that Syncthing waits after a change in the synced folder
USUAL_DELAY = 10  # what it waits if nobody chose anything else


@dataclass(frozen=True)
class Kind:
    """One of the app's two folders."""
    id: str
    label: str
    saves: bool  # every conflict copy is kept, and old versions if this device wants them


SAVES = Kind(FOLDER_ID, LABEL, True)
TRANSFER = Kind(TRANSFER_ID, TRANSFER_LABEL, False)


class SyncthingError(Exception):
    """Something went wrong. The message says what, in plain words."""

    def __init__(self, text, code=None):
        super().__init__(text)
        self.code = code  # if Syncthing answered with an error number


class NotInstalled(SyncthingError):
    """There is no Syncthing on this device, or it never ran."""


def find_config(home=None):
    """Return Syncthing's settings file on this device, or None."""
    for name in ("STHOMEDIR", "STCONFDIR"):  # how Syncthing itself is told to keep its files elsewhere
        if home is None and os.environ.get(name):
            place = Path(os.environ[name]) / "config.xml"
            if place.is_file():
                return place
    if sys.platform == "win32" and home is None:
        places = [Path(os.environ["LOCALAPPDATA"]) / "Syncthing" / "config.xml"]
    else:
        home = Path(home or Path.home())
        places = [home / ".local/state/syncthing/config.xml", home / ".config/syncthing/config.xml"]
        for inside in ("config/syncthing", ".local/state/syncthing", ".config/syncthing", "data"):
            places += sorted((home / ".var/app").glob("*yncthing*/%s/config.xml" % inside))
            places += sorted((home / ".var/app").glob("*yncThing*/%s/config.xml" % inside))
    found = [place for place in places if place.is_file()]
    # If there are several, the one in use is the one that changed last.
    return max(found, key=lambda place: place.stat().st_mtime) if found else None


def _local_address(text):
    """Return host and port, and refuse any address that is not this device."""
    host, _, port = text.strip().rpartition(":")
    host = host.strip("[]")
    if not port.isdigit():
        raise SyncthingError(say("syncthing.syncthings_address_is_of_a_kind_the"))
    if host in ("", "0.0.0.0", "::", "localhost"):
        return "127.0.0.1", int(port)
    try:
        if ipaddress.ip_address(host).is_loopback:
            return ("[%s]" % host if ":" in host else host), int(port)
    except ValueError:
        pass
    raise SyncthingError(say("syncthing.syncthings_address_is_not_on_this_device"))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # the key must never follow a redirect


class Client:
    def __init__(self, config):
        try:
            gui = ElementTree.parse(config).getroot().find("gui")
            self._key = gui.findtext("apikey").strip()
            secure = gui.get("tls") == "true"
            host, port = _local_address(gui.findtext("address"))
        except (OSError, ElementTree.ParseError, AttributeError):
            raise SyncthingError(say("syncthing.syncthings_settings_could_not_be_read")) from None
        self._base = "%s://%s:%d" % ("https" if secure else "http", host, port)
        handlers = [urllib.request.ProxyHandler({}), _NoRedirect()]
        if secure:
            # Trust only the certificate that this Syncthing made for itself.
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            try:
                context.load_verify_locations(Path(config).with_name("https-cert.pem"))
            except (OSError, ssl.SSLError):
                raise SyncthingError(say("syncthing.syncthings_certificate_could_not_be_read")) from None
            handlers.append(urllib.request.HTTPSHandler(context=context))
        self._opener = urllib.request.build_opener(*handlers)

    def __repr__(self):
        return "<Syncthing on this device>"

    def call(self, path, method="GET", body=None):
        data = self.fetch(path, method, body)
        try:
            return json.loads(data) if data.strip() else None
        except ValueError:
            raise SyncthingError(say("common.syncthing_gave_an_answer_the_app_does")) from None

    def fetch(self, path, method="GET", body=None):
        """Return the answer as it is, such as a picture."""
        request = urllib.request.Request(
            self._base + path, method=method,
            data=None if body is None else json.dumps(body).encode("utf-8"),
            headers={"X-API-Key": self._key, "Content-Type": "application/json"})
        try:
            with self._opener.open(request, timeout=15) as reply:
                return reply.read()
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise SyncthingError(say("syncthing.syncthing_refused_the_apps_key")) from None
            raise SyncthingError(say("syncthing.syncthing_answered_with_error", code=error.code),
                                 error.code) from None
        except (OSError, http.client.HTTPException):  # the second: it stopped in the middle of its answer
            raise SyncthingError(say("syncthing.syncthing_does_not_answer_is_it_running")) from None


def connect():
    """Return a client for the Syncthing on this device."""
    config = find_config()
    if config is None:
        raise NotInstalled(say("common.syncthing_was_not_found_on_this_device"))
    return Client(config)


class Once:
    """Connects like connect, but a Syncthing that does not answer is not asked again.

    On Windows it takes 2 seconds each time to find out. Use it only for one look at everything.
    """

    def __init__(self, connect):
        self.connect, self._client, self._silent = connect, None, None

    def __call__(self):
        if self._silent:
            raise self._silent
        self._client = self.connect()
        return self

    def __getattr__(self, name):
        return getattr(self._client, name)

    def call(self, *arguments):
        if self._silent:
            raise self._silent
        try:
            return self._client.call(*arguments)
        except SyncthingError as error:
            if error.code is None:
                self._silent = error
            raise


def _ours(folders):
    """Return the ID that the synced folder has on this device."""
    known = {f["id"] for f in folders or []}
    return OLD_ID if OLD_ID in known and FOLDER_ID not in known else FOLDER_ID


def saves_id(client):
    """The ID that the synced folder has on this device, or would get. It is the same on all devices."""
    return _folder_id(client)


def _folder_id(client):
    return _ours(client.call("/rest/config/folders"))


def shorten_wait(client, done):
    """Let Syncthing send changed saves sooner, unless the user chose a time or this was done for the folder before.

    done: the ID of the folder it was done for, or nothing. Returns (that ID now, True if this changed it).
    """
    folders = client.call("/rest/config/folders") or []
    folder = next((f for f in folders if f["id"] == _ours(folders)), None)
    if folder is None or folder["id"] == done:
        return done, False
    change = folder.get("fsWatcherDelayS") == USUAL_DELAY
    if change:
        client.call("/rest/config/folders/" + folder["id"], "PATCH", {"fsWatcherDelayS": SAVES_DELAY})
    return folder["id"], change


def scan(client, *inside):
    """Ask Syncthing to look at the synced folder now, or only at these parts of it, and to send them."""
    path = "/rest/db/scan?folder=" + _folder_id(client)
    client.call(path + "".join("&sub=" + urllib.parse.quote(name, safe="") for name in inside), "POST")


def arriving(client, folder):
    """Count the files of one game that this device still has to get."""
    def plain(name):
        return unicodedata.normalize("NFC", str(name)).replace("\\", "/").casefold()

    need = client.call("/rest/db/need?folder=" + _folder_id(client)) or {}
    return sum(plain(item["name"]).startswith(plain(folder) + "/")
               for part in ("progress", "queued", "rest") for item in need.get(part) or [])


def arrival_problem(connect, folder):
    """Say why the synced saves of a game can't be used yet. Empty if they are all here.

    Choosing between two sets of saves while one is still arriving could mix them.
    """
    try:
        number = arriving(connect(), folder)
    except SyncthingError as error:
        return say("syncthing.the_app_cant_tell_if_all_synced", problem=error)
    return say("syncthing.syncthing_is_still_receiving_files_of_this", count=number) if number else ""


def _retired(folder):
    """True for a folder whose saves were moved into the app. It is paused and has no marker.

    Syncthing refuses to use such a folder, even if someone starts it again.
    """
    path = os.path.expanduser(folder["path"])
    return bool(folder.get("paused")) and os.path.isdir(path) \
        and not os.path.exists(os.path.join(path, folder.get("markerName") or ".stfolder"))


def _not_saves(client):
    folders = client.call("/rest/config/folders") or []
    return [f for f in folders if f["id"] != _ours(folders) and not _retired(f)]


def older_folders(client):
    """Return the folders that the user set up in Syncthing, paused ones too. Not the app's own."""
    return [f for f in _not_saves(client) if f["id"] != TRANSFER_ID]


def other_folders(client):
    """Return every folder whose files have to be left alone, as [(path, name)]. With the transfer
    folder."""
    return [(Path(os.path.expanduser(f["path"])), f.get("label") or f["id"])
            for f in _not_saves(client)]


def transfer_folder(client):
    """Return the transfer folder as Syncthing has it, or None."""
    return next((f for f in client.call("/rest/config/folders") or [] if f["id"] == TRANSFER_ID), None)


def game_devices(client):
    """Return the short IDs of the other devices that get games."""
    folder = transfer_folder(client) or {}
    return {d["deviceID"][:7] for d in folder.get("devices", [])}


def _plain_name(name):
    return unicodedata.normalize("NFC", str(name)).replace("\\", "/")


def _pages(client, path):
    """Read every page of a list of files. Returns [(name, size)], without deleted ones."""
    found, page, size = [], 1, 500
    while True:
        reply = client.call("%s&page=%d&perpage=%d" % (path, page, size)) or {}
        files = [item for part in ("files", "progress", "queued", "rest") for item in reply.get(part) or []]
        found += [(_plain_name(item["name"]), item.get("size", 0)) for item in files
                  if not item.get("deleted")]
        if len(files) < size or page >= 200:
            return found
        page += 1


def _needed(files, prefixes):
    """Add up the sizes of the files in each folder. prefixes: names of folders."""
    totals = {prefix: [0, 0] for prefix in prefixes}
    for name, size in files:
        prefix = name.partition("/")[0]
        if prefix in totals:
            totals[prefix][0] += 1
            totals[prefix][1] += size
    return totals


def transfer_progress(client, folders):
    """Say how far each game in the transfer folder is on each other device that gets games.

    folders: the names of the games' folders in the transfer folder. Syncthing knows what a device
    has even while it is off, as of the last time that the two were connected. Returns a list of
    {"name", "connected", "last_seen", "accepted", "need": {folder: [files, bytes]}}.
    """
    folder = transfer_folder(client)
    if folder is None:
        return []
    own_id = client.call("/rest/system/status")["myID"]
    names = {d["deviceID"]: d.get("name") or say("common.no_name") for d in client.call("/rest/config/devices")}
    connections = client.call("/rest/system/connections")["connections"]
    seen = client.call("/rest/stats/device") or {}
    found, prefixes = [], [_plain_name(name) for name in folders]
    for device in (d["deviceID"] for d in folder["devices"] if d["deviceID"] != own_id):
        there = client.call("/rest/db/completion?folder=%s&device=%s" % (TRANSFER_ID, device)) or {}
        when = re.sub(r"\.\d+", "", (seen.get(device) or {}).get("lastSeen", "")).replace(
            "Z", "+00:00")
        try:
            last = datetime.datetime.fromisoformat(when).timestamp()
        except (ValueError, OSError, OverflowError):
            last = 0
        need = _pages(client, "/rest/db/remoteneed?folder=%s&device=%s" % (TRANSFER_ID, device)) \
            if prefixes else []
        found.append({"name": names.get(device, say("common.no_name")),
                      "connected": bool((connections.get(device) or {}).get("connected")),
                      "last_seen": last if last > 86400 else None,
                      "accepted": there.get("remoteState") != "notSharing",
                      "need": {k: tuple(v) for k, v in _needed(need, prefixes).items()}})
    return found


def files_known(client, folder):
    """Count the files of a game in the transfer folder that this device's Syncthing has read so far. It can
    only tell what other devices miss of these."""
    waiting, found = [client.call("/rest/db/browse?folder=%s&prefix=%s" % (
        TRANSFER_ID, urllib.parse.quote(_plain_name(folder), safe=""))) or []], 0
    while waiting:
        for item in waiting.pop():
            if item.get("type") == "FILE_INFO_TYPE_DIRECTORY":
                waiting.append(item.get("children") or [])
            else:
                found += 1
    return found


def still_to_get(client, folders):
    """Say how much of each game this device still has to get: {folder: [files, bytes]}."""
    if transfer_folder(client) is None:
        return {}
    files = _pages(client, "/rest/db/need?folder=" + TRANSFER_ID)
    return {k: tuple(v) for k, v in _needed(files, [_plain_name(n) for n in folders]).items()}


def scan_transfer(client):
    """Let Syncthing look at the transfer folder now, so a new game leaves at once."""
    client.call("/rest/db/scan?folder=" + TRANSFER_ID, "POST")


def folder_problem(connect, source):
    """Say why a save folder has to be left alone. Empty if Syncthing does not use it yet.

    The marker in a folder is not enough: it can be missing or have another name.
    """
    try:
        folders = _not_saves(connect())
    except SyncthingError as error:
        return say("syncthing.the_app_cant_tell_if_syncthing_already", problem=error)
    found = next((f for f in folders if overlap(os.path.expanduser(f["path"]), source)), None)
    if found and found["id"] == TRANSFER_ID:
        return say("syncthing.it_is_in_the_transfer_folder_for")
    return "" if found is None else \
        say("syncthing.it_belongs_to_the_syncthing_folder_so", folder=found.get("label") or found["id"])


def shown_names(devices):
    """Return {ID: name to show}. A device without a name, or with one that is not the only one, gets its
    short ID too."""
    names = {d["deviceID"]: d.get("name") or "" for d in devices}
    often = [name.casefold() for name in names.values()]
    return {key: name if name and often.count(name.casefold()) == 1
            else "%s (%s)" % (name or say("syncthing.new_device"), key[:7])
            for key, name in names.items()}


def offered_folders(client):
    """Return the app's folders that other devices share with this one, but not the other way round yet:
    {ID of the folder: IDs of the devices}."""
    waiting = client.call("/rest/cluster/pending/folders") or {}
    return {kind.id: {device for device, facts in ((waiting.get(kind.id) or {}).get("offeredBy") or {}).items()
                      if not facts.get("receiveEncrypted")} for kind in (SAVES, TRANSFER)}


def known_devices(client):
    """Return this device's short ID, the synced folder or None, and the other devices."""
    own_id = client.call("/rest/system/status")["myID"]
    folders = client.call("/rest/config/folders")
    folder = next((f for f in folders if f["id"] == _ours(folders)), None)
    shared = {d["deviceID"] for d in (folder or {}).get("devices", [])}
    devices = client.call("/rest/config/devices")
    names = shown_names(devices)
    others = [{"id": d["deviceID"][:7], "full_id": d["deviceID"], "name": names[d["deviceID"]],
               "shared": d["deviceID"] in shared} for d in devices if d["deviceID"] != own_id]
    return own_id[:7], folder, others


def _seconds(text):
    """Turn Syncthing's "2026-12-19T18:44:28.123-05:00" into seconds, or None."""
    match = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(Z|[+-]\d\d:\d\d)$", str(text))
    if not match:
        return None
    zone = "+00:00" if match.group(2) == "Z" else match.group(2)
    return datetime.datetime.fromisoformat(match.group(1) + zone).timestamp()


def conflict_owners(connect, folder, found):
    """Return this device's name and [(device of the current save, device of the copy), ...].

    folder: name of the game's folder in the synced folder. found: from history.conflicts.
    Both names are empty if there is any doubt, because a wrong one could cost the user a save.
    The ID in the name of a copy is the device whose version stayed, not the one the copy is from.
    So the copy is from the other device, which is only clear if two devices share the folder.
    """
    unknown = ("", "")
    try:
        client = connect()
        own_id, ours, _ = known_devices(client)
        listed = {d["deviceID"]: d.get("name") for d in client.call("/rest/config/devices")}
        names = {}
        for device in (ours or {}).get("devices", []):
            name = (listed.get(device["deviceID"]) or "").strip()
            names[device["deviceID"][:7]] = name if len(name) <= 30 else name[:29] + "\u2026"
        if len(names) != 2 or not all(names.values()) or len(set(names.values())) != 2:
            return "", [unknown] * len(found)
        owners = []
        for item in found:
            facts = _file(client, "%s/%s" % (folder, item.original))[1] if item.current else {}
            modified = _seconds(facts.get("modified"))
            # Saved again since the conflict, maybe by the other device? Then it is not clear.
            sure = _there(facts) and facts.get("modifiedBy") == item.device in names \
                and facts.get("size") == item.current[0] \
                and modified is not None and abs(modified - item.current[1]) < 2
            owners.append((names[item.device], next(n for i, n in names.items() if i != item.device))
                          if sure else unknown)
        return names.get(own_id, ""), owners
    except SyncthingError:
        return "", [unknown] * len(found)


def not_ready(client, folder, others=True):
    """Say why a folder is not in step yet. others: the other devices have to be, too."""
    problems, quoted = [], urllib.parse.quote(folder["id"], safe="")
    status = client.call("/rest/db/status?folder=" + quoted)
    if status.get("error"):
        return [say("syncthing.syncthing_cant_use_this_folder", problem=status["error"])]
    if status.get("state") != "idle" or status.get("needTotalItems") or status.get("pullErrors"):
        problems.append(say("syncthing.syncthing_is_still_busy_with_this_folder"))
    if not others:
        return problems
    own_id = client.call("/rest/system/status")["myID"]
    names = {d["deviceID"]: d.get("name") or say("common.no_name")
             for d in client.call("/rest/config/devices")}
    connections = client.call("/rest/system/connections")["connections"]
    for device in (d["deviceID"] for d in folder["devices"] if d["deviceID"] != own_id):
        name = names.get(device, say("common.no_name"))
        if not (connections.get(device) or {}).get("connected"):
            problems.append(say("syncthing.is_not_connected_so_the_app_cant", device=name))
            continue
        there = client.call("/rest/db/completion?folder=%s&device=%s" % (quoted, device))
        if there.get("remoteState") == "notSharing":
            continue
        missing = there["needItems"] + there["needDeletes"]
        if there.get("remoteState") == "paused":
            problems.append(say("syncthing.the_folder_is_paused_on", device=name))
        elif missing:
            problems.append(say("syncthing.still_has_to_get_changes_try_again", device=name, count=missing))
    return problems


def keeps_versions(folder):
    return bool((folder.get("versioning") or {}).get("type"))


def trouble(connect):
    """Say why saves don't sync on this device now, and what to do. Empty if all is well. Only asks."""
    try:
        client = connect()
        folders = client.call("/rest/config/folders") or []
        folder = next((f for f in folders if f["id"] == _ours(folders)), None)
        if folder is None:
            return say("syncthing.the_folder_with_your_saves_is_not")
        name = folder.get("label") or folder["id"]
        if folder.get("paused"):
            return say("syncthing.the_folder_is_paused_in_syncthing_open", folder=name)
        status = client.call("/rest/db/status?folder=" + folder["id"]) or {}
        if status.get("error"):
            return say("syncthing.syncthing_cant_use_the_folder", folder=name, problem=status["error"])
        if status.get("pullErrors"):
            return say("syncthing.syncthing_cant_receive_some_files_in_the", folder=name)
        return ""
    except SyncthingError as error:
        return str(error)


def device_states(client):
    """Say for each other device if it is there and if it has all saves."""
    own_id = client.call("/rest/system/status")["myID"]
    devices = client.call("/rest/config/devices")
    names = {d["deviceID"]: d.get("name") or say("common.no_name") for d in devices}
    paused = {d["deviceID"] for d in devices if d.get("paused")}
    folders = client.call("/rest/config/folders")
    shared = next((f["devices"] for f in folders if f["id"] == _ours(folders)), [])
    connections = client.call("/rest/system/connections")["connections"]
    seen = client.call("/rest/stats/device")
    found = []
    for device in (d["deviceID"] for d in shared if d["deviceID"] != own_id):
        missing = client.call("/rest/db/completion?folder=%s&device=%s" % (
            _ours(folders), device))
        when = re.sub(r"\.\d+", "", (seen.get(device) or {}).get("lastSeen", "")).replace(
            "Z", "+00:00")
        try:
            last = datetime.datetime.fromisoformat(when).timestamp()
        except (ValueError, OSError, OverflowError):
            last = 0
        found.append({
            "id": device[:7], "name": names.get(device, say("common.no_name")),
            "last_seen": last if last > 86400 else None,
            "connected": bool((connections.get(device) or {}).get("connected")),
            "paused": device in paused,
            "missing": missing["needItems"] + missing["needDeletes"]})
    return found


# ---------------------------------------------------------------- files that are left out


def _ignores(client):
    """Return the lines of this device's ignore list for the synced folder, and its escape character."""
    reply = client.call("/rest/db/ignores?folder=" + _folder_id(client)) or {}
    if reply.get("error"):
        raise SyncthingError(say("syncthing.syncthings_ignore_list_has_a_mistake_in", problem=reply["error"]))
    lines = list(reply.get("ignore") or [])
    escape = "|" if sys.platform == "win32" else "\\"
    for line in lines:
        found = re.fullmatch(r"#escape\s*=\s*(\S)", line.strip())
        if found:
            escape = found.group(1)
    return lines, escape


def ignore_line(name, escape):
    """Return the line that stands for exactly this one file."""
    name = unicodedata.normalize("NFC", name)
    return "/" + "".join(escape + c if c in "*?[]{}" + escape else c for c in name)


def is_ignored(client, name):
    """True if the app's own line for this file is there."""
    lines, escape = _ignores(client)
    return ignore_line(name, escape) in lines


def change_ignores(client, add, remove):
    """Add and remove lines for single files. Every other line stays as it is."""
    lines, escape = _ignores(client)
    unwanted = {ignore_line(name, escape) for name in remove}
    new = [line for line in lines if line not in unwanted]
    # The first line that fits counts, so these go to the top. Only #escape has to stay above.
    place = next((n for n, line in enumerate(new, 1) if line.strip().startswith("#escape")), 0)
    new[place:place] = [line for line in dict.fromkeys(ignore_line(name, escape) for name in add)
                        if line not in new]
    if new == lines:
        return
    client.call("/rest/db/ignores?folder=" + _folder_id(client), "POST", {"ignore": new})
    if _ignores(client)[0] != new:
        raise SyncthingError(say("syncthing.syncthing_did_not_take_over_the_files"))
    scan(client, *add, *remove)


def _file(client, name):
    """Return what Syncthing knows about a file: newest version, own version, who has it."""
    try:
        reply = client.call("/rest/db/file?folder=%s&file=%s" % (
            _folder_id(client), urllib.parse.quote(name, safe=""))) or {}
    except SyncthingError as error:
        if error.code == 404:  # no device syncs it
            return {}, {}, []
        raise
    return reply.get("global") or {}, reply.get("local") or {}, reply.get("availability") or []


def _there(facts):
    return bool(facts.get("version")) and not any(
        facts.get(key) for key in ("deleted", "ignored", "invalid"))


def caught_up(client, name):
    """True if this device has the newest version of a file, or if there is none to get."""
    newest, own, _ = _file(client, name)
    return not _there(newest) or _there(own) and own["version"] == newest["version"]


def can_catch_up(client, name):
    """True if this device could get the newest version of a file now, or if there is none."""
    newest, _, sources = _file(client, name)
    return not _there(newest) or bool(sources)


def local_version(client, name, size):
    """Return the number of this device's version, or nothing if Syncthing has another one."""
    own = _file(client, name)[1]
    return list(own["version"]) if _there(own) and own.get("size") == size else []


def _counters(version):
    return {part.partition(":")[0]: int(part.partition(":")[2] or 0) for part in version}


def offers(client, name, version):
    """True if this device can get that version of a file now, or a newer one."""
    newest, _, sources = _file(client, name)
    have, wanted = _counters(newest.get("version") or []), _counters(version)
    return bool(sources and wanted) and _there(newest) \
        and all(have.get(device, 0) >= number for device, number in wanted.items())


# ---------------------------------------------------------------- the synced folder


@dataclass
class Setup:
    path: Path
    id: str = FOLDER_ID
    share: List[str] = field(default_factory=list)  # names of the other devices
    known: List[str] = field(default_factory=list)
    keep_versions: bool = True
    exists: bool = False
    changes: List[str] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)
    folder: dict = field(default_factory=dict)  # what Syncthing would be given
    kind: Kind = SAVES


def same_path(one, other):
    return os.path.normcase(os.path.realpath(os.path.expanduser(one))) \
        == os.path.normcase(os.path.realpath(os.path.expanduser(other)))


def overlap(one, other):
    one, other = (Path(os.path.normcase(os.path.realpath(os.path.expanduser(str(p)))))
                  for p in (one, other))
    return one == other or one in other.parents or other in one.parents


def room(size):
    """How many GB games leave free on a drive with this many bytes: 3 more than the 1% at which
    Syncthing stops receiving anything, saves included."""
    return math.ceil(size / 1e11) + 3


def _room_at(path):
    path = Path(path).expanduser()
    try:
        return room(shutil.disk_usage(next(p for p in (path, *path.parents) if p.exists())).total)
    except (OSError, StopIteration):
        return None  # the drive is not there


def leaves_too_little(folder):
    """True if games can fill the drive until Syncthing doesn't receive saves either."""
    wanted, limit = _room_at(folder["path"]), folder.get("minDiskFree") or {}
    value, unit = limit.get("value") or 0, limit.get("unit") or ""
    if "%" in unit:
        return value <= 1
    return wanted is not None and value * {"K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}.get(
        unit[:1].upper(), 1) < wanted * 1e9


def _versioning(keep):
    if not keep:
        return {"type": "", "params": {}, "cleanupIntervalS": 3600, "fsPath": "", "fsType": "basic"}
    # maxAge 0 means that old versions never become too old to keep.
    return {"type": "staggered", "params": {"maxAge": "0"}, "cleanupIntervalS": 3600,
            "fsPath": "", "fsType": "basic"}


def plan_setup(client, path, share=(), keep_versions=True, kind=SAVES):
    """Work out what has to change. Only asks Syncthing, changes nothing.

    share: IDs of devices, or names, also parts of them, as someone types them
    kind: SAVES or TRANSFER. Games never keep old versions, so that sent games don't fill up space.
    """
    path = Path(os.path.abspath(os.path.expanduser(str(path))))
    keep_versions = keep_versions and kind.saves
    setup = Setup(path, keep_versions=keep_versions, kind=kind)
    own_id = client.call("/rest/system/status")["myID"]
    devices = client.call("/rest/config/devices")
    names = shown_names(devices)
    devices = [d for d in devices if d["deviceID"] != own_id]
    folders = client.call("/rest/config/folders")
    setup.known = sorted(names[d["deviceID"]] for d in devices)

    chosen = []
    for wanted in share:
        fits = [d for d in devices if wanted == d["deviceID"]]
        fits = fits or [d for d in devices if wanted.casefold() == (d.get("name") or "").casefold()]
        fits = fits or [d for d in devices if wanted.casefold() in (d.get("name") or "").casefold()]
        if len(fits) == 1:
            chosen.append(fits[0])
        else:
            setup.problems.append(say("syncthing.more_than_one_device_in_syncthing_is", device=wanted) if fits
                                  else say("syncthing.no_device_in_syncthing_is_called", device=wanted))
    setup.share = [names[d["deviceID"]] for d in chosen]

    setup.id = _ours(folders) if kind.saves else kind.id
    current = next((f for f in folders if f["id"] == setup.id), None)
    setup.exists = current is not None
    if path.parent == path:
        setup.problems.append(say("common.the_synced_folder_cant_be_a_whole") if kind.saves
                              else say("syncthing.the_transfer_folder_cant_be_a_whole"))
    elif path == Path.home() or path in Path.home().parents:
        setup.problems.append(say("common.this_folder_holds_far_more_than_saves") if kind.saves
                              else say("syncthing.this_folder_holds_far_more_than_games"))
    if os.path.lexists(path) and not path.is_dir():
        setup.problems.append(say("syncthing.there_is_already_a_file_with_this", folder=path))
    for other in folders:
        if other["id"] != setup.id and not _retired(other) and overlap(path, other["path"]):
            setup.problems.append(say("common.it_overlaps_with_the_syncthing_folder", folder=other.get("label")
                                      or other["id"]))

    if current:
        if not same_path(current["path"], path):
            setup.problems.append(
                say("syncthing.the_synced_folder_is_already_set_up", folder=current["path"])
                if kind.saves else
                say("syncthing.the_transfer_folder_is_already_set_up", folder=current["path"]))
        elif not path.is_dir():
            setup.problems.append(_not_there(setup))
        wanted = {"maxConflicts": -1} if kind.saves else {}
        if kind.saves and current.get("maxConflicts") != -1:
            setup.changes.append(say("syncthing.keep_every_conflict_copy_with_no_limit"))
        versions = current.get("versioning") or {}
        same_kind = versions.get("type", "") == ("staggered" if keep_versions else "")
        if not same_kind or (keep_versions
                             and str((versions.get("params") or {}).get("maxAge")) != "0"):
            wanted["versioning"] = _versioning(keep_versions)
            setup.changes.append(_versions_text(keep_versions, kind))
        if not kind.saves and _room_at(path) and leaves_too_little(current):
            wanted["minDiskFree"] = {"value": _room_at(path), "unit": "GB"}
            setup.changes.append(_room_text(path))
        have = {d["deviceID"] for d in current.get("devices", [])}
        new = [d for d in chosen if d["deviceID"] not in have]
        if new:
            wanted["devices"] = current["devices"] + [{"deviceID": d["deviceID"]} for d in new]
            setup.changes.append(say("syncthing.share_it_with", devices=commas(names[d["deviceID"]] for d in new)))
        setup.folder = wanted
        return setup

    if path.is_dir() and any(path.iterdir()):
        setup.problems.append(say("syncthing.the_folder_already_has_something_in_it", folder=path))
    setup.folder = dict(
        client.call("/rest/config/defaults/folder") or {},
        id=kind.id, label=kind.label, path=str(path), type="sendreceive", paused=False,
        devices=[{"deviceID": own_id}] + [{"deviceID": d["deviceID"]} for d in chosen],
        versioning=_versioning(keep_versions), **({"maxConflicts": -1, "fsWatcherDelayS": SAVES_DELAY} if kind.saves else {}))
    if not kind.saves and _room_at(path):
        setup.folder["minDiskFree"] = {"value": _room_at(path), "unit": "GB"}
        setup.changes.append(_room_text(path))
    setup.changes[:0] = [
        say("syncthing.create_the_folder", folder=path),
        say("syncthing.add_it_to_syncthing_as", folder=kind.label),
        say("syncthing.share_it_with", devices=commas(setup.share)) if setup.share
        else say("syncthing.share_it_with_no_other_device_yet"),
        _versions_text(keep_versions, kind),
    ] + ([say("syncthing.keep_every_conflict_copy_with_no_limit"),
          say("syncthing.send_changed_saves_after", seconds=SAVES_DELAY)] if kind.saves else [])
    return setup


def _not_there(setup):
    """Syncthing has the folder already, so an empty one in its place would only hide that it is gone."""
    return say("syncthing.the_synced_folder_cant_be_found_at", folder=setup.path) \
        if setup.kind.saves else \
        say("syncthing.the_transfer_folder_cant_be_found_at", folder=setup.path)


def _room_text(path):
    return say("syncthing.receive_no_more_games_once_less_than", folder=_room_at(path))


def _versions_text(keep, kind=SAVES):
    if not kind.saves:
        return say("syncthing.keep_no_old_versions_of_games_so")
    return (say("syncthing.keep_old_versions_on_this_device_with") if keep
            else say("syncthing.keep_no_old_versions_on_this_device"))


def apply_setup(client, setup):
    """Create or correct the synced folder, then check that nothing else changed."""
    if setup.problems:
        raise SyncthingError(sentences(*setup.problems))
    if setup.exists and not setup.path.is_dir():
        raise SyncthingError(_not_there(setup))
    if not setup.changes:
        return
    # Not from the plan: until the user confirmed it, the helper may have changed how long Syncthing waits.
    before = {f["id"]: f for f in client.call("/rest/config/folders")}
    made = not setup.path.exists()
    setup.path.mkdir(parents=True, exist_ok=True)
    try:
        if setup.exists:
            client.call("/rest/config/folders/" + setup.id, "PATCH", setup.folder)
        else:
            client.call("/rest/config/folders", "POST", setup.folder)
    except SyncthingError:
        if made and not any(setup.path.iterdir()):
            setup.path.rmdir()  # only the empty folder that was just created
        raise

    after = {f["id"]: f for f in client.call("/rest/config/folders")}
    changed = [name for name in set(before) | set(after)
               if name != setup.id and before.get(name) != after.get(name)]
    if changed:
        raise SyncthingError(say("syncthing.another_syncthing_folder_changed_at_the", folders=commas(sorted(changed))))
    mine = after.get(setup.id) or {}
    kept = (mine.get("versioning") or {}).get("type", "")
    if setup.kind.saves and mine.get("maxConflicts") != -1 \
            or kept != ("staggered" if setup.keep_versions else ""):
        raise SyncthingError(say("syncthing.syncthing_did_not_take_over_the_settings")
                             if setup.kind.saves else
                             say("syncthing.syncthing_did_not_take_over_the_settings_2"))
    wait_until_ready(client, setup.path, setup.id)


def wait_until_ready(client, path, folder_id=None):
    """Syncthing puts its marker in the folder once it can really use it."""
    end = time.monotonic() + WAIT_SECONDS
    while True:
        if os.path.exists(path / ".stfolder"):
            return
        if time.monotonic() > end:
            break
        time.sleep(0.3)
    folder_id = folder_id or _folder_id(client)
    status = client.call("/rest/db/status?folder=" + folder_id) or {}
    problem = status.get("error") or say("syncthing.no_reason_was_given")
    raise SyncthingError(
        say("syncthing.the_transfer_folder_was_added_but", problem=problem)
        if folder_id == TRANSFER_ID else
        say("syncthing.the_synced_folder_was_added_but_syncthing", problem=problem))
