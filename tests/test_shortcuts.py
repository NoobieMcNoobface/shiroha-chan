"""Tests for adding games to the contents of a shortcuts.vdf."""

import contextlib
import io
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tools"))

import try_shortcut  # noqa: E402
from shiroha import shortcuts, steam, vdf  # noqa: E402

REAL_COPY = PROJECT / "private" / "shortcuts.vdf"  # never committed
ONE, TWO = 0x80000001, 0x80000002


def game(name="ゲーム", exe="D:\\Games\\New Game\\game.exe", app_id=ONE, **more):
    return shortcuts.make(name, exe, app_id, **dict({"windows": True}, **more))


def entries(data):
    return vdf.parse_binary(data)["shortcuts"]


class MakeTest(unittest.TestCase):
    def test_on_the_pc(self):
        made = game("  ゲーム ")
        self.assertEqual((made.name, made.exe, made.start_in, made.options),
                         ("ゲーム", '"D:\\Games\\New Game\\game.exe"', "D:\\Games\\New Game\\", ""))

    def test_on_the_deck(self):
        made = game(exe="/home/user/games/New Game/game.exe", windows=False)
        self.assertEqual((made.exe, made.start_in, made.options), (
            '"/home/user/games/New Game/game.exe"', "/home/user/games/New Game/", ""))
        made = game(exe="/home/user/games/game.exe", windows=False, japanese=True)
        self.assertEqual(made.options, "LANG=ja_JP.UTF-8 %command%")

    def test_refused(self):
        for wrong in ({"name": " "}, {"name": "a\0b"}, {"name": "a\nb"}, {"exe": "game.exe"},
                      {"exe": "D:\\Games\\game.bat"}, {"exe": 'D:\\a".exe'}, {"app_id": 5},
                      {"exe": "games/game.exe", "windows": False}):
            with self.subTest(wrong), self.assertRaises(shortcuts.ShortcutError):
                game(**wrong)

    def test_new_id(self):
        for _ in range(100):
            self.assertTrue(0x80000000 <= shortcuts.new_id(()) < 0x100000000)


class AddTest(unittest.TestCase):
    def test_first_game(self):
        for empty in (b"", shortcuts.EMPTY):
            entry = entries(shortcuts.add(empty, game(), True))["0"]
            self.assertEqual(steam.shortcut_id(entry), ONE)
            self.assertEqual(entry["appname"], "ゲーム")
            self.assertEqual((entry["allowoverlay"], entry["ishidden"], entry["tags"]), (1, 0, {}))

    def test_others_stay_byte_for_byte(self):
        # Keys and values that the app does not know must survive too.
        odd = (b"\0shortcuts\0" b"\0" b"7\0" b"\1aPPnAME\0Odd \xff\0" b"\1EXE\0C:\\x\\odd.exe\0"
               b"\7future\0" + bytes(range(8)) + b"\0tags\0\1" b"0\0x\0\x08" b"\x08")
        for zeros in (b"", b"\0\0"):
            old = odd + b"\x08\x08" + zeros
            new = shortcuts.add(old, game(), True)
            self.assertTrue(new.startswith(odd))
            self.assertTrue(new.endswith(b"\x08\x08\x08\x08" + zeros))
            self.assertEqual(list(entries(new)), ["7", "8"])

    def test_the_app_finds_the_game_again(self):
        data = shortcuts.add(b"", game(), True)
        data = shortcuts.add(data, game("Other", "D:\\Other\\game.exe", TWO), True)
        found = steam.read_shortcuts(data, windows=True)
        self.assertEqual([(g.app_id, g.name, g.how) for g in found],
                         [(ONE, "ゲーム", "exe"), (TWO, "Other", "exe")])
        self.assertEqual(str(found[0].folder), "D:\\Games\\New Game")

    def test_already_there(self):
        data = shortcuts.add(b"", game(), True)
        for again, reason in (
                (game("Other", "D:\\Other\\game.exe"), "ID"),
                (game("Other", "d:\\GAMES\\New Game\\Game.exe", TWO), "exe"),
                (game(exe="D:\\Other\\game.exe", app_id=TWO), "called")):
            with self.assertRaisesRegex(shortcuts.ShortcutError, reason):
                shortcuts.add(data, again, True)

    def test_damaged_files_are_refused(self):
        data = shortcuts.add(b"", game(), True)
        broken = [data[:cut] for cut in range(1, len(data))]
        broken += [b"\x08", b"\0other\0\x08\x08", b"\0shortcuts\0\x08\0more\0\x08\x08",
                   b"\0shortcuts\0\1" b"0\0text\0\x08\x08", b"\0shortcuts\0\0name\0\x08\x08\x08"]
        for wrong in broken:
            with self.assertRaises(vdf.VdfError):
                shortcuts.add(wrong, game("Other", "D:\\Other\\game.exe", TWO), True)


