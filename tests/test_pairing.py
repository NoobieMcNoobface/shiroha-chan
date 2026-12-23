"""Tests for pairing devices, against pretend Syncthings. Nothing real is asked."""

import copy
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tools"))

from pretend_syncthing import Network, PretendSyncthing, made_up_id  # noqa: E402
from shiroha import pairing  # noqa: E402
from shiroha.syncthing import SyncthingError  # noqa: E402

# Ways to write one ID that Syncthing itself accepts, from its own tests (lib/protocol/deviceid_test.go).
KNOWN = "P56IOI7-MZJNU2Y-IQGDREY-DM2MGTI-MGL3BXN-PQ6W5BM-TBBZ4TJ-XZWICQ2"
SAME = ("P56IOI-7MZJNU-2IQGDR-EYDM2M-GTMGL3-BXNPQ6-W5BTBB-Z4TJXZ-WICQ",
        "P56IOI7 MZJNU2I QGDREYD M2MGTMGL 3BXNPQ6W 5BTB BZ4T JXZWICQ",
        "p56ioi7mzjnu2iqgdreydm2mgtmgl3bxnpq6w5btbbz4tjxzwicq",
        "P561017MZJNU2YIQGDREYDM2MGTIMGL3BXNPQ6W5BMT88Z4TJXZWICQ2",
        "p561017mzjnu2yiqgdreydm2mgtimgl3bxnpq6w5bmt88z4tjxzwicq2")


class IdTest(unittest.TestCase):
    def test_every_way_to_write_an_id(self):
        for text in (*SAME, KNOWN, KNOWN.replace("-", " "), "  %s\n" % KNOWN):
            self.assertEqual(pairing.full_id(text), KNOWN, text)

    def test_typing_mistakes(self):
        for wrong, reason in (("", "first"), ("   ", "first"), (KNOWN[:-1], "55 letters"),
                              ("Q" + KNOWN[1:], "group 1 or 2"), (KNOWN[:-1] + "3", "group 7 or 8"),
                              (KNOWN.replace("P", "9", 1), "never part"), ("steamdeck", "9 letters")):
            with self.assertRaisesRegex(SyncthingError, reason):
                pairing.full_id(wrong)

    def test_a_single_wrong_letter_is_always_noticed(self):
        for place, letter in enumerate(KNOWN):
            for other in "AZ27":
                if letter not in ("-", other):
                    with self.assertRaises(SyncthingError):
                        pairing.full_id(KNOWN[:place] + other + KNOWN[place + 1:])


