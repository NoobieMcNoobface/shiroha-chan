"""Tests for recognising Steam Cloud, on made-up catalogues in both layouts."""

import contextlib
import dataclasses
import hashlib
import io
import os
import struct
import sys
import unittest
import zlib
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import __main__ as cli  # noqa: E402
from shiroha import answers, attention, cloud, linking, links, notes, steam, syncthing  # noqa: E402
from shiroha.settings import Settings  # noqa: E402
from test_notes import Device, TempTest, sync  # noqa: E402

TOKEN = 0x5EC2E7705EC2E770
COMMON = {"name": "Novel", "type": "Game"}
RULES = {"quota": 1000000, "maxnumfiles": "10", "savefiles": {
    "0": {"root": "WinMyDocuments", "path": "Maker\\Novel/Saves", "pattern": "*.sav"},
    "1": {"root": "gameinstall", "path": ".", "pattern": "*"},
    "2": {"root": "gameinstall", "path": "", "pattern": "*", "platforms": {"1": "Windows"}}}}
WITH = {"common": COMMON, "ufs": RULES}
WITHOUT = {"common": COMMON, "config": {"installdir": "Novel"}}

opened = None


def audit(event, args):
    if opened is not None and event == "open":
        opened.append(str(args[0]))


sys.addaudithook(audit)


def encode(values, strings):
    """Write binary VDF whose keys are numbers of texts in a table."""
    data = b""
    for key, value in values.items():
        if key not in strings:
            strings.append(key)
        number = struct.pack("<I", strings.index(key))
        if isinstance(value, dict):
            data += b"\0" + number + encode(value, strings) + b"\x08"
        elif isinstance(value, int):
            data += b"\2" + number + struct.pack("<i", value)
        else:
            data += b"\1" + number + value.encode() + b"\0"
    return data


def one_file(root, apps, no_info=()):
    """Write appinfo.vdf in layout 41."""
    strings, body = ["unused"], b""
    for app_id, facts in apps.items():
        blob = encode({"appinfo": dict({"appid": app_id}, **facts)}, strings) + b"\x08"
        rest = struct.pack("<IIQ20sI20s", 1 if app_id in no_info else 2, 5, TOKEN, b"s" * 20, 6,
                           hashlib.sha1(blob).digest()) + blob
        body += struct.pack("<II", app_id, len(rest)) + rest
    body += struct.pack("<I", 0)
    path = root / "appcache/appinfo.vdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<IIq", 0x07564429, 1, 16 + len(body)) + body
                     + struct.pack("<I", len(strings)) + b"".join(s.encode() + b"\0" for s in strings))
    return [path]


def shards(root, apps, no_info=(), name="appinfo_%02x.vdf"):
    """Write the small files of layout 42."""
    groups, paths = {}, []
    for app_id in apps:
        groups.setdefault(cloud._shard(app_id), []).append(app_id)
    for number, members in groups.items():
        strings, index, data = [], b"", b""
        for app_id in members:
            blob = encode({"appinfo": dict({"appid": app_id}, **apps[app_id])}, strings) + b"\x08"
            entry = hashlib.sha1(blob).digest() + blob
            more = range(app_id % 4)  # entries differ in length
            rest = struct.pack("<IIQB20sIIBI", 6, 5, TOKEN, app_id in no_info, b"s" * 20, 1, 0, 0,
                               len(more)) + b"\1\0\0\0" * len(more) + struct.pack("<iiiB", 0, 0, 0, 0) \
                + b"DE,AT\0"
            index += struct.pack("<4I", app_id, len(data), len(entry), len(rest)) + rest
            data += entry
        table = b"".join(s.encode() + b"\0" for s in strings)
        header = struct.pack("<10I", 0x0756442A, 1, number, 256, len(members), len(index),
                             len(strings), len(table), len(data), zlib.crc32(index + table))
        path = root / "appcache/appinfo" / (name % number)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(header + struct.pack("<I", zlib.crc32(header)) + index + table + data)
        paths.append(path)
    return paths


LAYOUTS = (one_file, shards)


def neighbours(app_id, number):
    """Other games that share the small file of this one."""
    return [n for n in range(1, 9999) if n != app_id and cloud._shard(n) == cloud._shard(app_id)][:number]


