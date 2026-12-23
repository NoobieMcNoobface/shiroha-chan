"""Everything the window shows and does, without any Qt in it.

Each change is first described as a Change. Only do() carries it out.
"""

import os
import re
import time
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from . import (__version__, attention, builds, cloud, cloudsaves, deck, deleting, formats, history, installed, installing,
               japanese, launch, linking, links, migrate, notes, packing, pairing, pictures, resend, saves,
               shortcuts, startup, steam, steamchanges, storage, syncthing, transfers, uninstalling, unsynced,
               vdf, vndb)
from .gamelist import GameList
from .settings import IGNORE, BusyError, Settings, lock, state_folder
from .text import about, ands, commas, count, listing, say, sentences, short, short_text, with_more


LINKED, NOT_LINKED, IGNORED, MISSING = "linked", "not linked", "ignored", "missing"
SHARED = "shared"  # a switcheroo whose saves go into the folder that Steam Cloud syncs
LOST = "link missing"  # it was linked, but the link is gone
GONE = "gone from Steam"  # it is linked, but the user removed the game in Steam itself
ADDED = "added"  # not on the list, but the app has put it into Steam here


def _stand_in(entry):
    """Return a game for a link whose game is not in Steam any more, to look if it is still open.

    Only the folders around its saves can tell, and Steam if it started the game before it was removed.
    """
    return steam.Game(entry.get("app_id") or 0, entry["game"], False, None, None, "", None)


_when = formats.full  # these are all in the middle of a text


def _beside_notes(beside):
    """Say what Locale Emulator needs. beside: the names of what is missing beside the exe"""
    return [say("changes_page.created_beside_the_exe_just_before_steams", files=listing(beside)) if beside else
            say("changes_page.everything_that_locale_emulator_needs_is")]


def _launch_options(options):
    return say("common.launch_options", options=options) if options else say("common.launch_options_none")


def _until_now(options):
    return say("changes_page.until_now", options=options) if options else say("changes_page.until_now_none")


def _sort_name(name):
    return say("changes_page.sort_name", game=name) if name else say("changes_page.sort_name_none")


def _picture_names(slots):
    return listing([pictures.SLOT[slot].in_text for slot in slots])


def stays_listed(devices):
    """Why a game that another device links can't be taken off the list."""
    return say("changes_page.it_is_linked_on_so_it_stays", devices=listing(devices))


@dataclass(frozen=True)
class Row:
    """A game on the list, or one that the app has put into Steam on this device."""
    name: str
    state: str  # MISSING: it is not in Steam on this device
    saves: str = ""  # where the saves are, if linked
    key: str = ""
    cloud: Optional[bool] = False  # it uses Steam Cloud. None: the app can't tell
    app_id: int = 0  # only of a game that is not from Steam. Its entry there can be edited
    installer: int = 0  # the ID of a game that still starts with its installer, if it is not on the list
    elsewhere: tuple = ()  # the other devices that link it, so it stays on the list
    holders: tuple = ()  # the other devices that have it in Steam, so it can be asked for
    link: str = ""  # the ID of its link, if the game is GONE from Steam
    switched: int = 0  # the ID of a game from Steam that starts another exe, set up by the app
    steam_id: int = 0  # only of a game from Steam itself, for its cover


@dataclass(frozen=True)
class Pick:
    """A game in Steam that could be put on the list."""
    app_id: int
    name: str
    from_steam: bool  # else it was added to Steam by hand
    cloud: Optional[bool] = False


@dataclass(frozen=True)
class SteamWork:
    """Games that are on their way into Steam, and how the last change ended."""
    waiting: tuple = ()  # (app ID, name, it did not work last time, it is in Steam already)
    installers: tuple = ()  # games that start with their installer: (app ID, name, it was used)
    message: str = ""
    working: bool = False  # Steam is being restarted, or is about to be
    stuck: bool = False  # that was interrupted, and no helper is there to finish it


@dataclass(frozen=True)
class Start:
    """What is known about a new game once its exe was chosen."""
    exe: str
    words: str  # to search for
    accounts: tuple  # of Steam, to choose from: (number, games added by hand). The likely one is first
    remark: str = ""
    installer: bool = False  # it looks like one


@dataclass(frozen=True)
class Installed:
    """A game whose installer is in Steam, and what could be its exe. Also for another exe later."""
    name: str
    installer: str  # or the exe until now
    closed: bool  # the installer was used
    folder: str  # to browse from
    programs: tuple  # (exe, its folder as Windows shows it), the likely ones first


@dataclass(frozen=True)
class Entry:
    """A game that is in Steam already, with the changes that wait."""
    name: str
    exe: str
    special: str = ""  # why its exe can't be changed
    sort_as: str = ""
    waiting: bool = False  # for a restart of Steam
    japanese: bool = False  # it starts with a Japanese locale
    older: bool = False  # on the Deck: with the older graphics mode

    @property
    def program(self):
        return steamchanges.exe_name('"%s"' % self.exe)


@dataclass(frozen=True)
class Switch:
    """How a game from Steam starts."""
    app_id: int
    name: str
    exe: str = ""  # what it starts in place of its own exe
    options: str = ""  # its launch options in Steam now
    ours: bool = False  # the app has set it up
    japanese: bool = False
    script: bool = False  # it starts through the script
    older: bool = False  # on the Deck: with the older graphics mode
    waiting: bool = False  # for a restart of Steam
    changed: bool = False  # someone else changed the launch options since
    problem: str = ""  # why the app can't read them

    @property
    def program(self):
        return steamchanges.exe_name('"%s"' % self.exe)


@dataclass(frozen=True)
class SharedSaves:
    """Where the version that a switcheroo starts keeps its saves, and what can be done about it."""
    app_id: int
    name: str
    cloud: Optional[bool]  # Steam's version uses Steam Cloud. None: the app can't tell
    problem: str = ""  # why the app can't share them
    source: str = ""  # the save folder, if it is linked
    target: str = ""  # Steam's, if it is linked
    checked: bool = False  # Steam has a record of what it synced
    skipped: tuple = ()  # the files that are not in it
    folders: tuple = ()  # Options to choose the save folder from
    remarks: tuple = ()
    start: str = ""  # where browsing starts
    listed: bool = False  # it is on the list of games
    by_hand: bool = False  # the user made that link, so the app leaves it alone
    exe: str = ""  # the name of the exe that starts
    steams: tuple = ()  # the folders that Steam syncs


@dataclass(frozen=True)
class NewGame:
    exe: str
    name: str
    account: str
    japanese: bool = False  # start it with a Japanese locale
    leproc: str = ""  # Locale Emulator, which is needed for that on Windows
    installer: bool = False  # the exe is the game's installer. Deck only
    sync: bool = True  # its saves
    art: tuple = field(default=(), repr=False)  # (slot, contents of a PNG) for each picture
    sort_as: str = ""  # what Steam sorts it by, without showing it
    older: bool = False  # start it with the older graphics mode. Deck only


@dataclass(frozen=True)
class Overview:
    vnsaves: str  # empty if it is not set up
    rows: Tuple[Row, ...]
    waiting: Tuple[attention.Item, ...]
    missing: str = ""  # where the synced folder should be, if it is not there
    answers: dict = field(default_factory=dict)  # given here: {key of the question: answer}
    steam: SteamWork = SteamWork()
    incoming: tuple = ()  # transfers.Incoming: games that other devices sent
    transfer: bool = False  # games can be sent from here
    asking: pairing.Waiting = pairing.Waiting()  # what other devices want from this one
    first_run: bool = False  # this device is not set up yet
    trouble: bool = False  # saves don't sync now
    left: bool = False  # the user stopped using the app on this device

    @property
    def unread(self):
        """The item that says why games are missing here, if Steam's list can't be read."""
        return next((item for item in self.waiting if item.kind == attention.UNREAD), None)

    @property
    def count(self):
        """How many things need the user."""
        return len(self.waiting) + sum(1 for item in self.incoming if item.complete or item.problem) \
            + len(self.asking.requests) + len(self.asking.offers)


@dataclass(frozen=True)
class Other:
    """Another device that Syncthing knows."""
    name: str
    shared: bool  # it gets the saves
    connected: bool = False
    last_seen: Optional[float] = None
    missing: Optional[int] = 0  # changes that it does not have yet. None: not known
    keeps: Optional[bool] = None  # old versions. None: not known
    games: bool = False  # it gets the games that are sent
    left: bool = False  # the user stopped using the app there
    id: str = ""  # the whole one
    offers_saves: bool = False  # it shares its synced folder with this device, which has not agreed yet
    offers_games: bool = False
    paused: bool = False  # in Syncthing here, so it isn't looked for


@dataclass(frozen=True)
class Devices:
    path: str  # of the synced folder, empty if Syncthing does not have it yet
    keeps: bool  # old versions are kept on this device
    others: Tuple[Other, ...]
    warning: str = ""
    transfer: str = ""  # the transfer folder, empty if Syncthing does not have it yet
    trouble: str = ""  # why the saves don't sync now
    no_room: bool = False  # games can use up the space that saves need


MISSING_HERE, SILENT = "missing", "silent"


@dataclass(frozen=True)
class FirstSteps:
    """How far this device is set up."""
    system: str  # like sys.platform
    syncthing: str = ""  # MISSING_HERE, SILENT, or empty if it runs
    problem: str = ""
    game_mode: Optional[bool] = None  # Syncthing runs there too. None if there is no Game Mode
    others: Tuple[Other, ...] = ()
    waiting: pairing.Waiting = pairing.Waiting()
    games: int = 0  # on the list

    @property
    def done(self):
        """{step: what to say about it}"""
        getting = [other.name for other in self.others if other.shared and not other.left]
        found = {}
        if not self.syncthing:
            found["syncthing"] = say("changes_page.done_it_runs_on_this_device")
            if self.game_mode:
                found["game mode"] = say("changes_page.done_syncthing_runs_in_game_mode_too")
            if getting and not self.waiting.offers:
                found["pairing"] = say("changes_page.done_the_saves_are_shared_with_if", devices=listing(getting))
        if self.games:
            found["games"] = say("changes_page.done_games_are_on_the_list", count=self.games)
        return found


def versions_warning(keeps, others):
    """Warn if old versions are kept nowhere, or only where the user also plays."""
    keeping = [say("changes_page.this_device")] if keeps else []
    keeping += [o.name for o in others if o.shared and o.keeps]
    if not keeping:
        return say("changes_page.as_far_as_the_app_knows_no")
    if len(keeping) == 1:  # only devices with this app tell, and those are the ones for playing
        return say("changes_page.as_far_as_the_app_knows_only", device=keeping[0])
    return ""


def is_phone(name):
    return re.search("iphone|ipad|android|phone|pixel|galaxy", name, re.IGNORECASE) is not None


def phone_hint(names):
    if any(re.search("iphone|ipad", name, re.IGNORECASE) for name in names):
        return say("changes_page.an_iphone_or_ipad_only_syncs_while")
    return ""


@dataclass(frozen=True)
class Sending:
    """What would be sent of a game, with what the user chose."""
    plan: packing.Plan
    name: str  # of the game in Steam
    installer: str = ""  # the exe of its installer, if that is sent instead
    include: frozenset = frozenset()  # what looks like saves, but is sent
    devices: tuple = ()  # the names of the devices that get it
    exe: str = ""  # of the game itself, to choose the installer near it


@dataclass(frozen=True)
class Installing:
    """How a game from another device would be installed, with what the user chose."""
    plan: installing.Plan
    path: str  # of the package
    sender: str
    place: Path
    accounts: tuple = ()


@dataclass(frozen=True)
class FromOther:
    """A game on this device that was installed from another device, and what was asked for it."""
    app_id: int
    title: str
    sender: str
    files: int
    installed: int  # when
    asked: str = ""  # the mode of a request that waits for an answer
    asked_files: int = 0
    asked_at: int = 0
    request: str = ""  # its ID
    problem: str = ""  # why the other device can't send them
    arriving: Optional[transfers.Incoming] = None  # the files that were sent again
    status: Optional[dict] = None  # how far the other device is with the request, see resend.status


@dataclass
class Change:
    title: str
    button: str
    steps: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)
    choice: str = ""  # "keep", "create" or "where": the user has to decide this first
    game: str = ""  # set if there is a choice
    files: tuple = ()  # the sets of saves to compare, like attention.Item.files
    arriving: bool = False  # the problem solves itself, so ask again soon
    action: Optional[Callable[[], str]] = None  # returns what was done
    question: str = ""  # set if one of the options has to be picked first
    options: tuple = ()  # (text, function that returns the next Change)
    row: Optional[Row] = None  # go back to the page of this game afterwards
    browse: bool = False  # the user can choose another folder for the saves
    folder: Optional[Path] = None  # the one that they chose
    start: Optional[Path] = None  # where browsing starts: the folder that the app suggests
    alone: bool = False  # the action takes the lock by itself, and no saves change
    steam: bool = False  # it is about Steam's list of games, so go to its page afterwards
    page: str = ""  # go back to this page afterwards, like "storage"
    device: str = ""  # the ID of another device, to compare with what its screen shows
    warned: set = field(default_factory=set)  # those of the notes that are about a save that could be lost

    def warn(self, text):
        """Add a note that the user must not miss."""
        if text:
            self.notes.append(text)
            self.warned.add(text)


@dataclass(frozen=True)
class Files:
    """The save files of a linked game. Each is (name, text beside it, it can be changed)."""
    synced: tuple = ()
    left_out: tuple = ()
    problem: str = ""


@dataclass
class Option:
    """Something to pick from a list."""
    key: object
    title: str
    text: str


@dataclass(frozen=True)
class Choice:
    """A card with a question. Each answer is (text of the button, function that returns the Change)."""
    title: str
    text: str = ""
    answers: tuple = ()


def turned_off():
    return say("changes_page.shiroha_chan_is_turned_off_on_this")


def _after_deleting(size, for_good):
    return say("changes_page.this_frees_it_cant_be_undone",
               size=storage.amount(size)) if for_good else say("changes_page.it_can_be_put_back_from_the",
                                                               bin=deleting.bin_name())


