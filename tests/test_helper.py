"""Tests for the helper. Mock folders, made-up programs and a fake Syncthing only."""

import dataclasses
import json
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import (attention, helper, linking, links, notes, processes, saves,  # noqa: E402
                     steam)
from shiroha.linking import LinkError  # noqa: E402
from shiroha.settings import LINK, BusyError, Settings, lock  # noqa: E402
from shiroha.syncthing import SyncthingError  # noqa: E402
from test_cloud import WITH, WITHOUT, shards  # noqa: E402
from test_notes import Device, TempTest, note_entry, sync  # noqa: E402
from test_running_check import Registry  # noqa: E402


class FakeClient:
    def __init__(self, error=None):
        self.calls, self.notes_sent, self.error, self.folders = [], 0, error, []

    def call(self, path, method="GET", body=None):
        if path == "/rest/config/folders" and not self.error:
            return self.folders
        if path.endswith("&sub=Shiroha-chan%20notes"):
            self.notes_sent += 1
        else:
            self.calls.append((method, path))
        if self.error:
            raise SyncthingError(self.error)


class WatcherTest(TempTest):
    def game(self, folder, name="Game"):
        path = self.base / folder
        path.mkdir(parents=True, exist_ok=True)
        return steam.Game(1, name, False, path, path / "a.exe", "exe", None)

    def run_steps(self, watcher, steps):
        """steps: running programs, one set for each look. Returns the looks with an end."""
        found = {}
        for number, programs in enumerate(steps):
            ended = watcher.update({str(self.base / p): {7} for p in programs}, 1000 + number * 10)
            if ended:
                found[number] = [([g.name for g in games], since) for games, since in ended]
        return found

    def test_session(self):
        watcher = helper.Watcher([self.game("one")])
        steps = [{"other/x.exe"}, {"one/bin/a.exe"}, {"one/bin/a.exe"}, set(), set()]
        # The start is a little early, because it opened between two looks.
        self.assertEqual(self.run_steps(watcher, steps), {4: [(["Game"], 990)]})

    def test_launcher_that_closes_before_the_game_opens(self):
        watcher = helper.Watcher([self.game("one")])
        looks = [(0, {"one/launcher.exe"}), (4, set()), (6, {"one/game.exe"}), (30, set()),
                 (33, set())]
        ended, closing = [], []
        for at, programs in looks:
            found = watcher.update({str(self.base / p): {7} for p in programs}, 1000 + at)
            ended.append(bool(found))
            closing.append(watcher.closing)
        self.assertEqual(ended, [False, False, False, False, True])
        self.assertEqual(closing, [False, True, False, True, False])

    def test_what_closed_since_the_last_look(self):
        watcher, seen = helper.Watcher([self.game("one")]), []
        for at, programs in ((0, {"one/a.exe"}), (4, set()), (6, set()), (8, {"one/a.exe"}), (12, set()), (15, set())):
            watcher.update({str(self.base / p): {7} for p in programs}, 1000 + at)
            seen.append([game.name for game in watcher.just_closed])
        self.assertEqual(seen, [[], ["Game"], [], [], ["Game"], []])

    def test_only_processes_of_games_are_waited_for(self):
        watcher = helper.Watcher([self.game("one")])
        watcher.update({str(self.base / "one/a.exe"): {5, 6}, str(self.base / "x.exe"): {9}}, 1000)
        self.assertEqual(watcher.numbers, {5, 6})
        watcher.update({str(self.base / "x.exe"): {9}}, 1010)
        self.assertEqual(watcher.numbers, set())

    def test_inner_folder_wins(self):
        watcher = helper.Watcher([self.game("all", "Outer"), self.game("all/inner", "Inner")])
        ended = self.run_steps(watcher, [{"all/inner/a.exe"}, set(), set()])
        self.assertEqual([names for names, _ in ended[2]], [["Inner"]])

    def test_folder_itself_is_not_a_program_in_it(self):
        watcher = helper.Watcher([self.game("one")])
        self.assertEqual(self.run_steps(watcher, [{"one", "one2/a.exe"}, set(), set()]), {})