class CatalogueTest(TempTest):
    def in_both_layouts(self):
        for write in LAYOUTS:
            with self.subTest(layout=write.__name__):
                root = self.base / write.__name__
                yield write, root

    def test_the_file_of_a_game(self):
        # Published results of this hash: 1 gives 514E28B7 and FFFFFFFF gives 81F16F39.
        self.assertEqual([cloud._shard(n) for n in (0, 1, 0xFFFFFFFF)], [0, 0xB7, 0x39])

    def test_only_what_matters_on_this_device(self):
        def rule(root, *platforms):
            return {"root": root, "path": root, "pattern": "*",
                    "platforms": {str(n): name for n, name in enumerate(platforms, 1)}}

        rules = [rule("MacHome"), rule("MacAppSupport", "MacOS"), rule("LinuxHome", "Linux"),
                 rule("LinuxXdgDataHome"), rule("gameinstall", "MacOS"),
                 rule("WinAppDataLocalLow", "Windows"), rule("gameinstall", "all"),
                 rule("SteamCloudDocuments")]
        facts = {"common": COMMON, "ufs": {"quota": 5, "savefiles": {
            str(n): r for n, r in enumerate(rules)}}}
        windows = ("AppData LocalLow/WinAppDataLocalLow", "game folder/gameinstall",
                   "SteamCloudDocuments/SteamCloudDocuments")
        linux = ("LinuxHome/LinuxHome", "LinuxXdgDataHome/LinuxXdgDataHome")
        for system, expected in (("win32", windows), ("linux", linux + windows)):
            with mock.patch.object(cloud.sys, "platform", system):
                self.assertEqual(cloud._judge({"appinfo": facts}), cloud.Cloud(True, expected))
        for wrong in ("x", 1, {}, {"1": 5}):  # an unexpected shape must not hide that it is used
            with self.subTest(wrong):
                rules = {"0": {"root": "gameinstall", "path": "", "pattern": "*", "platforms": wrong}}
                self.assertTrue(cloud._judge({"appinfo": {
                    "common": COMMON, "ufs": {"savefiles": rules}}}).uses)
        many = cloud.Cloud(True, ("a", "b", "c", "d", "e"))
        with mock.patch.object(cloud, "check", return_value=many):
            self.assertIn("Steam syncs: a, b, c, and 2 more.", cloud.warning(None, self.base)[0])

    def test_yes_and_no(self):
        near = neighbours(100, 4)
        apps = {near[0]: WITHOUT, near[1]: WITH, 100: WITH, 200: WITHOUT, near[2]: WITHOUT,
                300: dict(WITHOUT, ufs={"quota": 0, "maxnumfiles": "0", "savefiles": {}}),
                400: {"common": COMMON, "ufs": {"quota": 5, "maxnumfiles": 1}}}
        for write, root in self.in_both_layouts():
            write(root, apps)
            found = cloud.lookup(root, 100)
            self.assertEqual(found, cloud.Cloud(True, (
                "Documents/Maker/Novel/Saves (*.sav)", "game folder")))
            self.assertEqual(cloud.lookup(root, 200), cloud.Cloud(False))
            self.assertEqual(cloud.lookup(root, 300), cloud.Cloud(False))
            self.assertEqual(cloud.lookup(root, 400), cloud.Cloud(True))  # the folder is not known
            self.assertEqual([cloud.lookup(root, n).uses for n in near], [False, True, False, None])

    def test_rules_that_are_not_for_players(self):
        """Like DARK SOULS III: rules for its saves, but Steam Cloud is hidden and not on its store page."""
        hidden, other, listed = dict(RULES, hidecloudui=1), {"category_2": 1}, {"category_2": 1, "category_23": 1}
        for ufs, category, uses in (
                (hidden, other, False), (dict(RULES, hidecloudui="1"), other, False),
                # One of the two is not enough, and neither is a catalogue that says nothing about the store.
                (hidden, listed, True), (RULES, other, True), (dict(RULES, hidecloudui=0), other, True),
                (hidden, {}, True), (hidden, None, True), (hidden, "x", True)):
            with self.subTest(ufs=ufs.get("hidecloudui"), category=category):
                common = dict(COMMON, category=category) if category is not None else COMMON
                facts = {"common": common, "ufs": ufs}
                self.assertEqual(cloud._judge({"appinfo": facts}).uses, uses)
                if category:
                    for write, root in self.in_both_layouts():
                        write(root, {100: facts})
                        self.assertEqual(cloud.lookup(root, 100).uses, uses)

    def test_no_facts_means_cannot_tell(self):
        for write, root in self.in_both_layouts():
            write(root, {100: WITHOUT, 200: {"public_only": "1"}, 300: WITHOUT}, no_info=(300,))
            for app_id in (200, 300, 999):
                found = cloud.lookup(root, app_id)
                self.assertIsNone(found.uses, app_id)
                self.assertTrue(found.problem)
        self.assertIn("wasn’t found", cloud.lookup(self.base / "nothing", 100).problem)

    def test_damage_is_never_a_no(self):
        for write, root in self.in_both_layouts():
            path, = write(root, {100: WITHOUT})
            good = path.read_bytes()
            for position in range(0, len(good)):
                path.write_bytes(good[:position])
                self.assertIsNone(cloud.lookup(root, 100).uses, "cut at %d" % position)
            path, = write(root, {100: WITH})
            good = path.read_bytes()
            # Layout 41 has no checksum for its table of texts, at the end of the file.
            end = len(good) if write is shards else struct.unpack_from("<q", good, 8)[0]
            for position in range(0, end):
                cloud._cache.clear()
                path.write_bytes(good[:position] + bytes([good[position] ^ 0xFF]) + good[position + 1:])
                self.assertIsNot(cloud.lookup(root, 100).uses, False, "changed at %d" % position)
            path.write_bytes(struct.pack("<I", 0x0756442B) + good[4:])
            self.assertIn("layout isn’t known", cloud.lookup(root, 100).problem)

    def test_new_layout_comes_first_and_capitals_do_not_matter(self):
        one_file(self.base, {100: WITHOUT})
        self.assertIs(cloud.lookup(self.base, 100).uses, False)
        shards(self.base, {100: WITH}, name="APPINFO_%02X.vdf")
        self.assertIs(cloud.lookup(self.base, 100).uses, True)

    def test_a_change_is_noticed(self):
        for write, root in self.in_both_layouts():
            write(root, {100: WITHOUT})
            self.assertIs(cloud.lookup(root, 100).uses, False)
            with mock.patch.object(cloud, "_judge", side_effect=AssertionError):
                self.assertIs(cloud.lookup(root, 100).uses, False)  # remembered
            write(root, {100: WITH})
            self.assertIs(cloud.lookup(root, 100).uses, True)


