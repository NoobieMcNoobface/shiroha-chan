"""Tests for sending a build of the app to another device. Temporary folders only."""

import contextlib
import http.client
import io
import json
import os
import sys
import time
import unittest
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))

from shiroha import __main__ as cli, __version__  # noqa: E402
from shiroha import attention, backend, builds, deck, formats, notes, startup, steam, syncthing  # noqa: E402
from shiroha.linking import LinkError  # noqa: E402
from test_deck import FakeSystem  # noqa: E402
from test_notes import Device, TempTest, sync  # noqa: E402



def version(number):
    return {"shiroha/__init__.py": b'"""About it."""\n\n__version__ = "%s"\n' % number.encode()}


OLD = {"shiroha/__main__.py": b"old", **version("1.9.0")}
NEW = {"shiroha/__main__.py": b"new", "shiroha/more/x.py": b"new too", **version("1.10.0")}


class System(FakeSystem):
    """Also runs the install command of a build, as if that build was running."""

    def __call__(self, arguments, show=False, **surroundings):
        code, text = super().__call__(arguments, show, **surroundings)
        words = [str(a) for a in arguments]
        if code == 0 and "install" in words and words[1].endswith(".pyz"):
            with mock.patch.object(startup, "modules", return_value=packed(Path(words[1]))):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    code = cli.main(words[2:])
                text = output.getvalue()
        return code, text


def packed(path):
    with zipfile.ZipFile(path) as file:
        return {name: file.read(name) for name in file.namelist() if name != "__main__.py"}


class RepositoryTest(unittest.TestCase):
    def test_the_address_is_set(self):
        """Without it, every version that is sent to a Deck gets a warning."""
        self.assertRegex(builds.REPOSITORY, r"^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$")
        readme = (PROJECT / "README.md").read_text("utf-8")
        self.assertIn("https://github.com/%s/releases/latest" % builds.REPOSITORY, readme)


