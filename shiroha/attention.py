"""The "needs attention" list: everything that waits for a decision by the user.

Conflicts, offers and interrupted changes are looked up each time. Only what the
helper found out after a play session is stored, on this device.
"""

import hashlib
import json
import os
import time
import uuid
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from . import __version__, builds, formats, history, linking, links, notes
from .gamelist import GameList
from .linking import LinkError
from .settings import IGNORE, state_folder, write_json
from .text import ands, listing, say, sentences, short_text
from .unsynced import Unsynced

RECOVER, OFFER, CONFLICT, LINK, CHOOSE, LOST = KINDS = (
    "recover", "offer", "conflict", "link", "choose", "lost")
SKIPPED = "skipped"  # Steam Cloud left out files of a switcheroo. Only this device can show them
UPDATE = "update"  # another device sent a build of the app. Never shown on a third device
SEND = "send"  # a Deck still has an older version of the app than this PC. Only the PC offers to send its own
INSTALLED = "installed"  # an installer was used here. Only this device can tell which exe is right
UNREAD = "unread"  # Steam's list of games can't be read. Only this device can do something about it
RESUME = "resume"  # an install of a game from another device was interrupted
RESEND = "resend"  # another device asks for files of a game again, and this device has to send them
SENDING = "sending"  # the same, while the helper sends them by itself. Only says how far it is
INSTALLER_WANTED = "installer wanted"  # another device asks for an installer that this device does not know
ON_ITS_WAY = "on its way"  # a game that another device asked for, packed and on its way there
TROUBLE = "trouble"  # Syncthing does not sync the saves on this device
NEWER = "newer"  # another device has a newer app, whose notes this one can't read
TROUBLE_FILE = "trouble.json"  # in the app's own folder, while the helper sees such trouble
REPAIR, DONT_ASK = "repair", "ignore"  # choices that mean the same for every question


def _ignore_option():
    return DONT_ASK, say("common.dont_ask_again")


@dataclass(frozen=True)
class Item:
    game: str
    text: str
    device: str = ""  # name of the other device, empty for this one
    kind: str = ""  # one of KINDS, UPDATE or INSTALLED. Says what the user can do about it
    options: tuple = ()  # the choices: (id, text), for answering on another device
    asked: str = ""  # differs if the same question comes up again later
    owner: str = ""  # id of the other device
    files: tuple = ()  # to compare: (title, lines of history.listing) for each set of saves

    @property
    def key(self):
        """Stands for exactly this question. If anything about it changes, so does the key."""
        whole = [self.kind, self.game, self.text, self.asked, [list(o) for o in self.options]]
        return hashlib.sha256(json.dumps(whole).encode("ascii")).hexdigest()[:16]


class Store:
    """What the helper could not decide: for each game a text, and the folder it found."""

    def __init__(self, folder=None):
        self.path = Path(folder or state_folder()) / "attention.json"
        self.answers_path = self.path.with_name("answers.json")

    def _read(self, path=None):
        try:
            values = json.loads((path or self.path).read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}
        return values if isinstance(values, dict) else {}

    def set(self, game, text, folder=None, folders=(), kind=""):
        """folder: the one the helper is sure about. folders: else, [(path, description)]. kind: if it is
        not about linking, SKIPPED."""
        values = self._read()
        item = {"text": text, "folder": folder and str(folder),
                "folders": [[str(path), described] for path, described in folders],
                **({"kind": kind} if kind else {})}
        if dict(values.get(game, {}), asked=None) != dict(item, asked=None):
            item["asked"] = uuid.uuid4().hex[:8]
            write_json(self.path, dict(values, **{game: item}))

    def folder(self, game):
        """Return the save folder that the helper is sure about, or None."""
        folder = self._read().get(game, {}).get("folder")
        return Path(folder) if folder else None

    def folder_for(self, game, option):
        """Return the folder that belongs to one of the options of a question, or None."""
        if option == "link":
            return self.folder(game)
        folders = self._read().get(game, {}).get("folders", [])
        return next((Path(path) for number, (path, _) in enumerate(folders, 1)
                     if option == "folder-%d" % number), None)

    def questions(self):
        """Like items(), but with the choices, so that other devices can answer."""
        found = []
        for item in self.items():
            if item.kind == SKIPPED:
                found.append(item)
                continue
            stored = self._read().get(item.game, {})
            options = [("link", say("common.link_the_saves"))] if item.kind == LINK else [
                ("folder-%d" % number, say("attention.use", folder=described))
                for number, (_, described) in enumerate(stored.get("folders", []), 1)]
            found.append(replace(item, options=(*options, _ignore_option()),
                                 asked=stored.get("asked", "")))
        return found

    # Answers that the user gave here to questions of other devices.

    def answers(self):
        return self._read(self.answers_path)

    def answer(self, item, option):
        given = {"for": item.owner, "option": option, "text": dict(item.options)[option]}
        write_json(self.answers_path, dict(self.answers(), **{item.key: given}))

    def keep_answers(self, wanted):
        """Forget the answers for which wanted(key, answer) is false."""
        values = self.answers()
        kept = {key: given for key, given in values.items() if wanted(key, given)}
        if kept != values:
            write_json(self.answers_path, kept)

    def clear(self, game):
        values = self._read()
        if values.pop(game, None) is not None:
            write_json(self.path, values)

    def items(self):
        return [Item(game, item["text"], kind=SKIPPED if item.get("kind") == SKIPPED
                     else LINK if item.get("folder") else CHOOSE)
                for game, item in sorted(self._read().items())]


