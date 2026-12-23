"""The helper: waits for games to close, then links or syncs their saves.

It only looks after the games on the list. It links by itself only if the app added the game to Steam and one folder is
clearly right. For a game that the user picked it asks once, through the "needs
attention" list. Without apply, it only says what it would do.
"""

import json
import os
import threading
import time
from pathlib import Path

from . import (answers, attention, backend, cloud, cloudsaves, linking, migrate, notes, packing, pairing,
               processes, resend, saves, steamchanges, syncthing, uninstalling)
from .gamelist import GameList
from .linking import LinkError
from .settings import IGNORE, LINK, BusyError, Settings, lock, state_folder, write_json
from .syncthing import SyncthingError
from .text import commas, say, sentences, use_setting
from .unsynced import Unsynced

INTERVAL = 10  # seconds between two looks at the running programs
GRACE = 3  # a launcher may close shortly before the game itself opens
SLEEP_GAP = 60  # if a pause was this much longer than planned, the device slept
REFRESH = 60  # seconds between two looks at the "needs attention" list, if there is no news
RETRY = 3  # seconds before an answer that had to wait is tried again. Doubles up to REFRESH
TROUBLE_WAIT = 180  # seconds that Syncthing may be away, such as while it starts or updates itself
RELOAD = 600  # seconds between two looks at the games in Steam
CLOUD_WAIT = 60  # seconds that Steam gets to sync the saves after a game, before its record is checked
RESEND = 10  # seconds between two looks for what another device asks for. Only lists a small folder


def _key(path):
    return os.path.normcase(os.path.normpath(path))


class Watcher:
    """Notices when a game has closed: nothing runs from its folder, and Steam says so too."""

    def __init__(self, games):
        self.sessions = {}  # folder: [start, time when it was found closed, or None]
        self.numbers = set()  # the processes of all games and installers that are open now
        self.installers, self.installing = set(), set()  # IDs of games that start with one, and open ones
        self.just_closed = []  # games that nothing runs of any more, since this very look
        self.watch(games)

    def watch(self, games, elsewhere=()):
        """elsewhere: [(folder, game)] for games that also run from another folder than their own."""
        self.games, self._folders, self._ids = {}, {}, {}
        for game in games:
            real = _key(os.path.realpath(game.folder))
            self.games.setdefault(real, []).append(game)
            self._ids[game.app_id] = real
            self._folders[real] = self._folders[_key(game.folder)] = real
        for folder, game in elsewhere:
            for key in (_key(folder), _key(os.path.realpath(folder))):
                self._folders.setdefault(key, _key(os.path.realpath(game.folder)))

    def _folder_of(self, program):
        path = _key(program)
        while True:
            parent = os.path.dirname(path)
            if parent == path:
                return None
            path = parent
            if path in self._folders:
                return self._folders[path]  # the innermost one

    def update(self, programs, now):
        """Return [(games of one folder, start of the session)] that just ended."""
        running, self.numbers = set(), set()
        for program, numbers in programs.items():
            folder = self._folder_of(program)
            if folder:
                running.add(folder)
                self.numbers.update(numbers)
        for app_id, numbers in getattr(programs, "games", {}).items():
            if app_id in self._ids:
                running.add(self._ids[app_id])
                self.numbers.update(numbers)
        for app_id, numbers in getattr(programs, "games", {}).items():
            if app_id in self.installers:
                self.installing.add(app_id)
                self.numbers.update(numbers)
        for folder in running:
            # It may have started, and saved, just after the last look.
            self.sessions.setdefault(folder, [now - 2 * INTERVAL, None])[1] = None
        ended, self.just_closed = [], []
        for folder, session in self.sessions.items():
            if folder not in running:
                if session[1] is None:
                    session[1] = now
                    self.just_closed += self.games.get(folder, [])
                if now - session[1] >= GRACE:
                    ended.append(folder)
        return [(self.games.get(folder, []), self.sessions.pop(folder)[0]) for folder in ended]

    def installed(self, programs):
        """Return the IDs of games whose installer was open, and is closed now."""
        return self.installing - set(getattr(programs, "games", {}))

    @property
    def closing(self):
        """True if a game seems closed, and the next look has to confirm it."""
        return any(closed is not None for _, closed in self.sessions.values())


