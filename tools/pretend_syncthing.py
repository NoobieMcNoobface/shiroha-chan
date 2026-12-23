"""A pretend Syncthing for tests and try-outs. It answers like the real one, but only in memory.

Several of them in one Network find each other and connect, once both have added the other one. No files
are sent. Written after Syncthing 2.2.0: lib/api and lib/config in its source.
"""

import copy
import hashlib
import base64
import urllib.parse
from pathlib import Path

from shiroha import pairing
from shiroha.syncthing import SyncthingError


def made_up_id(word):
    """An ID that is always the same for the same word."""
    return pairing.full_id(base64.b32encode(hashlib.sha256(word.encode("utf-8")).digest()).decode("ascii"))


class Network:
    def __init__(self):
        self.members = []

    def update(self):
        """What the devices do by themselves: ask each other, learn each other's name and offer folders."""
        for one in self.members:
            for other in self.members:
                if one is other or not one.running or not other.running or other.id not in one.known():
                    continue
                if one.id in other.known():
                    mine = one.known()[other.id]
                    mine["name"] = mine["name"] or other.name
                    one.offer_folders(other)
                elif one.id not in {d["deviceID"] for d in other.settings["remoteIgnoredDevices"]}:
                    other.pending.setdefault(one.id, {
                        "time": "2026-12-21T12:00:00Z", "name": one.name, "address": one.address})


class PretendSyncthing:
    """Stands in for syncthing.Client."""

    def __init__(self, name, network=None, visible=True, folders=()):
        self.id, self.name, self.visible, self.running = made_up_id(name), name, visible, True
        self.network = network or Network()
        self.network.members.append(self)
        self.address = "192.0.2.%d:22000" % len(self.network.members)
        self.picture = b""
        self.pending, self.offered, self.requests, self.meddle = {}, {}, [], None
        self.settings = {
            "version": 51, "folders": copy.deepcopy(list(folders)),
            "devices": [dict(self._new_device(), deviceID=self.id, name=name)],
            "gui": {"enabled": True, "apiKey": "SECRET-KEY-do-not-print", "password": "HASH"},
            "options": {"localAnnounceEnabled": True, "relaysEnabled": True},
            "remoteIgnoredDevices": [],
            "defaults": {"device": self._new_device(), "folder": {
                "id": "", "rescanIntervalS": 3600, "maxConflicts": 10, "fsWatcherEnabled": True}}}

    @staticmethod
    def _new_device():
        return {"deviceID": "", "name": "", "addresses": ["dynamic"], "compression": "metadata",
                "introducer": False, "autoAcceptFolders": False, "paused": False, "untrusted": False}

    def __repr__(self):
        return "<pretend Syncthing>"

    def known(self):
        return {d["deviceID"]: d for d in self.settings["devices"]}

    def writes(self):
        return [request for request in self.requests if request[0] != "GET"]

    def shares(self, folder, other):
        return any(f["id"] == folder and any(d["deviceID"] == other.id for d in f["devices"])
                   for f in self.settings["folders"])

    def offer_folders(self, other):
        for folder in self.settings["folders"]:
            if self.shares(folder["id"], other) and not other.shares(folder["id"], self):
                other.offered.setdefault(folder["id"], {"offeredBy": {}})["offeredBy"][self.id] = {
                    "time": "2026-12-21T12:00:00Z", "label": folder.get("label", ""),
                    "receiveEncrypted": False, "remoteEncrypted": False}

    def _connected(self, other):
        return self.running and other.running and other.id in self.known() and self.id in other.known()

    def call(self, path, method="GET", body=None):
        if not self.running:
            raise SyncthingError("Syncthing does not answer. Is it running?")
        self.requests.append((method, path))
        self.network.update()
        place, _, query = path.partition("?")
        query = dict(urllib.parse.parse_qsl(query))
        answer = getattr(self, "_%s_%s" % (method.lower(), place.replace("/rest/", "").replace("/", "_")), None)
        if answer is None and method == "PATCH" and place.startswith("/rest/config/folders/"):
            return self._patch_folder(place.rpartition("/")[2], copy.deepcopy(body))
        if answer is None:
            raise SyncthingError("Syncthing answered with error 404.", 404)
        reply = answer(query) if method != "POST" and method != "PUT" else answer(copy.deepcopy(body))
        if method != "GET":
            if self.meddle:
                self.meddle(self.settings)
            self.network.update()
        return copy.deepcopy(reply)

    def fetch(self, path):
        """Only the picture with the ID, if a test has set one."""
        if not path.startswith("/qr/?text=" + self.id) or not self.picture:
            raise SyncthingError("Syncthing answered with error 404.", 404)
        return self.picture

    # ------------------------------------------------------------ devices

    def _get_system_status(self, query):
        return {"myID": self.id}

    def _get_system_discovery(self, query):
        return {m.id: {"addresses": ["tcp://" + m.address]} for m in self.network.members
                if m is not self and m.visible and m.running}

    def _get_cluster_pending_devices(self, query):
        return self.pending

    def _get_cluster_pending_folders(self, query):
        waiting = {folder: {"offeredBy": {
            m.id: facts["offeredBy"][m.id] for m in self.network.members
            if m.id in facts["offeredBy"] and not self.shares(folder, m)}} for folder, facts in self.offered.items()}
        return {folder: facts for folder, facts in waiting.items() if facts["offeredBy"]}

    def _delete_cluster_pending_devices(self, query):
        self.pending.pop(pairing.full_id(query["device"]), None)

    def _get_config_devices(self, query):
        return self.settings["devices"]

    def _post_config_devices(self, body):
        device = dict(self.settings["defaults"]["device"], **body)
        others = [d for d in self.settings["devices"] if d["deviceID"] != device["deviceID"]]
        self.settings["devices"] = others + [device]  # one that is there already is replaced, like in the real one
        self._tidy()

    def _get_config_defaults_device(self, query):
        return self.settings["defaults"]["device"]

    def _get_config(self, query):
        return self.settings

    def _put_config(self, body):
        self.settings = body
        self._tidy()

    def _tidy(self):
        known = self.known()
        ignored = [d for d in self.settings["remoteIgnoredDevices"] if d["deviceID"] not in known]
        self.settings["remoteIgnoredDevices"] = ignored
        for gone in [*known, *(d["deviceID"] for d in ignored)]:
            self.pending.pop(gone, None)

    def _get_system_connections(self, query):
        return {"connections": {m.id: {"connected": self._connected(m)} for m in self.network.members
                                if m.id in self.known() and m is not self}}

    def _get_stats_device(self, query):
        return {key: {"lastSeen": "1970-01-01T00:00:00Z"} for key in self.known()}

    # ------------------------------------------------------------ folders, only as settings

    def _get_config_folders(self, query):
        return self.settings["folders"]

    def _get_config_defaults_folder(self, query):
        return self.settings["defaults"]["folder"]

    def _post_config_folders(self, body):
        self.settings["folders"].append(body)
        (Path(body["path"]) / ".stfolder").mkdir(exist_ok=True)

    def _patch_folder(self, folder, body):
        next(f for f in self.settings["folders"] if f["id"] == folder).update(body)

    def _get_db_completion(self, query):
        return {"needItems": 0, "needDeletes": 0}

    def _get_db_status(self, query):
        return {"state": "idle"}

    def _post_db_scan(self, body):
        return None
