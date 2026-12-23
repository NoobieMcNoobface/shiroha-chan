"""Tests for the command that sets up an always-on device, against a pretend Syncthing and a pretend Linux."""

import ast
import contextlib
import hashlib
import io
import json
import os
import shlex
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tools"))

from pretend_syncthing import Network, PretendSyncthing, made_up_id  # noqa: E402
from shiroha import always_on, always_on_script as script, syncthing  # noqa: E402

script.TEXTS.update(always_on.texts())
PC, DECK = (made_up_id("PC"), "PC"), (made_up_id("Deck"), "Steam Deck")


class CommandTest(unittest.TestCase):
    def test_a_shell_gives_every_word_to_the_script_as_it_is(self):
        names = ["Steam Deck", "it's; rm -rf ~", '"$(reboot)" `x` \\', "青い\nPC", "-", "a=b", "!!"]
        devices = [(made_up_id(name), name) for name in names]
        words = shlex.split(always_on.command(devices, "vnsaves", False, False))
        self.assertEqual(words[:2], ["python3", "-c"])
        self.assertEqual(words[3:], ["%s=%s" % (key, name.replace("\n", "")) for key, name in devices]
                         + ["--no-old-versions", "--saves-id", "vnsaves"])

    def test_command_is_one_line_with_the_whole_script(self):
        command = always_on.command([PC, DECK], syncthing.FOLDER_ID)
        self.assertTrue(command.isascii() and "\n" not in command)
        self.assertLess(len(command), 8000)
        self.assertEqual(shlex.split(command)[3:], ["%s=%s" % PC, "%s=%s" % DECK, "--games"])
        told, output = mock.Mock(argv=shlex.split(command)[2:] + ["--help"]), io.StringIO()
        with mock.patch.object(sys, "argv", ["-c", "--help"]), contextlib.redirect_stdout(output), \
                self.assertRaises(SystemExit) as ended:
            exec(told.argv[0], {"__name__": "__main__"})
        self.assertEqual(ended.exception.code, 0)
        self.assertIn("Set up this device for Shiroha-chan", output.getvalue())

    def test_older_python(self):
        for text in (always_on.script(), Path(script.__file__).read_text(encoding="utf-8")):
            ast.parse(text, feature_version=(3, 7))

    def test_same_room_for_saves_as_the_app(self):
        for size in (16e9, 64e9, 512e9, 4e12):
            self.assertEqual(script.room(size), syncthing.room(size))

    def test_same_ids_and_versioning_as_the_app(self):
        self.assertEqual(script.versioning(True), syncthing._versioning(True))
        self.assertEqual(script.versioning(False), syncthing._versioning(False))
        text = Path(script.__file__).read_text(encoding="utf-8")
        for word in (syncthing.FOLDER_ID, syncthing.LABEL, syncthing.TRANSFER_ID, syncthing.TRANSFER_LABEL):
            self.assertIn('"%s"' % word, text)


class Here(unittest.TestCase):
    """A made-up home folder, and no way to the real system or the internet."""

    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.home = Path(os.path.realpath(made.name))
        for patch in (mock.patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home)),
                      mock.patch.object(script, "run", side_effect=AssertionError("The real system was asked.")),
                      mock.patch.object(script, "get", side_effect=AssertionError("The internet was asked.")),
                      mock.patch.object(script.shutil, "which", return_value=None),
                      mock.patch.object(script.shutil, "disk_usage", return_value=mock.Mock(free=25e9, total=512e9))):
            patch.start()
            self.addCleanup(patch.stop)

    def files(self):
        return sorted(p.relative_to(self.home).as_posix() for p in self.home.rglob("*"))