class SteamSaysTest(TempTest):
    """What Steam says about running games, with made-up marks and processes."""

    def listed(self, programs, apps):
        with mock.patch.object(processes.sys, "platform", "win32"), \
                mock.patch.object(processes, "_windows_programs", return_value=programs), \
                mock.patch.dict(sys.modules, winreg=Registry(apps)):
            return processes.list_programs()

    def test_windows(self):
        apps = {"100": {"Running": 1}, "200": {"Running": 0}, "300": {"Installed": 1},
                "x": {"Running": 1}}
        steam_exe = (4, "C:\\Games\\Steam\\Steam.exe")
        found = self.listed([steam_exe, (5, "D:\\a.exe")], apps)
        self.assertEqual((found.games, found["D:\\a.exe"]), ({100: set()}, {5}))
        self.assertEqual(self.listed([(5, "D:\\a.exe")], apps).games, {})  # Steam is not open
        self.assertEqual(self.listed([steam_exe], None).games, {})  # no marks at all

    def test_deck(self):
        for number, words in (("10", ["reaper", "SteamLaunch", "AppId=100", "--", "bash", "x"]),
                              ("11", ["grep", "AppId=200"]), ("12", []),
                              ("13", ["sh", "SteamLaunch", "AppId=3000000000"]), ("self", ["x"]),
                              # this app itself, opened from Steam
                              ("15", ["reaper", "SteamLaunch", "AppId=500", "--",
                                      "/home/user/app/shiroha-chan", "window"]),
                              ("16", ["reaper", "SteamLaunch", "AppId=600", "--", "python3",
                                      "/home/user/app/shiroha-0123456789ab.pyz", "window"]),
                              ("17", ["reaper", "SteamLaunch", "AppId=700", "--",
                                      "/games/shiroha-chan/game.exe"])):
            (self.base / number).mkdir()
            (self.base / number / "cmdline").write_bytes("\0".join(words).encode() + b"\0")
        (self.base / "14").mkdir()  # ended just now
        self.assertEqual(sorted(processes._linux_games(self.base)), [
            (10, 100), (13, 3000000000), (17, 700)])


class WaitTest(unittest.TestCase):
    def test_returns_when_the_last_one_ends(self):
        children = [subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                                     stdin=subprocess.PIPE) for _ in range(2)]
        self.addCleanup(lambda: [(c.kill(), c.wait(), c.stdin.close()) for c in children])
        numbers = {child.pid for child in children}
        children[0].stdin.close()
        start = time.monotonic()
        processes.wait_for_exit(numbers, 1.5)
        self.assertGreater(time.monotonic() - start, 1.4)  # the other one is still open
        children[1].stdin.close()
        start = time.monotonic()
        processes.wait_for_exit(numbers, 20)
        self.assertLess(time.monotonic() - start, 10)

    def test_never_runs_in_circles(self):
        child = subprocess.Popen([sys.executable, "-c", ""])
        child.wait()
        for numbers in (set(), {child.pid}):
            start = time.monotonic()
            processes.wait_for_exit(numbers, 1.2)
            self.assertGreater(time.monotonic() - start, 0.9)


    def test_news_ends_the_sleep(self):
        start, looks = time.monotonic(), []
        processes.wait_for_exit(set(), 20, lambda: looks.append(1) or len(looks) == 2)
        self.assertEqual(len(looks), 2)
        self.assertLess(time.monotonic() - start, 10)


