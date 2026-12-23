"""Tests for tools/deck_check.py, using a mock Deck in a temporary folder."""

import contextlib
import hashlib
import http.server
import importlib.util
import io
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "deck_check.py"
SECRET = "SECRET-do-not-print"
FORBIDDEN = ("config.vdf", "localconfig.vdf", "config.xml", "cmdline", "environ", "save.dat")
CHANGE_EVENTS = ("os.mkdir", "os.remove", "os.rename", "os.rmdir", "os.link", "os.symlink",
                 "os.chmod", "os.chown", "os.truncate", "os.utime", "shutil.", "tempfile.")

events = []
recording = False


def audit(event, args):
    if recording and (event == "open" or event.startswith(CHANGE_EVENTS)):
        events.append((event, args))


sys.addaudithook(audit)


def load_script():
    spec = importlib.util.spec_from_file_location("deck_check", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def snapshot(root):
    return {
        str(p.relative_to(root)): (p.stat().st_mtime_ns,
                                   hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "")
        for p in root.rglob("*")
    }


class FakeSyncthing(http.server.BaseHTTPRequestHandler):
    requests = []

    def do_GET(self):
        FakeSyncthing.requests.append((self.path, dict(self.headers)))
        self.send_response(200)
        self.send_header("X-Syncthing-Version", "v2.2.0")
        self.send_header("X-Syncthing-ID", SECRET)
        self.end_headers()
        self.wfile.write(b'{"status": "OK"}')

    def log_message(self, *args):
        pass


class DeckCheckTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(os.path.realpath(temp.name))
        self.home = self.root / "home" / "someone"
        self.steam = self.home / ".local/share/Steam"
        self.card = self.root / "card"
        self.build_mock_deck()

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeSyncthing)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        FakeSyncthing.requests.clear()

        self.check = load_script()
        self.check.HOME = self.home
        self.check.PROC = self.root / "proc"
        self.check.OS_RELEASE = self.root / "os-release"
        self.check.MEDIA = self.root / "media"
        self.check.SYSTEM_COMPAT_TOOLS = self.root / "system-tools"
        self.check.SYNCTHING_GUI_PORT = self.server.server_port
        self.commands = []
        self.check.run = self.fake_run

    def build_mock_deck(self):
        card = str(self.card).replace("\\", "\\\\")
        write(self.root / "os-release", 'NAME="SteamOS"\nVERSION_ID="9.9"\nBUILD_ID=20260101.1\n')
        write(self.steam / "steamapps/libraryfolders.vdf",
              '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t\t"label"\t\t""\n'
              '\t\t"contentid"\t\t"%s"\n\t\t"apps"\n\t\t{\n\t\t\t"315810"\t\t"1"\n\t\t}\n\t}\n}\n'
              % (card, SECRET))
        write(self.steam / "steamapps/common/Proton 9.0/version", "1700000000 proton-9.0-4\n")
        write(self.steam / "steamapps/common/Some Game/save.dat", SECRET)
        write(self.steam / "compatibilitytools.d/GE-Proton10-1/version", "1700000001 GE-Proton10-1\n")
        write(self.steam / "compatibilitytools.d/Broken/readme.txt", "no version file")
        write(self.steam / "config/config.vdf", SECRET)
        write(self.steam / "userdata/123/config/localconfig.vdf", SECRET)
        write(self.home / ".local/state/syncthing/config.xml", "<apikey>%s</apikey>" % SECRET)
        write(self.card / "steamapps/common/Proton - Experimental/version", "1 experimental-9.0\n")
        write(self.root / "proc/42/comm", "syncthing\n")
        write(self.root / "proc/42/cmdline", "syncthing --gui-apikey=" + SECRET)
        write(self.root / "proc/42/environ", "STGUIAPIKEY=" + SECRET)
        write(self.root / "proc/42/cgroup",
              "0::/user.slice/user@1000.service/app.slice/syncthing.service\n")
        write(self.root / "proc/7/comm", "bash\n")

    def fake_run(self, *command):
        self.commands.append(command)
        if command[0] == "locale":
            return "C\nC.utf8\nPOSIX\nen_US.utf8"
        if "list-unit-files" in command:
            return "syncthing.service enabled enabled" if "--user" in command else ""
        if "show" in command:
            return "ActiveState=active\nUnitFileState=enabled\nFragmentPath=/usr/lib/syncthing.service"
        if command[0] == "loginctl":
            return "no"
        if command[-1] == "-p":
            return "\n".join("\t%s (libc6,x86-64) => /usr/lib/x" % n for n in self.check.QT_LIBRARIES)
        return None

    def report(self):
        global recording
        output = io.StringIO()
        events.clear()
        with mock.patch.dict(os.environ, {"DISPLAY": ":0"}):
            recording = True
            try:
                with contextlib.redirect_stdout(output):
                    self.check.main()
            finally:
                recording = False
        return output.getvalue()

    def test_reports_everything_asked_for(self):
        text = self.report()
        for expected in ("SteamOS", "9.9", "Proton 9.0", "proton-9.0-4", "GE-Proton10-1",
                         "experimental-9.0", "en_US.utf8", "not installed", "syncthing.service",
                         "v2.2.0", "API answers", "yes, http", "GB free", str(self.card),
                         "Can a Qt window run?"):
            self.assertIn(expected, text)
        self.assertNotIn("CHECK FAILED", text)

    def test_changes_nothing(self):
        before = snapshot(self.root)
        self.report()
        self.assertEqual(before, snapshot(self.root))
        for event, args in events:
            self.assertEqual(event, "open", "unexpected change: %s %s" % (event, args))
            mode, flags = args[1], args[2] or 0
            self.assertFalse(mode and set(str(mode)) & set("wax+"), args)
            self.assertFalse(flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT), args)

    def test_prints_and_opens_no_secrets(self):
        text = self.report()
        self.assertNotIn(SECRET, text)
        opened = [os.path.basename(str(args[0])) for event, args in events if event == "open"]
        self.assertIn("libraryfolders.vdf", opened)  # proves that opens are recorded
        for name in FORBIDDEN:
            self.assertNotIn(name, opened)

    def test_api_check_uses_only_the_public_address(self):
        self.report()
        self.assertTrue(FakeSyncthing.requests)
        for path, headers in FakeSyncthing.requests:
            self.assertEqual(path, "/rest/noauth/health")
            self.assertNotIn("x-api-key", {name.lower() for name in headers})

    def test_hides_the_user_name(self):
        text = self.report()
        self.assertNotIn("someone", text)
        self.assertEqual(self.check.redact("/run/media/someone/card"), "/run/media/<user>/card")

    def test_survives_an_empty_machine(self):
        empty = self.root / "empty"
        empty.mkdir()
        self.server.shutdown()
        self.server.server_close()
        self.check.HOME = empty
        self.check.PROC = empty / "proc"
        self.check.OS_RELEASE = empty / "os-release"
        self.check.run = lambda *command: None
        text = self.report()
        self.assertNotIn("CHECK FAILED", text)
        for expected in ("not found", "none found", "could not list"):
            self.assertIn(expected, text)

    def test_one_failed_check_does_not_stop_the_rest(self):
        self.check.SECTIONS = (("Bad", lambda: 1 / 0),) + self.check.SECTIONS
        text = self.report()
        self.assertIn("ZeroDivisionError", text)
        self.assertIn("End of check", text)

    def test_every_command_only_reports(self):
        self.report()
        allowed = {"locale", "ldconfig", "ss", "systemctl", "loginctl", "flatpak", sys.executable}
        for command in self.commands:
            self.assertIn(command[0], allowed)
            if command[0] == "systemctl":
                self.assertTrue({"list-unit-files", "show"} & set(command), command)


if __name__ == "__main__":
    unittest.main()