class LinkTest(TempTest):
    def setUp(self):
        super().setUp()
        self.pc, self.deck = self.device("pc"), self.device("deck")
        self.pc.save("1.sav", b"pc")
        for patch in (
            mock.patch.object(syncthing, "arrival_problem", return_value=""),
            mock.patch.object(syncthing, "folder_problem", return_value=""),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def device(self, name):
        device = Device(self.base, name)
        device.games = [dataclasses.replace(device.game, app_id=100, from_steam=True, exe=None,
                                            steam=device.base)]
        return device

    def link(self, device, *more):
        return device.run("link", "blue", "--folder", device.source, *more)

    def test_game_without_steam_cloud(self):
        shards(self.pc.base, {100: WITHOUT})
        code, text = self.link(self.pc, "--apply")
        self.assertEqual(code, 0, text)
        self.assertNotIn("Cloud", text)
        self.assertTrue(links.is_link(self.pc.source))

        # The second device finds it by its Steam ID, and needs its own catalogue.
        sync(self.pc, self.deck)
        code, text = self.deck.run("accept", "blue", "--create", "--apply")
        self.assertEqual(code, 1)
        self.assertIn("can’t tell if this game uses Steam Cloud", text)
        one_file(self.deck.base, {100: WITHOUT})
        self.assertIn("found by Steam ID", self.deck.run("offers")[1])
        code, text = self.deck.run("accept", "blue", "--create", "--apply")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.deck.seen(), {"1.sav": b"pc"})

    def test_a_marker_still_warns_for_hidden_rules(self):
        shards(self.pc.base, {100: {"common": dict(COMMON, category={"category_2": 1}),
                                    "ufs": dict(RULES, hidecloudui=1)}})
        (self.pc.source / "steam_autocloud.vdf").write_bytes(b"x")
        code, text = self.link(self.pc, "--apply")
        self.assertEqual(code, 1)
        self.assertIn("Steam Cloud already syncs this save folder", text)
        self.assertFalse(links.is_link(self.pc.source))
        (self.pc.source / "steam_autocloud.vdf").unlink()
        code, text = self.link(self.pc, "--apply")
        self.assertEqual(code, 0, text)
        self.assertNotIn("Cloud", text)

    def test_warning_comes_first(self):
        shards(self.pc.base, {100: WITH})
        code, text = self.link(self.pc)
        self.assertEqual(code, 1)
        self.assertIn("NOTE: This game uses Steam Cloud. Steam syncs: Documents/Maker/Novel/Saves"
                      " (*.sav), game folder.", text)
        self.assertIn("--despite-cloud", text)
        self.assertEqual(self.link(self.pc, "--apply")[0], 1)
        with self.assertRaisesRegex(linking.LinkError, "uses Steam Cloud"):
            linking.link(self.pc.games[0], self.pc.source, self.pc.vnsaves,
                         linking.Journal(self.pc.state), [])
        self.assertFalse(links.is_link(self.pc.source))
        code, text = self.link(self.pc, "--despite-cloud", "--apply")
        self.assertEqual(code, 0, text)

        sync(self.pc, self.deck)
        self.deck.save("1.sav", b"deck")
        one_file(self.deck.base, {100: WITH})
        self.assertEqual(self.deck.run("accept", "blue", "--keep", "synced", "--apply")[0], 1)
        self.assertEqual(self.deck.seen(), {"1.sav": b"deck"})
        self.assertFalse(links.is_link(self.deck.source))
        code, text = self.deck.run("accept", "blue", "--keep", "synced", "--despite-cloud", "--apply")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.deck.seen(), {"1.sav": b"pc"})

    def test_it_cannot_be_answered_from_another_device(self):
        """The warning is only shown on the device itself."""
        shards(self.pc.base, {100: WITHOUT})
        self.assertEqual(self.link(self.pc, "--apply")[0], 0)
        sync(self.pc, self.deck)
        settings, journal = Settings(self.deck.state), linking.Journal(self.deck.state)
        store = attention.Store(self.deck.state)

        def item():
            offers = notes.offers(self.deck.vnsaves, None, self.deck.games)
            return attention.shared(store, journal, offers, settings, self.deck.games)[0]

        shards(self.deck.base, {100: WITHOUT})
        before = item()
        self.assertEqual([name for name, _ in before.options], ["create", "ignore"])
        shards(self.deck.base, {100: WITH})
        self.assertEqual([name for name, _ in item().options], ["ignore"])
        with self.assertRaisesRegex(linking.LinkError, "uses Steam Cloud"):  # it was asked earlier
            answers.carry_out(before, "create", self.deck.games, settings, journal, store, None)
        self.assertFalse(os.path.lexists(self.deck.source))

    def test_traces_of_steam_cloud_in_the_folder(self):
        self.pc.games = [self.pc.game]  # added by hand, so there is nothing in the catalogue
        for place in (self.pc.source, self.pc.source.parent, self.pc.source / "slot"):
            place.mkdir(exist_ok=True)
            (place / "steam_autocloud.vdf").write_bytes(b"x")
            code, text = self.link(self.pc, "--apply")
            self.assertEqual(code, 1, place)
            self.assertIn("Steam Cloud already syncs this save folder", text)
            (place / "steam_autocloud.vdf").unlink()
        self.assertEqual(self.link(self.pc, "--apply")[0], 0)

    def test_list_only_reads(self):
        global opened
        root = self.base / "Steam"
        for name in ("config/config.vdf", "userdata/1/config/localconfig.vdf"):
            (root / name).parent.mkdir(parents=True)
            (root / name).write_text("do not open", encoding="utf-8")
        for app_id, name in ((100, "Cloud Novel"), (200, "Plain Novel"), (300, "New Novel")):
            (root / "steamapps/common" / name).mkdir(parents=True)
            (root / ("steamapps/appmanifest_%d.acf" % app_id)).write_text(
                '"AppState" { "appid" "%d" "name" "%s" "installdir" "%s" }' % (app_id, name, name),
                encoding="utf-8")
        for write in LAYOUTS:
            write(root, {100: WITH, 200: WITHOUT})
            before = {p: p.stat().st_mtime_ns for p in self.base.rglob("*")}
            output, opened = io.StringIO(), []
            try:
                with contextlib.redirect_stdout(output):
                    self.assertEqual(cli.main(["cloud", "--steam", str(root)]), 0)
            finally:
                seen, opened = opened, None
            text = output.getvalue()
            self.assertIn("Cloud Novel  [100]\n  Steam Cloud: yes\n  Syncs: Documents/Maker/Novel/Saves"
                          " (*.sav)\n  Syncs: game folder\n", text)
            self.assertIn("Plain Novel  [200]\n  Steam Cloud: no\n", text)
            self.assertIn("New Novel  [300]\n  Steam Cloud: can't tell.", text)
            self.assertNotIn(str(TOKEN), text)
            self.assertEqual([name for name in seen if name.endswith("config.vdf")], [])
            self.assertTrue([name for name in seen if "appinfo" in name])
            self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.base.rglob("*")})


if __name__ == "__main__":
    unittest.main()