class ChangeTest(unittest.TestCase):
    """The installer of a game is replaced by the exe that it has installed."""
    SETUP, EXE = "/home/user/Downloads/setup.exe", "/pfx/drive_c/青い/blue.exe"

    def setUp(self):
        self.setup = game(exe=self.SETUP, windows=False, japanese=True)
        self.old = b""
        for made in (game("Before", "/a/a.exe", TWO, windows=False), self.setup,
                     game("After", "/b/b.exe", 0x80000003, windows=False)):
            self.old = shortcuts.add(self.old, made, False)

    def change(self, data, exe=EXE, was=SETUP, **more):
        made = game(exe=exe, windows=False, japanese=True, **more)
        return shortcuts.change(data, made, '"%s"' % was, False)

    def test_only_the_exe_changes(self):
        for data in (self.old, self.old + b"\0\0"):
            new = self.change(data)
            expected = data.replace(('"%s"' % self.SETUP).encode(), ('"%s"' % self.EXE).encode()).replace(
                b"StartDir\0/home/user/Downloads/\0", "StartDir\0/pfx/drive_c/青い/\0".encode())
            self.assertEqual(new, expected)
            self.assertNotEqual(new, data)

    def test_what_the_user_changed_in_steam_stays(self):
        data = self.old.replace(b"LANG=ja_JP.UTF-8 %command%", b"PROTON_USE_WINED3D=1 %command%").replace(
            "ゲーム".encode(), b"Renamed")
        entry = entries(self.change(data))["1"]
        self.assertEqual((entry["appname"], entry["launchoptions"]),
                         ("Renamed", "PROTON_USE_WINED3D=1 %command%"))

    def test_refused(self):
        for wrong, reason in (({"app_id": 0x80000009}, "isn’t in Steam any more"),
                              ({"was": "/other/setup.exe"}, "already changed in Steam"),
                              ({"exe": "/b/b.exe"}, "already in Steam, as After")):
            with self.subTest(wrong), self.assertRaisesRegex(shortcuts.ShortcutError, reason):
                self.change(self.old, **wrong)
        for data in (self.old[:-1], self.old.replace(b"StartDir", b"StartXXX")):
            with self.assertRaises(vdf.VdfError):
                self.change(data)


