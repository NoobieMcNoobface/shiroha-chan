"""Tests for setting up VNSaves, against a fake Syncthing on this computer."""

import contextlib
import copy
import http.client
import http.server
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from shiroha import __main__ as cli  # noqa: E402
from shiroha import linking, links, pictures, steam, syncthing, vndb  # noqa: E402
from shiroha.settings import Settings  # noqa: E402

KEY = "SECRET-KEY-do-not-print"
OWN, DECK, PI = "OWN-ID", "DECK-ID", "PI-ID"


class FakeSyncthing:
    """Keeps a config in memory and records every request."""

    def __init__(self, base):
        self.requests, self.make_marker, self.meddle, self.redirect = [], True, False, None
        self.need = {"progress": None, "queued": [], "rest": []}
        self.replies = {}  # more answers to GET, for one test
        self.folders = [
            {"id": "old-game", "label": "Old Game", "path": str(base / "old/savedata"),
             "maxConflicts": 10, "versioning": {"type": "simple", "params": {"keep": "5"}},
             "devices": [{"deviceID": OWN}, {"deviceID": DECK}]},
            {"id": "blocks", "label": "", "path": str(base / "blocks"), "maxConflicts": 10,
             "versioning": {"type": ""}, "devices": [{"deviceID": OWN}]},
        ]
        self.devices = [{"deviceID": OWN, "name": "PC"}, {"deviceID": DECK, "name": "steamdeck"}]
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_any(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size)) if size else None
                fake.requests.append((self.command, self.path))
                code, reply = fake.answer(self.command, self.path, body, self.headers)
                data = b"" if reply is None else json.dumps(reply).encode()
                self.send_response(code)
                if code == 307:
                    self.send_header("Location", fake.redirect)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = handle_any

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def answer(self, method, path, body, headers):
        if self.redirect:
            return 307, None
        if headers.get("X-API-Key") != KEY:
            return 403, None
        if method == "GET":
            replies = {
                "/rest/system/status": {"myID": OWN},
                "/rest/config/devices": self.devices,
                "/rest/cluster/pending/folders": {},
                "/rest/config/folders": self.folders,
                "/rest/config/defaults/folder": {"id": "", "rescanIntervalS": 3600,
                                                 "maxConflicts": 10, "fsWatcherEnabled": True},
                **{"/rest/db/status?folder=shiroha-chan-" + name: {"state": "idle"} if self.make_marker else {
                    "error": "permission denied"} for name in ("saves", "transfer")},
                "/rest/db/need?folder=shiroha-chan-saves": self.need,
                "/rest/system/connections": {"connections": {DECK: {"connected": False}}},
                "/rest/stats/device": {DECK: {"lastSeen": "2026-12-19T12:00:00.1234567+01:00"}},
                "/rest/db/completion?folder=shiroha-chan-saves&device=" + DECK: {"needItems": 2,
                                                                      "needDeletes": 1},
            }
            replies.update(self.replies)
            return (200, replies[path]) if path in replies else (404, None)
        if method == "POST" and path.startswith("/rest/db/scan?folder=shiroha-chan-saves"):
            return 200, None
        ours = ("shiroha-chan-saves", "shiroha-chan-transfer")
        if method == "POST" and path == "/rest/config/folders":
            self.folders, changed = self.folders + [body], body["id"]
        elif method == "PATCH" and path.rpartition("/")[2] in ours:
            changed = path.rpartition("/")[2]
            self.folders = [dict(f, **body) if f["id"] == changed else f for f in self.folders]
        else:
            return 405, None
        if self.meddle:
            self.folders[0] = dict(self.folders[0], maxConflicts=0)
        if self.make_marker:
            place = next(f["path"] for f in self.folders if f["id"] == changed)
            (Path(place) / ".stfolder").mkdir(exist_ok=True)
        return 200, None

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def writes(self):
        """Changes of settings. To look for changed saves is none."""
        return [request for request in self.requests
                if request[0] != "GET" and not request[1].startswith("/rest/db/scan")]


class SetupTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(os.path.realpath(temp.name))
        self.fake = FakeSyncthing(self.base)
        self.addCleanup(self.fake.stop)
        self.config = self.base / "syncthing/config.xml"
        self.config.parent.mkdir()
        self.write_config("127.0.0.1:%d" % self.fake.server.server_port)
        self.place = self.base / "chosen/VNSaves"
        self.old = copy.deepcopy(self.fake.folders)

    def write_config(self, address, key=KEY):
        self.config.write_text(
            '<configuration version="51"><gui enabled="true" tls="false">'
            "<address>%s</address><user>someone</user><password>HASH</password>"
            "<apikey>%s</apikey></gui></configuration>" % (address, key), encoding="utf-8")

    def run_setup(self, *arguments):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output), \
                mock.patch.object(syncthing, "WAIT_SECONDS", 0.5):
            code = cli.main(["setup", *map(str, arguments), "--syncthing", str(self.config),
                             "--state", str(self.base / "state")])
        text = output.getvalue()
        for secret in (KEY, "HASH", OWN, DECK):
            self.assertNotIn(secret, text)
        return code, text

    def mine(self):
        return next((f for f in self.fake.folders if f["id"] == "shiroha-chan-saves"), None)

    def test_preview_changes_nothing(self):
        before = sorted(str(p) for p in self.base.rglob("*"))
        code, text = self.run_setup(self.place, "--share", "deck")
        self.assertEqual(code, 0, text)
        self.assertIn("Sync it with steamdeck", text)
        self.assertIn("Nothing was changed", text)
        self.assertEqual(self.fake.writes(), [])
        self.assertEqual(before, sorted(str(p) for p in self.base.rglob("*")))

    def test_create(self):
        code, text = self.run_setup(self.place, "--share", "steamdeck", "--apply")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.fake.writes(), [("POST", "/rest/config/folders")])
        mine = self.mine()
        self.assertEqual(mine["path"], str(self.place))
        self.assertEqual(mine["maxConflicts"], -1)
        self.assertEqual(mine["versioning"]["type"], "staggered")
        self.assertEqual(mine["versioning"]["params"], {"maxAge": "0"})
        self.assertEqual([d["deviceID"] for d in mine["devices"]], [OWN, DECK])
        self.assertEqual(mine["rescanIntervalS"], 3600)  # the user's own default is kept
        self.assertEqual([f for f in self.fake.folders if f["id"] != "shiroha-chan-saves"], self.old)
        self.assertEqual(Settings(self.base / "state").vnsaves, self.place)

        code, text = self.run_setup("--share", "steamdeck", "--apply")  # remembers the place
        self.assertEqual(code, 0, text)
        self.assertIn("already set up", text)
        self.assertEqual(len(self.fake.writes()), 1)

    def test_existing_vnsaves_is_corrected_not_replaced(self):
        self.place.mkdir(parents=True)
        self.fake.folders.append({
            "id": "shiroha-chan-saves", "label": "Shiroha-chan saves", "path": str(self.place), "maxConflicts": 10,
            "versioning": {"type": "staggered", "params": {"maxAge": "31536000"}},
            "devices": [{"deviceID": OWN}, {"deviceID": PI, "introducedBy": "x"}]})
        code, text = self.run_setup(self.place, "--share", "steamdeck", "--apply")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.fake.writes(), [("PATCH", "/rest/config/folders/shiroha-chan-saves")])
        self.assertEqual(self.mine()["devices"], [
            {"deviceID": OWN}, {"deviceID": PI, "introducedBy": "x"}, {"deviceID": DECK}])
        self.assertEqual(self.mine()["versioning"]["params"]["maxAge"], "0")
        self.assertEqual(self.mine()["maxConflicts"], -1)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_records_are_not_in_appdata(self):
        from shiroha.settings import state_folder
        with mock.patch.object(Path, "home", return_value=Path("C:/Users/someone")):
            self.assertEqual(state_folder(), Path("C:/Users/someone/.shiroha-chan"))

    def test_no_versions(self):
        code, text = self.run_setup(self.place, "--no-versions", "--apply")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.mine()["versioning"]["type"], "")
        self.assertIn("stay on this device", text)  # nothing was shared

    def refused(self, expected, *arguments):
        code, text = self.run_setup(*arguments, "--apply")
        self.assertEqual(code, 1, text)
        self.assertIn(expected, text)
        self.assertEqual(self.fake.writes(), [])
        self.assertEqual(self.fake.folders, self.old)
        self.assertIsNone(Settings(self.base / "state").vnsaves)

    def test_refusals(self):
        self.refused("No device", self.place, "--share", "toaster")
        self.refused("overlaps", self.base / "old")
        self.refused("overlaps", self.base / "blocks/VNSaves")
        self.refused("whole drive", self.place.anchor)
        self.refused("far more than saves", Path.home())
        full = self.base / "full"
        full.mkdir()
        (full / "file.txt").write_text("x")
        self.refused("already has something in it", full)

    def test_status_and_scan(self):
        self.run_setup(self.place, "--share", "steamdeck", "--apply")
        client = syncthing.Client(self.config)
        self.assertEqual(syncthing.device_states(client), [
            {"id": "DECK-ID", "name": "steamdeck", "last_seen": 1797678000.0, "connected": False, "paused": False,
             "missing": 3}])
        syncthing.scan(client, "ブルー & Co")
        self.assertEqual(self.fake.requests[-1], (
            "POST", "/rest/db/scan?folder=shiroha-chan-saves&sub=%E3%83%96%E3%83%AB%E3%83%BC%20%26%20Co"))
        syncthing.scan(client, "One", "Two")
        self.assertEqual(self.fake.requests[-1],
                         ("POST", "/rest/db/scan?folder=shiroha-chan-saves&sub=One&sub=Two"))

        output, library = io.StringIO(), steam.Library(self.base, [self.base], [], [])
        with mock.patch.object(steam, "scan", return_value=library), \
                contextlib.redirect_stdout(output):
            code = cli.main(["status", "--steam", str(self.base), "--syncthing", str(self.config),
                             "--state", str(self.base / "state")])
        self.assertEqual(code, 0, output.getvalue())
        self.assertIn("steamdeck: last seen 2026-12-19", output.getvalue())
        self.assertIn("3 change(s) still to send", output.getvalue())
        self.assertNotIn(KEY, output.getvalue())

    def test_folders_that_syncthing_uses_already(self):
        def problem(path):
            return syncthing.folder_problem(lambda: syncthing.Client(self.config), path)

        self.fake.folders = [
            {"id": "old", "label": "Old Game", "path": str(self.base / "old/savedata"), "paused": True},
            {"id": "no-label", "label": "", "path": str(self.base / "blocks") + os.sep},
            {"id": "shiroha-chan-saves", "label": "Shiroha-chan saves", "path": str(self.base / "VNSaves")}]
        self.assertEqual(problem(self.base / "old/savedata"),  # it does not even exist
                         "It belongs to the Syncthing folder “Old Game”, so the app leaves it alone. To"
                         " entrust its saves to Shiroha-chan, use “Move older Syncthing folders”, under Games.")
        self.assertIn("Old Game", problem(self.base / "old/savedata/slot1"))
        self.assertIn("Old Game", problem(self.base / "old"))
        self.assertIn("no-label", problem(self.base / "blocks/x"))
        if sys.platform == "win32":
            self.assertIn("no-label", problem(str(self.base / "BLOCKS")))
        for free in ("old/savedata2", "other", "VNSaves/Game"):
            self.assertEqual(problem(self.base / free), "")
        (self.base / "real").mkdir()
        links.make_link(self.base / "linked", self.base / "real")
        self.fake.folders = [{"id": "x", "path": str(self.base / "linked")}]
        self.assertIn("“x”", problem(self.base / "real/savedata"))
        self.assertEqual(self.fake.writes(), [])

        self.write_config("127.0.0.1:%d" % self.fake.server.server_port, "wrong")
        self.assertIn("can’t tell if Syncthing already uses this folder", problem(self.base / "other"))

    def test_saves_that_are_still_arriving(self):
        def problem():
            return syncthing.arrival_problem(lambda: syncthing.Client(self.config), "ガールズ")

        self.assertEqual(problem(), "")
        self.fake.need = {"progress": [{"name": "ガールズ/1.sav"}], "queued": None, "rest": [
            {"name": "カ\u3099ールス\u3099\\sub\\2.sav"}, {"name": "ガールズ 2/1.sav"}, {"name": "Other/1.sav"}]}
        self.assertEqual(problem(), "Syncthing is still receiving 2 files of this game.")
        self.fake.need = {"rest": [{"name": "Other/1.sav"}]}
        self.assertEqual(problem(), "")
        self.write_config("127.0.0.1:%d" % self.fake.server.server_port, "wrong")
        self.assertIn("can’t tell if all entrusted saves are here", problem())

    def test_other_place_is_not_moved(self):
        self.fake.folders.append({"id": "shiroha-chan-saves", "path": str(self.base / "first"), "devices": []})
        code, text = self.run_setup(self.place, "--apply")
        self.assertEqual(code, 1)
        self.assertIn("already set up in another place", text)
        self.assertEqual(self.fake.writes(), [])

    def test_wrong_key_and_silence(self):
        self.write_config("127.0.0.1:%d" % self.fake.server.server_port, "WRONG")
        self.assertIn("refused the app’s key", self.run_setup(self.place)[1])
        self.write_config("127.0.0.1:1")
        self.assertIn("Is it running?", self.run_setup(self.place)[1])

    def test_key_never_leaves_this_device(self):
        for address in ("192.168.1.5:8384", "example.com:8384", "/run/socket"):
            self.write_config(address)
            with self.assertRaises(syncthing.SyncthingError):
                syncthing.Client(self.config)
        for address, expected in (("0.0.0.0:80", "127.0.0.1"), ("[::1]:80", "[::1]"), (":80", "127.0.0.1")):
            self.assertEqual(syncthing._local_address(address), (expected, 80))

        other = FakeSyncthing(self.base)
        self.addCleanup(other.stop)
        self.fake.redirect = "http://127.0.0.1:%d/rest/system/status" % other.server.server_port
        self.assertEqual(self.run_setup(self.place)[0], 1)
        self.assertEqual(other.requests, [])

    def test_folder_that_syncthing_cannot_use(self):
        self.fake.make_marker = False  # like a Flatpak that can't see the folder
        code, text = self.run_setup(self.place, "--apply")
        self.assertEqual(code, 1)
        self.assertIn("permission denied", text)

    def test_change_to_another_folder_is_reported(self):
        self.fake.meddle = True
        code, text = self.run_setup(self.place, "--apply")
        self.assertEqual(code, 1)
        self.assertIn("old-game", text)

    def test_the_helper_shortens_the_wait_before_the_user_confirms(self):
        self.assertEqual(self.run_setup(self.place, "--apply")[0], 0)
        self.fake.folders[-1]["fsWatcherDelayS"] = 10
        client = syncthing.Client(self.config)
        plan = syncthing.plan_setup(client, self.base / "Shiroha-chan transfer", kind=syncthing.TRANSFER)
        self.assertEqual(syncthing.shorten_wait(client, None), (syncthing.FOLDER_ID, True))
        syncthing.apply_setup(client, plan)
        self.assertEqual((self.mine()["fsWatcherDelayS"], self.transfer()["label"]), (2, "Shiroha-chan transfer"))

    def test_why_saves_do_not_sync(self):
        client, status = syncthing.Client(self.config), "/rest/db/status?folder=shiroha-chan-saves"
        self.assertIn("isn’t in Syncthing", syncthing.trouble(lambda: client))
        folder = {"id": "shiroha-chan-saves", "label": "Saves", "path": str(self.place), "devices": []}
        self.fake.folders.append(folder)
        self.fake.replies[status] = {"state": "idle", "error": "", "pullErrors": 0}
        self.assertEqual(syncthing.trouble(lambda: client), "")
        self.fake.replies[status] = {"state": "error", "error": "folder marker missing"}
        self.assertIn("folder marker missing", syncthing.trouble(lambda: client))
        self.fake.replies[status] = {"state": "idle", "pullErrors": 3}
        self.assertIn("can’t receive some files", syncthing.trouble(lambda: client))
        folder["paused"] = True
        self.assertIn("“Saves” is paused", syncthing.trouble(lambda: client))
        self.assertIn("Is it running?", syncthing.trouble(mock.Mock(side_effect=syncthing.SyncthingError(
            "Syncthing doesn’t answer. Is it running?"))))

    # ------------------------------------------------------------ the transfer folder

    def run_transfer(self, *arguments):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch.object(syncthing, "WAIT_SECONDS", 0.5):
            code = cli.main(["setup-transfer", *map(str, arguments), "--syncthing", str(self.config),
                             "--state", str(self.base / "state")])
        self.assertNotIn(KEY, output.getvalue())
        return code, output.getvalue()

    def transfer(self):
        return next((f for f in self.fake.folders if f["id"] == "shiroha-chan-transfer"), None)

    def test_transfer_folder(self):
        place = self.base / "chosen/Shiroha-chan transfer"
        code, text = self.run_transfer(place, "--share", "steamdeck")
        self.assertEqual(code, 0, text)
        self.assertIn("Keep no old versions of games", text)
        self.assertNotIn("conflict", text)
        self.assertEqual((self.fake.writes(), place.exists()), ([], False))

        self.assertEqual(self.run_setup(self.place, "--share", "steamdeck", "--apply")[0], 0)
        saves = copy.deepcopy(self.mine())
        code, text = self.run_transfer(place, "--share", "steamdeck", "--apply")
        self.assertEqual(code, 0, text)
        mine = self.transfer()
        self.assertEqual((mine["label"], mine["path"], mine["versioning"]["type"], mine["maxConflicts"]),
                         ("Shiroha-chan transfer", str(place), "", 10))  # the user's own default
        self.assertEqual([d["deviceID"] for d in mine["devices"]], [OWN, DECK])
        self.assertEqual(self.mine(), saves)
        self.assertEqual([f for f in self.fake.folders if not f["id"].startswith("shiroha-chan")], self.old)
        self.assertEqual(Settings(self.base / "state").transfer, place)
        self.assertEqual(Settings(self.base / "state").vnsaves, self.place)

        client = syncthing.Client(self.config)
        self.assertEqual(syncthing.game_devices(client), {OWN[:7], DECK[:7]})
        self.assertEqual([f["id"] for f in syncthing.older_folders(client)], ["old-game", "blocks"])
        self.assertIn("Shiroha-chan transfer", [name for _, name in syncthing.other_folders(client)])
        self.assertEqual(syncthing.folder_problem(lambda: client, place / "Game/save"),
                         "It is in the transfer folder for games, so the app leaves it alone.")
        self.assertEqual(syncthing.folder_problem(lambda: client, self.place / "Game"), "")

        writes = len(self.fake.writes())
        code, text = self.run_transfer("--apply")  # Syncthing knows the place
        self.assertEqual((code, len(self.fake.writes())), (0, writes), text)
        self.assertIn("already set up", text)

    def test_transfer_folder_that_keeps_versions_is_corrected(self):
        place = self.base / "transfer"
        place.mkdir()
        self.fake.folders.append({"id": "shiroha-chan-transfer", "path": str(place), "maxConflicts": 10,
                                  "versioning": {"type": "simple"}, "devices": [{"deviceID": OWN}]})
        code, text = self.run_transfer("--share", "steamdeck", "--apply")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.fake.writes(), [("PATCH", "/rest/config/folders/shiroha-chan-transfer")])
        self.assertEqual((self.transfer()["versioning"]["type"], self.transfer()["maxConflicts"]), ("", 10))
        self.assertEqual(len(self.transfer()["devices"]), 2)

    def test_games_stop_before_saves_do(self):
        place = self.base / "transfer"
        # Syncthing receives nothing, saves included, once less than 1% of a drive is free.
        for size, expected in ((64e9, 4), (1000e9, 13), (4000e9, 43)):
            with mock.patch.object(syncthing.shutil, "disk_usage", return_value=mock.Mock(total=size)):
                plan = syncthing.plan_setup(syncthing.Client(self.config), place, kind=syncthing.TRANSFER)
                self.assertEqual(plan.folder["minDiskFree"], {"value": expected, "unit": "GB"})
                self.assertIn("%d GB" % expected, " ".join(plan.changes))
                saves_plan = syncthing.plan_setup(syncthing.Client(self.config), self.place)
                self.assertNotIn("minDiskFree", saves_plan.folder)

    def test_transfer_folder_that_was_there_before_gets_the_limit_too(self):
        place = self.base / "transfer"
        place.mkdir()
        folder = {"id": "shiroha-chan-transfer", "path": str(place), "versioning": {"type": ""},
                  "minDiskFree": {"value": 1, "unit": "%"}, "devices": [{"deviceID": OWN}]}
        self.fake.folders.append(folder)
        with mock.patch.object(syncthing.shutil, "disk_usage", return_value=mock.Mock(total=1000e9)):
            self.assertTrue(syncthing.leaves_too_little(folder))
            code, text = self.run_transfer("--apply")
            self.assertEqual(code, 0, text)
            self.assertIn("so there’s always room for saves", text)
            self.assertEqual(self.transfer()["minDiskFree"], {"value": 13, "unit": "GB"})
            self.assertFalse(syncthing.leaves_too_little(self.transfer()))
            for own in ({"value": 5, "unit": "%"}, {"value": 50, "unit": "GB"}, {"value": 1, "unit": "TB"}):
                self.assertFalse(syncthing.leaves_too_little(dict(folder, minDiskFree=own)))  # chosen by the user
            for own in ({"value": 0, "unit": ""}, {"value": 900, "unit": "MB"}, None):
                self.assertTrue(syncthing.leaves_too_little(dict(folder, minDiskFree=own)))

    def test_transfer_folder_refusals(self):
        self.assertEqual(self.run_setup(self.place, "--apply")[0], 0)
        writes = len(self.fake.writes())
        for place, expected in ((self.place / "games", "overlaps with the Syncthing folder “Shiroha-chan saves”"),
                                (self.base / "old", "overlaps"), (Path.home(), "far more than games"),
                                (self.place.anchor, "transfer folder can’t be a whole drive")):
            code, text = self.run_transfer(place, "--apply")
            self.assertEqual(code, 1, text)
            self.assertIn(expected, text)
        self.assertEqual(len(self.fake.writes()), writes)
        self.assertIsNone(Settings(self.base / "state").transfer)
        self.assertEqual(self.run_transfer()[0], 1)  # no place given

    def test_find_config_where_syncthing_was_told_to_keep_it(self):
        usual, own = self.base / "Local/Syncthing/config.xml", self.base / "scoop/config.xml"
        for place in (own, usual):
            place.parent.mkdir(parents=True)
            place.write_text("<configuration/>")
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.base / "Local")}), \
                mock.patch.object(syncthing.sys, "platform", "win32"):
            for name in ("STHOMEDIR", "STCONFDIR"):
                with mock.patch.dict(os.environ, {name: str(own.parent)}):
                    self.assertEqual(syncthing.find_config(), own)
            with mock.patch.dict(os.environ, {"STHOMEDIR": str(self.base / "gone")}):
                self.assertEqual(syncthing.find_config(), usual)

    def test_answer_that_is_cut_off(self):
        client = syncthing.Client(self.config)
        cut = mock.MagicMock()
        cut.__enter__.return_value.read.side_effect = http.client.IncompleteRead(b"half")
        with mock.patch.object(client, "_opener") as opener:
            opener.open.return_value = cut
            with self.assertRaisesRegex(syncthing.SyncthingError, "doesn’t answer"):
                client.call("/rest/system/status")
        with mock.patch.object(vndb.urllib.request, "urlopen", return_value=cut), \
                self.assertRaisesRegex(linking.LinkError, "can’t be reached"):
            vndb.ask("vn", {})
        with mock.patch.object(pictures.urllib.request, "build_opener") as opener:
            opener.return_value.open.return_value = cut
            with self.assertRaisesRegex(linking.LinkError, "couldn’t be downloaded"):
                pictures.download("https://example.com/cut-off.png")

    def test_find_config_on_the_deck(self):
        home = self.base / "home"
        place = home / ".var/app/com.example.SyncThingy/config/syncthing/config.xml"
        place.parent.mkdir(parents=True)
        place.write_text("x")
        self.assertEqual(syncthing.find_config(home), place)
        self.assertIsNone(syncthing.find_config(self.base / "nobody"))


if __name__ == "__main__":
    unittest.main()