def offer_text(offer):
    return say("attention.saves_from_can_be_linked", device=offer.device)


def _offer_item(offer, asked, unsynced, own_name):
    if offer.old:  # this device has to check its older folder, so it is confirmed here
        return Item(offer.game.name, say("attention.moved_the_older_syncthing_folder_of_this", device=offer.device,
                                         this_device=own_name), kind=OFFER,
                    options=(_ignore_option(),), asked=asked)
    if offer.source is None:
        return Item(offer.game.name, sentences(offer_text(offer),
                                               say("attention.choose_the_save_folder_in_the_app",
                                                   this_device=own_name)),
                    kind=OFFER, options=(_ignore_option(),), asked=asked)
    # Whether the game is open does not matter for the question, only for the answer.
    plan = linking.make_accept_plan(offer.game, offer.source, offer.target, programs={},
                                    unsynced=unsynced)
    options, files = [], ()
    if plan.warning:
        pass  # only this device shows the warning, so it can't be answered on another one
    elif plan.here == "missing":
        options = [("create", say("attention.create_the_save_folder_and_link_it",
                                  folder=notes.shown_place(offer.entry)))]
    elif plan.here == "different":
        options = [("here", say("attention.use_its_own_saves", details=plan.both[0])),
                   ("synced", say("attention.use_the_synced_saves", details=plan.both[1]))]
        files = ((say("attention.its_own_saves"), history.listing(offer.source)),
                 (say("common.the_synced_saves"), history.listing(offer.target)))
    elif plan.here and not plan.problems:
        options = [("accept", say("common.use_the_entrusted_saves"))]
    return Item(offer.game.name, offer_text(offer), kind=OFFER, options=(*options, _ignore_option()),
                asked=asked, files=files)


def shared(store, journal, offers, settings, listed):
    """Items of this device that the other devices should show too.

    listed: the games on this device that are on the list. Nothing is asked about others.
    """
    names, numbers = {g.name for g in listed}, {g.app_id for g in listed}
    # After each change of a game, its next question counts as a new one.
    changes = Counter(entry["game"] for entry in journal.entries() if entry["kind"] != "file")
    left_out, linked = Unsynced(settings, journal), linking.links_by_game(journal.active_links(), listed)
    found = [Item(e["game"], say("attention.a_change_was_interrupted"), kind=RECOVER, asked=e["id"],
                  options=((REPAIR, say("attention.repair_it")),)) for e in journal.unfinished()]
    busy = {e["source"] for e in journal.unfinished()}
    found += [Item(game.name, say("attention.the_link_to_the_synced_saves_is", device=settings.device()["name"]),
                   kind=LOST, asked=linked[game.app_id]["id"])
              for game in listed if game.app_id in linked and linked[game.app_id]["source"] not in busy
              and linking.lost(linked[game.app_id], game)]
    for offer in offers:
        if offer.game and offer.game.app_id in numbers and settings.choice(offer.game) != IGNORE \
                and offer.game.app_id not in linked \
                and (not links.is_link(offer.source) if offer.source
                     else offer.entry["place"] == notes.ELSEWHERE):
            found.append(_offer_item(offer, str(changes[offer.game.name]),
                                     left_out.names(offer.target.name),
                                     settings.device()["name"]))
    return found + [item for item in store.questions() if item.game in names]


def conflicts(vnsaves):
    """Conflict copies are synced, so every device finds them by itself."""
    found = []
    for folder in notes.game_folders(vnsaves):
        try:
            number = len(history.conflicts(folder))
        except (LinkError, OSError):
            continue  # being changed right now
        if number:
            found.append(Item(folder.name, say("attention.conflict_copies", count=number), kind=CONFLICT))
    return found