class EditTest(unittest.TestCase):
    """What happens to Target and Start In when a game gets another exe."""

    def made(self, exe, start_in="", options="", windows=True):
        return shortcuts.Shortcut(ONE, "Blue", exe, start_in, options)

    def test_another_exe(self):
        new = "D:\\Blue\\bin\\new.exe"
        for exe, start_in, expected in (
                ('"D:\\Blue\\bin\\old.exe"', "D:\\Blue\\bin\\", ('"%s"' % new, "D:\\Blue\\bin\\")),
                ("D:\\Blue\\old.exe", "", ('"%s"' % new, "D:\\Blue\\bin\\")),  # without quotes
                ('"D:\\Blue\\x\\old.exe" -w', "D:\\Blue\\", ('"%s" -w' % new, "D:\\Blue\\")),
                ('"D:\\Red\\x\\old.exe"', "D:\\Red\\", ('"%s"' % new, "D:\\Blue\\bin\\"))):
            with self.subTest(exe=exe, start_in=start_in):
                made = shortcuts.with_exe(self.made(exe, start_in, "-x"), new, True)
                self.assertEqual((made.exe, made.start_in), expected)
                self.assertEqual((made.name, made.options, made.app_id), ("Blue", "-x", ONE))
        same = self.made("D:\\Blue\\old.exe", "D:\\")
        self.assertIs(shortcuts.with_exe(same, "D:\\blue\\OLD.exe", True), same)

    def test_special_starts_are_left_alone(self):
        for exe, options in (('"D:\\tools\\steam-launch.bat"', '"D:\\Blue\\old.exe"'),
                             ('"D:\\LE\\LEProc.exe" "D:\\Blue\\old.exe"', ""),
                             ('"D:\\Blue\\old.exe"', '"D:\\Blue\\other.exe" %command%')):
            entry = self.made(exe, "", options)
            with self.subTest(exe), self.assertRaisesRegex(shortcuts.ShortcutError, "can’t change the exe"):
                shortcuts.with_exe(entry, "D:\\Blue\\new.exe", True)
            data = shortcuts.add(b"", entry, True)  # but they can get another name
            new = shortcuts.change(data, shortcuts.Shortcut(ONE, "Red", exe, "", options), exe, True, "Blue")
            self.assertEqual(new, data.replace(b"\1AppName\0Blue\0", b"\1AppName\0Red\0"))

    def test_locale_on_the_pc(self):
        for start_in in ("D:\\Blue\\bin\\", "D:\\Blue\\"):  # the second is the top folder of the game
            plain = self.made('"D:\\Blue\\bin\\old.exe"', start_in)
            made = shortcuts.with_locale(plain, True, True)
            self.assertEqual((made.exe, made.start_in, made.options), (
                '"D:\\Blue\\bin\\steam-launch.bat"', start_in, "old.exe"))
            self.assertTrue(shortcuts.is_japanese(made, True))
            self.assertIs(shortcuts.with_locale(made, True, True), made)
            self.assertEqual(shortcuts.with_locale(made, False, True), plain)
            data = shortcuts.add(b"", plain, True)
            new = shortcuts.change(data, made, plain.exe, True, was_options="")
            self.assertTrue(shortcuts.has(new, made, True, optioned=True))
            self.assertFalse(shortcuts.has(data, made, True, optioned=True))
            self.assertEqual(shortcuts.change(new, plain, made.exe, True, was_options=made.options), data)
            self.assertEqual(shortcuts.change(new, made, plain.exe, True, was_options=""), new)  # again
        for exe, options in (('"D:\\Blue\\old.exe" -w', ""), ('"D:\\Blue\\old.exe"', "-w")):
            with self.assertRaisesRegex(shortcuts.ShortcutError, "launch options of its own"):
                shortcuts.with_locale(self.made(exe, "", options), True, True)
        with self.assertRaisesRegex(shortcuts.ShortcutError, "can’t change the locale"):
            shortcuts.with_locale(self.made('"D:\\x\\run.bat"', "", "old.exe"), True, True)

    def test_exe_with_a_locale_on_the_pc(self):
        old = shortcuts.with_locale(self.made('"D:\\Blue\\old.exe"', "D:\\Blue\\"), True, True)
        new = shortcuts.with_exe(old, "D:\\Blue\\new.exe", True)
        self.assertEqual((new.exe, new.options), (old.exe, "new.exe"))
        self.assertIs(shortcuts.with_exe(old, "d:\\blue\\OLD.exe", True), old)
        data = shortcuts.add(b"", old, True)
        changed = shortcuts.change(data, new, old.exe, True, was_options="old.exe")
        self.assertEqual(changed, data.replace(b"\1LaunchOptions\0old.exe", b"\1LaunchOptions\0new.exe"))
        with self.assertRaisesRegex(shortcuts.ShortcutError, "launch options were already changed"):
            shortcuts.change(data, new, old.exe, True, was_options="else.exe")
        other = shortcuts.Shortcut(ONE + 1, "Red", '"D:\\Blue\\new.exe"', "")
        with self.assertRaisesRegex(shortcuts.ShortcutError, "already in Steam, as Red"):
            shortcuts.change(shortcuts.add(data, other, True), new, old.exe, True, was_options="old.exe")

    def test_locale_on_the_deck(self):
        for plain, on in (("", shortcuts.JAPANESE), ("-w", shortcuts.JAPANESE + " -w"),
                          ("PROTON_LOG=1 %command% -w", "LANG=ja_JP.UTF-8 PROTON_LOG=1 %command% -w")):
            entry = shortcuts.Shortcut(ONE, "Blue", '"/games/old.exe"', "/games/", plain)
            made = shortcuts.with_locale(entry, True, False)
            self.assertEqual((made.options, made.exe), (on, entry.exe))
            self.assertTrue(shortcuts.is_japanese(made, False))
            self.assertFalse(shortcuts.is_japanese(entry, False))
            off = shortcuts.with_locale(made, False, False).options
            self.assertEqual(off, "%command% -w" if plain == "-w" else plain)
        for options in ("LANG=en_US.UTF-8 %command%", "cd /x; %command%"):
            with self.assertRaisesRegex(shortcuts.ShortcutError, "special launch options"):
                shortcuts.with_locale(shortcuts.Shortcut(ONE, "Blue", '"/games/old.exe"', "", options), True, False)

    def test_older_graphics_on_the_deck(self):
        for plain, on in (("", "PROTON_USE_WINED3D=1 %command%"), ("-w", "PROTON_USE_WINED3D=1 %command% -w"),
                          (shortcuts.JAPANESE, "PROTON_USE_WINED3D=1 " + shortcuts.JAPANESE),
                          ("A=1 PROTON_USE_WINED3D=0 %command%", "PROTON_USE_WINED3D=1 A=1 %command%")):
            entry = shortcuts.Shortcut(ONE, "Blue", '"/games/old.exe"', "/games/", plain)
            self.assertFalse(shortcuts.is_older(entry))
            self.assertIs(shortcuts.with_older(entry, False), entry)
            made = shortcuts.with_older(entry, True)
            self.assertEqual((made.options, made.exe), (on, entry.exe))
            self.assertTrue(shortcuts.is_older(made))
            self.assertEqual(shortcuts.is_japanese(made, False), shortcuts.is_japanese(entry, False))
            off = shortcuts.with_older(made, False).options
            self.assertEqual(off, {"-w": "%command% -w", "A=1 PROTON_USE_WINED3D=0 %command%": "A=1 %command%"}.get(
                plain, plain))
        with self.assertRaisesRegex(shortcuts.ShortcutError, "special launch options"):
            shortcuts.with_older(shortcuts.Shortcut(ONE, "Blue", '"/a.exe"', "", "cd /x; %command%"), True)
        self.assertEqual(game(exe="/a/a.exe", windows=False).options, "")  # never by itself
        self.assertEqual(game(exe="/a/a.exe", windows=False, japanese=True, older=True).options,
                         "PROTON_USE_WINED3D=1 " + shortcuts.JAPANESE)
        self.assertEqual(game(exe="D:\\a\\a.exe", windows=True, older=True).options, "")

    def test_entry_without_an_id(self):
        data = shortcuts.encode(0, {"appname": "Blue", "exe": "D:\\b.exe"})
        data = shortcuts.EMPTY[:-2] + data + b"\x08\x08"
        number = steam.shortcut_id(entries(data)["0"])
        found = shortcuts.find(data, number)
        with self.assertRaisesRegex(shortcuts.ShortcutError, "an ID yet"):
            shortcuts.change(data, shortcuts.Shortcut(number, "Red", found.exe, ""), found.exe, True, "Blue")