class Helper:
    def __init__(self, steam_root, state=None, apply=False, report=print, connect=None,
                 waiting=None, client=None):
        self.root, self.state, self.apply, self.report = steam_root, state, apply, report
        self.settings = Settings(state)
        self.journal = linking.Journal(state)
        self.store = attention.Store(state)
        self.list = GameList(self.settings, self.journal)
        self.unsynced = Unsynced(self.settings, self.journal)
        self.changes = steamchanges.SteamChanges(steam_root, state, client)
        self._steam_at = 0  # when Steam's list may be changed again, after a problem
        self._connect = connect or syncthing.connect
        self._waiting = waiting  # gets the whole list at every look, and if a game is open
        self._known, self._silent = None, False
        self._told = set()  # what was reported about answers already
        self._seen = None  # the other devices' notes and the game list at the last look
        self._copies = attention.ConflictWatch()
        self._retry_at, self._delay = None, RETRY  # when to try an answer again that had to wait
        self._next_refresh = self._next_reload = self._next_resend = 0
        self._resending = None  # the thread that sends files again, while it runs
        self._cloud_checks = {}  # {ID of a game: (start of its session, when to look at Steam's record)}
        self._last_tick = None
        self._trouble_since = None
        self._next_shorten = 0  # when to look if Syncthing waits too long, or nothing once that is settled
        self._was_unread = False  # Steam's list of games could not be read at the last look either
        self.library = self.changes.scan()
        self.watcher = Watcher(())
        self._watch()

    def _watched(self):
        return self.list.here(self.library.games)

    def _played(self, game):
        """The game with the exe that really starts, if it is a switcheroo."""
        try:
            return cloudsaves.played(game, self.changes.switches())
        except LinkError:
            return game  # the window says what is wrong

    def _watch(self):
        self._follow_links()
        games = self._watched()
        watched = {game.app_id: game for game in games}
        linked = linking.links_by_game(self.journal.active_links(), self.library.games)
        self.watcher.watch(games, [
            (folder, watched[number]) for number, entry in linked.items() if number in watched
            for folder in linking.program_folders(watched[number].folder, entry["source"])[1:]] + [
            (made.folder, game) for game in games for made in [self._played(game)] if made is not game])
        try:
            self.watcher.installers = {
                entry["app_id"] for entry in self.changes.installers(self.library.games)}
        except LinkError:
            self.watcher.installers = set()  # the window says what is wrong

    def _follow_links(self):
        """Note down which entries in Steam the links belong to, also if one got a new name."""
        games = self.library.games
        self.journal.know(games)
        try:
            if self.apply and not self.journal.unfinished() \
                    and notes.follow(self.journal, games, self.list.own(), write=False):
                with lock("changes", self.state):
                    notes.follow(self.journal, games, self.list.own())
        except BusyError:
            pass  # there is another look soon, and the names are right already
        except (LinkError, OSError) as error:
            self._tell(str(error))

    # ------------------------------------------------------------ main loop

    def run(self):
        """Run until it is stopped."""
        # Patient, because another part of the app may only be looking if a helper runs.
        with lock("helper", self.state, say("helper.the_helper_is_already_running"), patience=1):
            self.start()
            self.learn()
            while True:
                use_setting(self.settings.language)  # it may have been changed in a window
                self.tick()
                self._shorten_wait()
                processes.wait_for_exit(self.watcher.numbers,
                                        GRACE if self.watcher.closing else INTERVAL, self.has_news)

    def start(self):
        self.report(say("helper.watching_games", count=len(self._watched())))
        if self.journal.unfinished():
            if self.apply:
                with lock("changes", self.state):
                    for outcome in linking.recover(self.journal):
                        self.report(say("helper.interrupted_change", outcome=outcome))
            else:
                self.report(say("helper.would_finish_or_undo_an_interrupted_change"))

    def learn(self):
        """Find out if this device keeps old versions. The notes tell the other devices."""
        if not self.apply or self.settings.vnsaves is None:
            return
        try:
            short_id, folder, _ = syncthing.known_devices(self._connect())
        except SyncthingError as error:
            self.report(str(error))
            return
        if folder:
            self.settings.remember_syncthing(short_id, syncthing.keeps_versions(folder))

    def _shorten_wait(self):
        """Let Syncthing send changed saves sooner. Only once, so that the user can change it back."""
        if self._next_shorten is None or time.monotonic() < self._next_shorten or not self.apply \
                or self.settings.left or self.settings.vnsaves is None:
            return
        self._next_shorten = time.monotonic() + REFRESH
        place = self.settings.path.with_name("shortened.json")
        try:
            done = json.loads(place.read_text(encoding="utf-8")).get("folder")
        except (OSError, ValueError, AttributeError):
            done = None
        try:
            folder, changed = syncthing.shorten_wait(self._connect(), done)
            if folder != done:
                write_json(place, {"folder": folder})
        except (SyncthingError, OSError):
            return  # Syncthing may be starting. There is another look soon
        if folder:
            self._next_shorten = None
        if changed:
            self.report(say("helper.sends_changed_saves_sooner"))

    def tick(self, programs=None, now=None):
        now = time.time() if now is None else now
        if programs is None:  # with an empty list there is nothing to look for
            programs = processes.list_programs() \
                if self.watcher.games or self.watcher.sessions or self.watcher.installers else {}
        if self.settings.left:  # the user stopped using the app here
            self._last_tick = now
            return
        slept = self._last_tick is not None and now - self._last_tick > INTERVAL + SLEEP_GAP
        self._last_tick = now
        if slept:
            self.report(say("helper.the_device_was_asleep"))
            self._trouble_since = None
            self.sync()
        if now >= self._next_reload:
            self._next_reload = now + RELOAD
            self.library = self.changes.scan()
            self._watch()
        ended = self.watcher.update(programs, now)
        if self.watcher.just_closed:
            try:
                self._send_at_once(self.watcher.just_closed)
            except (LinkError, OSError) as error:  # it is tried again once it is sure that the game stays closed
                self.report("  " + say("helper.not_done", problem=error))
        for games, since in ended:
            try:
                self.closed(games, since)
            except (LinkError, BusyError, OSError) as error:
                self.report("  " + say("helper.not_done", problem=error))
        for app_id in self.watcher.installed(programs):
            self._installer_closed(app_id)
        ended = self._check_cloud(now) or ended
        if ended or now >= self._next_refresh or self.has_news():
            self._next_refresh = now + REFRESH
            self.refresh()
        if now >= self._next_resend:
            self._next_resend = now + RESEND
            self.send_again(programs)

    # ------------------------------------------------------------ files asked for again

    def _pictures(self, app_id):
        """{slot: contents} of a game's pictures in Steam, to send with it. Without them if unreadable."""
        from .vdf import VdfError
        try:
            return dict(self.changes.art(app_id))
        except (LinkError, OSError, VdfError):
            return {}

    def send_again(self, programs=None, wait=False):
        """Send files that another device asked for again, unless the user wants to be asked first.

        It runs beside the helper's own work, because a whole game takes minutes to copy.
        wait: for tests, until it is done.
        """
        transfer = self.settings.transfer
        if not self.apply or transfer is None or self.settings.ask_before_sending_again \
                or self._resending is not None and self._resending.is_alive():
            return
        own_id = self.settings.device_id
        asked = resend.for_me(transfer, own_id, self.state) if Path(transfer).is_dir() else []
        if not asked:
            return
        games = list(self.library.games)

        names = {note["id"]: note["device"] for note in notes.read_others(
            self.settings.vnsaves, own_id)} if self.settings.vnsaves else {}

        def work():
            for request in asked:
                who = names.get(request["device"], say("devices.another"))
                try:
                    if resend.status(transfer, request["id"]) is None:
                        self.report(say("helper.asks_for_sending_it", device=who, game=request["title"]))
                    resend.answer(request, transfer, own_id, self.state, self.settings.vnsaves, games,
                                  programs=None, find=lambda key: self.list.find(key, games),
                                  art=self._pictures, sort_name=self.changes.sort_name)
                    self.report(say("helper.sent_as_asked", game=request["title"], device=who)
                                if request["mode"] == packing.GET else
                                say("helper.sent_again_as_asked", game=request["title"], device=who))
                except resend.Wait as error:
                    self._tell(say("helper.is_asked_for_but_has_to_wait", game=request["title"], problem=error))
                except (LinkError, BusyError, OSError) as error:
                    self.report(say("helper.could_not_be_sent_again", game=request["title"], problem=error))
            try:
                syncthing.scan_transfer(self._connect())
            except SyncthingError:
                pass

        self._resending = threading.Thread(target=work, daemon=True)
        self._resending.start()
        if wait:
            self._resending.join()

    # ------------------------------------------------------------ after a game

    def _installer_closed(self, app_id):
        """Let the window ask for the exe of the game that was installed."""
        try:
            if self.apply:
                with lock("changes", self.state):
                    self.changes.installer_closed(app_id)
            self.report(say("helper.an_installer_was_closed_the_app_asks"))
        except BusyError:
            return  # it is tried again at the next look
        except (LinkError, OSError) as error:
            self.report("  " + say("helper.not_done", problem=error))
        self.watcher.installing.discard(app_id)

    def _check_cloud(self, now):
        """After the first session with saves shared through Steam Cloud, see if Steam synced all of
        them. Returns True if that was found out."""
        found = False
        for app_id, (since, when) in list(self._cloud_checks.items()):
            if now < when:
                continue
            del self._cloud_checks[app_id]
            entry = next((e for e in self.journal.cloud_links() if e["app_id"] == app_id), None)
            game = next((g for g in self.library.games if g.app_id == app_id), None)
            if entry is None or game is None:
                continue
            try:
                missing = cloudsaves.skipped(entry, game)
                if missing is None or missing and not cloudsaves.synced_since(entry, game, since):
                    continue  # Steam has not synced yet, so look again after the next session
                if missing:
                    names, more = commas(missing[:5]), len(missing) - 5
                    self._ask(game, say("helper.steam_cloud_did_not_sync_files_and", count=len(missing), files=names,
                                        more=more) if more > 0
                              else say("helper.steam_cloud_did_not_sync_files", count=len(missing), files=names),
                        kind=attention.SKIPPED)
                else:
                    self.report("  " + say("helper.steam_cloud_has_synced_all_saves_of", game=game.name))
                if self.apply:
                    with lock("changes", self.state):
                        self.journal.write(dict(entry, checked=True))
                found = True
            except (LinkError, BusyError, OSError) as error:
                self._tell(say("helper.the_saves_in_steam_cloud_could_not", problem=error))
        return found

    def _send_at_once(self, games):
        """Don't wait until it is sure that the game stays closed, because the device may go to sleep. What it still
        writes after this is sent then."""
        linked = linking.links_by_game(self.journal.active_links(), self.library.games)
        for game in map(self._played, games):
            if game.app_id in linked and not linking.lost(linked[game.app_id], game):
                self.sync(Path(linked[game.app_id]["target"]).name)

    def closed(self, games, since):
        shared = {e["app_id"]: e for e in self.journal.cloud_links()}
        for game in games:
            if game.app_id in shared and not shared[game.app_id].get("checked"):
                self._cloud_checks[game.app_id] = since, time.time() + CLOUD_WAIT
        games = [self._played(game) for game in games]
        linked = linking.links_by_game(self.journal.active_links(), self.library.games)
        done = [g for g in games if g.app_id in linked]
        for game in done:
            self.report(say("helper.was_closed", game=game.name))
            if linking.lost(linked[game.app_id], game):
                self.report("  " + say("helper.the_link_to_its_synced_saves_is"))
                continue
            self.sync(Path(linked[game.app_id]["target"]).name)
        vnsaves = self.settings.vnsaves
        # Steam Cloud looks after its games by itself. If in doubt, the user has to start it.
        games = [g for g in games if self.settings.choice(g) != IGNORE
                 and cloud.check(g).uses is False]
        if done or not games or vnsaves is None:
            return
        self.report(say("helper.was_closed_looking_for_its_saves", game=games[0].name))
        if len(games) > 1:
            self._ask(games[0], say("helper.several_games_in_steam_use_this_folder",
                                    games=commas(g.name for g in games)))
            return
        game = games[0]
        others = [g for g in self.library.games if g.app_id != game.app_id]
        result = saves.find(game, since, others=others, folders=self._synced_folders())
        if result.sure:
            self._link(game, result.sure.path, vnsaves)
            return
        usable = [c for c in result.candidates if not c.blocked]
        if result.widened:  # other programs change files all the time
            usable = [c for c in usable
                      if {"save-like name", "files named like saves"} & set(c.reasons)]
        if usable:
            self._ask(game, say("helper.the_save_folder_is_not_certain_folders", count=len(usable)),
                folders=[(c.path, self._describe(game, c)) for c in usable[:8]])
        elif result.loose and not result.candidates:
            self._ask(game, say("helper.files_beside_the_exe_changed_such_as", file=result.loose[0].name))
        else:
            self.report("  " + say("helper.nothing_to_do"))

    def _synced_folders(self):
        try:
            return syncthing.other_folders(self._connect())
        except SyncthingError:
            return []  # it is asked again before anything is linked

    @staticmethod
    def _describe(game, candidate):
        where = notes.describe_place(game, candidate.path)
        return say("helper.files_newest", count=candidate.files, folder=notes.shown_place(where) if where
                   else candidate.path.name, time=time.strftime("%Y-%m-%d %H:%M", time.localtime(candidate.newest)))

    def _link(self, game, source, vnsaves):
        if notes.left_behind(vnsaves, self.settings.device_id, game, self.library.games, self.journal,
                             self.unsynced.names):  # the user chooses between those and the ones here
            where = notes.describe_place(game, source)
            self._ask(game, say("helper.its_saves_were_found_and_older_ones", folder=notes.shown_place(where) if where
                                else Path(source).name), source)
            return
        plan = linking.make_plan(game, source, vnsaves)
        if plan.problems or plan.warning:
            self._ask(game, sentences(*plan.problems) or plan.warning)
        elif self.settings.choice(game) != LINK:
            where = notes.describe_place(game, source)
            self._ask(game, say("helper.its_saves_were_found_do_you_want", folder=notes.shown_place(where) if where
                                else Path(source).name), source)
        elif not self.apply:
            self.report("  " + say("helper.would_link", folder=source))
        else:
            problem = syncthing.folder_problem(self._connect, source)
            if problem:
                self._ask(game, problem, source)
                return
            try:
                with lock("changes", self.state):
                    linking.link(game, source, vnsaves, self.journal)
            except (LinkError, BusyError) as error:
                self._ask(game, str(error))
                return
            self.store.clear(game.name)
            self.report("  " + say("helper.linked", folder=source))
            self.sync(plan.target.name)

    def _ask(self, game, text, folder=None, folders=(), kind=""):
        text = text.replace(str(Path.home()), "~")  # other devices show this too
        if self.apply:
            self.store.set(game.name, text, folder, folders, kind)
            self.report("  " + say("helper.needs_attention", text=text))
        else:
            self.report("  " + say("helper.would_add_to_the_list", text=text))

    # ------------------------------------------------------------ Syncthing and lists

    def sync(self, folder=None):
        """Ask Syncthing to look for changes now."""
        if self.settings.vnsaves is None:
            return
        if not self.apply:
            self.report("  " + say("helper.would_tell_syncthing_to_sync_now"))
            return
        try:
            syncthing.scan(self._connect(), *([folder] if folder else []))
            self.report("  " + say("helper.syncthing_is_syncing"))
        except SyncthingError as error:
            self.report("  " + str(error))

    def _notes_seen(self):
        vnsaves = self.settings.vnsaves
        changed = []
        for path in (self.list.path, self.unsynced.path):
            try:
                changed.append(path.stat().st_mtime_ns)
            except OSError:
                changed.append(None)
        return changed, vnsaves and (notes.signature(vnsaves, self.settings.device_id),
                                     self._copies.look(vnsaves))

    def has_news(self):
        """True if another device told something, a conflict copy came or went, the game list
        changed, or an answer should be tried again."""
        if self._retry_at is not None and time.monotonic() >= self._retry_at:
            return True
        return self.apply and self._steam_waits() or self._notes_seen() != self._seen

    def _steam_waits(self):
        """True if a change to Steam's list of games can be made now."""
        if time.monotonic() < self._steam_at:
            return False
        try:
            return self.changes.has_work()
        except (LinkError, OSError) as error:
            self._steam_at = time.monotonic() + REFRESH
            self._tell(str(error))
            return False

    def _change_steam(self):
        """Add games to Steam that wait for it. Also restarts Steam, if the user asked for that."""
        if not self._steam_waits():
            return
        try:
            steps = " > ".join(self.changes.steps())
            if not self.apply:
                self._tell(say("helper.would_change_steams_list_of_games", steps=steps))
                return
            with lock("changes", self.state):
                if steps:
                    self.report(say("helper.changing_steams_list_of_games", steps=steps))
                message = self.changes.work_and_adopt(self.list, self.settings)
            self._last_tick = None  # a restart of Steam takes long, but the device was not asleep
            self.library = self.changes.scan()
            self._watch()
            if message:
                self.report("  " + message)
        except BusyError:
            self._steam_at = time.monotonic() + RETRY
        except (LinkError, OSError, ValueError) as error:
            self._steam_at = time.monotonic() + REFRESH
            self._tell(say("helper.steams_list_of_games_has_to_wait", problem=error))

    def _finish_deletions(self):
        """Delete the rest of a game whose uninstall was interrupted."""
        if not self.apply or not (Path(self.state or state_folder()) / uninstalling.PENDING).exists():
            return
        try:
            with lock("changes", self.state):
                uninstalling.finish(self.state)
        except (BusyError, OSError):
            pass  # tried again at the next look

    def _send_note(self):
        try:
            syncthing.scan(self._connect(), notes.NOTES_FOLDER)
        except SyncthingError:
            pass  # Syncthing finds it by itself later

    def refresh(self):
        """Report new items, and tell the other devices about changes."""
        before, self._retry_at = self._seen, None
        self._change_steam()
        self._seen = self._notes_seen()
        try:
            if self._seen != before:
                self.library = self.changes.scan()  # a game on the list may be new here
            self._watch()
        except (LinkError, OSError) as error:
            self._tell(say("helper.the_game_list_could_not_be_read", problem=error))
        self._finish_relocation()
        self._finish_deletions()
        vnsaves = self.settings.vnsaves
        if vnsaves is None or not vnsaves.is_dir():
            if self._waiting and vnsaves is None:  # games can arrive without it
                self._waiting(self._only_here() + self._asking(), bool(self.watcher.sessions))
            return
        try:
            linked = linking.links_by_game(self.journal.active_links(), self.library.games)
            # Another game with the same name may still have a question.
            for name in {e["game"] for e in self.journal.active_links()} \
                    - {g.name for g in self._watched() if g.app_id not in linked}:
                if self.apply:
                    self.store.clear(name)
            self._finish_move()
            self._apply_unsynced()
            own = self._own_items(vnsaves)
            if self._follow_answers(own, vnsaves):
                own = self._own_items(vnsaves)
            self._delay = min(2 * self._delay, REFRESH) if self._retry_at else RETRY
            everything = own + attention.conflicts(vnsaves) \
                + attention.newer(vnsaves, self.settings.device_id) \
                + attention.from_others(vnsaves, self.settings.device_id)
            trouble = self._trouble()
            if self._waiting:
                self._waiting(trouble + self._only_here() + everything + self._asking(), bool(self.watcher.sessions))
            items = {(item.device, item.game, item.text) for item in everything}
            for device, game, text in sorted(items - (self._known or set())):
                self.report(say("helper.new", device=device, game=game, text=text) if device
                            else say("helper.new_2", game=game, text=text))
            self._known = items
            if self.apply:
                attention.publish(self.settings, self.journal, self.store, self.library.games, own,
                                  self._send_note)
            self._silent = False
        except (LinkError, OSError) as error:
            if not self._silent:
                self.report(say("helper.the_list_could_not_be_refreshed", problem=error))
            self._silent = True

    def _trouble(self):
        """Say so once saves have not been syncing for a while. Only this device can do something about it."""
        text, now = syncthing.trouble(self._connect), time.monotonic()
        self._trouble_since = None if not text else now if self._trouble_since is None else self._trouble_since
        lasting = bool(text) and now - self._trouble_since >= TROUBLE_WAIT
        if lasting:
            self._tell(sentences(say("helper.saves_are_not_syncing"), text))
        if self.apply:
            place = Path(self.state or state_folder()) / attention.TROUBLE_FILE
            if lasting and not place.exists():
                write_json(place, {"since": int(time.time())})
            elif not lasting:
                place.unlink(missing_ok=True)
        return attention.trouble(text) if lasting else []

    def _only_here(self):
        """What else waits for the user on this device. Only for the notice here."""
        try:
            work = backend.Backend(self.root, self.state, self._connect)
            work.library = self.library
            found = work.needs_user()
        except (LinkError, SyncthingError, OSError, ValueError) as error:
            self._tell(say("helper.not_everything_that_waits_is_known", problem=error))
            return []
        # Steam may just be writing its list, so the first time does not count.
        before, self._was_unread = self._was_unread, bool(self.library.unread)
        return [item for item in found if item.kind != attention.UNREAD or before]

    def _asking(self):
        """What other devices want from this one. Only for the notice here, so it is not published."""
        try:
            found = pairing.waiting(self._connect())
        except SyncthingError:
            return []
        return [attention.Item(one.name or say("devices.another_start"), one.text) for one in found.requests
                + found.offers]

    def _finish_relocation(self):
        """Go on with renaming the synced folder. Until then, nothing can be synced."""
        try:
            if not self.apply or not self._relocations():
                return
            with lock("changes", self.state):
                for entry in self._relocations():  # else it was being done right now
                    self._tell(say("helper.interrupted_change", outcome=linking.recover_entry(entry, self.journal)))
            if self._relocations():
                self._retry_at = time.monotonic() + self._delay
        except BusyError:
            self._retry_at = time.monotonic() + self._delay
        except (LinkError, OSError) as error:
            self._tell(str(error))

    def _relocations(self):
        return [e for e in self.journal.unfinished() if e["kind"] == "relocate"]

    def _finish_move(self):
        """Start an older Syncthing folder again, if moving its saves was interrupted."""
        if not self.apply or not migrate.interrupted(self.state):
            return
        try:
            with lock("changes", self.state):
                outcome = migrate.recover(self._connect, self.state, self.journal)
            if outcome:
                self.report(say("helper.interrupted_change", outcome=outcome))
        except (LinkError, SyncthingError, BusyError, OSError) as error:
            self._retry_at = time.monotonic() + self._delay
            self._tell(say("helper.the_older_syncthing_folder_has_to_wait", problem=error))

    def _apply_unsynced(self):
        """Leave files out of syncing, or sync them again, as it was chosen on any device."""
        choices = self.unsynced.read().values()
        if not self.apply:
            for choice in choices:
                if not choice.done:
                    self._tell(say("helper.would_leave_out", file=choice.name) if choice.on
                               else say("helper.would_sync_again", file=choice.name))
        elif choices:
            try:
                with lock("changes", self.state):
                    waiting = self.unsynced.apply(self._connect, self.library.games)
            except (LinkError, SyncthingError, BusyError, OSError) as error:
                waiting = [(None, str(error))]
            for choice, why in waiting:
                self._retry_at = time.monotonic() + self._delay
                self._tell(sentences(say("helper.has_to_wait", file=choice.name) if choice
                                     else say("helper.leaving_files_out_of_syncing_has_to"), why))

    def _own_items(self, vnsaves):
        offers = migrate.offers(self.settings, self.library.games, self._connect, self.journal)
        return attention.shared(self.store, self.journal, offers, self.settings, self._watched())

    def _follow_answers(self, own, vnsaves):
        """Do what the user chose on another device. Returns True if something was done."""
        done = False
        open_items = {item.key: item for item in own}
        for note in notes.read_others(vnsaves, self.settings.device_id):
            for answer in note["answers"]:
                item = open_items.get(answer["key"])
                if answer["for"] != self.settings.device_id or item is None \
                        or answer["option"] not in dict(item.options):
                    continue  # not for this device, or the question has changed since
                what = {"device": note["device"], "game": item.game, "answer": dict(item.options)[answer["option"]]}
                if not self.apply:
                    self._tell(say("helper.would_follow_the_answer_from", **what))
                    continue
                try:
                    with lock("changes", self.state):
                        answers.carry_out(item, answer["option"], self.library.games,
                                          self.settings, self.journal, self.store, self._connect)
                except (LinkError, BusyError, OSError) as error:
                    self._retry_at = time.monotonic() + self._delay
                    self._tell(say("helper.the_answer_from_has_to_wait", device=note["device"], game=item.game,
                                   problem=error))  # it is tried again
                    continue
                self.report(say("helper.followed_the_answer_from", **what))
                del open_items[answer["key"]]
                done = True
        if done:
            self.sync()
        return done

    def _tell(self, text):
        """Report something once, even if it comes up at every look."""
        if text not in self._told:
            self._told.add(text)
            self.report(text)
