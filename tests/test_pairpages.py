"""Tests for the pages that pair two devices. They press the buttons, against pretend Syncthings."""

import shlex
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / "tests"))
sys.path.insert(0, str(PROJECT / "tools"))

from test_window import LinkError, QtCore, QtGui, QtWidgets, WindowCase, backend, syncthing, window  # noqa: E402
from pretend_syncthing import Network, PretendSyncthing  # noqa: E402


class PairPagesTest(WindowCase):
    """The window is the Deck's. The PC is only a pretend Syncthing."""

    def setUp(self):
        super().setUp()
        self.network = Network()
        self.deck = PretendSyncthing("steamdeck", self.network)
        self.pc = PretendSyncthing("PC", self.network)
        syncthing.connect.side_effect = lambda: self.deck

    def text(self):
        return super().text().replace("<b>", "").replace("</b>", "")

    def pc_adds(self):
        backend.pairing.add(self.pc, backend.pairing.plan(self.pc, self.deck.id))

    def follow(self):
        self.window.looked = 0
        self.window.follow()
        self.settle()

    def words(self):
        self.press("Copy the command")
        return shlex.split(QtWidgets.QApplication.clipboard().text())[3:]

    def test_always_on_device(self):
        """The command follows what is chosen, and the request then shows up."""
        QtWidgets.QApplication.clipboard().setText("")
        self.pc_adds()
        self.deck_shares()
        self.open()
        self.press("Devices", "Add a device", "Add an always-on device")
        deck, pc = "%s=steamdeck" % self.deck.id, "%s=PC" % self.pc.id
        before = len(self.deck.writes())
        self.assertEqual(self.words(), [deck, pc, "--games"])
        self.press("Connect it to PC too, Yes", "Keep old versions of saves there, Yes",
                   "Carry the games that you send, Yes")
        self.assertEqual(self.words(), [deck, "--no-old-versions"])
        self.assertEqual(len(self.deck.writes()), before)  # only a command was made
        pi = PretendSyncthing("raspberrypi", self.network)
        backend.pairing.add(pi, backend.pairing.plan(pi, self.deck.id))
        self.follow()
        self.assertIn("These devices want to connect\nraspberrypi\n" + pi.id, self.text())
        self.press("Add", "The IDs are the same")
        self.assertIn("raspberrypi and this device have added each other.", self.text())

    def deck_shares(self):
        backend.pairing.add(self.deck, backend.pairing.plan(self.deck, self.pc.id))
        self.deck.settings["folders"].append({
            "id": syncthing.FOLDER_ID, "label": "", "path": str(self.device.vnsaves), "versioning": {"type": ""},
            "devices": [{"deviceID": self.deck.id}, {"deviceID": self.pc.id}]})

    def test_pair_from_the_list(self):
        self.open()
        self.press("Devices", "Add a device")
        self.assertIn("This device\n" + self.deck.id, self.text())
        self.assertIn("Devices nearby\n" + self.pc.id, self.text())
        self.press("Choose")
        self.assertIn("Does the other device show the same ID?\n" + self.pc.id, self.text())
        self.assertIn("The other device gets nothing yet", self.text())
        self.assertEqual(self.deck.writes(), [])  # only looked at so far
        self.press("The IDs are the same")
        self.assertIn("add this device. The request can take a minute", self.text())
        self.assertEqual(self.deck.writes(), [("POST", "/rest/config/devices")])
        self.assertEqual(self.pc.writes(), [])
        self.press("Later")
        self.assertIn("Add a device", self.buttons())

    def test_the_ids_are_different(self):
        self.open()
        self.press("Devices", "Add a device", "Choose", "The IDs are different")
        self.assertIn("This is a different device\nDon’t add this device.", self.text())
        self.assertEqual(self.deck.writes(), [])
        self.press("Back")
        self.assertIn("Devices nearby\n" + self.pc.id, self.text())

    def test_a_request_shows_up_by_itself(self):
        self.pc.visible = False
        self.open()
        self.press("Devices", "Add a device")
        self.assertIn("Looking for devices", self.text())
        self.pc_adds()
        self.follow()
        self.assertIn("These devices want to connect\nPC\n" + self.pc.id, self.text())
        self.press("Not now")
        self.assertIn("want to connect", self.text())  # it asked again at once
        self.press("Add", "The IDs are the same")
        self.assertIn("PC and this device have added each other. PC gets nothing yet.", self.text())
        self.assertIn(self.pc.id, self.deck.known())

    def test_ignore(self):
        self.pc_adds()
        self.open()
        self.press("Devices", "Add a device", "Ignore", "Cancel")
        self.assertEqual(self.deck.writes(), [])
        self.press("Ignore", "Ignore it")
        self.assertIn("aren’t shown any more", self.text())
        self.assertEqual(backend.pairing.around(self.deck).requests, ())

    def test_type_the_id(self):
        self.pc.visible = False
        self.open()
        self.press("Devices", "Add a device", "Type or paste its ID", "Continue")
        self.assertIn("Type or paste the ID of the other device first.", self.text())
        line, = self.window.page.findChildren(QtWidgets.QLineEdit)
        line.setText(self.pc.id[:-1])
        self.press("Continue")
        self.assertIn("55 letters", self.text())
        line = self.window.page.findChildren(QtWidgets.QLineEdit)[-1]
        self.assertEqual(line.text(), self.pc.id[:-1])  # it can be corrected
        line.setText(self.deck.id)
        self.press("Continue")
        self.assertIn("the ID of this device itself", self.text())
        self.press("Got it", "Type or paste its ID")
        self.window.page.findChildren(QtWidgets.QLineEdit)[-1].setText(self.pc.id.lower())
        self.press("Continue", "The IDs are the same")
        self.assertIn(self.pc.id, self.deck.known())

    def test_nothing_is_found_for_a_while(self):
        self.pc.visible = False
        self.open()
        self.press("Devices", "Add a device")
        with mock.patch.object(window.pairpages, "LOOKS", 1):
            self.follow()
            self.assertNotIn("VPN", self.text())
            self.follow()
            self.assertIn("VPN", self.text())
            self.pc.visible = True
            self.follow()
        self.assertNotIn("VPN", self.text())
        self.assertIn(self.pc.id, self.text())

    def test_preview_changes_nothing(self):
        self.pc_adds()
        self.open(preview=True)
        self.press("Devices", "Add a device")
        self.assertFalse(self.buttons()["Not now"].isEnabled())
        self.press("Ignore")
        self.assertFalse(self.buttons()["Ignore it (not in preview)"].isEnabled())
        self.press("Cancel", "Add")
        self.assertFalse(self.buttons()["The IDs are the same (not in preview)"].isEnabled())
        with self.assertRaises(LinkError):
            self.window.backend.dismiss_device(backend.pairing.Request(self.pc.id))
        self.assertEqual(self.deck.writes(), [])

    def test_syncthing_is_off(self):
        self.deck.running = False
        self.open()
        self.press("Devices")
        self.assertIn("Is it running?", self.text())

    def test_a_name_can_hold_no_markup(self):
        self.pc.name = "<b>PC</b><img src=x>"
        self.pc_adds()
        self.open()
        self.press("Devices", "Add a device")
        shown = [l for l in self.window.page.findChildren(QtWidgets.QLabel) if "<img src=x>" in l.text().replace("\u200b", "")]
        self.assertEqual([l.textFormat() for l in shown], [QtCore.Qt.PlainText])

    def qr(self):
        """A picture that stands for the code."""
        picture = QtGui.QPixmap(328, 328)
        picture.fill(QtCore.Qt.white)
        data = QtCore.QBuffer()
        data.open(QtCore.QIODevice.WriteOnly)
        picture.save(data, "PNG")
        return bytes(data.data())

    def pictures(self):
        return [l.pixmap().width() for l in self.window.page.findChildren(QtWidgets.QLabel) if not l.pixmap().isNull()]

    def test_a_phone_scans_the_code(self):
        self.deck.picture, phone = self.qr(), PretendSyncthing("SM-S921B", self.network)  # no name says "phone"
        self.open()
        self.press("Devices", "Add a device", "Add a phone")
        self.assertEqual(self.pictures(), [328])
        self.assertIn("scan this code", self.text())
        self.assertIn("only syncs while its Syncthing app is open", self.text())
        self.assertIn("Waiting for the phone", self.text())
        backend.pairing.add(phone, backend.pairing.plan(phone, self.deck.id))
        self.follow()
        self.assertIn("SM-S921B", self.text())
        self.assertEqual(self.pictures(), [328])
        self.press("Add", "The IDs are the same")
        self.assertIn("have added each other", self.text())
        self.press("Choose what it gets")
        self.assertEqual(sorted(n for n in self.buttons() if n.startswith("It gets them")),
                         ["It gets them, No", "It gets them, Yes"])  # no games
        with mock.patch.object(self.window.backend, "suggested_place", return_value=self.base / "new saves"):
            self.press("Cancel")
            self.window.choose_gets(phone.id)
            self.settle()
        self.press("Continue")
        self.assertIn("An iPhone or iPad only syncs", self.text())
        self.press("Save the changes")
        self.assertIn("Now accept it in the Syncthing app on the phone.", self.text())
        self.assertTrue(self.deck.shares("shiroha-chan-saves", phone))
        self.assertFalse(self.deck.shares("shiroha-chan-transfer", phone))

    def test_no_code(self):
        for wrong in (b"", b"<html>not a picture</html>", b"\x89PNG\r\n\x1a\nbroken"):
            self.deck.picture = wrong
            self.open()
            self.press("Devices", "Add a device", "Add a phone")
            self.assertEqual(self.pictures(), [])
            self.assertIn("type or paste this ID", self.text())
            self.assertIn(self.deck.id, self.text())