class SortNameTest(unittest.TestCase):
    def setUp(self):
        self.made = game(sort_as=" Game 1 ")
        self.data = shortcuts.add(shortcuts.add(b"", game("Before", "D:\\b.exe", TWO), True), self.made, True)

    def change(self, data, sort_as, was="Game 1", **more):
        made = replace(self.made, sort_as=sort_as, **more)
        return shortcuts.change(data, made, self.made.exe, True, was_sort=was)

    def test_a_new_game(self):
        self.assertEqual(entries(self.data)["1"]["sortas"], "Game 1")
        self.assertEqual(shortcuts.find(self.data, ONE), self.made)
        with self.assertRaisesRegex(shortcuts.ShortcutError, "sort name"):
            game(sort_as="a\nb")

    def test_only_the_sort_name_changes(self):
        for new in ("Gēmu ゲーム", ""):
            self.assertEqual(self.change(self.data, new), self.data.replace(
                b"\1sortas\0Game 1\0", b"\1sortas\0" + new.encode() + b"\0"))
        self.assertEqual(self.change(self.data, "Game 1"), self.data)

    def test_other_changes_leave_it_alone(self):
        new = shortcuts.change(self.data, replace(self.made, name="Red", sort_as=""), self.made.exe, True, "ゲーム")
        self.assertEqual(new, self.data.replace("\1AppName\0ゲーム\0".encode(), b"\1AppName\0Red\0"))
        self.assertEqual(shortcuts.with_exe(self.made, "D:\\Other\\x.exe", True).sort_as, "Game 1")

    def test_what_the_user_changed_in_steam_stays(self):
        with self.assertRaisesRegex(shortcuts.ShortcutError, "sort name was already changed"):
            self.change(self.data, "Game 2", was="Something")

    def test_entries_of_an_older_steam(self):
        """They have no place for it yet."""
        old = self.data.replace(b"\1sortas\0Game 1\0", b"").replace(b"\1sortas\0\0", b"")
        self.assertEqual(shortcuts.find(old, ONE).sort_as, "")
        self.assertEqual(self.change(old, "", was=""), old)
        self.assertEqual(self.change(old, "Game 1", was=""), old[:-2 - len(b"\0tags\0\x08\x08")]
                         + b"\1sortas\0Game 1\0" + b"\0tags\0\x08\x08" + b"\x08\x08")
        bare = old.replace(b"\0tags\0\x08", b"")
        new = self.change(bare, "Game 1", was="")
        self.assertEqual(new, bare[:-3] + b"\1sortas\0Game 1\0" + b"\x08\x08\x08")
        self.assertEqual(entries(new)["0"], entries(bare)["0"])


class ToolTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.copy = self.base / "copy.vdf"
        self.copy.write_bytes(shortcuts.add(b"", game(), True))

    def run_tool(self, *arguments):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = try_shortcut.main([str(a) for a in arguments])
        return code, output.getvalue()

    def test_preview_writes_nothing(self):
        before = self.copy.read_bytes()
        code, text = self.run_tool(self.copy, "D:\\Other\\game.exe", "Other")
        self.assertEqual(code, 0, text)
        self.assertIn("byte for byte: yes", text)
        self.assertIn("Nothing was written", text)
        self.assertEqual(self.copy.read_bytes(), before)
        self.assertEqual(list(self.base.iterdir()), [self.copy])

    def test_out_is_a_new_file(self):
        new = self.base / "new.vdf"
        before = self.copy.read_bytes()
        self.assertEqual(self.run_tool(self.copy, "D:\\Other\\game.exe", "Other", "--out", new)[0], 0)
        self.assertEqual(len(entries(new.read_bytes())), 2)
        for taken in (new, self.copy):
            content = taken.read_bytes()
            self.assertEqual(
                self.run_tool(self.copy, "D:\\Other\\game.exe", "Other", "--out", taken)[0], 1)
            self.assertEqual(taken.read_bytes(), content)
        self.assertEqual(self.copy.read_bytes(), before)

    def test_steams_own_folder_is_refused(self):
        place = self.base / "Steam" / "userdata" / "1" / "config"
        place.mkdir(parents=True)
        (place / "shortcuts.vdf").write_bytes(self.copy.read_bytes())
        for arguments in ((place / "shortcuts.vdf", "D:\\Other\\game.exe", "Other"),
                          (self.copy, "D:\\Other\\game.exe", "Other", "--out", place / "new.vdf")):
            code, text = self.run_tool(*arguments)
            self.assertEqual(code, 1)
            self.assertIn("Steam's own folders", text)
        self.assertEqual([p.name for p in place.iterdir()], ["shortcuts.vdf"])


@unittest.skipUnless(REAL_COPY.is_file(), "no private copy of a real shortcuts.vdf here")
class RealCopyTest(unittest.TestCase):
    def test_entries_are_written_exactly_as_steam_does(self):
        data = REAL_COPY.read_bytes()
        made = b"".join(shortcuts.encode(number, entry) for number, entry in entries(data).items())
        self.assertTrue(b"\0shortcuts\0" + made + b"\x08\x08" == data)  # shows no contents if not

    def test_adding_a_game(self):
        data = REAL_COPY.read_bytes()
        new = shortcuts.add(data, game("A new test game", "D:\\A new test game\\game.exe"), True)
        self.assertTrue(new[:len(data) - 2] == data[:-2] and new[-2:] == data[-2:])
        self.assertEqual(len(steam.read_shortcuts(new, windows=True)), 20)


    def test_changing_any_exe(self):
        data = REAL_COPY.read_bytes()
        tried = 0
        for number, entry in entries(data).items():
            found = shortcuts._exe_of(entry, True)
            if not found or entry["exe"].strip('"').lower() != found:
                continue  # it starts through a script
            made = game(entry["appname"], "D:\\Other\\new.exe", steam.shortcut_id(entry))
            after = entries(shortcuts.change(data, made, entry["exe"], True))
            wanted = dict(entry, exe=made.exe, startdir=made.start_in)
            self.assertTrue(after == dict(entries(data), **{number: wanted}))  # shows no contents if not
            tried += 1
        self.assertGreater(tried, 0)


if __name__ == "__main__":
    unittest.main()