class Backend:
    def __init__(self, steam_root, state=None, connect=None, client=None):
        self.root, self.state = steam_root, state
        self.changes = steamchanges.SteamChanges(steam_root, state, client)
        self.settings = Settings(state)
        self.journal = linking.Journal(state)
        self.store = attention.Store(state)
        self.list = GameList(self.settings, self.journal)
        self.unsynced = unsynced.Unsynced(self.settings, self.journal)
        self._connect = connect or syncthing.connect
        self.library = None
        self.preview = False  # if set, do() refuses to work
        self._links = []  # (source, target) of each link, to notice when one is gone
        self._place, self._seen = (None, None), None  # what the last overview was made from
        self._copies = attention.ConflictWatch()

    # ------------------------------------------------------------ what there is

    def _signature(self):
        """Differs once something changed that the overview shows."""
        vnsaves, own_id = self._place
        found = [vnsaves and (notes.signature(vnsaves, own_id), self._copies.look(vnsaves)),
                 [links.points_to(source, target) for source, target in self._links]]
        transfer = self.settings.transfer
        packages = packing.packages(transfer) if transfer else []
        for path in (self.store.path, self.store.answers_path, self.settings.path, self.list.path,
                     self.unsynced.path, self.journal.folder, self.changes.path, self._trouble_file(),
                     installing.Records(self.state).folder, *([transfer] if transfer else []),
                     *([transfer / resend.ASKED] if transfer else []),
                     *packages, *[p / packing.NOTE for p in packages]):
            try:
                found.append(path.stat().st_mtime_ns)
            except OSError:
                found.append(None)
        return found

    def has_news(self):
        """True if a new overview is worth it. Cheap enough for every second."""
        if self._signature() == self._seen:
            return False
        try:
            if self.journal.unfinished():
                # Free only if the change was really interrupted. Else it is being made right now.
                with lock("changes", self.state):
                    pass
        except (BusyError, OSError):
            return False
        except linking.LinkError:
            pass  # the overview says what is wrong
        return True

    def overview(self):
        self._place = (self.settings.vnsaves, self.settings.device_id)
        try:
            self._links = [(e["source"], e["target"]) for e in self.journal.active_links()]
        except linking.LinkError:
            self._links = []
        self._seen = self._signature()
        connect = self._connect.connect if isinstance(self._connect, syncthing.Once) else self._connect
        self._connect = syncthing.Once(connect)
        try:
            return self._overview()
        except OSError:
            self._seen = None  # a file was just being replaced
            raise
        finally:
            self._connect = connect

    def _overview(self):
        self.library = self.changes.scan()
        self.journal.know(self.library.games)
        linked = linking.links_by_game(self.journal.active_links(), self.library.games)
        shared, rows = {e["app_id"]: e for e in self.journal.cloud_links()}, []
        try:
            switches = self.changes.switches()
        except linking.LinkError:
            switches = {}  # steam_work says what is wrong
        listed = [item for item in self.list.read(self.library.games) if item.on]
        left_over = self._left_over()
        for item in listed:
            number = item.game.app_id if item.game and not item.game.from_steam else 0
            steam_id = item.game.app_id if item.game and item.game.from_steam else 0
            elsewhere = tuple(item.elsewhere)
            if item.linked:
                gone = linking.lost(linked[item.game.app_id], item.game)
                rows.append(Row(item.title, LOST if gone else LINKED, short(linked[item.game.app_id]["target"]), item.key,
                                app_id=number, elsewhere=elsewhere, steam_id=steam_id))
            elif self._link_of(item, left_over):
                pass  # it is shown with the others below
            elif item.game is None:
                rows.append(Row(item.title, MISSING, key=item.key, elsewhere=elsewhere,
                                holders=tuple(item.holders)))
            elif item.game.app_id in shared:
                rows.append(Row(item.title, SHARED, short(shared[item.game.app_id]["target"]), item.key,
                                elsewhere=elsewhere, steam_id=steam_id))
            else:
                ignored = self.settings.choice(item.game) == IGNORE
                rows.append(Row(item.title, IGNORED if ignored else NOT_LINKED, key=item.key,
                                cloud=cloud.check(item.game).uses, app_id=number, elsewhere=elsewhere,
                                switched=item.game.app_id if item.game.app_id in switches else 0, steam_id=steam_id))
        for entry in left_over:
            item = next((i for i in listed if self._link_of(i, [entry])), None)
            rows.append(Row(entry["game"], GONE, short(entry["target"]), item.key if item else "gone-" + entry["id"],
                            elsewhere=tuple(item.elsewhere) if item else (), link=entry["id"]))
        rows += self._added({item.game.app_id for item in listed if item.game},
                            {saves.title(row.name) for row in rows})
        order = [LOST, GONE, LINKED, SHARED, NOT_LINKED, IGNORED, ADDED, MISSING]
        sorted_as = self.changes.sort_names()
        rows.sort(key=lambda row: (order.index(row.state), sorted_as.get(row.app_id, row.name).casefold()))
        vnsaves, work = self.settings.vnsaves, self.steam_work()
        installed = attention.unread(self.library) + attention.installed(self._installers()) + self._interrupted() + self._asked_here() \
            + self._sent_as_asked()
        incoming, sending = tuple(self.incoming()), self.settings.transfer is not None
        asking = self._asking()
        first = not self.settings.first_run_done and not self.settings.left and (vnsaves is None or not listed)
        if vnsaves is None or not vnsaves.is_dir():
            return Overview("", tuple(rows), tuple(installed), short(vnsaves) if vnsaves else "", steam=work,
                            incoming=incoming, transfer=sending, asking=asking, first_run=first,
                            left=self.settings.left)
        # The helper says if it lasts. It could have been stopped since, so look if it is still true.
        trouble = attention.trouble(syncthing.trouble(self._connect)) \
            if self._trouble_file().exists() and not self.settings.left else []
        waiting = trouble + installed + attention.shared(
            self.store, self.journal, self._offers(), self.settings, [item.game for item in listed if item.game]) \
            + attention.conflicts(vnsaves) + attention.updates(self.settings, self.state) \
            + attention.to_send(self.settings) \
            + attention.newer(vnsaves, self.settings.device_id) \
            + attention.from_others(vnsaves, self.settings.device_id)
        return Overview(short(vnsaves), tuple(rows), tuple(waiting), answers=self.store.answers(),
                        steam=work, incoming=incoming, transfer=sending, asking=asking, first_run=first,
                        trouble=bool(trouble), left=self.settings.left)

    def needs_user(self):
        """Items for the notice beside the clock, about things that only this device knows. Not those that go
        on by themselves. The helper adds the rest."""
        self.library = self.library or self.changes.scan()
        found = attention.unread(self.library) + attention.installed(self._installers()) + self._interrupted() \
            + [item for item in self._asked_here() if item.kind != attention.SENDING] \
            + attention.updates(self.settings, self.state) + attention.to_send(self.settings)
        for item in self.incoming():
            if item.problem or item.complete:
                found.append(attention.Item(item.title, short_text(item.problem) or (
                    say("changes_page.from_the_files_that_were_sent_again", device=item.sender) if item.mode
                    else say("changes_page.from_it_is_all_here_and_can", device=item.sender)),
                                            asked=Path(item.path).name))
        return found

    def _left_over(self):
        """The links whose game is not in Steam any more, if that is sure."""
        if self.library.unread:
            return []
        return [e for e in self.journal.active_links() + self.journal.cloud_links()
                if linking.game_of(e, self.library.games) is None
                and (links.points_to(e["source"], e["target"]) or linking.gone(e))]

    @staticmethod
    def _link_of(item, left_over):
        """Return the link that was made for this game of the list before it was gone from Steam."""
        if item.game is not None:
            return None
        return next((e for e in left_over if saves.title(item.title) in {
            saves.title(e["game"]), saves.title(e.get("linked_as") or e["game"])}), None)

    def _trouble_file(self):
        return Path(self.state or state_folder()) / attention.TROUBLE_FILE

    def _asking(self):
        try:
            return pairing.waiting(self._connect())
        except syncthing.SyncthingError:
            return pairing.Waiting()  # the Devices page says what is wrong

    # ------------------------------------------------------------ the first run

    def system(self):
        return startup.system()

    def syncthing_in_game_mode(self):
        return deck.syncthing_in_game_mode()

    def first_steps(self):
        """Look how far this device is set up. Changes nothing."""
        system = self.system()
        self.library = self.changes.scan()
        games = sum(1 for item in self.list.read(self.library.games) if item.on)
        game_mode = self.syncthing_in_game_mode() if system == "linux" else None
        try:
            waiting, others = pairing.waiting(self._connect()), self.devices().others
        except syncthing.NotInstalled:
            return FirstSteps(system, MISSING_HERE, game_mode=game_mode, games=games)
        except syncthing.SyncthingError as error:
            return FirstSteps(system, SILENT, short_text(str(error)), game_mode, games=games)
        return FirstSteps(system, game_mode=game_mode, others=others, waiting=waiting, games=games)

    def finish_first_run(self):
        if not self.preview:
            self.settings.first_run_done = True

    def _added(self, listed, names):
        """The other games that the app has put into Steam here."""
        try:
            mine = self.changes.mine() - listed
        except linking.LinkError:
            return []  # steam_work says what is wrong
        return [Row(game.name, ADDED, key="app-%d" % game.app_id, app_id=game.app_id if game.folder else 0,
                    installer=0 if game.folder else game.app_id)
                for game in self.library.games if game.app_id in mine and not game.from_steam
                # One that starts with its installer can be on the list already, without an ID.
                and (game.folder or saves.title(game.name) not in names)]

    def _offers(self):
        return migrate.offers(self.settings, self.library.games, self._connect, self.journal)

    def _game(self, name, not_linked=False):
        """not_linked: if several games have this name, the one that is not linked yet is meant."""
        fits = [g for g in self.library.games if g.name == name and g.folder]
        if len(fits) > 1:  # like a game from Steam and a shortcut with the same name
            fits = [g for g in self.list.here(self.library.games) if g.name == name]
        if len(fits) > 1 and not_linked:
            linked = linking.links_by_game(self.journal.active_links(), self.library.games)
            fits = [g for g in fits if g.app_id not in linked]
        if len(fits) != 1:
            raise linking.LinkError(say("common.games_in_steam_have_this_name", count=len(fits)))
        return self.played(fits[0])

    def played(self, game):
        try:
            return cloudsaves.played(game, self.changes.switches())
        except linking.LinkError:
            return game  # steam_work says what is wrong

    def _game_of(self, entry):
        """Return the game that a link belongs to, also if another one has the same name."""
        game = linking.game_of(entry, self.library.games)
        if game is None:
            raise linking.LinkError(say("common.games_in_steam_have_this_name",
                                        count=sum( 1 for g in self.library.games if g.name == entry["game"]
                                                  and g.folder)))
        return self.played(game)

    def browse_start(self, name):
        """The folder to start browsing for the saves of a game from."""
        try:
            return self._game(name, True).folder
        except linking.LinkError:
            return None

    def _entry(self, name):
        fits = [e for e in self.journal.active_links() if e["game"] == name]
        if not fits:
            raise linking.LinkError(say("changes_page.this_game_is_not_linked_any_more"))
        if len(fits) > 1:
            raise linking.LinkError(say("changes_page.several_linked_games_have_this_name_give"))
        return fits[0]

    def devices(self):
        client = self._connect()
        short_id, folder, known = syncthing.known_devices(client)
        keeps = folder is None or syncthing.keeps_versions(folder)
        transfer, games = syncthing.transfer_folder(client), syncthing.game_devices(client)
        offered = syncthing.offered_folders(client)
        states, told, left = {}, {}, {}
        trouble = syncthing.trouble(lambda: client) if folder else ""
        if folder and not trouble:  # else Syncthing can't tell, or not rightly
            states = {state["id"]: state for state in syncthing.device_states(client)}
        vnsaves = self.settings.vnsaves
        if folder and vnsaves and vnsaves.is_dir():
            others_notes = notes.read_others(vnsaves, self.settings.device_id)
            told = {note["syncthing"]: note["keeps_versions"] for note in others_notes}
            left = {note["syncthing"]: note["left"] for note in others_notes}
            if not self.preview:
                self.settings.remember_syncthing(short_id, keeps)
        others = []
        for device in known:
            state = states.get(device["id"], {})
            others.append(Other(
                device["name"], device["shared"], state.get("connected", False),
                # Syncthing sees a connected one all the time. That is no news.
                None if state.get("connected") else state.get("last_seen"),
                state.get("missing", None if trouble else 0), told.get(device["id"]),
                device["id"] in games, bool(left.get(device["id"])), device["full_id"],
                device["full_id"] in offered[syncthing.FOLDER_ID] and not device["shared"],
                device["full_id"] in offered[syncthing.TRANSFER_ID] and device["id"] not in games,
                state.get("paused", False)))
        return Devices(short(folder["path"]) if folder else "", keeps, tuple(others),
                       versions_warning(keeps, others) if folder else "",
                       short(transfer["path"]) if transfer else "", trouble,
                       bool(transfer) and syncthing.leaves_too_little(transfer))

    # ------------------------------------------------------------ pairing

    def around(self):
        """The devices that are near or ask to be paired, and this device's own ID."""
        return pairing.around(self._connect())

    def qr_code(self):
        """A picture of this device's ID for a phone, or nothing."""
        return pairing.qr_code(self._connect())

    def always_on(self):
        """Who an always-on device can connect to: (this device, the others), each (ID, name), and the ID of
        the synced folder here."""
        client = self._connect()
        own_id = client.call("/rest/system/status")["myID"]
        names = syncthing.shown_names(client.call("/rest/config/devices"))
        _, _, known = syncthing.known_devices(client)
        others = [(d["full_id"], d["name"]) for d in known if d["shared"]]
        return (own_id, names.get(own_id, "PC")), others, syncthing.saves_id(client)

    def pair(self, device):
        """Add another device to Syncthing. device: its ID, as Syncthing shows it or as someone typed it"""
        client = self._connect()
        plan = pairing.plan(client, device)
        name = plan.name or say("devices.the_other_start")
        change = Change(say("changes_page.add", device=plan.name) if plan.name else say("common.add_a_device"),
                        say("window.the_ids_are_the_same"), problems=plan.problems,
                        notes=plan.notes, device=plan.id, page="paired", alone=True)
        change.steps = [say("changes_page.add_this_one_device_to_syncthing_on")] + ([] if plan.asked else [
            say("changes_page.syncthing_asks_the_other_device_it_is")])
        change.steps.append(say("changes_page.nothing_is_shared_with_it_yet_you"))

        def action():
            pairing.add(client, plan)
            if plan.asked:
                return say("changes_page.and_this_device_are_paired_nothing_is", device=name)
            return say("changes_page.was_added_on_this_device_now_open", device=name)

        change.action = action
        return change

    def ignore_device(self, request):
        """Never show requests of this device again."""
        client = self._connect()
        title = say("changes_page.ignore", device=request.name) if request.name else say("changes_page.ignore_a_device")
        return Change(title, say("changes_page.ignore_it"), steps=[
            say("changes_page.put_it_on_syncthings_list_of_ignored")], notes=[
            say("changes_page.if_you_change_your_mind_add_it")],
            device=request.id, page="pairing", alone=True, action=lambda: (
                pairing.ignore(client, request), say("changes_page.its_requests_are_not_shown_any_more"))[1])

    def dismiss_device(self, request):
        """Take a request away. It comes back if the device asks again. No setting is changed."""
        if self.preview:
            raise linking.LinkError(say("changes_page.this_is_only_a_preview_nothing_was"))
        pairing.dismiss(self._connect(), request.id)

    # ------------------------------------------------------------ the two folders

    def suggested_place(self):
        return Path.home() / syncthing.LABEL

    def suggested_transfer(self, vnsaves=None):
        """Beside the synced folder, so on a drive that has room for the saves. The user decides."""
        vnsaves = vnsaves or self.settings.vnsaves
        return (vnsaves.parent if vnsaves else Path.home()) / syncthing.TRANSFER_LABEL

    @staticmethod
    def game_devices(devices):
        """Which devices get games, unless the user says otherwise: not phones, because of the size."""
        return frozenset(o.id for o in devices.others if o.shared and not is_phone(o.name))

    def share(self, device, saves, games, place=None, transfer=None, keeps=None, phone=False):
        """Let one paired device get the saves, the games or both. Creates the folders that are missing.

        device: its ID. place, transfer: where a missing folder goes. It is also how this device agrees to
        folders that the other one offers, because both use the same IDs for them.
        phone: it has no Shiroha-chan, so the user agrees in its Syncthing app
        """
        other = next((o for o in self.devices().others if o.id == device), None)
        if other is None:
            raise syncthing.SyncthingError(say("common.syncthing_does_not_know_this_device_any"))
        makes = []
        if saves and not other.shared:
            makes.append(lambda: self.setup(place, [device], keeps))
        if games and not other.games:
            makes.append(lambda: self.setup_transfer(transfer, [device]))
        shown = [make() for make in makes]
        change = Change(say("common.share_with", device=other.name), say("changes_page.save_the_changes"),
                        page="devices")
        for part in shown:
            change.steps += [about(part.title, step) for step in part.steps]
            change.notes += [note for note in part.notes if note not in change.notes]
            change.problems += part.problems
        if phone and phone_hint(["iphone"]) not in change.notes:
            change.notes.append(phone_hint(["iphone"]))
        if not shown:
            change.problems.append(say("changes_page.nothing_new_was_chosen"))
        if len(shown) == 2 and place and transfer and syncthing.overlap(place, transfer):
            change.problems.append(say("changes_page.the_saves_and_the_games_need_two"))
        offered = (other.offers_saves or not saves) and (other.offers_games or not games)

        def action():
            done = []
            for make, part in zip(makes, shown):
                try:
                    now = make()  # the first folder is there by now
                    if now.steps != part.steps or now.problems:
                        raise syncthing.SyncthingError(sentences(*now.problems)
                                                       or say("changes_page.something_in_syncthing_changed_in_the"))
                    now.action()
                except (syncthing.SyncthingError, OSError) as error:
                    raise syncthing.SyncthingError(sentences(
                        *(say("changes_page.is_ready", folder=title) for title in done),
                        about(part.title, error))) from None
                done.append(part.title)
            ready = say("changes_page.are_ready", count=len(done), folders=listing(done))
            return sentences(ready, say("changes_page.both_devices_share_them_now", count=len(done))
                             if offered else say("changes_page.now_accept_it_in_the_syncthing_app") if phone else
                             say("changes_page.now_open_shiroha_chan_on_and_agree", device=other.name))

        change.action = action
        return change

    def setup_transfer(self, path=None, share=()):
        """Create the transfer folder, or send games to more devices."""
        client = self._connect()
        now = self.devices()
        folder = syncthing.transfer_folder(client)
        path = folder["path"] if folder else path
        plan = syncthing.plan_setup(client, path, share, False, syncthing.TRANSFER)
        change = Change(syncthing.TRANSFER_LABEL,
                        say("changes_page.save_the_changes") if folder
                        else say("changes_page.create_the_transfer_folder"),
                        steps=list(plan.changes), problems=list(plan.problems))
        if not plan.changes and not plan.problems:
            change.steps = [say("changes_page.use_the_transfer_folder_that_syncthing", folder=plan.path)]
        getting = [o.name for o in now.others if o.games or o.id in share or o.name in share]
        if not getting:
            change.notes.append(say("changes_page.no_other_device_is_chosen_so_no"))
        if any(is_phone(name) for name in getting):
            change.notes.append(say("changes_page.games_are_large_a_phone_only_needs"))
        change.notes.append(say("changes_page.games_only_pass_through_this_folder_once"))
        change.steps = [short_text(step) for step in change.steps]
        change.problems = [short_text(problem) for problem in change.problems]

        def action():
            syncthing.apply_setup(client, plan)
            self.settings.transfer = plan.path
            return say("changes_page.the_transfer_folder_is_ready_no_other")

        change.action, change.alone = action, True
        return change

    def setup(self, path=None, share=(), keeps=None):
        """Create the synced folder, or change who gets it and if this device keeps old versions."""
        client = self._connect()
        now = self.devices()
        _, folder, _ = syncthing.known_devices(client)
        path = folder["path"] if folder else path
        keeps = now.keeps if keeps is None else keeps
        plan = syncthing.plan_setup(client, path, share, keeps)
        change = Change(syncthing.LABEL,
                        say("changes_page.save_the_changes") if folder
                        else say("changes_page.create_the_synced_folder"),
                        steps=list(plan.changes), problems=list(plan.problems))
        if not plan.changes and not plan.problems:
            change.steps = [say("changes_page.use_the_synced_folder_that_syncthing", folder=plan.path)]
        change.steps.append(say("changes_page.write_this_devices_notes_into_the_synced"))
        getting = [o.name for o in now.others if o.shared or o.id in share or o.name in share]
        if not getting:
            change.notes.append(say("changes_page.no_other_device_is_chosen_so_the"))
        others = [Other(o.name, o.name in getting, keeps=o.keeps) for o in now.others]
        if keeps != now.keeps or not keeps:
            change.warn(versions_warning(keeps, others))
        if folder and now.keeps and not keeps:
            change.notes.append(say("changes_page.old_versions_that_this_device_already_has"))
        change.notes.append(phone_hint(getting))
        change.notes = [note for note in change.notes if note]
        change.steps = [short_text(step) for step in change.steps]
        change.problems = [short_text(problem) for problem in change.problems]

        def action():
            syncthing.apply_setup(client, plan)
            self.settings.vnsaves = plan.path
            self.settings.remember_syncthing(syncthing.known_devices(client)[0], keeps)
            return say("changes_page.the_synced_folder_is_ready_no_other")

        change.action = action
        return change

    def files(self, name):
        try:
            target = Path(self._entry(name)["target"])
            found = history.listing(target, None)
        except (linking.LinkError, OSError) as error:
            return Files(problem=short_text(str(error)))
        choices = {linking.plain(c.file): c for c in self.unsynced.in_folder(target.name)}
        times = {linking.plain(file): when for file, when in found}
        synced = [(file, when, self._can_leave_out(target.name, file)) for file, when in found
                  if linking.plain(file) not in choices]
        return Files(tuple(synced), tuple(
            (choice.file, times.get(key, say("window.this_file_is_not_on_this_device")) if choice.on
             else say("changes_page.waiting_to_be_synced_again"), choice.on) for key, choice in choices.items()))

    @staticmethod
    def _can_leave_out(folder, file):
        return not history.is_conflict_copy(file) and notes.is_unsynced(
            {"saves_in": folder, "file": file, "on": True, "at": 1, "keep": ""})

    def _row(self, name):
        entry = self._entry(name)
        game = linking.game_of(entry, self.library.games)
        return Row(name, LINKED, short(entry["target"]),
                   app_id=game.app_id if game and not game.from_steam else 0,
                   steam_id=game.app_id if game and game.from_steam else 0)

    def leave_out(self, name, files, asked=False):
        """Stop syncing single files of a linked game."""
        target = Path(self._entry(name)["target"])
        change = Change(name, say("changes_page.dont_sync_it") if len(files) == 1
                        else say("changes_page.dont_sync_them"),
                        row=self._row(name))
        other = None if asked or len(files) > 1 else unsynced.pair_of(
            files[0], [file for file, _ in history.listing(target, None)])
        if other:
            change.question = say("changes_page.belongs_to_leave_out_both", file=other, files=files[0])
            change.options = (
                (say("changes_page.both_files"), lambda: self.leave_out(name, [files[0], other], True)),
                (say("changes_page.only", files=files[0]), lambda: self.leave_out(name, files, True)))
            return change
        for file in files:
            if saves.like_a_save(file):
                change.warn(say("changes_page.looks_like_a_save_if_you_leave", file=file))
        change.steps = [say("changes_page.stop_syncing_on_all_your_devices", file=file) for file in files]
        change.notes.append(say("changes_page.nothing_is_deleted_each_device_keeps_its"))

        def action():
            client = self._connect()
            syncthing.is_ignored(client, target.name)  # if it does not answer, nothing is chosen
            keys = self.unsynced.choose(target.name, files, True)
            self.unsynced.apply(lambda: client, self.library.games, only=keys)
            return say("changes_page.not_synced_any_more_your_other_devices", files=commas(files))

        change.action = action
        return change

    def sync_again(self, name, file, keep=None):
        """Sync a file again that was left out. keep: id of the device whose version counts."""
        entry = self._entry(name)
        target = Path(entry["target"])
        choice = next((c for c in self.unsynced.in_folder(target.name)
                       if c.on and linking.plain(c.file) == linking.plain(file)), None)
        if choice is None:
            raise linking.LinkError(say("changes_page.this_file_is_synced_already"))
        change = Change(name, say("changes_page.sync_it_again"), row=self._row(name))
        found, silent = self.unsynced.versions(choice)
        there = [version for version in found if version.digest]
        own_id = self.settings.device()["id"]

        def words(version):
            return say("changes_page.s_version", device=version.name, time=_when(version.when)) if version.name \
                else say("changes_page.this_devices_version", time=_when(version.when))

        if keep is None and len({version.digest for version in there}) > 1:
            change.question = say("changes_page.your_devices_have_different_versions_of", file=choice.file)
            change.notes = [say("changes_page.the_others_are_kept_as_a_backup")]
            change.options = tuple((words(version), lambda version=version: self.sync_again(
                name, file, version.device or own_id)) for version in there)
            return change
        chosen = next((v for v in there if v.device == keep), there[0] if there else found[0])
        mine = not chosen.name
        change.steps = [say("changes_page.sync_again_on_all_your_devices", file=choice.file)]
        if there:
            change.steps.append(say("changes_page.use_everywhere", version=words(chosen)))
        if len(there) > 1 or silent:
            change.steps.append(say("changes_page.keep_every_other_version_as_a_backup"))
        if silent:
            change.notes.append(say("changes_page.the_app_does_not_know_yet_which", devices=commas(silent)))
        if mine:
            change.problems = [short_text(p) for p in linking.change_problems(
                entry, self._game_of(entry))]
        else:
            change.notes.append(say("changes_page.has_to_be_on_for_this_with", device=chosen.name))

        def action():
            client = self._connect()
            syncthing.is_ignored(client, target.name)
            keys = self.unsynced.choose(target.name, [choice.file], False,
                                        own_id if mine else chosen.device)
            waiting = self.unsynced.apply(lambda: client, self.library.games, only=keys)
            if waiting:
                return say("changes_page.your_choice_is_saved_and_the_app", problem=short_text( waiting[0][1]))
            return say("changes_page.is_synced_again", file=choice.file)

        change.action = action
        return change

    # ------------------------------------------------------------ the game list

    def picks(self):
        """Return the games in Steam that are not on the list yet."""
        listed = {g.app_id for g in self.list.here(self.library.games)}
        found = [Pick(g.app_id, g.name, g.from_steam, cloud.check(g).uses)
                 for g in self.library.games if g.folder and g.app_id not in listed]
        return sorted(found, key=lambda pick: pick.name.casefold())

    def add_games(self, app_ids):
        """Put games on the list. The user has confirmed them in the pop-up already."""
        chosen = [g for g in self.library.games if g.app_id in set(app_ids) and g.folder]

        def action():
            self.list.add(chosen, self.library.games)
            for game in chosen:
                if self.settings.choice(game) == IGNORE:
                    self.settings.choose(game, None)
            return say("changes_page.games_added", count=len(chosen))

        return Change(say("common.games"), "", action=action)

    def remove_game(self, key):
        def find():
            item = next((i for i in self.list.read(self.library.games) if i.key == key and i.on), None)
            if item is None:
                raise linking.LinkError(say("changes_page.this_game_is_not_on_the_list"))
            if self.library.unread and not item.game:
                raise linking.LinkError(say("changes_page.the_app_cant_read_steams_list_of"))
            if item.linked or self._link_of(item, self._left_over()):
                raise linking.LinkError(say("changes_page.this_game_is_linked_here_stop_syncing"))
            if item.elsewhere:
                raise linking.LinkError(stays_listed(item.elsewhere))
            return item

        def action():
            item = find()
            self.list.remove(item)
            self.store.clear(item.title)
            return say("changes_page.the_game_is_off_the_list")

        return Change(find().title, say("changes_page.remove_it"), [say("changes_page.take_this_game_off_the_list_on")],
                      [
            say("changes_page.no_save_is_changed_or_deleted_on")],
            action=action)

    # ------------------------------------------------------------ putting a new game into Steam

    def steam_work(self):
        try:
            record = self.changes.read()
        except linking.LinkError as error:
            return SteamWork(message=str(error))
        working = bool(record["now"] or record["step"])
        stuck = working and not deck.helper_runs(self.state)
        # The last one: False for a new game, True for a change, "remove" for a removal.
        return SteamWork(tuple((g["app_id"], g["name"], bool(g.get("held")),
                                "remove" if g.get("remove") else bool(g.get("was")))
                               for g in record["games"]),
                         tuple((e["app_id"], e["name"], e["closed"]) for e in self._installers()),
                         short_text(record["message"]), working and not stuck, stuck)

    def _installers(self):
        try:
            return self.changes.installers(self.library.games)
        except linking.LinkError:
            return []  # steam_work says what is wrong

    def _installer(self, app_id):
        entry = next((e for e in self._installers() if e["app_id"] == app_id), None)
        if entry is None:
            raise linking.LinkError(say("common.the_app_does_not_wait_for_the"))
        return entry

    def installed(self, app_id):
        """Look for the programs that the installer of this game has installed."""
        entry = self._installer(app_id)
        game = next(g for g in self.library.games if g.app_id == app_id)
        drive = game.prefix and game.prefix / "drive_c"
        return Installed(entry["name"], entry["program"], entry["closed"],
                         str(drive if drive and drive.is_dir() else game.exe.parent),
                         tuple((str(exe), place) for exe, place in installed.programs(game.prefix)))

    def choose_exe(self, app_id, exe):
        """Show how the entry of an installed game changes in Steam. The user confirms it."""
        entry = self._installer(app_id)
        if not Path(exe).is_file():
            raise linking.LinkError(say("common.this_file_does_not_exist", program=short(Path(exe))))
        if os.path.normcase(exe) == os.path.normcase(entry["program"]):
            return self.keep_installer(app_id)
        change = Change(entry["name"], say("changes_page.use_this_exe"), steam=True, alone=True)
        try:
            _, made, was = self.changes.installed_as(app_id, exe)
        except linking.LinkError as error:
            change.problems = [short_text(str(error))]
            return change
        except vdf.VdfError:
            change.problems = [say("changes_page.steams_list_of_games_is_damaged_so")]
            return change

        def action():
            with lock("changes", self.state):
                if made.options != was["options"]:  # it starts through Locale Emulator
                    japanese.check_writable(exe)
                self.changes.choose_exe(app_id, exe)
            packing.remember_installer(self.state, app_id, entry["program"])  # to send it later
            return say("changes_page.waits_until_steam_is_restarted", game=made.name)

        change.notes = [say("changes_page.target", program=short_text(made.exe)),
                        say("changes_page.start_in", folder=short_text(made.start_in)),
                        _launch_options(made.options),
                        say("changes_page.the_name_and_pictures_stay_as_they") if self.changes.windows else
                        say("changes_page.the_name_pictures_and_proton_version_stay")]
        change.steps = [say("changes_page.note_down_this_exe_steams_files_are"),
                        say("changes_page.ask_you_when_steam_may_restart_now")]
        change.action = action
        return change

    def keep_installer(self, app_id):
        entry = self._installer(app_id)

        def action():
            with lock("changes", self.state):
                self.changes.keep_installer(app_id)
                if not deck.helper_runs(self.state):
                    self.changes.work_and_adopt(self.list, self.settings)
            return ""

        name = os.path.basename(entry["program"])
        return Change(entry["name"], say("changes_page.keep_it"), [
            say("changes_page.let_steam_go_on_starting_with", game=entry["name"], program=name),
            say("changes_page.dont_ask_for_another_exe_any_more")], [
            say("changes_page.choose_this_only_if_also_starts_the", program=name)],
            action=action, steam=True, alone=True)

    def not_installed_yet(self, app_id):
        """Ask again after the installer has run once more."""
        def action():
            with lock("changes", self.state):
                self.changes.installer_closed(app_id, False)
            return ""

        return Change(say("common.steam"), "", action=action, steam=True, alone=True)

    # ------------------------------------------------------------ editing a game that is in Steam

    def entry(self, app_id):
        """Return what a game is called in Steam and what it starts, with the changes that wait."""
        _, now, waiting = self.changes.edited(app_id)
        found = steamchanges.planned(now, waiting)
        windows, special = self.changes.windows, ""
        # Through a script or another program, its own exe is only shown if the script is ours.
        japanese_now = shortcuts.is_japanese(found, windows)
        exe = shortcuts.program(found, windows) if windows and japanese_now else launch.split_target(found.exe)[0]
        try:
            shortcuts.with_exe(found, exe, windows)
        except linking.LinkError as error:
            special = str(error)
        return Entry(found.name, exe, special, found.sort_as, bool(waiting), japanese_now,
                     not windows and shortcuts.is_older(found))

    def other_programs(self, app_id):
        """Look for programs that a game could start with."""
        entry = self.entry(app_id)
        game = next((g for g in self.library.games if g.app_id == app_id), None)
        found = installed.beside(game.folder) if game and game.folder else []
        found += installed.beside(Path(entry.exe).parent)  # it can be another folder after a change
        found += installed.programs(game.prefix) if game else []
        seen, others = {os.path.normcase(entry.exe)}, []
        for exe, place in found:
            if os.path.normcase(exe) not in seen:
                seen.add(os.path.normcase(exe))
                others.append((str(exe), place))
        return Installed(entry.name, entry.exe, False, str(Path(entry.exe).parent), tuple(others))

    def art_of(self, app_id):
        """Return {slot: contents} of the pictures that a game has in Steam."""
        return self.changes.art(app_id)

    def cover(self, row):
        """Return the contents of the picture that Steam shows for a game on the list, or nothing."""
        kind, _, number = row.key.partition("-")
        # A game that is not on this device has its number only in its key.
        steam_id = row.steam_id or (int(number) if kind == "steam" and number.isdecimal() else 0)
        if not steam_id and not row.app_id:
            return b""
        return self.changes.cover(steam_id or row.app_id, bool(steam_id))

    def edit_game(self, app_id, name=None, exe=None, art=(), sort_as=None, japanese_locale=None, leproc="",
                  older=None):
        """Show how the entry of a game changes in Steam. The user confirms it.

        art: (slot, contents of a PNG, or None to take it away). japanese_locale: True or False to change it.
        leproc: LEProc.exe, for a game that starts through it. older: True or False to change the older
        graphics mode, only on the Deck. Returns None if nothing would change.
        """
        before = self.entry(app_id)
        change = Change(before.name, say("changes_page.change_it"), steam=True, alone=True)
        if exe is not None and not Path(exe).is_file():
            raise linking.LinkError(say("common.this_file_does_not_exist", program=short(Path(exe))))
        try:
            _, game, games = self.changes.plan_edit(app_id, name, exe, art, sort_as, japanese_locale, leproc,
                                                    older)
            starts = (exe, japanese_locale, older) != (None, None, None)
            through = starts and game.get("leproc")
            new_exe = shortcuts.program(steamchanges._shortcut(game), self.changes.windows)
            beside = [place.name for place, _ in japanese.plan(new_exe, through)] if through else []
        except linking.LinkError as error:
            change.problems = [short_text(str(error))]
            return change
        except vdf.VdfError:
            change.problems = [say("changes_page.steams_list_of_games_is_damaged_so")]
            return change
        if not art and games == self.changes.read()["games"]:
            return None
        games = self.library.games
        linked = app_id in linking.links_by_game(self.journal.active_links(), games)

        def action():
            with lock("changes", self.state):
                if linked and not self.journal.unfinished():  # so its link surely follows
                    notes.follow(self.journal, games, self.list.own())
                if beside:
                    japanese.check_writable(new_exe)
                if through:
                    self.settings.locale_emulator = through
                self.changes.edit(app_id, name, exe, art, sort_as, japanese_locale, leproc, older)
            return ""

        if name is not None:
            change.notes = [say("changes_page.name", game=game["name"]),
                            say("changes_page.until_now_2", game=before.name)]
            if linked:
                change.notes.append(say("changes_page.its_folder_in_the_synced_folder_keeps"))
        if sort_as is not None:
            change.notes = [_sort_name(game["sort_as"]), _until_now(before.sort_as),
                            say("changes_page.steam_still_shows_it_as", game=game["name"])]
        if starts:
            change.notes = [say("changes_page.target", program=short_text(game["exe"])),
                            say("changes_page.start_in", folder=short_text(game["start_in"])),
                            _launch_options(game["options"])]
            if japanese_locale is not None:
                change.notes.insert(0, say("changes_page.japanese_locale_no") if not japanese_locale else
                                    say("changes_page.japanese_locale_yes_with", program=short_text(through)) if through
                                    else say("changes_page.japanese_locale_yes"))
            if older is not None:
                change.notes.insert(0, say("changes_page.older_graphics_mode_yes") if older
                                    else say("changes_page.older_graphics_mode_no"))
            change.notes += _beside_notes(beside) if through else []
            if japanese_locale is False and before.japanese and self.changes.windows:
                change.notes.append(say("changes_page.what_was_created_beside_its_exe_for"))
            change.notes.append(say("changes_page.its_name_and_pictures_stay_as_they") if self.changes.windows else
                                say("changes_page.its_name_pictures_and_proton_version_stay"))
            if linked:
                change.notes.append(say("changes_page.its_save_folder_stays_linked"))
            if linked and japanese_locale is not None:
                change.warn(say("changes_page.if_its_save_folder_has_a_japanese"))
            if linked and exe is not None:
                if os.path.normcase(Path(exe).parent) != os.path.normcase(Path(before.exe).parent):
                    change.warn(say("changes_page.the_new_exe_is_in_another_folder"))
        new = [slot for slot, data in art if data is not None]
        gone = [slot for slot, data in art if data is None]
        change.notes += ([say("changes_page.new_pictures", pictures=_picture_names(new))] if new else []) \
            + ([say("changes_page.taken_away", pictures=_picture_names(gone))] if gone else []) \
            + ([say("changes_page.the_app_keeps_the_old_pictures_in")] if art else [])
        change.steps = [say("changes_page.note_down_this_change_steams_files_are"),
                        say("changes_page.ask_you_when_steam_may_restart_now")]
        change.action = action
        return change

    # ------------------------------------------------------------ switcheroos

    def steam_picks(self):
        """Return all games from Steam, to choose one for a switcheroo."""
        return sorted((Pick(g.app_id, g.name, True) for g in self.library.games if g.from_steam),
                      key=lambda pick: pick.name.casefold())

    def switcheroos(self):
        """Return the ones that the app has set up here. Opens no file of Steam."""
        found = [Switch(number, made["name"], made["exe"], made["options"], True, made["japanese"],
                        made.get("script", False), made.get("older", False))
                 for number, made in self.changes.switches().items()]
        return sorted(found, key=lambda switch: switch.name.casefold())

    def switch(self, app_id):
        """Return how a game from Steam starts now. This opens Steam's file with the launch options."""
        name = next((g.name for g in self.library.games if g.app_id == app_id), "")
        try:
            options, made, waiting = self.changes.switch(app_id)
        except linking.LinkError as error:
            return Switch(app_id, name, problem=short_text(str(error)))
        if made:
            return Switch(app_id, name, made["exe"], options, True, made["japanese"], made.get("script", False),
                          made.get("older", False), bool(waiting), options != made["options"])
        found = launch.resolve("", "", options, self.changes.windows)
        _, locale, older = launch.settings("" if self.changes.windows else options)
        return Switch(app_id, name, found.exe if found.how == "swapped" and found.exe else "", options,
                      japanese=locale, older=older, waiting=bool(waiting))

    def switch_programs(self, app_id):
        game = next((g for g in self.library.games if g.app_id == app_id and g.from_steam), None)
        if game is None:
            raise linking.LinkError(say("common.this_game_is_not_in_steam_any"))
        there = game.folder and game.folder.is_dir()
        return Installed(game.name, "", False, str(game.folder if there else self.settings.games or ""),
                         tuple(installed.beside(game.folder)) if there else ())

    def switch_line(self, exe, leproc="", script=False, locale=False, older=False, options=""):
        """Return the launch options that let a game start this exe. options: the ones until now"""
        if not Path(exe).is_file():
            raise linking.LinkError(say("common.this_file_does_not_exist", program=short(Path(exe))))
        if not self.changes.windows:
            return launch.swapped_by_bash(exe, options, locale, older)
        return japanese.swapped(exe) if script else launch.swapped(exe, leproc)

    def missing_beside(self, exe, leproc="", script=False):
        """Return the names of what Locale Emulator still needs beside the exe, as one text."""
        return listing(place.name for place, _ in japanese.plan(exe, leproc, script)) if leproc else ""

    def create_beside(self, exe, leproc, script=False):
        def action():
            japanese.check_writable(exe)
            japanese.prepare(exe, leproc, script)
            self.settings.locale_emulator = leproc
            return ""

        return Change(say("changes_page.locale_emulator"), say("common.create_it"), action=action, alone=True)

    def set_switch(self, app_id, name, exe, leproc="", script=False, locale=False, older=False):
        """Show how the launch options of a game from Steam change. The user confirms it. Returns None if
        nothing would change."""
        self.switch_line(exe, leproc, script, locale, older)
        change = Change(name, say("common.set_it_up"), steam=True, alone=True)
        try:
            game, games = self.changes.plan_switch(app_id, name, exe, leproc, script, locale, older)
            beside = self.missing_beside(exe, leproc, script)
        except linking.LinkError as error:
            change.problems = [short_text(str(error))]
            return change
        if games == self.changes.read()["games"]:
            return None

        def action():
            with lock("changes", self.state):
                if beside:
                    japanese.check_writable(exe)
                if leproc:
                    self.settings.locale_emulator = leproc
                self.changes.let_switch(app_id, name, exe, leproc, script, locale, older)
            return ""

        change.notes = [say("common.launch_options", options=game["options"]), _until_now(game["was_options"])]
        if beside:
            change.notes.append(say("changes_page.created_beside_the_exe_just_before_that", files=beside))
        change.notes.append(say("changes_page.only_this_changes_in_steams_file"))
        change.notes.append(say("changes_page.the_saves_of_this_version_are_not"))
        change.steps = [say("changes_page.note_down_this_change_steams_files_are"),
                        say("changes_page.ask_you_when_steam_may_restart_now")]
        change.action = action
        return change

    def remove_switch(self, app_id, name):
        change = Change(name, say("common.remove_the_switcheroo"), steam=True, alone=True)
        try:
            game, _ = self.changes.plan_switch(app_id, name)
        except linking.LinkError as error:
            change.problems = [short_text(str(error))]
            return change

        def action():
            with lock("changes", self.state):
                self.changes.let_switch(app_id, name)
            return ""

        change.notes = [_launch_options(game["options"]), _until_now(game["was_options"]),
                        say("changes_page.steam_starts_its_own_version_again_the")]
        change.steps = [say("changes_page.note_down_this_change_steams_files_are"),
                        say("changes_page.ask_you_when_steam_may_restart_now")]
        change.action = action
        return change

    # ------------------------------------------------------------ the saves of switcheroos

    def _switched(self, app_id):
        """Return (the game as Steam knows it, the same with the exe that starts, its Steam account)."""
        game = next((g for g in self.library.games if g.app_id == app_id and g.from_steam), None)
        made = self.changes.switches().get(app_id)
        entry = self._shared_entry(app_id)
        if game is None:
            raise linking.LinkError(say("common.this_game_is_not_in_steam_any"))
        if not made and not entry:
            raise linking.LinkError(say("common.the_app_has_not_set_up_a"))
        return game, cloudsaves.played(game, {app_id: made}), (made or entry)["account"]

    def _shared_entry(self, app_id):
        return next((e for e in self.journal.cloud_links() if e["app_id"] == app_id), None)

    def _shared_elsewhere(self, app_id):
        """Return [(name of another device, what its note says)] for those that share these saves."""
        vnsaves = self.settings.vnsaves
        if vnsaves is None or not vnsaves.is_dir():
            return []
        return [(note["device"] or say("devices.another"), entry)
                for note in notes.read_others(vnsaves, self.settings.device_id)
                for entry in note["cloud"] if entry["steam_id"] == app_id and not note["left"]]

    def shared_saves(self, app_id):
        """Look at where the saves of a switcheroo are. Changes nothing."""
        game, played, account = self._switched(app_id)
        found, entry = cloud.check(game), self._shared_entry(app_id)
        made = partial(SharedSaves, app_id, game.name, found.uses, start=str(played.folder),
                       exe=played.exe.name if played.exe else "",
                       listed=any(g.app_id == app_id for g in self._listed()))
        if entry:
            try:
                skipped, problem = cloudsaves.skipped(entry, game), ""
            except (linking.LinkError, OSError) as error:
                skipped, problem = None, short_text(str(error))
            if not links.points_to(entry["source"], entry["target"]):
                problem = say("common.is_no_longer_the_link_that_the", folder=short(entry["source"]))
            return made(problem, short(entry["source"]), short(entry["target"]), skipped is not None,
                        tuple(skipped or ()))
        if found.uses is None:
            return made(say("common.the_app_cant_tell_if_this_game", problem=found.problem))
        if not found.uses:
            return made()
        theirs = cloudsaves.folders(game, account)
        if not theirs:
            return made(say("changes_page.steam_doesnt_tell_which_folder_it_syncs"))
        options, remarks, linked = self._found_saves(played, [f.path for f in theirs])
        for path in linked:
            folder = next((f for f in theirs if os.path.isdir(f.path)
                           and os.path.realpath(path) == os.path.realpath(f.path)), None)
            if folder:  # it works already
                try:
                    skipped, problem = cloudsaves.skipped({"account": account, "cloud_key": folder.key,
                                                           "target": str(folder.path)}, game), ""
                except (linking.LinkError, OSError) as error:
                    skipped, problem = None, short_text(str(error))
                return made(problem, short(path), short(folder.path), by_hand=True, checked=skipped is not None,
                            skipped=tuple(skipped or ()))
        known = [o.key for o in options]
        for device, where in self._shared_elsewhere(app_id):
            place = notes.local_folder(where, played)
            if place and place not in known and not links.is_link(place):
                known.append(place)
                options.append(Option(place, short(place), sentences(
                    "" if os.path.lexists(place) else say("changes_page.not_there_yet"),
                    say("changes_page.the_same_folder_as_on", device=device))))
        return made(folders=tuple(options), remarks=tuple(remarks), steams=tuple(short(f.path) for f in theirs))

    def share_saves(self, app_id, folder, keep=None, target=None):
        """Link the save folder of a switcheroo to the one that Steam Cloud syncs.

        keep: whose saves, if both versions have some: "here" or "steam". target: the folder of Steam's
        version, if there are several.
        """
        game, played, account = self._switched(app_id)
        folder, others = Path(folder), self._shared_elsewhere(app_id)
        change = Change(game.name, say("changes_page.share_the_saves"),
                        row=Row(game.name, SHARED, key="app-%d" % app_id))
        if self.settings.left:
            change.problems = [turned_off()]
            return change
        theirs = cloudsaves.folders(game, account)
        if len(theirs) > 1 and target is None:  # those with files in them are the ones it uses
            theirs = [f for f in theirs if f.path.is_dir() and any(f.path.iterdir())] or theirs
        chosen = next((f for f in theirs if f.path == target), None) if target else \
            theirs[0] if len(theirs) == 1 else None
        if chosen is None:
            if not theirs or target:
                raise linking.LinkError(say("changes_page.steam_doesnt_tell_which_folder_it_syncs_2"))
            change.question = say("changes_page.steam_syncs_several_folders_of_this_game")
            change.options = tuple((short(f.path), partial(self.share_saves, app_id, folder, keep, f.path))
                                   for f in theirs)
            return change
        # Only a folder that another device uses too may be created. Everything else has to be there.
        create = any(notes.local_folder(where, played) == folder for _, where in others)
        more = dict(create=create, elsewhere=[device for device, _ in others])
        plan = cloudsaves.make_plan(played, chosen, folder, account, keep, **more)
        if plan.both and keep is None and len(plan.problems) == 1:
            change.question = say("changes_page.both_versions_have_saves_which_ones_do")
            change.options = tuple((text, partial(self.share_saves, app_id, folder, which, chosen.path))
                                   for text, which in ((say("changes_page.use_the_switcheroos_saves"), "here"),
                                                       (say("changes_page.use_the_saves_of_steams_version"), "steam")))
            change.files = ((say("changes_page.the_switcheroo"), history.listing(folder)),
                            (say("changes_page.steams_version"), history.listing(chosen.path, skip=(cloud.MARKER,))))
            return change
        if plan.keep == "here":
            uploads = say("changes_page.steam_uploads_these_saves_the_next_time")
            plan.notes.append(uploads)
            change.warned.add(uploads)
        plan.notes.append(say("changes_page.both_versions_then_use_the_same_saves"))

        def action():
            entry = cloudsaves.share(played, chosen, folder, account, self.journal, keep, **more)
            self.store.clear(game.name)
            self.list.add([game], self.library.games)
            kept = [short(path) for path in (entry["backup"], entry["aside"]) if path]
            return "\n".join([say("changes_page.the_saves_are_shared_steam_cloud_syncs")]
                             + [say("common.kept_as_a_backup", folder=path) for path in kept])

        change.action = action
        return self._fill(change, plan)

    def unshare_saves(self, app_id):
        """Give the version of a switcheroo a save folder of its own again."""
        entry = self._shared_entry(app_id)
        if entry is None:
            raise linking.LinkError(say("changes_page.these_saves_are_not_shared_any_more"))
        game, played, _ = self._switched(app_id)

        def action():
            linking.undo(entry, self.journal, played)
            self.store.clear(game.name)
            return say("changes_page.the_game_uses_its_own_save_folder")

        return Change(game.name, say("common.stop_sharing"), [
            say("changes_page.copy_the_current_saves_back_from", folder=short(entry["target"])),
            say("changes_page.remove_the_link_at_and_put_the", folder=short(entry["source"])),
        ], [say("changes_page.the_saves_of_steams_version_and_all")],
            [short_text(p) for p in linking.change_problems(entry, played)], action=action,
            row=Row(game.name, SHARED, key="app-%d" % app_id))

    def skipped_seen(self, name):
        def action():
            self.store.clear(name)
            return ""

        return Change(name, "", action=action)

    # ------------------------------------------------------------ putting in a new game

    def start_adding(self, exe):
        """Check the exe that the user chose. Nothing is sent anywhere yet."""
        made = shortcuts.make("x", exe, shortcuts.new_id(()), self.changes.windows)
        exe = made.exe.strip('"')
        path = Path(exe)
        if not path.is_file():
            raise linking.LinkError(say("changes_page.this_file_does_not_exist", folder=short(path)))
        same = next((g for g in steam.scan(self.root).games
                     if g.exe and os.path.normcase(g.exe) == os.path.normcase(path)), None)
        if same:
            raise linking.LinkError(say("changes_page.this_game_is_already_in_steam_as", game=same.name))
        likely, accounts = self.changes.client.active_account(), []
        for number in steamchanges.accounts(self.root):
            try:
                data = self.changes.file(number).read_bytes()
                accounts.append((number, len(shortcuts.names(data or shortcuts.EMPTY))))
            except FileNotFoundError:
                accounts.append((number, 0))
            except vdf.VdfError:
                accounts.append((number, None))
        if not accounts:
            raise linking.LinkError(say("common.no_steam_account_was_used_on_this"))
        if likely in [number for number, _ in accounts]:
            accounts = [account for account in accounts if account[0] == likely]
        odd = re.search("unins|config|setting|patch|update", path.stem, re.IGNORECASE)
        installer = not odd and bool(re.search("setup|install|セットアップ|インストール", path.stem,
                                               re.IGNORECASE))
        remark = say("changes_page.does_not_look_like_the_game_itself", program=path.name) if odd else ""
        if installer and self.changes.windows:
            remark = say("changes_page.looks_like_an_installer_run_it_in", program=path.name)
        return Start(exe, vndb.words_for([folder.name for folder in path.parents]), tuple(accounts),
                     remark, installer)

    def find_titles(self, words):
        return vndb.search(words)

    def gallery(self, name, novel=None):
        """Look for pictures of a game. novel: on VNDB, if it is known"""
        return pictures.Gallery((name.strip(),), novel).look(self.settings.grid_key)

    def set_grid_key(self, key):
        """Keep a key for SteamGridDB on this device, if it works. Without a key, forget it."""
        if self.preview:
            raise linking.LinkError(say("changes_page.this_is_only_a_preview_nothing_was"))
        key = key.strip()
        if key and not re.fullmatch("[!-~]{8,200}", key):
            raise linking.LinkError(say("changes_page.this_does_not_look_like_a_key"))
        if key:
            pictures.Grid(key).check()
        self.settings.grid_key = key
        return key

    def locale_emulator(self):
        """Return the path of LEProc.exe, or nothing if it was not found."""
        known = self.settings.locale_emulator
        return known if japanese.is_program(known) else self.changes.locale_emulator()

    def new_game(self, game):
        """Show how a new game will look in Steam. The user confirms it."""
        through = game.japanese and self.changes.windows  # Locale Emulator
        beside = []
        change = Change(game.name.strip() or say("changes_page.new_game"), say("common.add_it"), steam=True, alone=True)
        try:
            made = shortcuts.make(game.name, game.exe, self.changes.new_id(), self.changes.windows,
                                  game.japanese, game.sort_as, game.older)
            self.changes.check(game.account, made)
            if through:
                beside = [place.name for place, _ in japanese.plan(game.exe, game.leproc)]
        except linking.LinkError as error:
            change.problems = [short_text(str(error))]
            return change
        except vdf.VdfError:
            change.problems = [say("changes_page.steams_list_of_games_is_damaged_so")]
            return change

        def action():
            with lock("changes", self.state):
                if through:
                    if beside:
                        japanese.check_writable(game.exe)
                    self.settings.locale_emulator = game.leproc
                self.changes.add(game.account, made, game.art, game.sync, game.installer,
                                 game.leproc if through else "")
            return say("changes_page.waits_until_steam_is_restarted", game=made.name)

        change.notes = [say("changes_page.name", game=made.name), _sort_name(made.sort_as),
                        say("changes_page.target", program=short_text(made.exe)),
                        say("changes_page.start_in", folder=short_text(made.start_in)),
                        _launch_options(made.options),
                        say("changes_page.pictures", pictures=_picture_names(slot for slot, _ in game.art)) if game.art
                        else say("changes_page.pictures_none"),
                        say("common.sync_its_saves_yes_once_you_have") if game.sync
                        else say("common.sync_its_saves_no")]
        if not self.changes.windows:
            change.notes.append(say("changes_page.if_it_needs_another_proton_version_choose"))
        change.steps = [say("changes_page.note_down_this_game_steams_files_are"),
                        say("changes_page.ask_you_when_steam_may_restart_now")]
        if through:
            change.notes.insert(5, say("changes_page.japanese_locale_yes_with", program=short_text(game.leproc)))
            change.notes += _beside_notes(beside)
        if game.installer:
            change.notes.insert(3, say("changes_page.this_is_its_installer_start_it_from"))
        change.action = action
        return change

    def drop_new_game(self, app_id):
        name, changes = next(((name, changes) for number, name, _, changes in self.steam_work().waiting
                              if number == app_id), (None, False))
        if name is None:
            raise linking.LinkError(say("changes_page.this_game_does_not_wait_any_more"))

        def action():
            with lock("changes", self.state):
                self.changes.drop(app_id)
            return say("common.it_was_not_added_to_steam")

        if changes == "remove":
            return Change(name, say("common.keep_it_in_steam"),
                          [say("changes_page.forget_the_removal_the_game_stays_in")],
                          action=action, steam=True, alone=True)
        if changes and not any(e["app_id"] == app_id for e in self.changes.read()["installers"]):
            return Change(name, say("common.dont_change_it"), [
                say("changes_page.forget_what_you_changed_the_game_stays")],
                action=action, steam=True, alone=True)
        if changes:
            return Change(name, say("common.dont_change_it"), [
                say("changes_page.forget_the_exe_that_you_chose_steam"),
                say("changes_page.ask_for_the_exe_again")], action=action, steam=True, alone=True)
        return Change(name, say("common.dont_add_it"), [say("changes_page.forget_this_game_it_was_not_added")],
                      [say("changes_page.the_game_itself_stays_where_it_is")], action=action, steam=True, alone=True)

    def restart_steam(self, restore=""):
        """Ask for the restart. The helper does it. Without one, it is done here."""
        change = Change(say("common.steam"), say("common.restart_now"), steam=True, alone=True)

        def action():
            if not deck.helper_runs(self.state) and self.changes.client.game_mode():
                # This window closes together with Steam there, in the middle of the change.
                raise linking.LinkError(say("changes_page.the_helper_is_not_running_without_it"))
            with lock("changes", self.state):
                self.changes.ask(restore)
                if not deck.helper_runs(self.state):
                    self.changes.work_and_adopt(self.list, self.settings)
            return ""

        change.action = action
        if restore:
            backup, lost = self.changes.backup(restore), self.changes.lost_by_restoring(restore)
            change.steps = [say("common.close_steam"), say("changes_page.back_up_steams_list_of_games_as"),
                            say("changes_page.put_back_the_list_from", time=backup["when"]),
                            say("common.start_steam_again")]
            change.notes = [say("changes_page.these_games_are_not_in_that_list", games=listing(lost))] if lost else []
        return change

    def game_mode(self):
        return self.changes.client.game_mode()

    def finish_steam(self):
        """Finish a change that was interrupted, if no helper is there to do it."""
        def action():
            with lock("changes", self.state):
                self.changes.work_and_adopt(self.list, self.settings)
            return ""

        return Change(say("common.steam"), say("common.finish_it"), action=action, steam=True, alone=True)

    def steam_backups(self):
        """Return older versions of Steam's list of games, newest first."""
        return [Option(b["id"], b["when"], count(len(b["names"]), "games"))
                for b in self.changes.backups()[:20]]

    def steam_message_seen(self):
        def action():
            with lock("changes", self.state):
                self.changes.seen()
            return ""

        return Change(say("common.steam"), "", action=action, alone=True)

    # ------------------------------------------------------------ changes

    def do(self, change):
        """Carry out a change that the user has confirmed."""
        if self.preview:
            raise linking.LinkError(say("changes_page.this_is_only_a_preview_nothing_was"))
        if change.alone:
            return change.action()
        with lock("changes", self.state):
            done = change.action()
            if self.library and not self.journal.unfinished():
                notes.follow(self.journal, self.library.games, self.list.own())
            vnsaves = self.settings.vnsaves
            ready = vnsaves is not None and vnsaves.is_dir()
            if ready:
                try:
                    attention.publish(self.settings, self.journal, self.store, self.library.games,
                                      waiting=[] if self.settings.left else None, offers=self._offers())
                except OSError as error:
                    done += "\n" + say("changes_page.the_notes_for_your_other_devices_could", problem=error.strerror)
        if ready:
            self._send(vnsaves)
        return done

    def _send(self, vnsaves):
        """Let Syncthing send everything now. The saves go first, so the note never comes alone."""
        try:
            client = self._connect()
            folders = [Path(e["target"]).name for e in notes.entries_in(vnsaves, self.journal)]
            if folders:
                syncthing.scan(client, *folders)
            syncthing.scan(client, notes.NOTES_FOLDER)
        except syncthing.SyncthingError:
            pass  # Syncthing finds the changes by itself later

    @staticmethod
    def _fill(change, plan):
        change.notes = [short_text(note) for note in plan.notes]
        change.warned.add(short_text(getattr(plan, "warning", "") or ""))
        change.problems = [short_text(problem) for problem in plan.problems]
        change.steps = [short_text(step) for step in plan.steps()]
        return change

    def save_folders(self, name):
        """Return (folders to choose from, remarks)."""
        game = self._game(name, True)
        found, stored = [], self.store.folder(name)
        if stored and stored.is_dir():
            found.append(Option(stored, short(stored), say("changes_page.changed_while_you_played")))
        more, remarks, _ = self._found_saves(game, [stored])
        return found + more, remarks

    def _found_saves(self, game, without=()):
        """Return (folders to choose from, remarks, links). without: folders that are known already"""
        try:
            folders = syncthing.other_folders(self._connect())
        except syncthing.SyncthingError:
            folders = []  # link() says so
        result = saves.find(game, others=[g for g in self.library.games if g.app_id != game.app_id],
                            folders=folders)
        found, remarks, linked = [], [], []
        for item in result.candidates:
            if saves.BACKUP_REASON in item.reasons or item.path in without:
                continue
            if links.is_link(item.path):
                linked.append(item.path)
            if item.blocked:
                remarks.append(say("changes_page.left_alone", folder=short(item.path),
                                   blocked=short_text(item.blocked)))
                continue
            text = say("common.files_newest", count=item.files,
                       time=_when(item.newest)) if item.files else say("changes_page.empty")
            found.append(Option(item.path, short(item.path), text))
        if result.loose:
            remarks.append(say("changes_page.files_beside_the_exe_may_hold_saves", count=len(result.loose),
                               file=result.loose[0].name))
        return found, remarks, linked

    def link(self, name, folder):
        game, vnsaves = self._game(name, True), self.settings.vnsaves
        change = Change(name, say("common.link_the_saves"))
        if self.settings.left:
            change.problems = [turned_off()]
            return change
        if vnsaves is None:
            change.problems = [say("changes_page.the_synced_folder_is_not_set_up")]
            return change
        if self._offer(game) or self._left_behind(game):  # another device was first, or this one before
            return self.accept(name, folder=folder)
        problem = syncthing.folder_problem(self._connect, folder)
        if problem:
            change.problems = [short_text(problem)]
            return change

        own = self.unsynced.names(linking.folder_name(game.name))
        plan = linking.make_plan(game, folder, vnsaves, left_out=own)

        def arrival_problem():  # an empty folder can also mean that its saves are still on their way
            return syncthing.arrival_problem(self._connect, plan.target.name) if plan.empty else ""

        problem = arrival_problem()
        if problem:
            change.problems, change.arriving = [problem], True
            return change

        def action():
            problem = syncthing.folder_problem(self._connect, folder) or arrival_problem()
            if problem:
                raise linking.LinkError(problem)
            entry = linking.link(game, folder, vnsaves, self.journal, cloud_ok=bool(plan.warning), left_out=own)
            self.store.clear(name)
            self.list.add([game], self.library.games)
            return say("changes_page.the_saves_are_linked_the_originals_are", folder=short(entry["backup"]))

        change.action = action
        return self._fill(change, plan)

    # ------------------------------------------------------------ older Syncthing folders

    def _listed(self):
        return self.list.here(self.library.games)

    def older_folders(self):
        """Return (folders that hold saves of a known game, number of other folders)."""
        return migrate.find(self._connect(), self.library.games, self._listed(), self.journal,
                            self._offers() if self.settings.vnsaves else ())

    def _add_check(self, change, old, check):
        """Say what a move does besides the link itself."""
        change.steps.insert(0, say("common.pause_the_syncthing_folder_on_this_device", folder=old.name))
        change.notes += [short_text(note) for note in check.notes]
        problems = list(check.problems)
        if migrate.interrupted(self.state):
            problems = [say("changes_page.an_earlier_move_was_interrupted_the_app")]
        change.problems += [short_text(p) for p in problems]

    def move(self, folder_id):
        """Move the saves of an older Syncthing folder into the synced folder."""
        vnsaves = self.settings.vnsaves
        old = next((o for o in self.older_folders()[0] if o.id == folder_id), None)
        if old is None or old.problem:
            raise linking.LinkError(old.problem if old else say("changes_page.this_folder_cant_be_moved_any_more"))
        change = Change(old.game.name, say("changes_page.move_the_saves"))
        if self.settings.left:
            change.problems = [turned_off()]
            return change
        if vnsaves is None:
            change.problems = [say("changes_page.the_synced_folder_is_not_set_up")]
            return change
        plan = linking.make_plan(old.game, old.path, vnsaves, old=old.id)
        check = migrate.check(self._connect(), old, plan.target.name)
        self._fill(change, plan)
        self._add_check(change, old, check)

        def action():
            entry = migrate.link(self._connect, self.state, self.journal, self.unsynced, old,
                                 vnsaves, check.left_out, cloud_ok=bool(plan.warning))
            self.store.clear(old.game.name)
            self.list.add([old.game], self.library.games)
            return say("changes_page.the_saves_are_linked_and_the_old", folder=short(entry["backup"]))

        change.action = action
        return change

    def unlink(self, name):
        entry = self._entry(name)
        game = self._game_of(entry)
        if linking.lost(entry, game):
            def forget():
                linking.forget(entry, self.journal)
                self.list.add([game], self.library.games)
                return say("changes_page.the_saves_of_this_game_are_not")

            return Change(name, say("common.stop_entrusting"),
                          [say("changes_page.stop_looking_after_the_link_that_was", folder=short(entry["source"]))],
                          [say("changes_page.the_link_is_gone_already_so_the")], action=forget)

        def action():
            linking.undo(entry, self.journal, game)
            self.list.add([game], self.library.games)  # only the link goes away
            return say("changes_page.the_game_uses_its_own_folder_again")

        return Change(name, say("common.stop_syncing"), [
            say("changes_page.copy_the_current_saves_back_from", folder=short(entry["target"])),
            say("changes_page.remove_the_link_at_and_put_the", folder=short(entry["source"])),
        ], [say("changes_page.the_saves_in_the_synced_folder_and")],
            linking.change_problems(entry, game), action=action)

    def let_go(self, link):
        """Stop syncing a game that is not in Steam any more. link: the ID of its link"""
        def find():
            if self.library.unread:
                raise linking.LinkError(say("changes_page.the_app_cant_read_steams_list_of_2"))
            entry = next((e for e in self.journal.active_links() + self.journal.cloud_links()
                          if e["id"] == link), None)
            if entry is None:
                raise linking.LinkError(say("changes_page.this_game_is_not_linked_any_more"))
            if linking.game_of(entry, self.library.games):
                raise linking.LinkError(say("changes_page.this_game_is_in_steam_again_stop"))
            return entry

        entry = find()
        game, gone = _stand_in(entry), linking.gone(entry)

        def action():
            self.library = self.changes.scan()
            now = find()
            if gone:
                linking.forget(now, self.journal)
                return say("changes_page.the_saves_of_this_game_are_not")
            linking.undo(now, self.journal, game)
            return say("changes_page.the_saves_are_in_a_folder_of", folder=short(now["source"]))

        if gone:
            return Change(entry["game"], say("common.stop_entrusting"), [
                say("changes_page.stop_looking_after_the_link_that_was", folder=short(entry["source"]))], [
                say("changes_page.the_link_is_gone_already_the_saves")],
                action=action)
        return Change(entry["game"], say("common.stop_entrusting"), [
            say("changes_page.copy_the_current_saves_back_from", folder=short(entry["target"])),
            say("changes_page.remove_the_link_at_and_put_the", folder=short(entry["source"])),
        ], [say("changes_page.close_the_game_first_it_is_not"),
            say("changes_page.the_saves_in_the_synced_folder_and")],
            [short_text(p) for p in linking.change_problems(entry, game)], action=action)

    def ignore(self, name, ignored=True):
        game = self._game(name, True)

        def action():
            self.settings.choose(game, IGNORE if ignored else None)
            self.store.clear(name)
            return say("changes_page.the_app_will_not_ask_about_this") if ignored \
                else say("changes_page.the_app_will_ask_about_this_game")

        return Change(name, "", action=action)

    def answer(self, item, option):
        """Answer a question of another device."""
        def action():
            self.store.answer(item, option)
            return say("changes_page.gets_your_answer_through_syncthing", device=item.device)

        change = Change(say("common.on_2", game=item.game, device=item.device), say("changes_page.send_the_answer"), [
            say("changes_page.tell", device=item.device, answer=dict(item.options)[option])], action=action)
        if option not in (attention.REPAIR, attention.DONT_ASK):
            change.notes = [say("changes_page.does_it_as_soon_as_the_apps", device=item.device)]
        return change

    def withdraw(self, item):
        def action():
            self.store.keep_answers(lambda key, given: key != item.key)
            return say("changes_page.the_answer_was_taken_back")

        return Change(item.game, "", action=action)

    def recover(self):
        def action():
            done = linking.recover(self.journal)
            try:
                done.append(migrate.recover(self._connect, self.state, self.journal))
            except syncthing.SyncthingError as error:
                done.append(say("changes_page.the_older_syncthing_folder_is_still_paused", problem=error))
            return "\n".join(short_text(text) for text in done if text)

        return Change(say("changes_page.interrupted_changes"), say("common.repair"), [
            say("changes_page.finish_or_undo_the_interrupted_change_of", game=e["game"])
            for e in self.journal.unfinished()], action=action)

    def _offer(self, game):
        """What another device shares for this very game. Another one can have the same name."""
        offers = [o for o in self._offers() if o.game is not None and o.game.app_id == game.app_id]
        return next((o for o in offers if o.source), offers[0] if offers else None)

    def _left_behind(self, game):
        """The saves of this game that are still in the synced folder from before, if no other device uses them."""
        vnsaves = self.settings.vnsaves
        return None if vnsaves is None else notes.left_behind(
            vnsaves, self.settings.device_id, game, self.library.games, self.journal, self.unsynced.names)

    def _lost(self, name):
        """Return the link of this game, if it is gone, and the game. Else None, None."""
        fits = [e for e in self.journal.active_links() if e["game"] == name]
        found = [(e, g) for e in fits for g in [linking.game_of(e, self.library.games)] if linking.lost(e, g)]
        return found[0] if len(found) == 1 else (None, None)

    @staticmethod
    def _place_again(entry, game):
        """Return where a link that is gone belongs. The app never makes a Proton prefix by itself."""
        source = Path(entry["source"])
        prefix = next((up for up in source.parents if up.parent.parent.name == "compatdata"), None)
        if prefix is None or prefix.is_dir():
            return source
        # A game that was added to Steam again has another prefix.
        where = entry.get("where")
        place = notes.local_folder(where, game) if where and where["place"] != notes.ELSEWHERE else None
        if place is None:
            raise linking.LinkError(say("changes_page.start_the_game_once_first_so_that"))
        return place

    def accept(self, name, keep=None, create=False, folder=None):
        """Link to saves that came from another device, or link again if the link of this game is gone or was undone.
        folder: the user says where they go."""
        # Only with "here" the saves of this device become the entrusted ones.
        use = say("common.link_the_saves") if keep == "here" else say("common.use_the_entrusted_saves")
        if self.settings.left:
            return Change(name, use, problems=[turned_off()], game=name)
        again, game = self._lost(name)
        if again:
            game, offer = self.played(game), None
            try:
                place = Path(folder) if folder else self._place_again(again, game)
            except linking.LinkError as error:
                return Change(name, use, problems=[str(error)], game=name)
            create = create or not folder  # it was there before
            offer = notes.Offer("", name, Path(again["target"]), {"inside": Path(again["source"]).name}, game, place)
        else:
            game = self._game(name, True)
            offer = self._offer(game) or self._left_behind(game)
        if offer is None:
            raise linking.LinkError(say("common.these_saves_are_not_offered_any_more"))
        if folder and offer.before:  # chosen from the ones on this device, so there is nothing to work out
            offer = replace(offer, source=Path(folder))
        elif folder:
            folder = linking.save_folder_in(Path(folder), offer.entry["inside"])
            if folder != offer.source:
                offer = replace(offer, source=folder, old=None)
        change = Change(name if again or offer.before else say("changes_page.from", name=name, device=offer.device),
                        use, game=name,
                        browse=not offer.old, folder=folder, start=offer.source or game.folder)
        if offer.source is None:
            change.choice = "where"
            return change

        def arrival_problem():
            if not offer.target.is_dir():
                return say("common.the_saves_have_not_arrived_on_this")
            return syncthing.arrival_problem(self._connect, offer.target.name)

        old = offer.old
        problem = migrate.accept_problem(old, self.library.games, self._listed()) if old \
            else syncthing.folder_problem(self._connect, offer.source)
        if problem:
            change.problems = [short_text(problem)]
            return change
        problem = arrival_problem()
        if problem:
            change.problems, change.arriving = [problem], True
            return change
        own = self.unsynced.names(offer.target.name)
        check = migrate.check(self._connect(), old, offer.target.name, first=False) if old else None
        if check:
            own |= set(check.left_out)
        more = dict(unsynced=own, old=old.id if old else "")
        plan = linking.make_accept_plan(game, offer.source, offer.target, keep, create, **more)
        if plan.here == "different" and keep is None:
            change.choice = "keep"
            change.question = say("changes_page.both_places_have_saves_which_ones_do") if again or offer.before else ""
            change.files = ((say("common.this_devices_saves"), history.listing(
                offer.source, skip=linking.SYNCTHINGS_OWN if old else ())),
                            (say("common.the_synced_saves"), history.listing(offer.target)))
            plan = linking.make_accept_plan(game, offer.source, offer.target, "synced", create,
                                            **more)
        elif plan.here == "missing" and not create:
            change.choice = "create"
            plan = linking.make_accept_plan(game, offer.source, offer.target, keep, True, **more)

        def action():
            problem = "" if old else syncthing.folder_problem(self._connect, offer.source)
            problem = problem or arrival_problem()  # more may have come since
            if problem:
                raise linking.LinkError(problem)
            if old:
                entry = migrate.accept(self._connect, self.state, self.journal, self.unsynced, offer,
                                       check.left_out, keep=keep, cloud_ok=bool(plan.warning))
            else:
                entry = linking.accept(game, offer.source, offer.target, self.journal, keep, create,
                                       cloud_ok=bool(plan.warning), unsynced=self.unsynced.prepare(
                                           self._connect, offer.target.name), again=again or offer.record)
            self.list.add([game], self.library.games)
            kept = [short(path) for path in (entry["backup"], entry["aside"]) if path]
            return "\n".join([say("changes_page.the_saves_are_linked")]
                             + [say("common.kept_as_a_backup", folder=k) for k in kept])

        change.action = None if change.choice else action
        self._fill(change, plan)
        if change.choice == "keep":  # the page shows both sides with their files
            change.notes = [note for note in change.notes if not any(side in note for side in plan.both)]
        if old:
            self._add_check(change, old, check)
        if change.choice == "create":
            change.notes.append(say("changes_page.this_folder_does_not_exist_here_yet", folder=short(offer.source)))
        return change

    # ------------------------------------------------------------ uninstalling

    def _installer_copies(self, leaving=0):
        """Return [(installing.InstallerCopy, name of its game now, why it can't be deleted or "")].
        leaving: the ID of a game that is being uninstalled, so it may still start from there."""
        copies = installing.installer_copies(self.state)
        if not copies:
            return []
        names, programs, unclear = {}, [], ""
        try:
            library, record = self.changes.scan(), self.changes.read()
            names = {game.app_id: game.name for game in library.games}
            programs = [(game.app_id, game.name, place) for game in library.games
                        for place in (game.exe, game.folder) if place]
            programs += [(game["app_id"], game["name"], steamchanges._program(game, self.changes.windows))
                         for game in record["games"] if not game.get("remove") and not game.get("switch")]
            programs += [(int(number), made["name"], made["exe"]) for number, made in record["switches"].items()]
            programs += [(game["app_id"], game["name"], game["exe"]) for game in record["games"]
                         if game.get("switch") and game["exe"]]
            if library.unread:
                unclear = say("changes_page.the_app_cant_read_steams_list_of_3")
        except linking.LinkError as error:
            unclear = str(error)
        found = []
        for copy in copies:
            starts = next((name for app_id, name, place in programs if app_id != leaving and place
                           and uninstalling._same_or_below(place, copy.folder)), "")
            shared = uninstalling.synced(copy.folder)
            found.append((copy, names.get(copy.app_id, copy.title), unclear or (
                say("changes_page.still_starts_from_this_folder_in_steam", game=starts) if starts else
                say("changes_page.is_synced_by_syncthing_so_deleting_it", folder=short(shared)) if shared else "")))
        return found

    def _uninstall_plan(self, app_id, folder=True, prefix=True, installer=True):
        game = next((g for g in self.library.games if g.app_id == app_id and not g.from_steam), None)
        if game is None:
            raise linking.LinkError(say("changes_page.this_game_is_not_in_steam_on"))
        vnsaves, transfer = self.settings.vnsaves, self.settings.transfer
        never = uninstalling.protected(self.library.folders, [
            self.root, Path(self.state or state_folder()), *(place for place in (vnsaves, transfer) if place)])
        backups = self._backups()
        copy, why = next(((copy, why) for copy, _, why in self._installer_copies(app_id)
                          if copy.app_id == app_id), (None, "")) if installer else (None, "")
        plan = uninstalling.make_plan(game, self.library.games, self.journal, backups, never, folder, prefix,
                                      installer=copy, installer_why=why)
        return game, plan

    def uninstall_choices(self, app_id):
        """Return the Plan with everything that could be deleted, for the user to choose from."""
        game, plan = self._uninstall_plan(app_id)
        return game, plan

    def uninstall(self, app_id, folder=True, prefix=True, for_good=True, installer=True):
        game, plan = self._uninstall_plan(app_id, folder, prefix, installer)
        change = Change(game.name, say("common.uninstall"), page="steam")
        change.problems = list(plan.problems)
        if self.journal.unfinished():
            change.problems.append(say("changes_page.a_change_was_interrupted_let_the_app"))
        try:
            self.changes.check_remove(app_id)
        except linking.LinkError as error:
            change.problems.append(str(error))
        if plan.link:
            source = Path(plan.link["source"])
            change.steps.append(
                say("changes_page.remove_the_link_at_the_synced_saves", folder=short(source))
                if any(uninstalling._same_or_below(source, place) for place in plan.deleted) else
                say("changes_page.stop_syncing_its_saves_and_copy_them", folder=short(source)))
        if plan.saves:
            change.steps.append(say("changes_page.copy_what_looks_like_saves_to", folder=short(plan.backup),
                                    files=commas(path.name for path in plan.saves)))
        change.steps.append(say("changes_page.remove_it_from_steam_the_next_time"))
        if plan.folder:
            words = {"folder": short(plan.folder), "size": storage.amount(plan.sizes[plan.folder])}
            change.steps.append(say("changes_page.delete_the_games_folder", **words) if for_good
                                else say("changes_page.move_to_the_the_games_folder", bin=deleting.bin_name(), **words))
        if plan.prefix:
            words = {"folder": short(plan.prefix), "size": storage.amount(plan.sizes[plan.prefix])}
            change.steps.append(say("changes_page.delete_its_proton_prefix", **words) if for_good
                                else say("changes_page.move_to_the_its_proton_prefix", bin=deleting.bin_name(),
                                         **words))
        if plan.installer:
            words = {"folder": short(plan.installer.folder), "size": storage.amount(plan.installer.size)}
            change.steps.append(say("changes_page.delete_its_installer", **words) if for_good
                                else say("changes_page.move_to_the_its_installer", bin=deleting.bin_name(), **words))
            if plan.installer.others:
                change.notes.append(say("changes_page.the_folder_of_the_installer_has_other"))
        change.notes.append(say("changes_page.the_synced_saves_and_the_game_on"))
        if plan.deleted or plan.installer:
            freed = sum(plan.sizes.values())
            change.notes.append(_after_deleting(freed, for_good))

        def action():
            done = uninstalling.uninstall(plan, game, self.journal, self.changes, for_good, state=self.state)
            return "\n".join(done + [say("changes_page.is_removed_from_steam_when_steam_restarts", game=game.name)])

        change.action = None if change.problems else action
        return change

    # ------------------------------------------------------------ storage

    def _unfinished(self):
        """Why nothing may be deleted now, or ""."""
        try:
            if self.journal.unfinished() or installing.Records(self.state).unfinished():
                return say("changes_page.a_change_was_interrupted_let_the_app_2")
        except linking.LinkError as error:
            return str(error)
        return ""

    def storage(self):
        """Return ([storage.Item], why nothing can be deleted now or "")."""
        vnsaves, transfer = self.settings.vnsaves, self._transfer()
        names = {Path(e["target"]).name: e["game"] for e in self.journal.active_links()}
        items = []
        if vnsaves is not None and vnsaves.is_dir():
            items += storage.save_backups(vnsaves, names, self.journal.entries()) \
                + storage.versions(vnsaves, names)
        try:
            record = self.changes.read()
            items += storage.steam_backups(self.changes.backups_folder,
                                           {record["restore"], record["backup"]} - {""})
        except linking.LinkError:
            pass  # without its record, the app can't tell which backups Steam's change needs
        problem = self._unfinished()
        if transfer:
            try:
                busy = {r["package"] for r in installing.Records(self.state).unfinished() if r.get("package")}
            except linking.LinkError:
                busy = None
            if busy is not None:
                items += storage.transfer_games(transfer, self.settings.device_id, self._senders(), busy)
        try:
            items += storage.installers(self._installer_copies(), short)
        except linking.LinkError:
            pass  # its records are damaged, which _unfinished says already
        if not problem:
            items += storage.leftovers(storage.waiting_folders(vnsaves, transfer, self.state),
                                       uninstalling.unfinished(self.state))
        return items, problem

    def storage_page(self):
        """Return ([storage.Group] of games, [storage.Item] of no game, why nothing can be deleted
        now or ""). Changes nothing, and reads the size of every game folder."""
        items, problem = self.storage()
        library = self.library or self.changes.scan()
        listed = [item.game for item in self.list.read(library.games) if item.on and item.game]
        try:
            mine = self.changes.mine()
        except linking.LinkError:
            mine = set()
        games = listed + [g for g in library.games if g.app_id in mine and g not in listed and g.folder]
        never = uninstalling.protected(library.folders, [
            self.root, Path(self.state or state_folder()),
            *(place for place in (self.settings.vnsaves, self.settings.transfer) if place)])
        sizes = {}
        for game in games:
            if game.from_steam:
                fits = game.folder and game.folder.parent.name == "common" and game.folder.is_dir()
                sizes[game.app_id] = (deleting.size(game.folder), "") if fits else (0, "")
                continue
            why = uninstalling.folder_problem(game.folder, game, library.games, never) \
                if game.folder and game.folder.is_dir() else say("changes_page.its_folder_is_missing")
            sizes[game.app_id] = (0, why) if why else (deleting.size(game.folder), "")
        active = self.journal.active_links()
        owners = {entry["id"]: number for number, entry in linking.links_by_game(active, library.games).items()}
        linked = [(e["game"], Path(e["target"]), owners.get(e["id"], 0)) for e in active]
        groups, others = storage.group(items, games, linked, sizes)
        return groups, others, problem

    def delete_plan(self, keys=(), kind="", before=None, for_good=True, group=None):
        """Delete these items, or of one kind everything from before a time. group: only of this
        game, or "" for what belongs to no game."""
        items, problem = self.storage()
        chosen = [(item, list(item.parts)) for item in items if item.key in keys]
        if kind:
            before = float("inf") if before is None else before
            chosen += [(item, [p for p in item.parts if p.when < before]) for item in items
                       if item.kind == kind and item.key not in keys
                       and (group is None or saves.title(item.group) == saves.title(group))]
        blocked = [item.blocked for item, _ in chosen if item.blocked]
        chosen = [(item, parts) for item, parts in chosen if parts and not item.blocked]
        title = group if group else storage.kinds()[kind][0] if kind else \
            chosen[0][0].title if len(chosen) == 1 else say("common.storage")
        size = sum(part.size for _, parts in chosen for part in parts)
        change = Change(title, say("common.delete_for_good") if for_good
                        else say("changes_page.move_to_the", bin=deleting.bin_name()),
                        page="storage")
        if problem:
            change.problems = [problem]
        if not chosen:
            change.problems.append(blocked[0] if blocked else say("changes_page.there_is_nothing_to_delete") if not kind else
                                   say("changes_page.nothing_of_this_kind_is_older_than"))
            return change
        for item, parts in chosen:
            words = {"game": item.title, "size": storage.amount(sum(p.size for p in parts)),
                     "date": formats.day(max(p.when for p in parts))}
            whole_item = len(parts) == len(item.parts) and item.kind != storage.VERSIONS
            if for_good:
                step = say("changes_page.delete_the_installer_of", **words) if item.kind == storage.INSTALLERS else \
                    say("changes_page.delete", **words) if whole_item else \
                    say("changes_page.delete_old_versions_of", count=len(parts), **words)
            else:
                words["bin"] = deleting.bin_name()
                step = say("changes_page.move_the_installer_of_to_the", **words) \
                    if item.kind == storage.INSTALLERS else \
                    say("changes_page.move_item_to_the", **words) if whole_item else \
                    say("changes_page.move_old_versions_of_to_the", count=len(parts), **words)
            change.steps.append(step)
        whole = {item.key for item, parts in chosen if len(parts) == len(item.parts)}
        for game in storage.last_backups(items, whole):
            change.warn(say("changes_page.warning_this_deletes_the_last_backup_of", game=game))
        if any(item.kind == storage.TRANSFER for item, _ in chosen):
            change.notes.append(say("changes_page.a_game_in_the_transfer_folder_is"))
        if any(item.kind == storage.INSTALLERS for item, _ in chosen):
            change.notes.append(say("changes_page.this_device_cant_send_or_repair_the"))
        change.notes += [item.text for item, _ in chosen if item.kind == storage.INSTALLERS]
        change.notes.append(_after_deleting(size, for_good))
        paths = [part.path for _, parts in chosen for part in parts]

        def action():
            with lock("changes", self.state), lock("transfer", self.state,
                                                   say("changes_page.a_game_is_being_sent_or_installed")):
                now, problem = self.storage()
                if problem:
                    raise linking.LinkError(problem)
                listed = {os.path.normcase(str(p.path)): (p, item.kind) for item in now for p in item.parts
                          if not item.blocked}
                gone, freed = 0, 0
                for path in paths:
                    part, sort = listed.get(os.path.normcase(str(path)), (None, ""))
                    if part is None:
                        continue  # it went away meanwhile, or is needed now
                    if sort == storage.INSTALLERS:
                        installing.delete_installer(self.state, part.path, for_good)
                    else:
                        deleting.delete(part.path, for_good)
                    gone, freed = gone + 1, freed + part.size
            if not gone:
                return say("changes_page.nothing_was_deleted_it_was_gone_already")
            return (say("changes_page.deleted_items_was_freed", count=gone, size=storage.amount(freed)) if for_good
                    else say("changes_page.moved_items_to_the", count=gone, bin=deleting.bin_name()))

        change.action = None if change.problems else action
        change.alone = True
        return change

    # ------------------------------------------------------------ sending games

    def _senders(self):
        vnsaves = self.settings.vnsaves
        if vnsaves is None or not vnsaves.is_dir():
            return {}
        return {note["id"]: note["device"] for note in notes.read_others(vnsaves, self.settings.device_id)}

    def _transfer(self):
        transfer = self.settings.transfer
        return transfer if transfer is not None and transfer.is_dir() else None

    def incoming(self):
        """The games that other devices sent, and how much of each is here."""
        transfer = self._transfer()
        if transfer is None:
            return []
        return transfers.incoming(transfer, self.settings.device_id, self._senders(), self._connect)

    def outgoing(self):
        """The games that this device sent, and how far each is on each device."""
        transfer = self._transfer()
        return transfers.outgoing(transfer, self.settings.device_id, self._connect) if transfer else []

    def _interrupted(self):
        try:
            unfinished = installing.Records(self.state).unfinished()
        except linking.LinkError as error:
            return [attention.Item(say("changes_page.an_install"), str(error), kind=attention.RESUME)]
        return [attention.Item(record["title"], say("changes_page.its_install_was_interrupted_the_app"),
                               kind=attention.RESUME) for record in unfinished]

    # ------------------------------------------------------------ verify, repair and reinstall

    def from_other(self, app_id):
        """What is known about a game that came from another device, or None."""
        found = installing.Records(self.state).installed(app_id)
        if not found:
            return None
        record, transfer = found[-1], self._transfer()
        if record.get("installer") and not os.path.lexists(record["target"]):
            return None  # the installer was deleted, so there is nothing to compare
        info = FromOther(app_id, record["title"], self._senders().get(record["sender"], say("devices.another")),
                         len(record["files"]), int(record["at"]))
        if transfer is None:
            return info
        mine = [r for r in resend.requests(transfer)
                if r["device"] == self.settings.device_id and r["install"] == record["id"]]
        answers = [(key, text) for key, (install, text) in
                   resend.answers(transfer, self.settings.device_id).items() if install == record["id"]]
        problem_id, problem = answers[0] if answers and not mine else ("", "")
        arriving = next((item for item in self.incoming() if item.mode
                         and self._purpose(item.path).get("install") == record["id"]), None)
        if mine:
            info = replace(info, asked=mine[-1]["mode"], asked_files=len(mine[-1]["files"]),
                           request=mine[-1]["id"], status=resend.status(transfer, mine[-1]["id"]),
                           asked_at=mine[-1]["asked"])
        elif problem:
            info = replace(info, problem=problem, request=problem_id)
        return replace(info, arriving=arriving)

    @staticmethod
    def _purpose(path):
        try:
            found = packing.read(Path(path))
        except linking.LinkError:
            return {}
        return (found.purpose or {}) if found else {}

    def verify(self, app_id, progress=None):
        found = installing.Records(self.state).installed(app_id)
        if not found:
            raise linking.LinkError(say("changes_page.the_app_does_not_know_this_games"))
        return installing.verify(found[-1], progress)

    def ask_again(self, app_id, mode, names=()):
        """Ask the device that sent the game for files again. It sends them by itself, or asks first."""
        if self.preview:
            raise linking.LinkError(say("changes_page.this_is_only_a_preview_nothing_was"))
        found, transfer = installing.Records(self.state).installed(app_id), self._transfer()
        if not found or transfer is None:
            raise linking.LinkError(say("changes_page.the_transfer_folder_is_not_set_up"))
        record, own_id = found[-1], self.settings.device()["id"]
        for old in resend.requests(transfer):
            if old["device"] == own_id and old["install"] == record["id"]:
                resend.forget(transfer, old["id"])  # only the newest one counts
        for request_id in resend.answers(transfer, own_id):
            resend.forget(transfer, request_id)
        resend.ask(transfer, own_id, record, mode, names)
        try:
            syncthing.scan_transfer(self._connect())
        except syncthing.SyncthingError:
            pass
        sender = self._senders().get(record["sender"]) or say("devices.the_other")
        return say("changes_page.asked_for_these_files_they_arrive_under", device=sender) \
            if mode == packing.REPAIR else \
            say("changes_page.asked_for_the_whole_game_it_arrives", device=sender)

    def asked_for_game(self, key):
        """Return (the request of this device for a game that it does not have, why the other device
        can't send it, the game if it is on its way), or (None, "", None).

        The request also has "status" (see resend.status) and "to_name", the name of the other device.
        """
        transfer = self._transfer()
        if transfer is None:
            return None, "", None
        own_id = self.settings.device_id or ""  # only looking makes up no ID
        arriving = next((item for item in self.incoming() if item.title and "name-" + (
            saves.plain(item.title) or item.title) == key and self._purpose(item.path).get("mode") == packing.GET
            and self._purpose(item.path).get("device") == own_id), None)
        mine = [r for r in resend.requests(transfer) if r["device"] == own_id and r.get("game") == key]
        if mine:
            return dict(mine[-1], status=resend.status(transfer, mine[-1]["id"]),
                        to_name=self._senders().get(mine[-1]["to"], "The other device")), "", arriving
        refused = [problem for _, (install, problem) in resend.answers(transfer, own_id).items()
                   if install == "" and problem]
        return None, refused[-1] if refused else "", arriving

    def ask_for_game(self, key, device, installer=False):
        """Ask another device that links a game to send it. installer: its installer, in place of the
        installed game."""
        transfer = self._transfer()
        item = next((i for i in self.list.read(self.library.games) if i.key == key and i.on), None)
        if item is None:
            raise linking.LinkError(say("changes_page.this_game_is_not_on_the_list"))
        to = item.holders.get(device)
        change = Change(item.title, say("changes_page.ask_for_it"))
        if transfer is None:
            change.problems.append(say("changes_page.the_transfer_folder_is_not_set_up_2"))
        if not to:
            change.problems.append(say("changes_page.does_not_have_this_game_in_steam", device=device))
        change.steps = [say("changes_page.ask_to_send_the_installer_of_through", device=device, game=item.title)
                        if installer else
                        say("changes_page.ask_to_send_through_the_transfer_folder", device=device, game=item.title)]
        change.notes = [say("changes_page.sends_it_by_itself_unless_it_is", device=device)]
        if installer:
            change.notes.append(say("changes_page.it_sends_the_installer_it_knows_the"))

        def action():
            own_id = self.settings.device()["id"]
            for old in resend.requests(transfer):
                if old["device"] == own_id and old.get("game") == key:
                    resend.forget(transfer, old["id"])  # only the newest one counts
            for request_id, (install, _) in resend.answers(transfer, own_id).items():
                if install == "":
                    resend.forget(transfer, request_id)
            resend.ask_for_game(transfer, own_id, to, key, item.title, installer)
            try:
                syncthing.scan_transfer(self._connect())
            except syncthing.SyncthingError:
                pass
            return say("changes_page.asked_for_it_arrives_under_needs_attention", device=device, game=item.title)

        change.action = None if change.problems else action
        change.alone = True
        return change

    def forget_request(self, request_id):
        if self.preview:
            raise linking.LinkError(say("changes_page.this_is_only_a_preview_nothing_was"))
        transfer = self._transfer()
        if transfer is not None:
            resend.forget(transfer, request_id)

    def put_back_plan(self, path):
        """Show what putting back files that were sent again would do. Changes nothing."""
        transfer, path = self._transfer(), Path(path)
        package = packing.read(path) if transfer and path.parent == transfer else None
        if package is None or not package.purpose:
            raise linking.LinkError(say("changes_page.these_files_are_not_in_the_transfer"))
        install = next((r for r in installing.Records(self.state).all()
                        if r["id"] == package.purpose["install"]), None)
        if install is None:
            raise linking.LinkError(say("changes_page.the_app_does_not_know_the_game"))
        words = {"count": len(package.files), "folder": short(install["target"])}
        step = say("changes_page.put_back_files_in", **words) \
            if package.purpose["mode"] == packing.REPAIR else \
            say("changes_page.put_back_all_files_of_the_game", **words)
        return Change(package.title, say("common.put_them_back"), [
            step,
            say("changes_page.remove_them_from_the_transfer_folder_which")],
            [say("changes_page.only_files_that_were_sent_before_are"),
             say("changes_page.other_files_that_changed_here_are_copied"),
             say("changes_page.close_the_game_first")])

    def put_back(self, path, progress=None):
        if self.preview:
            raise linking.LinkError(say("changes_page.this_is_only_a_preview_nothing_was"))
        installing.recover(self.changes, self.state)
        package = packing.read(Path(path))
        if package is None:
            raise linking.LinkError(say("changes_page.these_files_are_not_in_the_transfer"))
        return installing.put_back(package, self.state, progress, backups=self._backups())

    def _backups(self):
        """The folder for copies of what is deleted or replaced."""
        vnsaves = self.settings.vnsaves
        return linking.backups_folder(vnsaves / "x") if vnsaves else Path(self.state or state_folder()) / "backups"

    def _asked_here(self):
        """Requests for files that this device has to send again, if it has to ask the user first, or
        if no helper is running to send them by itself. Else how far the helper is with them."""
        transfer = self._transfer()
        if transfer is None:
            return []
        senders = self._senders()
        wanted = self._installers_wanted(transfer, senders)
        if not self.settings.ask_before_sending_again and deck.helper_runs(self.state):
            return list(wanted.values()) + [attention.Item(r["title"], self._sending_text(
                senders.get(r["device"], say("devices.another_start")), resend.status(transfer, r["id"])),
                kind=attention.SENDING, asked=r["id"])
                for r in resend.for_me(transfer, self.settings.device_id, self.state) if r["id"] not in wanted]
        if wanted:
            return list(wanted.values()) + [i for i in self._asked_items(transfer, senders) if i.asked not in wanted]
        return self._asked_items(transfer, senders)

    def _sent_as_asked(self):
        """Games that another device asked for, which this device packed. They stay in the transfer
        folder until that device has installed them."""
        transfer = self._transfer()
        if transfer is None:
            return []
        senders, found = self._senders(), []
        for path in packing.packages(transfer):
            try:
                package = packing.read(path)
            except linking.LinkError:
                continue
            purpose = (package.purpose or {}) if package else {}
            if package and package.device == self.settings.device_id and purpose.get("mode") == packing.GET:
                found.append(attention.Item(package.title,
                                            say("changes_page.copied_for_as_it_asked_it_is",
                                                device=senders.get(purpose["device"], say("devices.another"))),
                                            kind=attention.ON_ITS_WAY, asked=package.number))
        return found

    def _installers_wanted(self, transfer, senders):
        """{request ID: Item} for requests for an installer that this device does not know."""
        self.library = self.library or self.changes.scan()
        games = self.library.games
        return {r["id"]: attention.Item(r["title"],
                                        say("changes_page.asks_for_its_installer_the_app_does",
                                            device=senders.get(r["device"], say("devices.another_start"))),
                                        kind=attention.INSTALLER_WANTED,
                                        asked=r["id"])
                for r in resend.for_me(transfer, self.settings.device_id, self.state)
                if resend.wants_installer(r, self.state, lambda key: self.list.find(key, games))}

    def _asked_items(self, transfer, senders):
        def text(request):
            who = senders.get(request["device"]) or say("devices.another_start")
            if request["mode"] == packing.GET:
                return say("changes_page.asks_for_its_installer_because_it_does", device=who) \
                    if request.get("installer") else \
                    say("changes_page.asks_for_this_game_because_it_does", device=who)
            return say("changes_page.asks_for_files_again", device=who,
                       count=len(request["files"])) if request["mode"] == packing.REPAIR else \
                say("changes_page.asks_for_the_whole_game_again", device=who)

        return [attention.Item(r["title"], text(r), kind=attention.RESEND, asked=r["id"])
                for r in resend.for_me(transfer, self.settings.device_id, self.state)]

    @staticmethod
    def _sending_text(who, status):
        if status is None or status["state"] == resend.RECEIVED:
            return say("changes_page.asks_for_it_the_app_sends_it", device=who)
        if status["state"] == resend.WAITING:
            return say("changes_page.asks_for_it_but_it_has_to", device=who, text=status["text"])
        words = {"device": who, "done": transfers.gb(status["done"]),
                 "time": formats.clock(status["at"])}
        return say("changes_page.copying_it_into_the_transfer_folder_for", size=transfers.gb(status["size"]),
                   **words) if status["size"] else \
            say("changes_page.copying_it_into_the_transfer_folder_for_2", **words)

    def installer_wanted(self, request_id):
        """True if a request is for an installer that this device does not know, so the user chooses it."""
        transfer = self._transfer()
        request = next((r for r in resend.for_me(transfer, self.settings.device_id, self.state)
                        if r["id"] == request_id), None) if transfer else None
        if request is None:
            return False
        self.library = self.library or self.changes.scan()
        games = self.library.games
        return resend.wants_installer(request, self.state, lambda key: self.list.find(key, games))

    def send_again(self, request_id, progress=None, installer=None):
        """Send the files that another device asked for. The original is only read. installer: the one
        that the user chose, for a request for an installer."""
        if self.preview:
            raise linking.LinkError(say("changes_page.this_is_only_a_preview_nothing_was"))
        transfer = self._transfer()
        request = next((r for r in resend.for_me(transfer, self.settings.device_id, self.state)
                        if r["id"] == request_id), None) if transfer else None
        if request is None:
            raise linking.LinkError(say("changes_page.this_request_is_not_there_any_more"))
        self.library = self.library or self.changes.scan()
        games = self.library.games
        path = resend.answer(request, transfer, self.settings.device_id, self.state,
                             self.settings.vnsaves, games, progress,
                             find=lambda key: self.list.find(key, games), installer=installer,
                             art=self._pictures, sort_name=self.changes.sort_name)
        try:
            syncthing.scan_transfer(self._connect())
        except syncthing.SyncthingError:
            pass
        return path

    def set_ask_before_sending_again(self, ask):
        if self.preview:
            raise linking.LinkError(say("changes_page.this_is_only_a_preview_nothing_was"))
        self.settings.ask_before_sending_again = ask
        return ask

    def send_plan(self, name, installer="", as_name="", include=frozenset()):
        """Show what would be sent of a game. Changes nothing."""
        self.library = self.library or self.changes.scan()
        game = self._game(name)
        if not game.exe or not game.folder:
            raise linking.LinkError(say("changes_page.the_app_does_not_know_the_exe"))
        exe, folder = (Path(installer), Path(installer).parent) if installer else (game.exe, game.folder)
        transfer = self.settings.transfer
        plan = packing.make_plan(name, folder, exe, transfer, self.settings.vnsaves,
                                 installer=bool(installer), name=as_name, send=include,
                                 others=self.library.games)
        plan.art = self._pictures(game.app_id)
        plan.sort_as = self.changes.sort_name(game.app_id)
        if transfer is None:
            plan.problems.insert(0, say("changes_page.sending_games_is_not_set_up_on"))
        devices = ()
        try:
            client = self._connect()
            names = {d["deviceID"]: d.get("name") or say("common.no_name") for d in client.call("/rest/config/devices")}
            own = client.call("/rest/system/status")["myID"]
            folder_now = syncthing.transfer_folder(client)
            devices = tuple(names.get(d["deviceID"], say("common.no_name")) for d in (folder_now or {}).get(
                "devices", []) if d["deviceID"] != own)
            if transfer is not None and not devices:
                plan.problems.append(say("changes_page.no_other_device_gets_games_yet_choose"))
        except syncthing.SyncthingError as error:
            plan.warnings.append(say("changes_page.the_app_cant_tell_which_devices_get", problem=error))
        plan.problems[:] = [short_text(text) for text in plan.problems]
        plan.warnings[:] = [short_text(text) for text in plan.warnings]
        return Sending(plan, name, str(installer or ""), frozenset(include), devices, str(game.exe))

    def _pictures(self, app_id):
        """{slot: contents} of a game's pictures in Steam, to send with it. Without them if unreadable."""
        try:
            return dict(self.changes.art(app_id))
        except (linking.LinkError, OSError, vdf.VdfError):
            return {}

    def send(self, sending, progress=None):
        """Put a copy of the game into the transfer folder. The game itself is not changed."""
        if self.preview:
            raise linking.LinkError(say("changes_page.this_is_only_a_preview_nothing_was"))
        path = packing.pack(sending.plan, self.settings.transfer, self.settings.device()["id"],
                            self.state, progress)
        try:
            syncthing.scan_transfer(self._connect())
        except syncthing.SyncthingError:
            pass  # Syncthing finds it by itself soon
        return path

    def stop_sending(self, path):
        """Take a game that this device sent back out of the transfer folder."""
        transfer, path = self._transfer(), Path(path)
        package = packing.read(path) if transfer and path.parent == transfer else None
        if package is None or package.device != self.settings.device_id:
            raise linking.LinkError(say("changes_page.this_game_is_not_in_the_transfer"))

        def action():
            with lock("transfer", self.state, say("changes_page.a_game_is_being_sent_or_installed")):
                installing._remove_package(path)
            return say("changes_page.is_not_sent_any_more_the_game", game=package.title)

        return Change(package.title, say("changes_page.stop_sending_it"), [
            say("changes_page.remove_its_copy_from_the_transfer_folder")],
            [say("changes_page.a_device_that_installed_it_already_keeps")], action=action, alone=True)

    def install_plan(self, path, place=None, title="", account="", japanese=False, sync=True, art=None,
                     leproc="", older=False):
        """Show how a game from another device would be installed. Changes nothing."""
        transfer, path = self._transfer(), Path(path)
        package = packing.read(path) if transfer and path.parent == transfer else None
        if package is None:
            raise linking.LinkError(say("changes_page.this_game_is_not_in_the_transfer"))
        accounts = tuple(steamchanges.accounts(self.root))
        if not account and len(accounts) > 1:
            account = accounts[0]
        place = Path(place or self.settings.games or Path(self.root) / "steamapps" / "common")
        plan = installing.make_plan(package, place, self.changes, transfer, self.settings.vnsaves,
                                    account, title, japanese, sync, art, leproc, older)
        plan.problems[:] = [short_text(text) for text in plan.problems]
        return Installing(plan, str(path), self._senders().get(package.device, say("devices.another")),
                          place, accounts)

    def install(self, installing_now, progress=None):
        """Install it. Its entry waits for a restart of Steam."""
        if self.preview:
            raise linking.LinkError(say("changes_page.this_is_only_a_preview_nothing_was"))
        installing.recover(self.changes, self.state)
        plan = installing_now.plan
        installing.install(plan, self.changes, self.state, progress)
        self.settings.games = plan.target.parent
        if plan.leproc:
            self.settings.locale_emulator = plan.leproc
        return say("changes_page.waits_for_a_restart_of_steam", game=plan.title)

    def recover_installs(self):
        def action():
            return "\n".join(installing.recover(self.changes, self.state)) or say("changes_page.nothing_was_left_to_do")

        return Change(say("changes_page.an_interrupted_install"), say("common.repair"), [
            say("changes_page.finish_each_install_whose_game_is_in"), say("changes_page.take_back_the_copy_of_any_other")],
            action=action, alone=True)

    # ------------------------------------------------------------ settings

    def login_state(self):
        return startup.state(self.state)

    def start_at_login(self, on=True):
        windows = startup.system() == "win32"
        if not on:
            def stop():
                startup.disable()
                return say("changes_page.the_app_does_not_start_at_login") \
                    if windows else say("changes_page.the_helper_was_stopped_and_does_not")

            return Change(say("common.settings"), say("changes_page.stop_it"), [
                say("changes_page.take_shiroha_chan_off_the_programs_that") if windows else
                say("changes_page.stop_the_helper_now_and_dont_start")], action=stop)

        def start():
            startup.enable(self.state)
            return say("changes_page.the_app_starts_the_next_time_you") if windows \
                else say("changes_page.the_helper_is_running_and_starts_at")

        return Change(say("common.settings"), say("changes_page.start_it_at_login"), [
            say("common.copy_this_version_of_the_app_to", folder=short(self.store.path.parent / "app")),
            say("changes_page.add_it_to_the_programs_that_windows") if windows else
            say("common.start_the_helper_now_and_at_every"),
        ], [say("changes_page.it_only_looks_after_the_games_on"),
            say("changes_page.it_keeps_using_this_version_until_you")], action=start)

    # ------------------------------------------------------------ leaving

    def leave(self):
        """Stop using the app on this device. Every linked game uses its own folder again."""
        self.library = self.library or self.changes.scan()

        def linked():
            return self.journal.active_links() + self.journal.cloud_links()

        entries = linked()
        change = Change(say("changes_page.stop_using_shiroha_chan_here"), say("changes_page.stop_using_it"),
                        alone=False)
        if self.journal.unfinished():
            change.problems.append(say("changes_page.a_change_was_interrupted_repair_it_under"))
        found = {entry["id"]: linking.game_of(entry, self.library.games) for entry in entries}
        games = {number: game and self.played(game) for number, game in found.items()}
        for entry in entries:
            game = games[entry["id"]]
            if game is None:
                change.problems.append(sentences(
                    say("changes_page.is_linked_but_not_in_steam_here", game=entry["game"]),
                    say("changes_page.stop_syncing_it_on_its_page_first") if entry in self._left_over() else
                    say("changes_page.the_app_cant_reach_its_save_folder")))
                continue
            if entry["kind"] != "cloud" and linking.lost(entry, game):
                change.steps.append(say("changes_page.stop_syncing_its_link_is_gone_already", game=entry["game"]))
                continue
            change.problems += linking.change_problems(entry, game)
            change.steps.append(say("changes_page.stop_syncing_copy_its_current_saves_back", game=entry["game"],
                                    folder=short(entry["source"])))
        windows = startup.system() == "win32"
        if startup.state(self.state) != startup.OFF:
            change.steps.append(say("changes_page.take_shiroha_chan_off_the_programs_that") if windows
                                else say("changes_page.stop_the_helper_and_dont_start_it"))
        change.steps.append(say("changes_page.tell_your_other_devices_that_this_device"))
        change.notes = [
            say("changes_page.your_games_their_entries_in_steam_all"),
            say("changes_page.syncthing_is_not_changed_if_you_want",
                folders=ands((syncthing.LABEL, syncthing.TRANSFER_LABEL))),
            say("changes_page.to_use_the_app_again_open_it")]

        def publish():
            if self.settings.vnsaves and self.settings.vnsaves.is_dir():
                attention.publish(self.settings, self.journal, self.store, self.library.games, waiting=[])

        def action():
            if {entry["id"] for entry in linked()} != set(games):
                raise linking.LinkError(say("changes_page.your_linked_games_have_changed_since_this"))
            done = []
            for entry in entries:
                game = games[entry["id"]]
                try:
                    if entry["kind"] != "cloud" and linking.lost(entry, game):
                        linking.forget(entry, self.journal)
                    else:
                        linking.undo(entry, self.journal, game)
                except (linking.LinkError, OSError) as error:
                    if not done:
                        raise
                    publish()
                    raise linking.LinkError(say("changes_page.these_games_use_their_own_folders_again",
                                                game=entry["game"], problem=str(error).rstrip("."), done=commas(done),
                                                linked=commas(e["game"] for e in entries[len(done):]))) from error
                done.append(entry["game"])
            self.settings.left = True
            if startup.state(self.state) != startup.OFF:
                startup.disable()
            publish()
            return sentences(say("changes_page.this_device_stopped_using_shiroha_chan"),
                             say("changes_page.these_games_use_their_own_folders_again_2", games=commas(done)) if done
                             else say("changes_page.no_game_was_linked_here"))

        change.action = None if change.problems else action
        return change

    def come_back(self):
        """Use the app on this device again, after leave()."""
        def action():
            self.settings.left = False
            return say("changes_page.the_app_looks_after_your_games_here")

        return Change(say("changes_page.use_shiroha_chan_here_again"), say("common.use_it_again"), [
            say("changes_page.let_the_app_look_after_the_games")], action=action)

    def can_uninstall(self):
        from . import removing
        return removing.available(self.state)

    def start_uninstaller(self):
        """Open the uninstaller of the app. It shows what it would do, and asks."""
        from . import removing
        removing.start(self.state, self.changes.client.game_mode())

    # ------------------------------------------------------------ builds of the app

    def build_sent(self):
        """Return (this device can send its build, when it did so or None)."""
        vnsaves = self.settings.vnsaves
        ready = vnsaves is not None and vnsaves.is_dir()
        return ready, builds.sent(self.settings) if ready else None

    def send_build(self):
        def action():
            builds.send(self.settings)
            return say("changes_page.your_other_devices_get_this_build_through")

        return Change(say("common.send_this_build"), say("common.send_this_build"), [
            say("changes_page.put_a_copy_of_this_build_of"),
            say("changes_page.offer_it_on_your_other_devices_nothing")],
            action=action)

    def dont_send_build(self):
        """Don't offer to send this version any more. The next one is offered again."""
        if not self.preview:
            self.settings.not_sending = __version__

    def install_build(self):
        found = builds.offer(self.settings, self.state)
        if found is None:
            raise linking.LinkError(say("changes_page.this_build_is_not_offered_any_more"))
        official = builds.official(found)

        def action():
            builds.install(found, self.state)
            return say("changes_page.the_new_build_is_installed_and_the")

        change = Change(say("changes_page.update_shiroha_chan"), say("common.update"), [
            say("changes_page.check_that_the_build_from_arrived_complete", version=found.version, device=found.device),
            say("changes_page.run_its_self_test_which_only_uses"),
            say("changes_page.install_it_and_restart_the_helper_your"),
        ], action=action, alone=True)
        if official == builds.OFFICIAL:
            change.notes.append(say("changes_page.this_is_the_official_version", version=found.version))
        else:
            change.warn(sentences(say("changes_page.this_is_not_an_official_version")
                                  if official == builds.OTHER else say("changes_page.not_known_if_it_is_official"),
                                  say("changes_page.only_go_on_if_you_sent_this")))
        change.notes.append(say("changes_page.if_anything_fails_the_version_stays"))
        return change

    # ------------------------------------------------------------ conflicts and older saves

    def _entry_for_folder(self, folder):
        entry = next((e for e in self.journal.active_links()
                      if Path(e["target"]).name == folder), None)
        if entry is None:
            raise linking.LinkError(say("changes_page.this_game_is_not_linked_on_this"))
        return entry

    def conflicts(self, folder):
        """Return a Choice for each conflict in one game's synced folder, with the question on top."""
        entry = self._entry_for_folder(folder)
        found = history.conflicts(entry["target"])
        own, owners = syncthing.conflict_owners(self._connect, folder, found)
        if not found:
            return []
        named = all(now for now, _ in owners)
        # The same order on every card, whichever device has the newer version of that file.
        devices = next(((aside, now) for now, aside in owners if now), ())

        def from_device(items, device):
            """Keep each file as one device has it. Of several copies from it, the newest one."""
            groups = {}
            for item, (now, aside) in items:
                groups.setdefault(item.original, []).append((item, now, aside))
            picks = []
            for group in groups.values():
                chosen = None
                if not any(now == device for _, now, _ in group):
                    theirs = [item for item, _, aside in group if aside == device]
                    chosen = max(theirs, key=lambda item: item.other[1]) if theirs else None
                picks += [(item, "copy" if item is chosen else "current") for item, _, _ in group]
            return picks

        def answers(items, use):
            if use:  # items: [(conflict, (device of the current save, device of the copy))]
                found = [(
                    say("changes_page.use_the_saves_from", device=device) if len(items) > 1 else
                    say("changes_page.use_the_save_from", device=device),
                    partial(self.resolve, folder, from_device(items, device),
                            device, next(d for d in devices if d != device), own))
                    for device in devices]
                now = [(item, "current") for item, _ in items]
                if len(items) > 1 and all(from_device(items, d) != now for d in devices):
                    # The game uses some saves from each device now.
                    found.append((say("changes_page.keep_the_mix_that_the_game_uses"),
                                  partial(self.resolve, folder, now)))
                return tuple(found)
            gone = all(item.current is None for item, _ in items)
            both = [(say("changes_page.keep_the_saves_that_the_game_uses"), "current"),
                    (say("changes_page.use_all_that_were_set_aside"), "copy")] if len(items) > 1 else \
                [(say("changes_page.leave_it_deleted") if gone else say("changes_page.keep_the_one_the_game_uses_now"),
                  "current"),
                 (say("changes_page.use_the_one_set_aside"), "copy")]
            both = [(text, [(item, keep) for item, _ in items]) for text, keep in both]
            return tuple((text, partial(self.resolve, folder, picks)) for text, picks in both
                         if not history.resolve_problem(picks))

        pairs = list(zip(found, owners))
        choices = [Choice(say("changes_page.you_saved_on_both_devices_before_they"),
                          say("changes_page.choose_which_devices_saves_to_keep_both")) if named else
                   Choice(say("changes_page.the_same_file_was_saved_on_two"),
                          say("changes_page.choose_which_one_to_keep_all_your"))]
        if len(pairs) > 1:
            choices.append(Choice(say("changes_page.all_files_at_once", count=len(pairs)),
                                  say("changes_page.or_choose_for_each_one_below"),
                                  answers(pairs, named)))
        for item, (now, aside) in pairs:
            current, other = item.current and _when(item.current[1]), _when(item.other[1])
            lines = {aside: say("changes_page.saved", device=aside, time=other),
                     now: say("changes_page.saved_the_game_uses_this_one_now", device=now, time=current)}
            choices.append(Choice(item.original, "\n".join(lines[d] for d in devices) if now else "\n".join((
                                      say("changes_page.the_game_uses_now_saved", time=current) if current else
                                      say("changes_page.the_game_uses_now_nothing_because_it"),
                                      say("changes_page.set_aside_by_syncthing_saved", time=other))),
                                  answers([(item, (now, aside))], bool(now))))
        return choices

    def resolve(self, folder, picks, device="", other="", own=""):
        """picks: see history.resolve. If the names are known, device is the one whose saves are
        kept, other is the other one, and own is this one."""
        entry = self._entry_for_folder(folder)
        game = self._game_of(entry)
        replaced = [item.original for item, k in picks if k == "copy"]
        kept = list(dict.fromkeys(item.original for item, k in picks
                                  if k == "current" and item.original not in replaced))
        names = {"copy": listing(replaced), "current": listing(kept)}

        def changed():
            there = history.conflicts(entry["target"])
            return "" if all(item in there for item, _ in picks) else \
                say("changes_page.these_saves_have_changed_just_now_go")

        def action():
            if changed():
                raise linking.LinkError(changed())
            done = history.resolve(entry, picks, self.journal, game)
            return say("changes_page.all_saves_from_before_are_kept_in", folder=short(done["backup"]))

        many = {"copy": len(replaced) > 1, "current": len(kept) > 1}
        if device:
            steps = [say("changes_page.back_up_all_current_saves_on_this", device=other)
                     if len(picks) > 1 else
                     say("changes_page.back_up_all_current_saves_on_this_2", device=other)]
            if names["copy"]:
                words = {"files": names["copy"], "device": device}
                steps.append(say("changes_page.replace_with_the_ones_from", **words) if many["copy"] else
                             say("changes_page.replace_with_the_one_from", **words))
            if names["current"]:
                words = {"files": names["current"], "device": device}
                steps.append(say("changes_page.keep_the_current_already_the_ones_from", **words)
                             if many["current"] else
                             say("changes_page.keep_the_current_already_the_one_from", **words))
            title = say("changes_page.use_the_saves_from", device=device) if len(picks) > 1 else \
                say("changes_page.use_the_save_from", device=device)
            steps.append(say("changes_page.syncthing_then_makes_the_same_change_on", device=other if device == own
                             else device))
        else:
            steps = [say("changes_page.back_up_all_current_saves_on_this_3")]
            if names["copy"]:
                steps.append(say("changes_page.replace_with_the_ones_set_aside", files=names["copy"]) if many["copy"] else
                             say("changes_page.replace_with_the_one_set_aside", files=names["copy"]))
                title = say("changes_page.use_the_ones_set_aside") if many["copy"] else say("changes_page.use_the_one_set_aside")
            else:
                steps.append(say("changes_page.keep_as_the_game_has_it_now", files=names["current"]))
                title = say("changes_page.keep_the_ones_the_game_uses_now") if many["current"] else \
                    say("changes_page.keep_the_one_the_game_uses_now")
            steps.append(say("changes_page.syncthing_then_makes_the_same_change_on_2"))
        problem = history.resolve_problem(picks) or changed()
        return Change(title, title, steps, problems=[problem] if problem else
                      linking.change_problems(entry, game), action=action)

    def older_saves(self, name):
        found = []
        for moment in history.moments(self._entry(name)["target"]):
            title = say("changes_page.backup_by_the_app_from", time=_when(moment.when)) if moment.whole else \
                say("changes_page.before_the_sync_on", time=_when(moment.when))
            found.append(Option(moment, title, say("changes_page.files_newest_save", count=len(moment.files),
                                                   time=_when(moment.newest))))
        return found

    def restore(self, name, moment):
        entry = self._entry(name)
        game = self._game_of(entry)
        own = self.unsynced.names(Path(entry["target"]).name)
        back, away = history.changes(entry["target"], moment, own)
        problems = linking.change_problems(entry, game)
        if not back and not away:
            problems.append(say("common.the_saves_are_already_the_same_as"))
        steps = [say("changes_page.keep_a_backup_of_all_current_saves",
                     folder=short(linking.backups_folder(Path(entry["target"]))))]
        if back:
            steps.append(say("changes_page.put_back_files", count=len(back),
                             files=commas(
                                 with_more(n, _when(moment.files[n].stat().st_mtime)) for n in back)))
        if away:
            steps.append(say("changes_page.take_newer_files_out_of_the_synced", count=len(away), files=commas(away)))

        def action():
            done = history.restore(entry, moment, self.journal, game, unsynced=own)
            return say("changes_page.the_older_save_is_back_all_saves", folder=short( done["backup"]))

        return Change(name, say("changes_page.restore_this_save"), steps,
                      [say("common.your_other_devices_get_these_saves_too")],
                      problems, action=action)