class PairingTest(unittest.TestCase):
    def setUp(self):
        self.network = Network()
        folder = {"id": "old-game", "label": "Old Game", "path": "/nowhere", "devices": []}
        self.pc = PretendSyncthing("PC", self.network, folders=[folder])
        self.deck = PretendSyncthing("steamdeck", self.network)

    def add(self, here, device):
        pairing.add(here, pairing.plan(here, device))

    def test_nearby_then_request_then_paired(self):
        found = pairing.around(self.pc)
        self.assertEqual((found.own_id, found.own_name), (self.pc.id, "PC"))
        self.assertEqual((found.nearby, found.requests), ((self.deck.id,), ()))
        self.assertEqual(self.pc.writes() + self.deck.writes(), [])  # looking changes nothing

        plan = pairing.plan(self.pc, self.deck.id)
        self.assertEqual((plan.problems, plan.asked, plan.name), ([], False, ""))
        self.assertEqual(self.pc.writes(), [])
        pairing.add(self.pc, plan)
        self.assertEqual(self.pc.writes(), [("POST", "/rest/config/devices")])
        self.assertEqual(self.deck.writes(), [])  # nothing is paired before the other side agrees
        self.assertNotIn(self.pc.id, self.deck.known())

        found = pairing.around(self.deck)
        self.assertEqual(found.requests, (pairing.Request(self.pc.id, "PC", self.pc.address),))
        self.assertEqual(found.nearby, ())  # it is not listed twice
        plan = pairing.plan(self.deck, self.pc.id)
        self.assertEqual((plan.asked, plan.name), (True, "PC"))
        pairing.add(self.deck, plan)
        for one, other in ((self.pc, self.deck), (self.deck, self.pc)):
            self.assertEqual(one.known()[other.id]["name"], other.name)
            self.assertTrue(one.call("/rest/system/connections")["connections"][other.id]["connected"])
            self.assertEqual(pairing.around(one).requests + pairing.around(one).nearby, ())

    def test_pairing_shares_nothing(self):
        before = copy.deepcopy(self.pc.settings["folders"])
        self.add(self.pc, self.deck.id)
        self.add(self.deck, self.pc.id)
        self.assertEqual(self.pc.settings["folders"], before)
        self.assertEqual(self.deck.settings["folders"], [])

    def test_dangerous_defaults_are_not_used(self):
        self.pc.settings["defaults"]["device"].update(autoAcceptFolders=True, introducer=True,
                                                      compression="always")
        self.add(self.pc, self.deck.id)
        made = self.pc.known()[self.deck.id]
        self.assertEqual((made["autoAcceptFolders"], made["introducer"]), (False, False))
        self.assertEqual(made["compression"], "always")  # the user's own choice counts for the rest
        self.assertTrue(self.pc.settings["defaults"]["device"]["introducer"])  # and stays as it was

    def test_a_paired_device_is_never_replaced(self):
        self.add(self.pc, self.deck.id)
        self.pc.known()[self.deck.id]["name"] = "My Deck"
        before, writes = copy.deepcopy(self.pc.settings), self.pc.writes()
        stale = pairing.Pairing(self.deck.id)
        with self.assertRaisesRegex(SyncthingError, "already added"):
            pairing.add(self.pc, stale)
        self.assertEqual((self.pc.settings, self.pc.writes()), (before, writes))

    def test_its_own_id(self):
        self.assertIn("this device itself", pairing.plan(self.pc, self.pc.id).problems[0])
        with self.assertRaises(SyncthingError):
            pairing.add(self.pc, pairing.Pairing(self.pc.id))
        self.assertEqual(self.pc.writes(), [])

    def test_a_device_on_another_network(self):
        self.deck.visible = self.pc.visible = False
        self.assertEqual(pairing.around(self.pc).nearby, ())
        self.add(self.pc, self.deck.id.lower().replace("-", " "))
        self.assertEqual([r.name for r in pairing.around(self.deck).requests], ["PC"])

    def test_dismiss_and_ignore(self):
        self.add(self.pc, self.deck.id)
        request, = pairing.around(self.deck).requests
        pairing.dismiss(self.deck, request.id)
        self.assertEqual(self.deck.settings["remoteIgnoredDevices"], [])
        self.assertEqual(pairing.around(self.deck).requests, (request,))  # it asked again

        before = copy.deepcopy(self.deck.settings)
        pairing.ignore(self.deck, request)
        self.assertEqual(pairing.around(self.deck).requests, ())
        self.assertEqual(dict(self.deck.settings, remoteIgnoredDevices=[]), before)
        pairing.ignore(self.deck, request)  # once is enough
        self.assertEqual(len(self.deck.settings["remoteIgnoredDevices"]), 1)
        self.assertEqual(pairing.around(self.deck).nearby, (self.pc.id,))
        self.add(self.deck, self.pc.id)  # changed your mind
        self.assertEqual(self.deck.settings["remoteIgnoredDevices"], [])

    def test_a_change_at_the_same_time_is_noticed(self):
        self.pc.meddle = lambda settings: settings["folders"][0].update(label="Changed")
        with self.assertRaisesRegex(SyncthingError, "another device or folder"):
            self.add(self.pc, self.deck.id)
        self.add(self.pc, made_up_id("a third one"))  # nothing changes any more
        self.deck.call("/rest/config/devices")
        self.deck.meddle = lambda settings: settings["options"].update(relaysEnabled=False)
        with self.assertRaisesRegex(SyncthingError, "other settings changed"):
            pairing.ignore(self.deck, pairing.Request(self.pc.id, "PC"))

    def test_a_setting_that_turns_itself_on_is_noticed(self):
        self.pc.meddle = lambda settings: settings["devices"][-1].update(introducer=True)
        with self.assertRaisesRegex(SyncthingError, "never uses"):
            self.add(self.pc, self.deck.id)

    def test_names_from_other_devices(self):
        self.pc.name = "PC\n\x1b[31m" + "x" * 100
        self.add(self.pc, self.deck.id)
        name = pairing.around(self.deck).requests[0].name
        self.assertTrue(name.isprintable() and len(name) <= 60, name)

    def test_two_devices_with_the_same_name(self):
        other = PretendSyncthing("second", self.network)
        self.add(self.pc, self.deck.id)
        self.add(self.deck, self.pc.id)
        other.name = "steamdeck"
        self.add(other, self.pc.id)
        plan = pairing.plan(self.pc, other.id)
        self.assertEqual(plan.problems, [])
        self.assertIn("Compare the IDs", plan.notes[0])
        pairing.add(self.pc, plan)
        self.assertEqual(len(self.pc.known()), 3)

    def test_rubbish_in_the_lists_is_left_out(self):
        self.pc.pending["not an ID"] = {"name": "x"}
        self.assertEqual(pairing.around(self.pc).requests, ())

    def test_no_secret_in_what_is_kept(self):
        self.add(self.pc, self.deck.id)
        self.assertNotIn("SECRET", json.dumps([str(pairing.around(self.pc)), str(pairing.plan(
            self.pc, made_up_id("x")))]) + repr(self.pc))


class OddAnswerTest(unittest.TestCase):
    def test_an_odd_answer_is_only_a_syncthing_error(self):
        """The helper and the overview go on without it."""
        for answer in (None, [], {}, "text", {"myID": None}, {"myID": 5}, [None], [{}]):
            client = mock.Mock()
            client.call.return_value = answer
            with self.assertRaises(SyncthingError, msg=repr(answer)):
                pairing.waiting(client)


if __name__ == "__main__":
    unittest.main()
