"""Tests for the save finder, on mock PC and Deck folders."""

import contextlib
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from shiroha import __main__ as cli  # noqa: E402
from shiroha import launch, links, saves, steam  # noqa: E402

NOW = time.time()
SESSION = NOW - 3600  # the mock play session started an hour ago
OLD = NOW - 90 * 86400

opened = None


def audit(event, args):
    if opened is not None and event == "open":
        opened.append(args)


sys.addaudithook(audit)


def make_link(link, target):
    link.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


class SavesTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(os.path.realpath(temp.name))
        self.games = self.base / "games"
        self.user = {
            "Documents": self.base / "user/Documents",
            "Saved Games": self.base / "user/Saved Games",
            "AppData Roaming": self.base / "user/AppData/Roaming",
            "AppData Local": self.base / "user/AppData/Local",
            "AppData LocalLow": self.base / "user/AppData/LocalLow",
        }
        for folder in self.user.values():
            folder.mkdir(parents=True)

    def file(self, path, when=NOW):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        os.utime(path, (when, when))

    def game(self, name="Blue Novel", folder=None, exe="blue.exe", prefix=None):
        folder = folder or self.games / name
        self.file(folder / exe, OLD)
        self.file(folder / "data.xp3", OLD)
        return steam.Game(1, name, False, folder, folder / exe, "exe", prefix)

    def pc(self, game, since=SESSION):
        return saves.find(game, since, windows=True, user_folders=self.user)

    def deck(self, game, since=SESSION):
        return saves.find(game, since, windows=False)

    def paths(self, result):
        return [item.path for item in result.candidates]

    def test_save_folder_in_the_game_folder_is_clear(self):
        game = self.game()
        self.file(game.folder / "savedata/slot1/a.dat")
        self.file(game.folder / "savedata/global.dat")
        result = self.pc(game)
        self.assertEqual(self.paths(result), [game.folder / "savedata"])
        self.assertIs(result.sure, result.candidates[0])
        self.assertEqual(result.sure.files, 2)

    def test_documents_folder_named_after_the_game(self):
        game = self.game()
        self.file(self.user["Documents"] / "Maker/BLUE_NOVEL(dl)/system.dat")
        self.file(self.user["Documents"] / "Other Game/save/1.sav")
        result = self.pc(game)
        self.assertEqual(self.paths(result), [self.user["Documents"] / "Maker/BLUE_NOVEL(dl)"])
        self.assertFalse(result.widened)
        self.assertIsNone(result.sure)  # no save-like name, so it asks

        self.file(self.user["AppData Roaming"] / "Maker/Blue Novel/save/1.dat")
        # Another game's save folder changed too, but that does not cause doubt.
        self.assertEqual(self.pc(game).sure.path,
                         self.user["AppData Roaming"] / "Maker/Blue Novel/save")

    def test_japanese_names(self):
        game = self.game("紅血の物語", exe="物語.exe")
        self.file(self.user["Documents"] / "紅血の物語/セーブデータ/1.dat")
        self.assertEqual(self.pc(game).sure.path,
                         self.user["Documents"] / "紅血の物語/セーブデータ")

    def test_short_names_do_not_match_other_programs(self):
        game = self.game("ONE.", exe="one.exe")
        self.file(self.user["AppData Local"] / "Phonebook/save/1.dat")
        self.assertEqual(self.paths(self.pc(game, since=None)), [])
        self.file(self.user["Documents"] / "ONE/save/1.dat")
        self.assertEqual(self.paths(self.pc(game, since=None)),
                         [self.user["Documents"] / "ONE/save"])

    def test_shared_engine_name_does_not_match(self):
        game = self.game("Beats", exe="SiglusEngine.exe")
        self.file(self.user["Documents"] / "SiglusEngine/save/1.dat")
        self.assertEqual(self.paths(self.pc(game, since=None)), [])
        self.assertIsNone(self.pc(game).sure)

    def test_a_word_from_the_title_is_not_enough(self):
        game = self.game("Amazing Novel - What color is your gaslight")
        self.file(self.user["AppData Local"] / "Painter/Color/a.dat")
        self.file(self.user["AppData Roaming"] / "Light/save/a.dat")
        self.assertEqual(self.paths(self.pc(game, since=None)), [])

    def test_names_deep_inside_other_programs_do_not_count(self):
        game = self.game("Emu", folder=self.games / "emu-v1.7-windows-64bit")
        self.file(self.user["Documents"] / "Other/Saved/Config/Windows/a.dat")
        self.assertEqual(self.paths(self.pc(game, since=None)), [])

    def test_nearly_the_same_name(self):
        game = self.game("The Battle for Blue Earth HD")
        folder = self.user["AppData Roaming"] / "My Battle for Blue-earth Files"
        self.file(folder / "a.dat")
        self.assertEqual(self.paths(self.pc(game, since=None)), [folder])

    def test_sequel_numbers(self):
        for text, expected in (("Novel II", {2}), ("novel2", {2}), ("Novel(tm) Ⅲ Files", {3}),
                               ("Novel", set()), ("Novel I", set()), ("-1st beat-", set()),
                               ("novel_v16_eng", set()), ("emu-v1.7", set()), ("Novel 1999", set())):
            self.assertEqual(saves.numbers(text), expected, text)

    def test_sequels_are_not_mixed_up(self):
        roaming = self.user["AppData Roaming"]
        first = roaming / "My Battle for Blue-earth Files"
        second = roaming / "My Battle for Blue-earth(tm) II Files"
        self.file(first / "a.dat")
        self.file(second / "a.dat")
        one = self.game("The Battle for Blue Earth HD", self.games / "The Battle for Blue Earth I")
        two = self.game("The Battle for Blue Earth II HD",
                        self.games / "The Battle for Blue Earth II")
        self.assertEqual(self.paths(self.pc(one, since=None)), [first])
        self.assertEqual(self.paths(self.pc(two, since=None)), [second])

    def test_a_few_shared_letters_are_not_enough(self):
        self.file(self.user["Documents"] / "My Games/Digger/Worlds/a.wld")
        self.file(self.user["AppData Roaming"] / "Other-TPT-Launcher/a.dat")
        for exe in ("WorldActor.exe", "BlockcraftLauncher.exe"):
            game = self.game("Meteor " + exe[:-4], exe=exe)
            self.assertEqual(self.paths(self.pc(game, since=None)), [])

    def test_file_names_tie_a_developer_folder_to_the_game(self):
        game = self.game("紅血の物語", exe="物語A.exe")
        other = self.game("Other Novel")
        self.file(game.folder / "engineA.rio", OLD)
        self.file(game.folder / "config.dat", OLD)
        maker = self.user["Documents"] / "maker"
        self.file(maker / "abbrevA/engineA.rio.ici", OLD)
        self.file(maker / "abbrevB/engineB.rio.ici", OLD)
        self.file(maker / "abbrevC/config.dat", OLD)
        for folder in ("abbrevA", "abbrevB"):
            for number in range(1, 5):
                self.file(maker / folder / "Vmreg" / ("vmr0000%d.uuc" % number))
        result = self.pc(game, since=None)
        self.assertEqual(self.paths(result), [maker / "abbrevA/Vmreg"])
        self.assertEqual(result.candidates[0].reasons,
                         ["shares a file name with the game", "files named like saves"])
        self.assertEqual(self.paths(self.pc(other, since=None)), [])
        result = self.pc(game)
        self.assertEqual(result.candidates[0].path, maker / "abbrevA/Vmreg")
        self.assertIsNone(result.sure)  # good, but it still asks

    def test_name_inside_the_longer_name_of_another_game(self):
        """A game can be installed in a folder with a short name that says little."""
        game = self.game("Crimson Night", folder=self.games / "Horse")
        other = self.game("Sword & Horse Warlord")
        own = self.user["Documents"] / "Sword&Horse Warlord Savegames"
        short = self.user["Documents"] / "Horse Saves"
        for folder in (own, short):
            self.file(folder / "sg00.sav")

        def found(one, others):
            return self.paths(saves.find(one, windows=True, user_folders=self.user, others=others))

        self.assertEqual(found(game, [other]), [short])
        self.assertEqual(found(other, [game]), [own])

    def test_shared_file_name_in_the_folder_of_another_game(self):
        game, other = self.game("Crimson Night"), self.game("Sword & Horse Warlord")
        own = self.user["Documents"] / "Sword&Horse Warlord Savegames/Big Mod (Workshop)"
        self.file(own / "sg00.sav")
        for name in ("steam_autocloud.vdf", "engine_log.dat"):
            for folder in (own, game.folder):
                self.file(folder / name, OLD)

            def found(one, others):
                return self.paths(saves.find(one, windows=True, user_folders=self.user, others=others))

            self.assertEqual(found(game, [other]), [], name)
            self.assertEqual(found(other, [game]), [own], name)
            if name == "steam_autocloud.vdf":  # Steam's own file never counts
                self.assertEqual(found(game, []), [])

    def test_numbered_pictures_do_not_look_like_saves(self):
        self.assertTrue(saves._look_like_saves(["q01.uux", "q02.uux", "q03.uux"]))
        self.assertTrue(saves._look_like_saves(["save1.dat"]))
        self.assertFalse(saves._look_like_saves(["cg01.png", "cg02.png", "cg03.png"]))
        self.assertFalse(saves._look_like_saves(["a01.dat", "b02.dat", "c03.bin"]))

    def test_folder_of_another_game_in_the_series(self):
        first = self.game("Blue Novel", exe="BlueNovel.exe")
        second = self.game("Blue Novel Gold", exe="BlueNovelGB.exe")
        folder = self.user["AppData Roaming"] / "Maker/BlueNovel"
        self.file(folder / "a.dat")
        for game, other, expected in ((first, second, [folder]), (second, first, [])):
            result = saves.find(game, None, True, self.user, others=[other])
            self.assertEqual(self.paths(result), expected)

    def test_folder_named_after_the_developer(self):
        game = self.game()
        folder = self.user["Documents"] / "maker"
        self.file(folder / "a.dat")
        self.file(self.user["AppData Local"] / "Browser/state.dat")
        self.assertEqual(self.paths(self.pc(game, since=None)), [])
        result = self.pc(game)  # it changed during the session, so ask
        self.assertEqual(self.paths(result), [folder])
        self.assertIsNone(result.sure)

        self.file(self.user["Documents"] / "maker2/save/1.sav")
        self.assertIsNone(self.pc(game).sure)  # never sure without a tie to the game

    def test_other_places_are_only_a_fallback(self):
        game = self.game()
        self.file(game.folder / "UserData/a.dat")
        noise = [self.user["AppData Local"] / name for name in
                 ("CEF/User Data/x.dat", "Other App/list/item.dat", "Comms/db/q01.b")]
        noise += [self.user["AppData Roaming"] / "Other/rows" / ("r0%d.b" % n) for n in range(5)]
        for path in noise + [self.user["Documents"] / "maker/a.dat"]:
            self.file(path)
        result = self.pc(game)
        self.assertEqual(self.paths(result), [game.folder / "UserData"])
        self.assertIs(result.sure, result.candidates[0])
        self.assertFalse(result.widened)

        self.file(game.folder / "UserData/a.dat", OLD)  # now nothing likely has changed
        result = self.pc(game)
        self.assertTrue(result.widened)
        self.assertEqual(self.paths(result), [self.user["Documents"] / "maker"])
        self.assertIsNone(result.sure)

    def test_everywhere_can_be_asked_for(self):
        game = self.game()
        self.file(game.folder / "UserData/a.dat")
        self.file(self.user["Documents"] / "maker/a.dat")
        result = saves.find(game, SESSION, True, self.user, everywhere=True)
        self.assertEqual(self.paths(result),
                         [game.folder / "UserData", self.user["Documents"] / "maker"])

    def test_synced_saves_do_not_start_the_wide_search(self):
        game = self.game()
        self.file(game.folder / "savedata/a.dat")
        (game.folder / "savedata/.stfolder").mkdir()
        self.file(self.user["Documents"] / "maker/a.dat")
        result = self.pc(game)
        self.assertEqual(self.paths(result), [game.folder / "savedata"])
        self.assertFalse(result.widened)

    def test_other_appdata_folders_are_not_listed_in_the_first_search(self):
        game = self.game()
        self.file(game.folder / "UserData/a.dat")
        self.file(self.user["AppData Local"] / "a/b/c/d/e/f/g.dat")
        self.file(self.user["AppData Local"] / "Maker/Blue Novel/deep/er/x.sav")
        listed, real = [], os.scandir
        with mock.patch.object(saves.os, "scandir", lambda p: listed.append(Path(p)) or real(p)):
            result = self.pc(game)
        local = self.user["AppData Local"]
        self.assertNotIn(local / "a/b/c/d/e", listed)
        self.assertIn(local / "Maker/Blue Novel/deep/er", self.paths(result))

    def test_files_beside_the_exe(self):
        game = self.game()
        self.file(game.folder / "UserData/a.dat")
        self.file(game.folder / "engine.gdb")
        self.file(game.folder / "blue.ini")
        self.assertEqual(saves.beside_the_exe(game, game.folder / "UserData"), ["engine.gdb"])
        self.assertIsNone(self.pc(game).sure)

    def test_empty_standard_folder_is_not_offered(self):
        folder, prefix = self.base / "deck/Blue Novel", self.base / "deck/pfx"
        (folder / "UserData").mkdir(parents=True)
        user = prefix / "drive_c/users/steamuser"
        (user / "Saved Games").mkdir(parents=True)
        game = steam.Game(5, "Blue Novel", False, folder, folder / "blue.exe", "exe", prefix)
        self.assertEqual(self.paths(saves.find(game, windows=False)), [folder / "UserData"])

    def test_backup_copies_come_last(self):
        game = self.game()
        for folder in ("backup/savedata", "savedata", "save backup/savedata"):
            self.file(game.folder / folder / "1.sav")
        result = self.pc(game)
        self.assertEqual(result.candidates[0].path, game.folder / "savedata")
        self.assertEqual(len(result.candidates), 3)
        self.assertIs(result.sure, result.candidates[0])

    def test_empty_save_folder_is_shown_but_never_sure(self):
        game = self.game()
        (game.folder / "userdata").mkdir()
        result = self.pc(game, since=None)
        self.assertEqual(self.paths(result), [game.folder / "userdata"])
        self.assertIn("still empty", result.candidates[0].reasons)
        self.assertEqual(self.paths(self.pc(game)), [])

    def test_old_files_logs_and_caches_do_not_count(self):
        game = self.game()
        self.file(game.folder / "savedata/a.dat", OLD)
        self.file(game.folder / "logs/today.dat")
        self.file(game.folder / "cache/x.dat")
        self.file(game.folder / "extra/run.log")
        result = self.pc(game)
        self.assertEqual((result.candidates, result.loose), ([], []))
        self.assertEqual(self.paths(self.pc(game, since=None)), [game.folder / "savedata"])

    def test_without_a_session_nothing_is_called_sure(self):
        game = self.game()
        self.file(game.folder / "savedata/a.dat")
        self.file(game.folder / "voice/a.ogg")
        result = self.pc(game, since=None)
        self.assertEqual(self.paths(result), [game.folder / "savedata"])
        self.assertIsNone(result.sure)

    def test_two_likely_folders_means_asking(self):
        game = self.game()
        self.file(game.folder / "savedata/a.dat")
        self.file(self.user["Documents"] / "Blue Novel/save/a.dat")
        result = self.pc(game)
        self.assertEqual(len(result.candidates), 2)
        self.assertIsNone(result.sure)

    def test_loose_saves_stop_it(self):
        game = self.game()
        self.file(game.folder / "savedata/a.dat")
        self.file(game.folder / "blue.ini")
        self.assertIsNotNone(self.pc(game).sure)  # settings alone are fine
        self.file(game.folder / "save001.dat")
        result = self.pc(game)
        self.assertEqual(result.loose, [game.folder / "save001.dat"])
        self.assertIsNone(result.sure)

    @unittest.skipUnless(sys.platform == "win32", "Windows paths")
    def test_virtualstore_for_program_files(self):
        inside = Path("Program Files (x86)/Mock Novel That Does Not Exist")
        game = steam.Game(1, "Mock Novel", False, Path("C:/") / inside, None, "exe", None)
        store = self.user["AppData Local"] / "VirtualStore" / inside
        self.file(store / "save/1.dat")
        result = self.pc(game)
        self.assertEqual(self.paths(result), [store / "save"])
        self.assertEqual(result.candidates[0].place, "VirtualStore")

    def test_existing_link_is_left_alone(self):
        game = self.game()
        target = self.base / "elsewhere"
        self.file(target / "a.dat")
        make_link(game.folder / "savedata", target)
        self.assertTrue(links.is_link(game.folder / "savedata"))
        self.assertFalse(links.is_link(target))
        result = self.pc(game)
        self.assertEqual(self.paths(result), [game.folder / "savedata"])
        self.assertIn("already a link to", result.candidates[0].blocked)
        self.assertIn("elsewhere", result.candidates[0].blocked)
        self.assertIsNone(result.sure)

    def test_folder_with_a_link_inside_is_left_alone(self):
        game = self.game()
        self.file(game.folder / "savedata/a.dat")
        make_link(game.folder / "savedata/save", self.base / "games")
        result = self.pc(game)
        self.assertIn("has a link inside it", result.candidates[0].blocked
                      if result.candidates[0].path.name == "savedata"
                      else result.candidates[1].blocked)
        self.assertIsNone(result.sure)

    def test_existing_syncthing_folders_are_left_alone(self):
        for marker in ("savedata", ".", "savedata/inner"):
            with self.subTest(marker):
                game = self.game("Synced " + str(len(marker)))
                self.file(game.folder / "savedata/a.dat")
                (game.folder / marker / ".stfolder").mkdir(parents=True)
                result = self.pc(game)
                self.assertEqual(self.paths(result), [game.folder / "savedata"])
                self.assertIn("in a Syncthing folder", result.candidates[0].blocked)
                self.assertIsNone(result.sure)

    def test_marker_copied_into_a_backup_causes_no_doubt(self):
        game = self.game()
        self.file(game.folder / "savedata/1.sav")
        copy = game.folder / "save backup/savedata"
        self.file(copy / "1.sav")
        (copy / ".stfolder").mkdir()
        result = self.pc(game)
        self.assertEqual(result.sure.path, game.folder / "savedata")
        self.assertEqual(result.candidates[1].path, copy)
        self.assertIn("a backup copy", result.candidates[1].blocked)

    def test_backup_inside_a_synced_folder_is_still_synced(self):
        game = self.game()
        (game.folder / "data/.stfolder").mkdir(parents=True)
        self.file(game.folder / "data/backup/savedata/1.sav")
        self.assertIn("in a Syncthing folder", self.pc(game).candidates[0].blocked)

    def test_deck_prefix(self):
        prefix = self.base / "compatdata/3000000001/pfx"
        user = prefix / "drive_c/users/steamuser"
        game = self.game(prefix=prefix)
        self.file(user / "Documents/Maker/Blue Novel/save/1.dat")
        self.file(user / "AppData/Local/openvr/openvrpaths.vrpath")
        self.file(user / "AppData/Roaming/Microsoft/x.dat")
        result = self.deck(game)
        self.assertEqual(self.paths(result), [user / "Documents/Maker/Blue Novel/save"])
        self.assertIsNotNone(result.sure)

    def test_deck_without_a_prefix_looks_in_the_game_folder(self):
        game = self.game()
        self.file(game.folder / "UserData/1.dat")
        self.assertEqual(self.deck(game).sure.path, game.folder / "UserData")

    def test_system_programs_have_no_game_folder(self):
        for target, windows in (("/usr/bin/flatpak", False), (r"C:\Windows\notepad.exe", True)):
            found = launch.resolve('"%s"' % target, "", "run x", windows)
            self.assertEqual((found.exe, found.folder, found.how), (None, None, "other program"))

    def test_command_opens_no_save(self):
        global opened
        game = self.game()
        self.file(game.folder / "savedata/secret.dat")
        library = steam.Library(self.base, [self.base], [game])
        output = io.StringIO()
        before = {p: p.stat().st_mtime_ns for p in self.base.rglob("*")}
        opened = []
        try:
            with contextlib.redirect_stdout(output), \
                    mock.patch.object(steam, "scan", return_value=library), \
                    mock.patch.object(cli, "_synced_folders", return_value=[]), \
                    mock.patch.object(saves, "windows_user_folders", return_value=self.user):
                self.assertEqual(cli.main(["saves", "blue", "--hours", "2",
                                           "--steam", str(self.base)]), 0)
        finally:
            seen, opened = opened, None
        self.assertIn("Clearly right: yes", output.getvalue())
        self.assertEqual([a for a in seen if str(self.base) in str(a[0])], [])
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.base.rglob("*")})


if __name__ == "__main__":
    unittest.main()
