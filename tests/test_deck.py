"""Tests for installing on the Deck. A mock home folder, and no real system commands."""

import contextlib
import io
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))
sys.path.insert(0, str(PROJECT / "tools"))

from shiroha import __main__ as cli  # noqa: E402
from pretend_steam import PretendSteam  # noqa: E402
from shiroha import (app_art, app_in_steam, backend, deck, pictures, shortcuts, startup, steam,  # noqa: E402
                     steamchanges, steamclient)
from shiroha.gamelist import GameList  # noqa: E402
from shiroha.linking import Journal, LinkError  # noqa: E402
from shiroha.settings import Settings, lock  # noqa: E402
from test_notes import TempTest  # noqa: E402


class FakeSystem:
    """Stands for systemd, pip and Python on the Deck. Records every command."""

    def __init__(self, state):
        self.state, self.calls, self.fail = state, [], ""
        self.enabled, self.held, self.starts = False, None, True
        self.shown, self.answers = [], []  # windows with buttons. 0 is yes, 1 is no, 127: can't show one

    def __call__(self, arguments, show=False, **surroundings):
        words = [str(a) for a in arguments]
        self.calls.append(words)
        line = " ".join(words)
        if self.fail and self.fail in line:
            return 1, "it broke"
        if "--target" in words:
            (Path(words[words.index("--target") + 1]) / "PySide6").mkdir(parents=True)
            self.wanted = Path(words[-1]).read_text()
        if words[0] == "kdialog":
            self.shown.append(words[-1])
            return (self.answers.pop(0) if self.answers else 0), ""
        if "is-enabled" in words:
            return (0 if self.enabled else 1), ""
        if "is-active" in words:
            return (0 if self.held else 3), ""
        if "enable" in words:
            self.enabled = True
        if "restart" in words:
            self.stop()
            if self.starts:
                self.held = lock("helper", self.state)
                self.held.__enter__()
        if "disable" in words:
            self.enabled = False
            self.stop()
        return 0, ""

    def stop(self):
        if self.held:
            self.held.__exit__(None, None, None)
        self.held = None

    def changes(self):
        return [c for c in self.calls if not {"is-enabled", "is-active", "show-environment"} & set(c)]


