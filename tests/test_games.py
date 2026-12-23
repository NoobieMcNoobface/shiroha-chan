"""Tests for reading Steam's files and finding each game's real exe."""

import contextlib
import io
import ntpath
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from shiroha import __main__ as cli  # noqa: E402
from shiroha import launch, steam, vdf  # noqa: E402

REAL_COPY = PROJECT / "private" / "shortcuts.vdf"  # never committed

opened = None


def audit(event, args):
    if opened is not None and event == "open":
        opened.append(args)


sys.addaudithook(audit)


def binary_shortcuts(*entries):
    """Build a shortcuts.vdf the way Steam writes it."""
    def text(key, value):
        return b"\1" + key.encode() + b"\0" + value.encode() + b"\0"

    body = b""
    for number, entry in enumerate(entries):
        body += b"\0" + str(number).encode() + b"\0"
        body += b"\2appid\0" + struct.pack("<I", entry.get("appid", 0))
        for key in ("AppName", "Exe", "StartDir", "LaunchOptions"):
            body += text(key, entry.get(key, ""))
        body += b"\0tags\0" + text("0", "favorite") + b"\x08" + b"\x08"
    return b"\0shortcuts\0" + body + b"\x08\x08"


class VdfTest(unittest.TestCase):
    def test_binary(self):
        data = binary_shortcuts({"appid": 4000000000, "AppName": "ゲーム", "Exe": '"C:\\g.exe"'})
        entry = vdf.parse_binary(data)["shortcuts"]["0"]
        self.assertEqual(entry["appname"], "ゲーム")
        self.assertEqual(entry["tags"], {"0": "favorite"})
        self.assertEqual(steam.shortcut_id(entry), 4000000000)

    def test_damaged_binary_is_refused(self):
        data = binary_shortcuts({"AppName": "x"})
        for cut in range(1, len(data)):
            with self.assertRaises(vdf.VdfError):
                vdf.parse_binary(data[:cut])
        with self.assertRaises(vdf.VdfError):
            vdf.parse_binary(b"\x63oops\0")
        with self.assertRaises(vdf.VdfError):
            vdf.parse_binary(data + b"more")

    def test_text(self):
        parsed = vdf.parse_text('// note\n"A"\n{\n "Path" "D:\\\\x \\"y\\""\n bare 1 [$WIN32]\n}\n')
        self.assertEqual(parsed, {"a": {"path": 'D:\\x "y"', "bare": "1"}})
        for bad in ('"a" {', '"a" "b" }', '"a"', '{ }'):
            with self.assertRaises(vdf.VdfError):
                vdf.parse_text(bad)


class LaunchTest(unittest.TestCase):
    def check(self, expected_exe, expected_folder, how, *entry, windows=True):
        found = launch.resolve(*entry, windows=windows)
        self.assertEqual((found.exe, found.folder, found.how), (expected_exe, expected_folder, how))

    def test_plain(self):
        self.check(r"D:\G\Game One\a.exe", r"D:\G\Game One", "exe",
                   '"D:\\G\\Game One\\a.exe"', "D:\\G\\Game One\\")

    def test_unquoted_exe_deep_inside_the_game(self):
        self.check(r"D:\G\My Game\Data\engine.exe", r"D:\G\My Game", "exe",
                   r"D:\G\My Game\Data\engine.exe", "D:\\G\\My Game\\")

    def test_arguments_in_target(self):
        self.check(r"D:\G\a.exe", r"D:\G", "exe", '"D:\\G\\a.exe" -mod "C:\\m\\b.big"', "")

    def test_start_in_elsewhere_or_whole_drive(self):
        self.check(r"D:\G\a.exe", r"D:\G", "exe", r'"D:\G\a.exe"', r"C:\Other")
        self.check(r"D:\G\a.exe", r"D:\G", "exe", r'"D:\G\a.exe"', "D:\\")

    def test_launch_script(self):
        self.check(r"D:\紅血\ゲームA.exe", r"D:\紅血", "script",
                   r'"D:\紅血\steam-launch.bat"', "D:\\紅血\\", "ゲームA.exe")
        self.check(r"D:\G\my game.exe", r"D:\G", "script",
                   r'"D:\G\steam-launch.bat"', "D:\\G\\", '"my game.exe"')

    def test_script_without_exe_is_not_guessed(self):
        self.check(None, None, "script", r'"D:\G\run.bat"', "D:\\G\\", "")

    def test_switcheroos_on_the_pc(self):
        swap = r'"D:\JP Version\jp.exe" %command%'
        self.check(r"D:\JP Version\jp.exe", r"D:\JP Version", "swapped", "", "", swap)
        emulator = r'"C:\LE\LEProc.exe" -run "D:\JP Version\jp.exe" %command%'
        self.check(r"D:\JP Version\jp.exe", r"D:\JP Version", "swapped", "", "", emulator)

    def test_locale_emulator_as_target(self):
        self.check(r"D:\G\a.exe", r"D:\G", "locale emulator",
                   r'"C:\LE\LEProc.exe"', "", r'-run "D:\G\a.exe"')

    def test_deck(self):
        self.check("/games/One/a.exe", "/games/One", "exe", '"/games/One/a.exe"',
                   '"/games/One/"', "LANG=ja_JP.UTF-8 %command%", windows=False)
        swap = ("LANG=ja_JP.UTF-8 bash -c 'exec \"${@/*.exe//games/en/JP Version/jp.exe}\"'"
                " -- %command%")
        self.check("/games/en/JP Version/jp.exe", "/games/en/JP Version", "swapped",
                   "", "", swap, windows=False)


class ScanTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(os.path.realpath(temp.name))
        self.steam = self.base / "Steam"
        self.card = self.base / "card"
        self.other = self.base / "Other Games"
        for name in ("One", "Two"):
            (self.other / name).mkdir(parents=True)
            (self.other / name / "game.exe").touch()
        self.write(self.steam / "steamapps/libraryfolders.vdf",
                   '"libraryfolders" { "0" { "path" "%s" } "1" { "path" "%s" } }'
                   % tuple(str(p).replace("\\", "\\\\") for p in (self.steam, self.card)))
        self.manifest(self.steam, 100, "Steam Novel", "SteamNovel")
        self.manifest(self.card, 200, "Card Novel", "CardNovel")
        self.manifest(self.steam, 300, "Proton 10.0", "Proton 10.0")
        self.manifest(self.steam, 228980, "Steamworks Common Redistributables", "Shared")
        (self.card / "steamapps/compatdata/100/pfx").mkdir(parents=True)
        (self.steam / "steamapps/compatdata/3000000001/pfx").mkdir(parents=True)
        for name in ("config/config.vdf", "userdata/1/config/localconfig.vdf"):
            self.write(self.steam / name, "do not open")
        self.shortcuts = self.steam / "userdata/1/config/shortcuts.vdf"
        self.shortcuts.write_bytes(binary_shortcuts(
            {"appid": 3000000001, "AppName": "One", "Exe": '"%s"' % (self.other / "One/game.exe"),
             "StartDir": str(self.other)},
            {"appid": 3000000002, "AppName": "Two", "Exe": '"%s"' % (self.other / "Two/game.exe"),
             "StartDir": str(self.other / "Two")}))

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def manifest(self, library, app_id, name, folder):
        self.write(library / ("steamapps/appmanifest_%d.acf" % app_id),
                   '"AppState" { "appid" "%d" "name" "%s" "installdir" "%s" }'
                   % (app_id, name, folder))
        (library / "steamapps/common" / folder).mkdir(parents=True, exist_ok=True)

    def scan(self, windows):
        library = steam.scan(self.steam, windows=windows)
        self.assertEqual(library.problems, [])
        return {game.name: game for game in library.games}

    def test_finds_games_and_hides_tools(self):
        games = self.scan(sys.platform == "win32")
        self.assertEqual(set(games), {"One", "Two", "Steam Novel", "Card Novel"})
        self.assertEqual(games["Card Novel"].folder, self.card / "steamapps/common/CardNovel")

    def test_start_in_that_holds_several_games_is_not_used(self):
        games = self.scan(sys.platform == "win32")
        self.assertEqual(games["One"].folder, self.other / "One")
        self.assertEqual(games["Two"].folder, self.other / "Two")

    def test_prefixes_only_on_the_deck(self):
        library = steam.scan(self.steam, windows=True)
        self.assertTrue(all(game.prefix is None for game in library.games))
        folders = [self.steam, self.card]
        self.assertEqual(steam._prefix(folders, 100), self.card / "steamapps/compatdata/100/pfx")
        self.assertEqual(steam._prefix(folders, 3000000001),
                         self.steam / "steamapps/compatdata/3000000001/pfx")
        self.assertIsNone(steam._prefix(folders, 200))

    def test_damaged_shortcuts_are_reported(self):
        self.shortcuts.write_bytes(b"\0shortcuts\0broken")
        library = steam.scan(self.steam)
        self.assertEqual(len(library.problems), 1)
        self.assertEqual({g.name for g in library.games}, {"Steam Novel", "Card Novel"})

    def test_command_only_reads_and_skips_private_files(self):
        global opened
        before = {p: p.stat().st_mtime_ns for p in self.base.rglob("*")}
        output = io.StringIO()
        opened = []
        try:
            with contextlib.redirect_stdout(output):
                self.assertEqual(cli.main(["games", "--steam", str(self.steam)]), 0)
        finally:
            seen, opened = opened, None
        self.assertIn("Steam Novel", output.getvalue())
        self.assertNotIn("MISSING", output.getvalue())
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.base.rglob("*")})
        names = {os.path.basename(str(args[0])) for args in seen}
        self.assertIn("shortcuts.vdf", names)
        self.assertFalse(names & {"config.vdf", "localconfig.vdf"})
        for _, mode, flags in seen:
            self.assertFalse(set(str(mode or "")) & set("wax+"))
            self.assertFalse((flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))


@unittest.skipUnless(REAL_COPY.is_file(), "no private copy of a real shortcuts.vdf here")
class RealCopyTest(unittest.TestCase):
    def test_every_entry_leads_to_an_exe(self):
        games = steam.read_shortcuts(REAL_COPY.read_bytes(), windows=True)
        self.assertEqual(len(games), 19)
        self.assertEqual(len({game.app_id for game in games}), 19)
        for game in games:
            self.assertTrue(str(game.exe).lower().endswith(".exe"), game)
            self.assertTrue(ntpath.isabs(str(game.exe)), game)
            self.assertNotIn('"', str(game.exe) + str(game.folder))
        self.assertGreaterEqual(sum(game.how == "script" for game in games), 4)
        deep = next(game for game in games if game.name.startswith("anemoi"))
        self.assertTrue(launch.contains(str(deep.folder), str(deep.exe.parent), True))


if __name__ == "__main__":
    unittest.main()