class HelperTest(TempTest):
    def setUp(self):
        super().setUp()
        self.device = Device(self.base, "pc")
        self.client, self.lines = FakeClient(), []
        for patch in (
            mock.patch.object(steam, "scan", side_effect=lambda root, windows=None: steam.Library(
                self.base, [self.base], self.device.games, [])),
            # Never look into the real Documents and AppData.
            mock.patch.object(saves, "windows_user_folders", return_value={}),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def helper(self, apply=True, device=None):
        return helper.Helper(self.base, (device or self.device).state, apply, self.lines.append,
                             lambda: self.client)

    def play(self, tool, save=None):
        """Open the game, save something, and close it."""
        now = time.time()
        program = str(self.device.game.folder / "blue.exe")
        tool.tick({program: {7}}, now - 20)
        if save:
            save()
        tool.tick({program: {7}}, now - 10)
        tool.tick({}, now - helper.GRACE)
        tool.tick({}, now)

    def text(self):
        return "\n".join(self.lines)

    def own_note(self):
        files = list((self.device.vnsaves / notes.NOTES_FOLDER).glob("*.json"))
        return json.loads(files[0].read_text(encoding="utf-8")) if files else None

    def added_by_the_app(self):
        Settings(self.device.state).choose(self.device.game, LINK)

    def test_says_that_saves_stopped_syncing(self):
        saves_folder = {"id": "shiroha-chan-saves", "label": "Shiroha-chan saves", "devices": []}
        self.client.folders, shown, clock = [saves_folder], [], [1000.0]
        tool = helper.Helper(self.base, self.device.state, True, self.lines.append, lambda: self.client,
                             waiting=lambda items, playing: shown.append(
                                 [item.text for item in items if item.kind == attention.TROUBLE]))
        place = self.device.state / attention.TROUBLE_FILE
        with mock.patch.object(helper.time, "monotonic", side_effect=lambda: clock[0]):
            tool.refresh()
            self.assertEqual(shown.pop(), [])
            saves_folder["paused"] = True
            tool.refresh()
            clock[0] += helper.TROUBLE_WAIT - 1  # it may just be starting, or updating itself
            tool.refresh()
            self.assertEqual((shown.pop(), place.exists()), ([], False))
            clock[0] += 2
            tool.refresh()
            self.assertIn("is paused", shown.pop()[0])
            self.assertTrue(place.exists())  # for the window, which can be another program
            self.assertNotIn("paused", json.dumps(self.own_note()))  # the others can't do anything about it
            saves_folder["paused"] = False
            tool.refresh()
            self.assertEqual((shown.pop(), place.exists()), ([], False))
            self.client.error = "Syncthing doesn’t answer."
            tool.refresh()
            clock[0] += helper.TROUBLE_WAIT
            tool.tick({}, 5000)
            tool.tick({}, 5000 + 8 * 3600)  # after sleeping, it gets the same time again
            self.assertEqual(shown.pop(), [])

    def test_preview_writes_no_trouble_down(self):
        self.client.error, clock = "Syncthing doesn’t answer.", [1000.0]
        tool = self.helper(apply=False)
        with mock.patch.object(helper.time, "monotonic", side_effect=lambda: clock[0]):
            tool.refresh()
            clock[0] += helper.TROUBLE_WAIT
            tool.refresh()
        self.assertFalse((self.device.state / attention.TROUBLE_FILE).exists())

    def test_game_added_by_hand_is_asked_about_once(self):
        self.play(self.helper(), lambda: self.device.save("1.sav", b"one"))
        self.assertFalse(links.is_link(self.device.source))
        self.assertIn("New: Blue Novel: Its saves were found (game folder, savedata)", self.text())
        self.assertNotIn(self.base.name, json.dumps(self.own_note()))

        # Yes: link uses the folder that the helper found.
        code, text = self.device.run("link", "blue", "--apply")
        self.assertEqual(code, 0, text)
        self.assertEqual(self.device.seen(), {"1.sav": b"one"})
        self.assertEqual(attention.Store(self.device.state).items(), [])

    def test_no_is_remembered(self):
        self.play(self.helper(), lambda: self.device.save("1.sav", b"one"))
        self.assertIn("preview", self.device.run("ignore", "blue")[1])
        self.assertEqual(len(attention.Store(self.device.state).items()), 1)
        self.assertEqual(self.device.run("ignore", "blue", "--apply")[0], 0)
        self.assertEqual(self.own_note()["attention"], [])
        self.lines.clear()
        self.play(self.helper(), lambda: self.device.save("1.sav", b"two"))
        self.assertNotIn("Blue Novel", self.text())

        self.assertEqual(self.device.run("ignore", "blue", "--stop", "--apply")[0], 0)
        self.play(self.helper(), lambda: self.device.save("1.sav", b"three"))
        self.assertIn("Its saves were found", self.text())

    def test_links_after_the_first_save(self):
        self.added_by_the_app()
        tool = self.helper()
        self.play(tool)
        self.assertIn("Nothing to do", self.text())
        self.assertFalse(os.path.lexists(self.device.source))

        self.play(tool, lambda: self.device.save("1.sav", b"one"))
        self.assertTrue(links.is_link(self.device.source), self.text())
        self.assertEqual(self.device.seen(), {"1.sav": b"one"})
        self.assertEqual(self.client.calls, [("POST", "/rest/db/scan?folder=shiroha-chan-saves&sub=Blue%20Novel")])
        self.assertEqual([g["title"] for g in self.own_note()["games"]], ["Blue Novel"])
        self.assertEqual(self.own_note()["attention"], [])
        self.assertEqual(self.client.notes_sent, 2)  # the first note, and the one about the link

        self.client.calls.clear()
        self.play(tool, lambda: self.device.save("2.sav", b"two"))
        # Only synced, not linked again: at once, and when it is sure that the game stays closed.
        self.assertEqual(self.client.calls, 2 * [
            ("POST", "/rest/db/scan?folder=shiroha-chan-saves&sub=Blue%20Novel")])
        self.assertEqual(self.client.notes_sent, 2)
        self.assertEqual(len(linking.Journal(self.device.state).entries()), 1)

    def test_preview_changes_nothing(self):
        self.added_by_the_app()
        self.device.save("1.sav", b"one")
        before = self.device.everything()
        tool = self.helper(apply=False)
        tool.start()
        self.play(tool, lambda: self.device.save("1.sav", b"two"))
        self.assertIn("Would link", self.text())
        self.assertEqual(before, self.device.everything())
        self.assertEqual((self.client.calls, self.client.notes_sent), ([], 0))

    def test_one_folder_that_is_not_certain(self):
        def save():
            self.device.save("1.sav", b"one")

        with mock.patch.object(saves, "_clear_winner", return_value=None):
            self.play(self.helper(), save)
        self.assertIn("Shiroha-chan isn’t sure which folder holds the saves. 1 folder is possible.", self.text())
        self.assertFalse(links.is_link(self.device.source))

    def test_not_sure_goes_on_the_list(self):
        def save():
            self.device.save("1.sav", b"one")
            (self.device.game.folder / "save").mkdir()
            (self.device.game.folder / "save/1.sav").write_bytes(b"one")

        self.play(self.helper(), save)
        self.assertFalse(links.is_link(self.device.source))
        self.assertIn("New: Blue Novel: Shiroha-chan isn’t sure which folder holds the saves. 2 folders are possible.",
                      self.text())
        self.assertEqual(self.own_note()["attention"][0]["game"], "Blue Novel")

        code, text = self.device.run("link", "blue", "--folder", self.device.source, "--apply")
        self.assertEqual(code, 0, text)
        self.helper().refresh()
        self.assertEqual(attention.Store(self.device.state).items(), [])
        self.assertEqual(self.own_note()["attention"], [])

    def test_loose_saves_go_on_the_list(self):
        self.play(self.helper(), lambda: (self.device.game.folder / "a.sav").write_bytes(b"x"))
        self.assertIn("Files beside the exe changed, such as a.sav", self.text())

    def test_failed_link_goes_on_the_list(self):
        self.added_by_the_app()
        with mock.patch.object(linking, "link", side_effect=linking.LinkError("It broke.")):
            self.play(self.helper(), lambda: self.device.save("1.sav", b"one"))
        self.assertEqual(attention.Store(self.device.state).items(),
                         [attention.Item("Blue Novel", "It broke.", kind=attention.CHOOSE)])
        self.assertEqual(self.device.seen(), {"1.sav": b"one"})

    def test_folders_in_syncthing_are_left_alone_quietly(self):
        self.device.save("1.sav", b"one")
        (self.device.source / ".stfolder").mkdir()
        self.play(self.helper(), lambda: self.device.save("1.sav", b"two"))
        self.assertFalse(links.is_link(self.device.source))
        self.assertIn("Nothing to do", self.text())
        self.assertNotIn("New:", self.text())

    def test_folders_in_syncthings_own_list_are_left_alone(self):
        """They have no marker here, so only the list can tell."""
        self.added_by_the_app()
        self.device.save("1.sav", b"one")
        for path in (self.device.source, self.device.game.folder, self.device.source / "slot1"):
            self.client.folders = [{"id": "old", "label": "Old saves", "path": str(path)}]
            self.lines.clear()
            self.play(self.helper(), lambda: self.device.save("1.sav", b"two"))
            self.assertFalse(links.is_link(self.device.source), path)
            self.assertIn("Nothing to do", self.text())
            self.assertNotIn("New:", self.text())
        self.assertEqual(linking.Journal(self.device.state).entries(), [])
        self.assertEqual(self.client.calls, [])

    def test_two_entries_for_one_folder(self):
        self.device.use(self.device.game, dataclasses.replace(self.device.game, name="Patch", app_id=8))
        self.play(self.helper(), lambda: self.device.save("1.sav", b"one"))
        self.assertFalse(links.is_link(self.device.source))
        self.assertIn("Several games in Steam use this folder", self.text())

    def test_games_from_steam(self):
        """They are like any other game on the list, unless Steam Cloud syncs them."""
        game = dataclasses.replace(self.device.game, from_steam=True, app_id=100, steam=self.base)
        self.device.use(game)
        tool = self.helper()
        for facts in ({}, {100: WITH}):  # can't tell, and yes
            shards(self.base, facts)
            self.play(tool, lambda: self.device.save("1.sav", b"one"))
            self.assertNotIn("closed", self.text())
            self.assertEqual(attention.Store(self.device.state).items(), [])

        shards(self.base, {100: WITHOUT})
        self.play(tool, lambda: self.device.save("1.sav", b"new"))
        self.assertIn("Its saves were found", self.text())
        self.assertFalse(links.is_link(self.device.source))
        code, text = self.device.run("link", "blue", "--folder", self.device.source, "--apply")
        self.assertEqual(code, 0, text)
        self.play(tool, lambda: self.device.save("1.sav", b"two"))
        self.assertIn("Blue Novel was closed.", self.text())
        self.assertEqual(self.client.calls, 2 * [("POST", "/rest/db/scan?folder=shiroha-chan-saves&sub=Blue%20Novel")])

    def test_records_that_cant_be_read_just_as_a_game_closes(self):
        self.added_by_the_app()
        self.play(tool := self.helper(), lambda: self.device.save("1.sav", b"one"))
        self.client.calls.clear()
        real, problems = linking.Journal.active_links, [PermissionError("in use"), LinkError("damaged")]

        def active_links(*arguments):
            if problems and tool.watcher.just_closed:
                raise problems.pop()
            return real(*arguments)

        with mock.patch.object(linking.Journal, "active_links", active_links):
            for left in (1, 0):
                self.play(tool, lambda: self.device.save("1.sav", b"two"))
                self.assertEqual(len(problems), left)
        # Only the early one is left out each time. The one after it is sent.
        self.assertEqual(self.client.calls, 2 * [("POST", "/rest/db/scan?folder=shiroha-chan-saves&sub=Blue%20Novel")])
        self.assertIn("in use", self.text())

    def test_games_that_are_not_on_the_list(self):
        item = self.device.list().read(self.device.games)[0]
        self.device.list().remove(item)
        tool = self.helper()
        with mock.patch.object(processes, "list_programs", side_effect=AssertionError):
            tool.tick()  # nothing to look for, so it does not even look
        with mock.patch.object(saves, "find", side_effect=AssertionError):
            self.play(tool, lambda: self.device.save("1.sav", b"one"))
        self.assertNotIn("closed", self.text())
        self.assertEqual(attention.Store(self.device.state).items(), [])

        self.assertFalse(tool.has_news())
        self.device.use(self.device.game)  # while the helper runs
        self.assertTrue(tool.has_news())
        tool.tick({})
        self.assertFalse(tool.has_news())
        self.play(tool, lambda: self.device.save("1.sav", b"two"))
        self.assertIn("Its saves were found", self.text())

    def test_steam_cloud_is_never_decided_by_the_helper(self):
        self.added_by_the_app()
        self.device.save("steam_autocloud.vdf", b"x")
        self.play(self.helper(), lambda: self.device.save("1.sav", b"one"))
        self.assertFalse(links.is_link(self.device.source))
        self.assertIn("Needs attention: Steam Cloud already syncs this save folder", self.text())

    def test_after_sleep(self):
        tool, now = self.helper(), time.time()
        tool.tick({}, now)
        tool.tick({}, now + 10)
        self.assertEqual(self.client.calls, [])
        tool.tick({}, now + 5000)
        self.assertEqual(self.client.calls, [("POST", "/rest/db/scan?folder=shiroha-chan-saves")])

    def test_syncthing_is_off(self):
        self.added_by_the_app()
        self.client.error = "Syncthing doesn’t answer. Is it running?"
        tool = self.helper()
        self.play(tool, lambda: self.device.save("1.sav", b"one"))
        # Nobody can say if Syncthing already uses the folder, so it is not touched.
        self.assertFalse(links.is_link(self.device.source))
        self.assertIn("can’t tell if Syncthing already uses this folder", self.text())
        self.assertEqual([i.kind for i in attention.Store(self.device.state).items()], [attention.LINK])

        self.client.error = None
        self.play(tool, lambda: self.device.save("1.sav", b"two"))
        self.assertTrue(links.is_link(self.device.source))
        self.assertEqual(attention.Store(self.device.state).items(), [])

        self.client.error = "Syncthing doesn’t answer. Is it running?"
        self.lines.clear()
        self.play(tool, lambda: self.device.save("1.sav", b"three"))  # a linked game goes on
        self.assertIn("doesn’t answer", self.text())
        self.assertEqual(self.device.seen(), {"1.sav": b"three"})

    def test_interrupted_change_is_repaired_at_the_start(self):
        self.device.save("1.sav", b"one")

        class PowerCut(BaseException):
            pass

        def stop(step):
            if step == "backed up":
                raise PowerCut()

        with mock.patch.object(linking, "checkpoint", stop), self.assertRaises(PowerCut):
            linking.link(self.device.game, self.device.source, self.device.vnsaves,
                         linking.Journal(self.device.state), [])
        self.helper(apply=False).start()
        self.assertFalse(os.path.lexists(self.device.source))
        self.helper().start()
        self.assertEqual(self.device.seen(), {"1.sav": b"one"})

    def test_lists_from_both_devices(self):
        self.added_by_the_app()
        deck = Device(self.base, "deck")
        self.play(self.helper(), lambda: self.device.save("1.sav", b"one"))
        sync(self.device, deck)
        deck.source.mkdir()
        self.lines.clear()
        tool = self.helper(device=deck)
        with mock.patch.object(steam, "scan", return_value=steam.Library(
                self.base, [self.base], deck.games, [])):
            tool = self.helper(device=deck)
            tool.refresh()
            tool.refresh()
        self.assertEqual(self.text().count("can be used here too."), 1)  # said only once

        sync(deck, self.device)
        (self.device.vnsaves / "Blue Novel/1.sync-conflict-20261219-120000-ABCDEFG.sav").write_bytes(b"x")
        self.lines.clear()
        self.helper().refresh()
        self.assertIn("can be used here too", self.text())  # the Deck's item, shown on the PC
        self.assertIn("A save has two versions, made before your devices could sync. Choose which one to keep.",
                      self.text())

    def test_tells_if_this_device_keeps_old_versions(self):
        folder = {"id": "shiroha-chan-saves", "versioning": {"type": "staggered"}}
        with mock.patch("shiroha.syncthing.known_devices", return_value=("ABC", folder, [])):
            self.helper(apply=False).learn()
            self.assertNotIn("keeps_versions", Settings(self.device.state).device())
            tool = self.helper()
            tool.learn()
        tool.refresh()
        self.assertIs(self.own_note()["device"]["keeps_versions"], True)

    def test_note_is_written_only_when_it_changed(self):
        tool = self.helper()
        tool.refresh()
        path = next((self.device.vnsaves / notes.NOTES_FOLDER).glob("*.json"))
        os.utime(path, (1000, 1000))
        tool.refresh()
        self.assertEqual(path.stat().st_mtime, 1000)

    def test_news_from_another_device(self):
        tool, now = self.helper(), time.time()
        tool.tick({}, now)
        self.assertFalse(tool.has_news())
        path = self.device.vnsaves / notes.NOTES_FOLDER / "other.json"
        path.write_text(json.dumps({"format": 1, "device": {"name": "deck"}, "games": [], "attention": [
            {"game": "Red", "text": "Look."}]}), encoding="utf-8")
        self.assertTrue(tool.has_news())
        self.assertNotIn("Red", self.text())
        tool.tick({}, now + 1)  # long before the next full look
        self.assertIn("New: deck, Red: Look.", self.text())
        self.assertFalse(tool.has_news())

    def test_strange_texts_from_another_device(self):
        folder = self.base / notes.NOTES_FOLDER
        folder.mkdir()
        good = {"game": "Blue", "text": "Look"}
        value = {"format": 1, "device": {"name": "pc"}, "games": [note_entry()], "attention": [
            good, "x", {"game": "a"}, {"game": "a", "text": "\x1b[2J"}, {"game": "a", "text": "y" * 900}]}
        (folder / "other.json").write_text(json.dumps(value), encoding="utf-8")
        self.assertEqual(notes.read_others(self.base, "own")[0]["attention"], [good])

    def test_changed_saves_are_sent_sooner(self):
        folder = {"id": "shiroha-chan-saves", "fsWatcherDelayS": 10}
        others, changes = {"id": "other", "fsWatcherDelayS": 10}, []

        class Client(FakeClient):
            def call(self, path, method="GET", body=None):
                if method == "PATCH":
                    changes.append((path, body))
                    folder.update(body)
                    return None
                return super().call(path, method, body)

        self.client, tool = Client("Syncthing is starting."), self.helper()
        tool._shorten_wait()
        for nothing in (None, []):  # an empty answer, or the folder isn't set up yet
            self.client.error, self.client.folders, tool._next_shorten = None, nothing, 0
            tool._shorten_wait()
        self.client.folders = [folder, others]
        self.helper(apply=False)._shorten_wait()
        tool._shorten_wait()  # not every time, only once a minute
        self.assertEqual(changes, [])

        tool._next_shorten = 0
        tool._shorten_wait()
        self.assertEqual(changes, [("/rest/config/folders/shiroha-chan-saves", {"fsWatcherDelayS": 2})])
        self.assertEqual(self.text().count("after 2 seconds instead of 10"), 1)

        folder["fsWatcherDelayS"] = 10  # the user wants it back
        tool._shorten_wait()
        self.helper()._shorten_wait()  # after a restart
        self.assertEqual(len(changes), 1)

    def test_a_wait_that_the_user_chose_stays(self):
        with mock.patch.object(self.client, "folders", [{"id": "shiroha-chan-saves", "fsWatcherDelayS": 30}]), \
                mock.patch.object(self.client, "call", wraps=self.client.call) as call:
            self.helper()._shorten_wait()
        self.assertEqual([c.args for c in call.call_args_list], [("/rest/config/folders",)])

    def test_the_wait_stays_once_the_app_is_not_used_here(self):
        tool = self.helper()
        tool.settings.left = True
        with mock.patch.object(self.client, "call") as call:
            tool._shorten_wait()
        call.assert_not_called()

    def test_only_one_at_a_time(self):
        with lock("helper", self.device.state), self.assertRaises(BusyError):
            self.helper().run()
        with lock("helper", self.device.state):
            pass  # free again

        # A short look at the lock does not stop a helper that is just starting.
        held, timer = lock("helper", self.device.state), threading.Event()
        held.__enter__()
        threading.Timer(0.3, lambda: (held.__exit__(None, None, None), timer.set())).start()
        with lock("helper", self.device.state, patience=10):
            self.assertTrue(timer.wait(5))

        self.device.save("1.sav", b"one")
        with lock("changes", self.device.state):
            code, text = self.device.run("link", "blue", "--folder", self.device.source, "--apply")
        self.assertEqual(code, 1)
        self.assertIn("already making a change", text)
        self.assertFalse(links.is_link(self.device.source))


if __name__ == "__main__":
    unittest.main()