class BuildsTest(TempTest):
    def setUp(self):
        super().setUp()
        self.pc, self.deck = Device(self.base, "pc"), Device(self.base, "deck")
        self.home = self.base / "home"
        self.home.mkdir()
        self.system = System(self.deck.state)
        self.addCleanup(self.system.stop)
        self.now = "win32"
        library = {d.state: steam.Library(self.base, [self.base], d.games, []) for d in (self.pc, self.deck)}
        for patch in (
            mock.patch.object(deck, "_run", self.system),
            mock.patch.object(deck, "WAIT", 0.3),
            mock.patch.object(deck, "has_qt", return_value=True),
            mock.patch.object(deck, "unit_path", lambda home=None: self.home / "unit.service"),
            mock.patch.object(deck, "menu_path", lambda home=None: self.home / "menu.desktop"),
            mock.patch.object(startup, "system", side_effect=lambda: self.now),
            mock.patch.object(startup, "modules", side_effect=lambda: self.files),
            mock.patch.object(syncthing, "connect", side_effect=syncthing.SyncthingError("Off.")),
            mock.patch.object(builds, "REPOSITORY", ""),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        web = mock.patch.object(builds, "_download", side_effect=AssertionError("Nothing may be downloaded here."))
        self.web = web.start()
        self.addCleanup(web.stop)
        self.window = {}
        for device in (self.pc, self.deck):
            self.window[device] = made = backend.Backend(self.base, device.state)
            made.library = library[device.state]
        self.files = OLD
        self.on(self.deck)
        startup.enable(self.deck.state)
        for path in (self.deck.state / "app").iterdir():
            os.utime(path, (time.time() - 600,) * 2)

    def on(self, device):
        self.now = "linux" if device is self.deck else "win32"

    def send(self, files=NEW):
        self.on(self.pc)
        self.files = files
        made = self.window[self.pc]
        change = made.send_build()
        before = self.pc.everything()
        self.assertEqual(self.pc.everything(), before)
        made.do(change)
        self.arrive()

    def arrive(self):
        there = self.deck.vnsaves / notes.NOTES_FOLDER
        for path in there.glob("*.pyz") if there.is_dir() else ():
            path.unlink()
        sync(self.pc, self.deck)
        self.on(self.deck)
        self.files = OLD  # what the window on the Deck runs from

    def waiting(self):
        return attention.updates(self.window[self.deck].settings, self.deck.state)

    def sent(self):
        return sorted((self.pc.vnsaves / notes.NOTES_FOLDER).glob("*.pyz"))

    def unit(self):
        return (self.home / "unit.service").read_text("utf-8")

    def test_send(self):
        pc = self.window[self.pc]
        self.files = NEW
        self.assertEqual(pc.build_sent(), (True, None))
        self.send(OLD)
        self.send()
        path, = self.sent()  # only the last one stays
        self.assertTrue(path.name.startswith(pc.settings.device_id + ".build-"))
        self.assertEqual(packed(path), NEW)
        self.on(self.pc)
        self.files = NEW
        self.assertAlmostEqual(pc.build_sent()[1], time.time(), delta=60)
        self.assertEqual(attention.updates(pc.settings, self.pc.state), [])  # not offered to itself
        pc.preview = True
        with self.assertRaises(LinkError):
            pc.do(pc.send_build())

    def test_the_build_of_another_device_is_left_alone(self):
        self.send()
        mine = self.pc.vnsaves / notes.NOTES_FOLDER / ("0" * 12 + ".build-" + "a" * 64 + ".pyz")
        mine.write_bytes(b"from the Deck")
        self.send(dict(NEW, **{"shiroha/y.py": b"y"}))
        self.assertIn(mine, self.sent())
        self.assertEqual(len(self.sent()), 2)

    def test_update(self):
        self.assertEqual(self.waiting(), [])
        before = notes.signature(self.deck.vnsaves, "x")
        self.send()
        self.assertNotEqual(notes.signature(self.deck.vnsaves, "x"), before)
        item, = self.waiting()
        self.assertRegex(item.text, "^Version 1.10.0, sent from .+ on %s" % formats.full(time.time())[:6])
        made, unit = self.window[self.deck], self.unit()
        change, seen = made.install_build(), self.deck.everything()
        self.assertEqual((self.deck.everything(), self.unit()), (seen, unit))  # only described yet
        self.assertIn("close it", made.do(change))
        app = startup.app_path(self.deck.state, startup.build_id(NEW))
        self.assertEqual(deck.installed_app(), app)
        self.assertEqual(packed(app), NEW)
        self.assertTrue(deck.helper_runs(self.deck.state))
        order = [next(n for n, c in enumerate(self.system.calls) if word in c)
                 for word in ("selftest", "install")]
        self.assertEqual(order, sorted(order))
        self.assertTrue(all(str(self.deck.vnsaves) not in " ".join(c) for c in self.system.calls))
        self.assertEqual(self.waiting(), [])
        with self.assertRaisesRegex(LinkError, "offered any more"):
            made.install_build()

    def test_when_it_is_offered(self):
        self.send(dict(NEW, **version("1.9.0")))  # the same version, as while building the app
        path, = (self.deck.vnsaves / notes.NOTES_FOLDER).glob("*.pyz")
        os.utime(path, (time.time() - 900,) * 2)  # sent before this one was installed
        self.assertEqual(self.waiting(), [])
        os.utime(path)
        self.assertEqual(len(self.waiting()), 1)
        for change in ("win32", "unknown sender", "off"):
            with self.subTest(change):
                if change == "win32":
                    self.on(self.pc)
                elif change == "unknown sender":
                    path = path.rename(path.with_name("0" * 12 + path.name[12:]))
                else:
                    path.rename(path.with_name(self.window[self.pc].settings.device_id + path.name[12:]))
                    self.assertEqual(len(self.waiting()), 1)
                    self.system.enabled = False
                self.assertEqual(self.waiting(), [])
                self.on(self.deck)

    def test_a_newer_version_is_offered_whenever_it_was_sent(self):
        self.send()
        path, = (self.deck.vnsaves / notes.NOTES_FOLDER).glob("*.pyz")
        os.utime(path, (time.time() - 900,) * 2)
        self.assertEqual(len(self.waiting()), 1)

    def test_an_older_version_is_never_offered(self):
        made = self.window[self.deck]
        self.send()
        made.do(made.install_build())
        os.utime(deck.installed_app(), (time.time() - 60,) * 2)
        for older in (OLD, dict(NEW, **version("1.2.0")), dict(NEW, **version("0.99.99"))):
            self.send(older)
            self.assertEqual(self.waiting(), [])
            with self.assertRaisesRegex(LinkError, "offered any more"):
                made.install_build()
        self.assertEqual(deck.installed_app(), startup.app_path(self.deck.state, startup.build_id(NEW)))

    def test_a_newer_version_came_in_between(self):
        made = self.window[self.deck]
        self.send(dict(NEW, **version("1.9.5")))
        change = made.install_build()
        self.files = NEW  # like the installer from GitHub
        startup.enable(self.deck.state)
        with self.assertRaisesRegex(LinkError, "older than the one on this device"):
            made.do(change)
        self.assertEqual(deck.installed_app(), startup.app_path(self.deck.state, startup.build_id(NEW)))

    def test_a_build_without_a_version_is_not_offered(self):
        for odd in ({"shiroha/__main__.py": b"x"}, version("1.10"), version("9.9.9; import os"), version("99999.0.0")):
            self.send(dict({"shiroha/__main__.py": b"x"}, **odd))
            self.assertEqual(self.waiting(), [])

    def test_official_or_not(self):
        self.send()
        made, build = self.window[self.deck], startup.build_id(NEW).encode()

        def error(code):
            return urllib.error.HTTPError("", code, "", {}, None)

        with mock.patch.object(builds, "REPOSITORY", "someone/app"):
            for answer, words, warned in (
                    (build + b"\n", "is the official version 1.10.0", False), (b"0" * 64, "isn’t an official", True),
                    (error(404), "isn’t an official", True), (error(500), "can’t check", True),
                    (OSError(), "can’t check", True), (http.client.IncompleteRead(b""), "can’t check", True),
                    (b"<html>", "can’t check", True), (b"", "can’t check", True)):
                with self.subTest(answer=answer):
                    self.web.side_effect = [answer]
                    change = made.install_build()
                    self.assertIn(words, " ".join(change.notes))
                    self.assertEqual(bool(change.warned), warned)
                    self.assertEqual("sent this version yourself" in " ".join(change.notes), warned)
            self.assertEqual(self.web.call_args.args[0],
                             "https://github.com/someone/app/releases/download/v1.10.0/Shiroha-chan-build.txt")
        self.web.reset_mock()
        change = made.install_build()  # a copy of the app that is not on GitHub
        self.assertIn("can’t check", " ".join(change.notes))
        self.web.assert_not_called()
        made.do(change)  # it can still be installed
        self.assertEqual(deck.installed_app().name, startup.app_path(self.deck.state, build.decode()).name)

    def test_the_pc_offers_to_send_it(self):
        pc = self.window[self.pc]

        def offered():
            self.on(self.pc)
            self.files = NEW
            return attention.to_send(pc.settings)

        def tell(app, system="SteamOS", left=False):
            self.on(self.deck)
            path = notes._note_path(self.pc.vnsaves, self.window[self.deck].settings.device()["id"])
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps({"format": 1, "games": [], "left": left, "device": {
                "name": "Deck", "system": system, "app": app}}), "utf-8")

        with mock.patch.object(builds, "__version__", "1.10.0"):
            self.assertEqual(offered(), [])  # there is no other device
            for app, expected in (("1.9.0", 1), ("1.10.0", 0), ("1.11.0", 0), ("", 0), ("x", 0), (7, 0), (None, 0)):
                with self.subTest(app=app):
                    tell(app)
                    self.assertEqual(len(offered()), expected)
            tell("1.9.0", "Windows")
            self.assertEqual(offered(), [])
            tell("1.9.0", left=True)
            self.assertEqual(offered(), [])
            tell("1.9.0")
            item, = offered()
            self.assertIn("to Deck", item.game)
            self.assertIn(attention.SEND, [item.kind for item in pc.overview().waiting])
            self.on(self.deck)
            self.assertEqual(attention.to_send(self.window[self.deck].settings), [])
            offered()
            with mock.patch.object(backend, "__version__", "1.10.0"):
                pc.dont_send_build()
            self.assertEqual(offered(), [])
            with mock.patch.object(builds, "__version__", "1.11.0"):
                self.assertEqual(len(offered()), 1)  # the next version is offered again
            pc.settings.not_sending = ""
            pc.do(pc.send_build())
            self.assertEqual(offered(), [])  # it is on its way

    def test_the_note_tells_the_version(self):
        note = notes.make_note({"id": "0" * 12, "name": "PC"}, [], [])
        self.assertEqual(note["device"]["app"], __version__)
        self.assertRegex(__version__, "^%s$" % notes._APP.pattern)
        real = {"shiroha/__init__.py": (PROJECT / "shiroha/__init__.py").read_bytes()}
        self.assertEqual(builds._version_in(real["shiroha/__init__.py"]), __version__)

    def test_damaged_files(self):
        self.send()
        path, = (self.deck.vnsaves / notes.NOTES_FOLDER).glob("*.pyz")
        whole, unit, made = path.read_bytes(), self.unit(), self.window[self.deck]

        def pack(files, start=startup.START):
            with zipfile.ZipFile(path, "w") as file:
                for name, content in dict(files, **{"__main__.py": start}).items():
                    file.writestr(name, content)

        def big():
            with mock.patch.object(builds, "LARGEST", 10):
                made.do(made.install_build())

        for damage in (lambda: path.write_bytes(b""), lambda: path.write_bytes(whole[:-30]),
                       lambda: path.write_bytes(whole[:45] + bytes([whole[45] ^ 1]) + whole[46:]),
                       lambda: pack(OLD), lambda: pack(NEW, b"import os"),
                       lambda: pack(dict(NEW, **{"extra.py": b"x"})),
                       lambda: pack(dict(NEW, **{"shiroha/../../x.py": b"x"})), path.unlink, big):
            path.write_bytes(whole)
            self.system.calls.clear()
            with self.assertRaises(LinkError) as caught:
                change = made.install_build()
                damage()
                made.do(change)
            self.assertIn("didn’t arrive completely", str(caught.exception))
            self.assertEqual(self.system.changes(), [])  # nothing of it was started
            self.assertEqual(self.unit(), unit)
        path.write_bytes(whole)
        made.do(made.install_build())

    def test_failures_keep_the_old_build(self):
        unit, menu = self.unit(), (self.home / "menu.desktop").read_text("utf-8")
        self.send()
        new = startup.app_path(self.deck.state, startup.build_id(NEW)).name
        made = self.window[self.deck]
        for fail in ("selftest", "install --apply", "show-environment", "helper"):
            with self.subTest(fail):
                self.system.fail = "" if fail == "helper" else fail
                real = deck.enable

                def enable(app, *more, **others):
                    self.system.starts = app.name != new  # the new helper does not start
                    return real(app, *more, **others)

                with mock.patch.object(deck, "enable", enable if fail == "helper" else real):
                    with self.assertRaisesRegex(LinkError, "from before is still in use"):
                        made.do(made.install_build())
                self.system.fail, self.system.starts = "", True
                self.assertEqual(self.unit(), unit)
                self.assertEqual((self.home / "menu.desktop").read_text("utf-8"), menu)
                self.assertTrue(deck.helper_runs(self.deck.state))
                self.assertEqual(len(self.waiting()), 1)  # it can be tried again
        made.do(made.install_build())
        self.assertEqual(deck.installed_app().name, new)

    def test_status_shows_it(self):
        self.send()
        code, text = self.deck.run("status")
        self.assertIn("New version of Shiroha-chan", text)
        self.assertIn("Run: window", text)


if __name__ == "__main__":
    unittest.main()