class DeckCase(TempTest):
    """Only helpers, no tests."""

    def setUp(self):
        super().setUp()
        self.home, self.state = self.base / "home", self.base / "home/records"
        self.state.mkdir(parents=True)
        self.system, self.steam_root = FakeSystem(self.state), None
        self.addCleanup(self.system.stop)
        for patch in (
            mock.patch.object(deck, "_run", self.system),
            mock.patch.object(deck, "WAIT", 0.3),
            mock.patch.object(deck, "unit_path", lambda home=None: self.home / "unit.service"),
            mock.patch.object(deck, "menu_path", lambda home=None: self.home / "menu.desktop"),
            mock.patch.object(startup, "system", return_value="linux"),
            mock.patch.object(app_in_steam, "steam_folder", lambda: self.steam_root),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def install(self, *arguments):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = cli.main(["install", *arguments, "--state", str(self.state)])
        return code, output.getvalue()

    def everything(self):
        return sorted(str(p) for p in self.base.rglob("*") if p.suffix != ".lock")

    def ask(self, *answers):
        self.system.shown, self.system.answers = [], list(answers)
        with mock.patch.object(deck, "open_app") as opened:
            code, text = self.install("--ask")
        return code, text, opened.called


class DeckTest(DeckCase):
    def test_preview_changes_nothing(self):
        before = self.everything()
        code, text = self.install()
        self.assertEqual(code, 0, text)
        self.assertIn("Download Qt", text)
        self.assertIn("Game Mode too", text)
        self.assertIn("Nothing was changed", text)
        self.assertEqual(self.system.changes(), [])
        self.assertEqual(self.everything(), before)

    def test_install_then_update(self):
        code, text = self.install("--apply")
        self.assertEqual(code, 0, text)
        self.assertTrue(deck.has_qt(self.state))
        self.assertEqual(self.system.wanted.count("--hash=sha256:"), 2)
        pip = next(c for c in self.system.calls if "pip" in c)
        self.assertIn("--require-hashes", pip)
        app = next((self.state / "app").glob("*.pyz"))
        unit = (self.home / "unit.service").read_text("utf-8")
        self.assertIn('"%s" helper --apply\n' % app.as_posix(), unit)
        menu = (self.home / "menu.desktop").read_text("utf-8")
        start = self.state / "app/shiroha-chan"  # an entry in Steam needs a name that stays
        self.assertIn('Exec="%s" window\n' % start.as_posix(), menu)
        self.assertEqual(start.read_text("utf-8"), '#!/bin/sh\nexec "%s" "%s" "$@"\n' % (
            deck.python(), app.as_posix()))
        icon = self.state / "app/icon.png"
        self.assertEqual(icon.read_bytes(), app_art.get("icon"))
        self.assertIn("\nIcon=%s\n" % icon.as_posix(), (self.home / "menu.desktop").read_text("utf-8"))
        self.assertFalse((self.state / "qt.work").exists())
        self.assertEqual(startup.state(self.state), startup.ON)

        self.system.calls.clear()
        self.assertIn("already installed", self.install("--apply")[1])
        self.assertEqual(self.system.changes(), [])

        with mock.patch.object(startup, "modules", return_value={"shiroha/x.py": b"newer"}):
            self.assertEqual(startup.state(self.state), startup.OLD)
            code, text = self.install("--apply")
            self.assertEqual(code, 0, text)
            self.assertNotIn("Download Qt", text)  # that is there already
            newer = deck.installed_app(self.home)
            self.assertNotEqual(newer, app)
            self.assertIn('"%s" "$@"' % newer.as_posix(), start.read_text("utf-8"))
            self.assertEqual((self.home / "menu.desktop").read_text("utf-8"), menu)
            self.assertEqual(startup.state(self.state), startup.ON)
        self.assertEqual([c for c in self.system.calls if "pip" in c], [])

        startup.disable()
        self.assertEqual(startup.state(self.state), startup.OFF)
        self.assertFalse((self.home / "unit.service").exists())

    def test_failed_download_leaves_nothing_half_done(self):
        for step in ("venv", "--target", "QApplication"):
            self.system.fail = step
            code, text = self.install("--apply")
            self.assertEqual(code, 1)
            self.assertIn("it broke", text)
            self.assertEqual(sorted(p.name for p in self.state.iterdir()), ["changes.lock", "helper.lock"])
            self.assertFalse((self.home / "unit.service").exists())

    def test_double_click_installs_after_a_yes(self):
        before = self.everything()
        code, text, opened = self.ask(1)
        self.assertEqual((code, opened), (0, False))
        self.assertIn("Nothing was changed", text)
        self.assertIn("Download Qt", self.system.shown[0])
        self.assertIn("in Game Mode too", self.system.shown[0])
        self.assertEqual(self.everything(), before)
        self.assertEqual([c for c in self.system.changes() if c[0] != "kdialog"], [])

        self.assertEqual(self.ask(2)[0], 0)  # the window was closed
        self.assertEqual(self.everything(), before)

        code, text, opened = self.ask(0, 0)
        self.assertEqual((code, opened), (0, True), text)
        self.assertIn("is installed", self.system.shown[1])
        self.assertEqual(startup.state(self.state), startup.ON)

        code, text, opened = self.ask(1)
        self.assertEqual((code, opened), (0, False))
        self.assertIn("already installed", self.system.shown[0])

        with mock.patch.object(startup, "modules", return_value={"shiroha/x.py": b"newer"}):
            self.assertEqual(self.ask(0, 1)[0], 0)
            self.assertIn("Replace the version", self.system.shown[0])
            self.assertNotIn("Download Qt", self.system.shown[0])
            self.assertEqual(startup.state(self.state), startup.ON)

    def test_double_click_says_what_went_wrong(self):
        self.system.fail = "--target"
        code, _, opened = self.ask(0)
        self.assertEqual((code, opened), (1, False))
        self.assertIn("wasn’t installed", self.system.shown[1])
        self.assertIn("it broke", self.system.shown[1])
        self.system.fail = "show-environment"
        self.assertEqual(self.ask()[0], 1)
        self.assertIn("can’t be installed now", self.system.shown[0])

    def test_without_windows_it_asks_in_the_terminal(self):
        for typed, state in (("", startup.OFF), ("n", startup.OFF), ("y", startup.ON)):
            with mock.patch("builtins.input", return_value=typed):
                self.assertEqual(self.ask(127, 127)[0], 0)
            self.assertEqual(startup.state(self.state), state)

    def test_helper_that_does_not_start_is_reported(self):
        self.system.starts = False
        code, text = self.install("--apply")
        self.assertEqual(code, 1)
        self.assertIn("The app didn’t start in the background", text)

    def test_failed_update_goes_back_to_the_version_before(self):
        self.assertEqual(self.install("--apply")[0], 0)
        app, places = deck.installed_app(self.home), [self.home / "unit.service", self.home / "menu.desktop",
                                                      self.state / "app/shiroha-chan"]
        before = [path.read_bytes() for path in places]
        self.system.calls.clear()
        with mock.patch.object(startup, "modules", return_value={"shiroha/x.py": b"broken"}):
            self.system.starts = False
            code, text = self.install("--apply")
        self.assertEqual(code, 1)
        self.assertIn("The app didn’t start in the background", text)
        self.assertIn("version from before", text)
        self.assertEqual(deck.installed_app(self.home), app)
        self.assertEqual([path.read_bytes() for path in places], before)
        self.assertEqual(self.system.changes()[-1][-2:], ["restart", deck.SERVICE])  # the one from before

    def test_helper_in_a_terminal(self):
        with lock("helper", self.state):
            code, text = self.install("--apply")
        self.assertEqual(code, 1)
        self.assertIn("Ctrl+C", text)
        self.assertEqual(self.system.changes(), [])

    def test_no_services_or_space(self):
        self.system.fail = "show-environment"
        self.assertIn("Desktop Mode", self.install("--apply")[1])
        self.system.fail = ""
        with mock.patch.object(deck, "NEEDED_SPACE", 1e30):
            self.assertIn("free space", self.install("--apply")[1])
        self.assertEqual(self.system.changes(), [])

    def test_strange_paths_are_refused(self):
        for name in ('a"b', "a$b", "a%b", "a`b", "a\nb"):
            with self.assertRaises(LinkError):
                deck._texts(name, "icon")

    def test_only_on_linux(self):
        startup.system.return_value = "win32"
        code, text = self.install("--apply")
        self.assertEqual(code, 1)
        self.assertIn("only for the Steam Deck", text)
        self.assertEqual(self.system.calls, [])


class InSteamTest(DeckCase):
    """The installer also puts the app into a pretend Steam."""

    def setUp(self):
        super().setUp()
        self.game = shortcuts.make("Blue Novel", "/games/blue/blue.exe", 0x80000001, False)
        self.old = shortcuts.add(b"", self.game, False)
        self.steam = PretendSteam(self.base / "Steam", games=self.old)
        self.steam._open()
        self.steam_root = self.steam.root
        for patch in (mock.patch.object(steamclient, "Client", lambda root, windows=False: self.steam),
                      mock.patch.object(app_in_steam, "time", mock.Mock(
                          monotonic=time.monotonic, sleep=lambda seconds: self.helper())),
                      *(mock.patch.object(steamchanges, name, value) for name, value in (
                          ("CLOSE_WAIT", 0.05), ("START_WAIT", 0.1), ("STEADY", 0), ("SETTLE", 0.01)))):
            patch.start()
            self.addCleanup(patch.stop)
        self.looks = 0

    def helper(self):
        """What the helper does by itself, while the installer waits."""
        self.looks += 1
        changes = steamchanges.SteamChanges(self.steam.root, self.state, self.steam, False)
        if self.looks < 50 and changes.has_work():
            changes.work_and_adopt(GameList(Settings(self.state), Journal(self.state)), Settings(self.state))

    def names(self):
        return shortcuts.names(self.steam.file.read_bytes())

    def entry(self):
        return shortcuts._list_of(self.steam.file.read_bytes())["1"]

    def record(self):
        return steamchanges.SteamChanges(self.steam.root, self.state, self.steam, False).read()

    def test_install_and_restart(self):
        code, text, _ = self.ask(0, 0, 1)
        self.assertEqual(code, 0, text)
        self.assertIn("4. Start the app in the background", self.system.shown[0])
        self.assertIn("5. Add Shiroha-chan to Steam", self.system.shown[0])
        self.assertIn("Restart Steam now", self.system.shown[1])
        self.assertIn("in your Steam library now", self.system.shown[2])
        self.assertEqual((self.steam.calls, self.names()), (["close", "start"], ["Blue Novel", "Shiroha-chan"]))
        self.assertTrue(self.steam.file.read_bytes().startswith(self.old[:-2]))
        entry, app = self.entry(), (self.state / "app").as_posix()
        self.assertEqual((entry["exe"], entry["launchoptions"], entry["icon"]),
                         ('"%s/shiroha-chan"' % app, "window", app + "/icon.png"))
        self.assertTrue(Path(entry["exe"].strip('"')).is_file() and Path(entry["icon"]).is_file())
        for slot in pictures.SLOTS:
            place = self.steam.file.with_name("grid") / ("%d%s.png" % (steam.shortcut_id(entry), slot.ending))
            self.assertEqual(place.read_bytes(), app_art.get(slot.key))
        backup = next((self.state / "steam-backups").glob("*/shortcuts.vdf"))
        self.assertEqual(backup.read_bytes(), self.old)

        record = self.record()  # it is not a game, so nothing looks after it
        self.assertEqual((record["games"], record["new"], record["mine"], record["installers"]), ([], [], [], []))
        found = steam.read_shortcuts(self.steam.file.read_bytes(), False)
        self.assertEqual([g.name for g in found], ["Blue Novel"])
        rows = backend.Backend(self.steam.root, self.state, client=self.steam).overview().rows
        self.assertNotIn("Shiroha-chan", [row.name for row in rows])

        before = self.steam.file.read_bytes()  # and it is only added once
        self.assertEqual(self.ask(1)[0], 0)
        self.assertEqual(len(self.system.shown), 1)
        with mock.patch.object(startup, "modules", return_value={"shiroha/x.py": b"newer"}):
            self.assertEqual(self.ask(0, 1)[0], 0)
            self.assertNotIn("to Steam", self.system.shown[0])
        self.assertEqual((self.steam.calls, self.steam.file.read_bytes()), (["close", "start"], before))

    def test_later(self):
        self.assertEqual(self.ask(0, 1, 1)[0], 0)
        self.assertIn("next time you close Steam", self.system.shown[2])
        self.helper()
        self.assertEqual((self.steam.calls, self.names()), ([], ["Blue Novel"]))
        self.assertEqual(self.ask(1, 1)[0], 0)  # the installer again: it offers the restart, and adds nothing twice
        self.assertIn("Restart Steam now", self.system.shown[0])
        self.assertEqual(len(self.record()["games"]), 1)
        self.steam._close()
        self.helper()
        self.assertEqual((self.steam.calls, self.names()), ([], ["Blue Novel", "Shiroha-chan"]))

    def test_steam_is_closed(self):
        self.steam._close()
        self.assertEqual(self.ask(0, 1)[0], 0)
        self.assertIn("in your Steam library now", self.system.shown[1])
        self.assertEqual((self.steam.calls, self.names()), ([], ["Blue Novel", "Shiroha-chan"]))

    def test_an_app_that_is_installed_can_be_added_later(self):
        self.steam_root = None
        self.assertEqual(self.ask(0, 1)[0], 0)
        self.assertIn("Steam wasn’t found", self.system.shown[1])
        self.steam_root = self.steam.root
        pip = len(self.system.calls)
        self.assertEqual(self.ask(0, 0, 1)[0], 0)
        self.assertIn("already installed", self.system.shown[0])
        self.assertIn("Add Shiroha-chan to Steam", self.system.shown[0])
        self.assertFalse([c for c in self.system.calls[pip:] if "restart" in c])  # the helper just goes on
        self.assertEqual(self.names(), ["Blue Novel", "Shiroha-chan"])

    def test_an_entry_made_by_hand_stays(self):
        for name, exe in (("My sync app", (self.state / "app/shiroha-chan").as_posix()),
                          ("Shiroha-chan", "/somewhere/else")):
            by_hand = shortcuts.add(self.old, shortcuts.Shortcut(0x80000005, name, '"%s"' % exe, "/", "window"), False)
            self.steam.memory = by_hand
            self.steam.file.write_bytes(by_hand)
            self.assertFalse(app_in_steam.AppInSteam(self.state).is_missing())
        self.assertEqual(self.ask(0, 1)[0], 0)
        self.assertNotIn("to Steam", self.system.shown[0])
        self.assertEqual((self.steam.calls, self.steam.file.read_bytes()), ([], by_hand))

    def test_problems_with_steam_do_not_stop_the_installation(self):
        second = self.steam.root / "userdata/2002/config"
        second.mkdir(parents=True)
        self.assertEqual(self.ask(0, 1)[0], 0)
        self.assertIn("Several Steam accounts", self.system.shown[1])
        self.assertEqual(startup.state(self.state), startup.ON)
        second.rmdir()
        self.steam.file.write_bytes(b"broken")
        self.assertIn("Add a Non-Steam Game", self.ask(1) and self.system.shown[0])
        self.assertEqual(self.steam.file.read_bytes(), b"broken")

    def test_a_game_is_running(self):
        self.steam.busy_text = "Blue Novel is running."
        self.assertEqual(self.ask(0, 0, 1)[0], 0)
        self.assertIn("isn’t in Steam yet. Blue Novel is running.", self.system.shown[2])
        self.assertEqual((self.steam.calls, self.names()), ([], ["Blue Novel"]))

    def test_steam_does_not_start_again(self):
        self.steam.bad_starts = 1
        self.assertEqual(self.ask(0, 0, 1)[0], 0)
        self.assertIn("put Steam’s list of games back", self.system.shown[2])
        self.assertEqual(self.steam.file.read_bytes(), self.old)

    def test_command(self):
        before = self.everything()
        code, text = self.install()
        self.assertIn("5. Add Shiroha-chan to Steam", text)
        self.assertEqual(self.everything(), before)
        code, text = self.install("--apply")
        self.assertEqual(code, 0, text)
        self.assertIn("the next time you close Steam", text)
        self.assertEqual([g["name"] for g in self.record()["games"]], ["Shiroha-chan"])
        self.assertIn("already installed", self.install("--apply")[1])
        self.assertEqual(len(self.record()["games"]), 1)


class NewPicturesTest(InSteamTest):
    """The app is in Steam since an older version, whose pictures were other ones."""

    def setUp(self):
        super().setUp()
        get = app_art.get
        with mock.patch.object(app_art, "get", lambda key: b"old " + key.encode() if key != "icon" else get(key)):
            self.assertEqual(self.ask(0, 0, 1)[0], 0)
        self.grid, self.number = self.steam.file.with_name("grid"), steam.shortcut_id(self.entry())
        self.place = self.grid / ("%d_hero.png" % self.number)
        (self.grid / ("%d_hero.png" % self.game.app_id)).write_bytes(b"of a game")
        self.before, self.looks = self.pictures(), 0
        self.assertEqual(self.place.read_bytes(), b"old background")
        self.list, self.steam.calls = self.steam.file.read_bytes(), []

    def pictures(self):
        return {place.name: place.read_bytes() for place in self.grid.iterdir()}

    def update(self, *arguments):
        with mock.patch.object(startup, "modules", return_value={"shiroha/x.py": b"newer"}):
            return self.ask(*arguments) if arguments else self.install("--apply")

    def restart(self):
        self.steam._close()
        self.helper()
        self.steam._open()

    def renewed(self, *slots):
        """Return the pictures as they were, but with the new ones of the app in these slots."""
        return dict(self.before, **{"%d%s.png" % (self.number, pictures.SLOT[slot].ending): app_art.get(slot)
                                    for slot in slots})

    def assert_the_pictures_are_new(self):  # but not the logo, nor one of a game
        self.assertEqual(self.pictures(), self.renewed("background", "cover", "banner"))
        self.assertEqual(self.pictures()["%d_logo.png" % self.number], b"old logo")
        self.assertEqual(self.steam.file.read_bytes(), self.list)
        self.assertEqual(self.record()["games"], [])

    def test_the_installer(self):
        code, text, _ = self.update(0, 1)
        self.assertEqual(code, 0, text)
        self.assertIn("5. Give Shiroha-chan its new pictures in Steam", self.system.shown[0])
        self.assertNotIn("Add Shiroha-chan to Steam", self.system.shown[0])
        self.assertIn("appear the next time you close Steam", self.system.shown[1])
        self.helper()
        self.assertEqual((self.pictures(), self.steam.calls), (self.before, []))  # Steam is open
        self.restart()
        self.assert_the_pictures_are_new()
        kept = next((self.state / "steam-backups").glob("*/grid/" + self.place.name)).parent
        self.assertEqual({place.name: place.read_bytes() for place in kept.iterdir()},
                         {name: data for name, data in self.before.items() if data != self.pictures()[name]})
        self.assertEqual(self.record()["mine"], [])  # it is still not a game

        self.assertIsNone(app_in_steam.AppInSteam(self.state).old_pictures())  # and that was all
        with mock.patch.object(app_art, "get", lambda key: b"the one after that"):
            self.assertEqual(app_in_steam.AppInSteam(self.state).old_pictures(),
                             (self.number, ["background", "cover", "banner"]))

    def test_a_version_that_another_device_sent(self):
        before = self.everything()
        with mock.patch.object(startup, "modules", return_value={"shiroha/x.py": b"newer"}):
            self.assertIn("new pictures in Steam", self.install()[1])  # the preview
        self.assertEqual(self.everything(), before)
        code, text = self.update()
        self.assertEqual(code, 0, text)
        self.assertIn("Restart now", text)
        self.assertNotIn("new pictures", self.update()[1])  # it waits already
        self.assertEqual(len(self.record()["games"]), 1)
        changes = steamchanges.SteamChanges(self.steam.root, self.state, self.steam, False)
        self.assertEqual(changes.steps()[-1], "Change the pictures of Shiroha-chan")
        changes.ask()
        self.helper()
        self.assertEqual(self.steam.calls, ["close", "start"])
        self.assert_the_pictures_are_new()

    def test_the_same_version_again(self):
        self.assertEqual(self.ask(1, 1)[0], 0)
        self.assertIn("already installed", self.system.shown[0])
        self.assertEqual(self.record()["games"], [])
        self.assertEqual(self.ask(0, 1)[0], 0)
        self.restart()
        self.assert_the_pictures_are_new()

    def test_pictures_that_the_user_chose_stay(self):
        places = [self.grid / ("%d%s.png" % (self.number, pictures.SLOT[slot].ending)) for slot in app_in_steam.RENEWED]
        others = [place.with_suffix(".jpg") for place in places]
        for change in (lambda: [place.write_bytes(b"chosen") for place in places],
                       lambda: [place.write_bytes(b"chosen") for place in others],
                       lambda: [place.unlink() for place in places]):
            change()
            chosen = self.pictures()
            self.assertNotIn("new pictures", self.update()[1])
            self.restart()
            self.assertEqual((self.pictures(), self.record()["games"]), (chosen, []))
            self.system.enabled = False  # so that it is installed again
            for place in others:
                place.unlink(missing_ok=True)
            for place in places:
                place.write_bytes(self.before[place.name])

    def test_only_the_picture_that_the_user_chose_stays(self):
        for slot in app_in_steam.RENEWED:
            with self.subTest(slot):
                self.setUp()
                place = self.grid / ("%d%s.png" % (self.number, pictures.SLOT[slot].ending))
                place.write_bytes(b"chosen")
                self.assertIn("new pictures", self.update()[1])
                self.restart()
                wanted = self.renewed(*(other for other in app_in_steam.RENEWED if other != slot))
                self.assertEqual(self.pictures(), dict(wanted, **{place.name: b"chosen"}))
                self.assertIsNone(app_in_steam.AppInSteam(self.state).old_pictures())

    def test_a_cover_and_wide_cover_after_a_background_that_waits(self):
        with mock.patch.object(app_in_steam, "RENEWED", ("background",)):  # the version before did only this one
            self.update()
        self.system.enabled = False
        self.assertIn("new pictures", self.update()[1])
        self.assertEqual(len(self.record()["games"]), 1)
        self.restart()
        self.assert_the_pictures_are_new()

    def test_pictures_that_the_user_chooses_while_the_new_ones_wait(self):
        self.update()
        for slot in app_in_steam.RENEWED:
            (self.grid / ("%d%s.png" % (self.number, pictures.SLOT[slot].ending))).write_bytes(b"chosen")
        chosen = self.pictures()
        self.restart()
        self.assertEqual((self.pictures(), self.record()["games"], self.record()["message"]), (chosen, [], ""))
        self.assertIsNone(app_in_steam.AppInSteam(self.state).old_pictures())

    def test_steam_does_not_start_with_it(self):
        self.update()
        self.steam.bad_starts = 1
        steamchanges.SteamChanges(self.steam.root, self.state, self.steam, False).ask()
        self.helper()
        self.assertEqual((self.pictures(), self.steam.file.read_bytes()), (self.before, self.list))

    def test_the_entry_goes_while_the_new_one_waits(self):
        self.update()
        self.steam.memory = self.old
        self.steam._close()
        self.steam._open()
        self.assertEqual(self.ask(0, 0, 1)[0], 0)  # the installer adds it again
        self.assertEqual((self.names(), self.record()["games"]), (["Blue Novel", "Shiroha-chan"], []))

    def test_an_entry_that_still_waits_gets_the_new_pictures(self):
        self.steam.memory = self.old
        self.steam._close()
        self.steam._open()
        with mock.patch.object(app_art, "get", lambda key: b"old"):
            self.ask(0, 1, 1)
        number = self.record()["games"][0]["app_id"]
        self.update()
        self.restart()
        for slot in pictures.SLOTS:
            self.assertEqual((self.grid / ("%d%s.png" % (number, slot.ending))).read_bytes(), app_art.get(slot.key))


# Only its own tests, not those of the class that it takes its pretend Steam from.
for name in [name for name in vars(InSteamTest) if name.startswith("test_")]:
    setattr(NewPicturesTest, name, None)


class PlacesTest(unittest.TestCase):
    def test_everything_is_in_the_home_folder(self):
        home = Path("home/someone")
        self.assertEqual(deck.unit_path(home).as_posix(),
                         "home/someone/.config/systemd/user/shiroha-chan.service")
        self.assertEqual(deck.menu_path(home).as_posix(),
                         "home/someone/.local/share/applications/shiroha-chan.desktop")


if __name__ == "__main__":
    unittest.main()