class SetUpTest(Here):
    def setUp(self):
        super().setUp()
        self.pi = PretendSyncthing("raspberrypi", Network())
        client = mock.Mock(call=lambda path, *more: self.pi.call("/rest/" + path, *more))
        patch = mock.patch.object(script, "connect", return_value=(client, self.pi.id))
        self.connect = patch.start()
        self.addCleanup(patch.stop)

    def command(self, *more, devices=(PC, DECK)):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = script.main(["%s=%s" % device for device in devices] + list(more))
        return code, output.getvalue()

    def folders(self):
        return {f["id"]: f for f in self.pi.settings["folders"]}

    def test_new_device(self):
        self.pi.settings["defaults"]["device"].update(autoAcceptFolders=True, introducer=True)
        code, text = self.command("--games")
        self.assertEqual(code, 0, text)
        self.assertIn(self.pi.id[:15], text)
        self.assertIn("on PC and Steam Deck", text)
        self.assertEqual({d["deviceID"]: (d["name"], d["autoAcceptFolders"], d["introducer"])
                          for d in self.pi.settings["devices"][1:]},
                         {PC[0]: ("PC", False, False), DECK[0]: ("Steam Deck", False, False)})
        saves, games = (self.folders()[key] for key in (syncthing.FOLDER_ID, syncthing.TRANSFER_ID))
        for folder in (saves, games):
            self.assertEqual({d["deviceID"] for d in folder["devices"]}, {self.pi.id, PC[0], DECK[0]})
            self.assertTrue(Path(folder["path"]).is_dir())
        self.assertEqual((saves["maxConflicts"], saves["versioning"]["type"]), (-1, "staggered"))
        self.assertEqual((games["minDiskFree"], games["versioning"]["type"]), ({"value": 9, "unit": "GB"}, ""))
        self.pi.requests.clear()
        self.assertEqual(self.command("--games")[0], 0)  # again
        self.assertEqual(self.pi.writes(), [])

    def test_preview(self):
        code, text = self.command("--games", "--preview")
        self.assertEqual((code, self.pi.writes(), self.files()), (0, [], []))
        self.assertIn("nothing was changed", text)

    def test_choices(self):
        self.command("--no-old-versions", "--saves-id", "vnsaves")
        self.assertEqual(list(self.folders()), ["vnsaves"])
        self.assertEqual(self.folders()["vnsaves"]["versioning"]["type"], "")

    def test_a_folder_that_is_there_stays_and_only_gets_the_new_device(self):
        self.command(devices=(PC,))
        self.pi.settings["folders"].append({"id": "photos", "path": "x", "devices": []})
        place = self.folders()[syncthing.FOLDER_ID]["path"]
        (Path(place) / "1.sav").write_bytes(b"one")
        code, text = self.command("--in", str(self.home.parent))
        self.assertEqual(code, 0, text)
        self.assertEqual(self.folders()[syncthing.FOLDER_ID]["path"], place)
        self.assertEqual(len(self.folders()[syncthing.FOLDER_ID]["devices"]), 3)
        self.assertEqual(self.folders()["photos"], {"id": "photos", "path": "x", "devices": []})

    def test_files_in_the_way(self):
        there = self.home / "Shiroha-chan saves"
        there.mkdir()
        (there / "1.sav").write_bytes(b"one")
        code, text = self.command()
        self.assertEqual((code, self.pi.writes()), (1, []))
        self.assertIn("There are files in", text)

    def test_the_command_can_name_this_device_itself(self):
        """Made again on the PC, once this device is on its list."""
        own = (self.pi.id, "raspberrypi")
        self.assertEqual(self.command(devices=(PC, own))[0], 0)
        self.assertEqual(len(self.pi.settings["devices"]), 2)
        self.assertEqual(self.command(devices=(own,))[0], 1)

    def test_another_folder_changes(self):
        self.pi.settings["folders"].append({"id": "photos", "path": "x", "devices": []})
        self.pi.meddle = lambda settings: settings["folders"][0].update(path="y")
        code, text = self.command()
        self.assertEqual(code, 1)
        self.assertIn("Another folder", text)

    def test_little_room(self):
        script.shutil.disk_usage.return_value.free = 4e9
        self.assertIn("Only 4 GB is free", self.command("--games", "--preview")[1])


class InstallTest(Here):
    def setUp(self):
        super().setUp()
        self.ran, self.answers = [], {"cat": "No files found"}
        script.run.side_effect = lambda *words: (self.ran.append(" ".join(words)), next(
            (text for word, text in self.answers.items() if word in words), ""))[1]
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w:gz") as made:
            for name, data in (("etc/linux/syncthing", b"no"), ("syncthing", b"the program"), ("LICENSE", b"no")):
                entry = tarfile.TarInfo("syncthing-linux-arm64-v9.9.9/" + name)
                entry.size = len(data)
                made.addfile(entry, io.BytesIO(data))
        self.packed = packed.getvalue()
        self.release = {"tag_name": "v9.9.9", "assets": [{
            "name": "syncthing-linux-arm64-v9.9.9.tar.gz", "browser_download_url": "the file",
            "digest": "sha256:" + hashlib.sha256(self.packed).hexdigest()}]}
        script.get.side_effect = lambda address: {
            script.RELEASE: json.dumps(self.release).encode(), "the file": self.packed}[address]
        patch = mock.patch.object(script.platform, "machine", return_value="aarch64")
        patch.start()
        self.addCleanup(patch.stop)
        self.program = self.home / ".local/bin/syncthing"
        self.unit = self.home / ".config/systemd/user/syncthing.service"

    def start(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            script.start()
        return output.getvalue()

    def test_install(self):
        self.assertNotIn("NOTE", self.start())
        self.assertEqual(self.program.read_bytes(), b"the program")
        self.assertIn('ExecStart="%s" serve' % script.home(".local/bin/syncthing"), self.unit.read_text())
        self.assertEqual(self.ran[-3:], ["systemctl --user daemon-reload",
                                         "systemctl --user enable --now syncthing.service", "loginctl enable-linger"])

    def test_damaged_or_unknown_download(self):
        for change in ({"digest": "sha256:" + "0" * 64}, {"digest": None}, {"name": "other"}):
            with self.subTest(change), mock.patch.dict(self.release["assets"][0], change), \
                    self.assertRaises(script.Problem):
                self.start()
            self.assertFalse(self.program.exists())
            self.assertFalse(self.unit.exists())

    def test_a_syncthing_from_a_package_is_only_started(self):
        script.shutil.which.return_value = "/usr/bin/syncthing"
        self.answers.clear()
        self.start()
        self.assertEqual(self.files(), [])
        self.assertIn("systemctl --user enable --now syncthing.service", self.ran)

    def test_no_systemd(self):
        self.answers["show-environment"] = "Failed to connect to bus"
        with self.assertRaisesRegex(script.Problem, "app store of a NAS"):
            self.start()
        self.assertEqual(self.files(), [])

    def test_not_kept_running_after_logout(self):
        self.answers["enable-linger"] = "Access denied"
        self.assertIn("sudo loginctl enable-linger", self.start())


if __name__ == "__main__":
    unittest.main()