def updates(settings, state=None):
    """A build of the app that another device sent."""
    found = builds.offer(settings, state)
    return [Item(say("attention.new_build_of_shiroha_chan"),
                 say("attention.sent_from_on_at", version=found.version, device=found.device,
                     date=formats.day(found.when), time=formats.clock(found.when)),
        kind=UPDATE)] if found else []


def to_send(settings):
    """This version of the app, while a Deck still has an older one."""
    names = builds.behind(settings)
    return [Item(say("attention.send_this_version_to", device=ands(names)),
                 say("attention.it_still_has_an_older_version", version=__version__), kind=SEND)] if names else []


def trouble(text):
    if not text:
        return []
    return [Item(say("common.your_saves_are_not_syncing"),
                 sentences(_whole(text), say("attention.until_then_new_saves_stay_on_this")), kind=TROUBLE)]


def _whole(text):
    return text if text.endswith((".", "?", "!", "\u3002", "\uff1f", "\uff01")) else say("joins.full_stop", text=text)


def unread(library):
    if not library.unread:
        return []
    return [Item(say("attention.the_app_cant_read_steams_list_of"),
                 sentences(say("attention.so_games_that_you_added_to_steam"),
        _whole(short_text(library.unread))), kind=UNREAD)]


def newer(vnsaves, own_id):
    return [Item(say("attention.the_app_on_is_newer", device=name),
                 say("attention.this_version_of_the_app_cant_read", device=name), kind=NEWER) if name else
            Item(say("attention.another_device_has_a_newer_app"), say("attention.this_version_of_the_app_cant_read_2"),
                 kind=NEWER) for name in notes.newer(vnsaves, own_id)]


def installed(installers):
    """Games whose installer was used. installers: from SteamChanges.installers"""
    return [Item(entry["name"], say("common.its_installer_was_closed_which_exe_starts"),
                 kind=INSTALLED, asked=str(entry["app_id"])) for entry in installers if entry["closed"]]


class ConflictWatch:
    """Notices new conflict copies. Cheap enough for every second: it only reads the folders that
    have changed since the last time."""

    def __init__(self):
        self._known = {}  # folder: (when it changed, conflict copies in it, folders in it)

    def look(self, vnsaves):
        """Return the conflict copies of all games."""
        found, known = [], {}
        try:
            waiting = [str(folder) for folder in notes.game_folders(vnsaves)]
        except OSError:
            return []
        while waiting:
            folder = waiting.pop()
            try:
                changed = os.stat(folder).st_mtime_ns
                seen = self._known.get(folder)
                if seen is None or seen[0] != changed:
                    with os.scandir(folder) as listing:
                        entries = list(listing)
                    inside = [e.path for e in entries if e.is_dir(follow_symlinks=False)
                              and not links.is_link(e.path)]
                    copies = [e.path for e in entries if history.is_conflict_copy(e.name)]
                    # Another change right now could get the same time, so look once more then.
                    fresh = abs(time.time_ns() - changed) < 2e9
                    seen = (None if fresh else changed, copies, inside)
            except OSError:
                continue  # gone, or being changed right now
            known[folder] = seen
            found += seen[1]
            waiting += seen[2]
        self._known = known
        return sorted(found)


def from_others(vnsaves, own_id):
    return [item for note in notes.read_others(vnsaves, own_id) for item in _items_of(note)]


def _items_of(note):
    return [Item(item["game"], item["text"], note["device"],
                 item["kind"] if item.get("kind") in KINDS else "", notes.options_of(item),
                 str(item.get("asked", "")), note["id"], notes.files_of(item))
            for item in note["attention"]]


def publish(settings, journal, store, games, waiting=None, sent=None, offers=None):
    """Tell the other devices which games are linked here, what waits here, and any answers.

    sent is called if there was something new to tell. offers: from migrate.offers, if asked.
    """
    vnsaves, device = Path(settings.vnsaves).absolute(), settings.device()
    game_list = GameList(settings, journal)
    if waiting is None:
        waiting = shared(store, journal, notes.offers(
            vnsaves, device["id"], games, known=game_list.known(games))
                         if offers is None else offers, settings, game_list.here(games))
    # An answer is settled once the other device does not ask that question any more.
    asked = {note["id"]: {item.key for item in _items_of(note)}
             for note in notes.read_others(vnsaves, device["id"])}
    store.keep_answers(lambda key, given: key in asked.get(given["for"], {key}))
    note = notes.make_note(device, notes.entries_in(vnsaves, journal), games, attention=waiting,
                           answers=store.answers(), listed=game_list.to_share(),
                           unsynced=Unsynced(settings, journal).to_share(), left=settings.left,
                           have=game_list.have(games), shared=journal.cloud_links())
    notes.publish(vnsaves, note, sent)
    return note