class GetsTest(WindowCase):
    """The PC shares its folders, and the Deck agrees. Each has a window of its own."""

    def setUp(self):
        super().setUp()
        network = Network()
        self.members = {name: PretendSyncthing(name, network) for name in ("PC", "steamdeck")}
        self.windows = {}
        for name, member in self.members.items():
            work = backend.Backend(self.base, self.base / name / "state", connect=lambda member=member: member)
            work.suggested_place = lambda name=name: self.base / name / "Shiroha-chan saves"
            self.window = self.windows[name] = window.Window(work)
            self.addCleanup(self.window.close)
            self.window.show()
            self.settle()

    def on(self, name):
        self.window = self.windows[name]

    def pair(self):
        for here, there in (("PC", "steamdeck"), ("steamdeck", "PC")):
            backend.pairing.add(self.members[here], backend.pairing.plan(self.members[here], self.members[there].id))

    def folders(self, name):
        return {f["id"]: f for f in self.members[name].settings["folders"]}

    def shared(self, name, other):
        return sorted(f for f in self.folders(name) if self.members[name].shares(f, self.members[other]))

    def test_from_nothing_to_sharing_both(self):
        self.on("PC")
        self.press("Devices", "Add a device", "Choose", "The IDs are the same", "Choose what it gets")
        self.assertIn("Choose what New device (", self.text())  # it has no name before it answers
        self.press("Continue")
        self.assertIn("Shiroha-chan saves: Create the folder ", self.text())
        self.assertIn("Shiroha-chan transfer: Create the folder ", self.text())
        self.assertEqual(self.folders("PC"), {})
        self.press("Save the changes")
        self.assertIn("Shiroha-chan saves and Shiroha-chan transfer are ready. Now open Shiroha-chan on", self.text())
        self.assertEqual(self.shared("PC", "steamdeck"), ["shiroha-chan-saves", "shiroha-chan-transfer"])
        self.assertEqual(self.folders("steamdeck"), {})  # nothing happens there by itself

        self.on("steamdeck")
        self.press("Devices", "Add a device", "Add", "The IDs are the same", "Later")
        self.assertIn("PC wants to sync its saves with this device, and to exchange games", self.text())
        self.press("Look at it")
        self.assertEqual(self.text().count("It offers them to this device already."), 2)
        self.press("Continue", "Save the changes")
        self.assertIn("Both devices use them now.", self.text())
        self.press("Got it", "Devices")
        self.assertNotIn("wants to sync its saves", self.text())
        self.assertIn("Connected now.\nHas all saves.", self.text())
        self.assertNotIn("Choose what it gets", self.buttons())
        self.assertEqual(self.shared("steamdeck", "PC"), ["shiroha-chan-saves", "shiroha-chan-transfer"])
        for name in self.members:
            saves, games = self.folders(name)["shiroha-chan-saves"], self.folders(name)["shiroha-chan-transfer"]
            self.assertEqual((saves["versioning"]["type"], games["versioning"]["type"]), ("staggered", ""))
            self.assertEqual(saves["maxConflicts"], -1)
            self.assertTrue(Path(saves["path"]).is_relative_to(self.base / name))
            self.assertEqual(Path(games["path"]).parent, Path(saves["path"]).parent)
            self.assertTrue(self.windows[name].backend.settings.vnsaves.is_dir())

    def test_only_the_saves_and_the_games_later(self):
        self.pair()
        self.on("PC")
        self.press("Devices")
        self.assertIn("steamdeck\nGets nothing yet.", self.text())
        self.press("Choose what it gets")
        both = [b for b in self.window.page.findChildren(QtWidgets.QPushButton)
                if b.accessibleName() == "It gets them, Yes"]
        both[1].click()
        self.settle()
        self.assertNotIn("Where games wait", self.text())
        self.press("Keep old versions of saves here, so you can restore them, Yes", "Continue", "Save the changes",
                   "Got it")
        self.assertEqual(self.shared("PC", "steamdeck"), ["shiroha-chan-saves"])
        self.assertEqual(self.folders("PC")["shiroha-chan-saves"]["versioning"]["type"], "")
        before = self.folders("PC")["shiroha-chan-saves"].copy()
        self.press("Choose what it gets")
        self.assertIn("It gets them already.", self.text())
        self.press("Continue", "Save the changes")
        self.assertEqual(self.shared("PC", "steamdeck"), ["shiroha-chan-saves", "shiroha-chan-transfer"])
        self.assertEqual(self.folders("PC")["shiroha-chan-saves"], before)

    def test_an_offer_shows_up_by_itself(self):
        self.pair()
        self.on("steamdeck")
        self.press("Devices")
        self.assertNotIn("wants to sync its saves", self.text())
        pc = self.windows["PC"].backend
        pc.do(pc.share(self.members["steamdeck"].id, True, False, pc.suggested_place()))
        self.window.looked = 0
        self.window.follow()
        self.settle()
        self.assertIn("PC wants to sync its saves with this device", self.text())
        self.assertEqual(self.folders("steamdeck"), {})

    def test_two_devices_with_the_same_name(self):
        self.pair()
        third = PretendSyncthing("third", self.members["PC"].network)
        third.name = "steamdeck"
        backend.pairing.add(third, backend.pairing.plan(third, self.members["PC"].id))
        backend.pairing.add(self.members["PC"], backend.pairing.plan(self.members["PC"], third.id))
        pc = self.windows["PC"].backend
        names = {other.id: other.name for other in pc.devices().others}
        self.assertEqual(names[third.id], "steamdeck (%s)" % third.id[:7])
        change = pc.share(third.id, True, False, pc.suggested_place())
        self.assertEqual(change.problems, [])
        pc.do(change)
        self.assertTrue(self.members["PC"].shares("shiroha-chan-saves", third))
        self.assertFalse(self.members["PC"].shares("shiroha-chan-saves", self.members["steamdeck"]))

    def test_places_that_do_not_work(self):
        self.pair()
        pc, deck = self.windows["PC"].backend, self.members["steamdeck"].id
        place = pc.suggested_place()
        self.assertIn("two separate folders", " ".join(pc.share(deck, True, True, place, place / "in").problems))
        place.mkdir(parents=True)
        (place / "mine.txt").write_text("x")
        change = pc.share(deck, True, True, place, place.parent / "Shiroha-chan transfer")
        self.assertIn("already has something in it", " ".join(change.problems))
        with self.assertRaises(syncthing.SyncthingError):
            pc.do(change)
        self.assertEqual(self.folders("PC"), {})
        self.assertEqual(pc.share(deck, False, False).problems, ["You haven’t chosen anything new."])

    def test_the_second_folder_fails(self):
        self.pair()
        pc, deck = self.windows["PC"].backend, self.members["steamdeck"].id
        change = pc.share(deck, True, True, pc.suggested_place(), self.base / "PC/Shiroha-chan transfer")
        (self.base / "PC/Shiroha-chan transfer").mkdir(parents=True)
        (self.base / "PC/Shiroha-chan transfer/new.txt").write_text("x")  # after it was shown
        with self.assertRaisesRegex(syncthing.SyncthingError, "Shiroha-chan saves is ready. Shiroha-chan transfer: "):
            pc.do(change)
        self.assertEqual(self.shared("PC", "steamdeck"), ["shiroha-chan-saves"])
        change = pc.share(deck, True, True, None, self.base / "PC/other drive")  # and again, with another place
        pc.do(change)
        self.assertEqual(len(self.shared("PC", "steamdeck")), 2)

    def test_a_phone_gets_no_games_by_itself(self):
        phone = PretendSyncthing("My iPhone", self.members["PC"].network)
        backend.pairing.add(phone, backend.pairing.plan(phone, self.members["PC"].id))
        backend.pairing.add(self.members["PC"], backend.pairing.plan(self.members["PC"], phone.id))
        self.on("PC")
        self.press("Devices", "Choose what it gets")
        self.assertEqual(sorted(n for n in self.buttons() if n.startswith("It gets them")),
                         ["It gets them, No", "It gets them, Yes"])

    def test_preview(self):
        self.pair()
        self.on("PC")
        self.window.preview = self.window.backend.preview = True
        writes = self.members["PC"].writes()
        self.press("Devices", "Choose what it gets", "Continue")
        self.assertFalse(self.buttons()["Save the changes (not in preview)"].isEnabled())
        self.assertEqual(self.members["PC"].writes(), writes)
        self.assertFalse((self.base / "PC/Shiroha-chan saves").exists())


if __name__ == "__main__":
    unittest.main()
