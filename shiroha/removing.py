"""Uninstalling the app itself, on Windows and on the Deck.

Saves that are still entrusted go back to their games first. If that is not possible, only the program can be
removed: then the links and the app's records stay, and a new installation goes on from there.

Only files that the app is known to write are deleted. Saves, backups of saves and of game files, the synced
folders and Syncthing are never touched. What is left, and where, is told at the end.

On the Deck this program deletes everything itself. On Windows it deletes only the records, and the uninstaller of
the setup program removes the rest. See tools/setup.iss.
"""

import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

from . import (attention, backend, deck, deleting, installing, linking, links, migrate, shortcuts, startup,
               steamchanges, uninstalling, vdf)
from .linking import LinkError
from .settings import Settings, lock, state_folder
from .text import ands, say, sentences, short

CLOSING = 30  # seconds for the app that is running to quit
APPROVED = 10  # exit code: the uninstaller of the setup program goes on. Also in tools/setup.iss

# Everything that the app keeps in its own folder. "backups" is left out on purpose: it can hold saves.
RECORDS = ("settings.json", "steamgriddb.json", "games.json", "unsynced.json", "attention.json", "answers.json",
           attention.TROUBLE_FILE, "noticed.json", "installers.json", "moving.json", "shortened.json",
           uninstalling.PENDING, "steam-changes.json", "helper.log", "helper.old.log", "journal", "installs",
           "install-art", "sent", "steam-backups", "steam-art", "changes.lock", "transfer.lock", "helper.lock")
PROGRAM = ("app", "qt", "qt.work")
BACKUPS = "backups"


@dataclass
class Plan:
    steps: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    warning: str = ""
    problems: List[str] = field(default_factory=list)  # why the saves or the records can't be dealt with now
    entries: tuple = ()  # IDs of the app's own entries in Steam that can be removed
    restarts: bool = False  # Steam is open, so it has to be restarted for that


def uninstaller():
    """The uninstaller of the setup program, or None if this app was not installed by it."""
    found = [place for place in Path(sys.executable).parent.parent.parent.glob("unins[0-9][0-9][0-9].exe")
             if place.with_suffix(".dat").is_file()]
    return max(found, default=None)  # it gets the next number if an old one is still there


def available(state=None):
    """True if this is an installed app."""
    if startup.system() == "win32":
        return uninstaller() is not None
    return startup.system() == "linux" and (Path(state or state_folder()) / "app/shiroha-chan").is_file()


def start(state=None, game_mode=False):
    """Open the uninstaller in a program of its own, that goes on when this one ends."""
    if startup.system() == "win32":  # not started in the app's folder, else that could not be deleted
        subprocess.Popen([str(uninstaller())], cwd=Path.home(), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        return
    if game_mode:
        raise LinkError(say("removing.switch_to_desktop_mode_first"))
    command = [str(Path(state or state_folder()) / "app/shiroha-chan"), "uninstall", "--ask"]
    if shutil.which("systemd-run"):  # else it would be a part of Steam if the app was started there
        command = ["systemd-run", "--user", "--collect", "--quiet", *command]
    subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def _windows_of(folder, proc=Path("/proc")):
    """True if a window of the installed app is open on the Deck."""
    start = os.fsencode(folder.as_posix() + "/")
    for place in proc.iterdir():
        if not place.name.isdigit() or int(place.name) == os.getpid():
            continue
        try:
            words = (place / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if b"window" in words and any(word.startswith(start) for word in words):
            return True
    return False


class Removal:
    def __init__(self, root=None, state=None, client=None, connect=None, preview=False):
        """root: Steam's folder, or None if there is no Steam any more"""
        self.state, self.preview = state, preview
        self.folder = Path(state or state_folder())
        self.settings, self.journal = Settings(state), linking.Journal(state)
        self.work = backend.Backend(root, state, connect, client) if root else None
        self.windows = startup.system() == "win32"
        self.start = (self.folder / "app/shiroha-chan").as_posix()  # what the entry in Steam starts
        self.kept_in_steam = False  # the app's own entry in Steam stays

    # ------------------------------------------------------------ what would happen

    def _links(self):
        return self.journal.active_links() + self.journal.cloud_links()

    def _entries(self):
        """Return the IDs of the entries in Steam that start this app. One that the user made for another copy of
        the app is not among them."""
        found = []
        if self.windows or self.work is None:
            return found
        for account in steamchanges.accounts(self.work.root):
            found += shortcuts.started_by(steamchanges._contents(self.work.changes.file(account)), self.start)
        return found

    def _others_wait(self):
        """True if changes to Steam's list of games are not done yet, other than for the app itself."""
        record = self.work.changes.read()
        return bool(record["step"] or record["restore"] or any(not game.get("app") for game in record["games"]))

    def _unfinished(self):
        """Say what has to be finished before the records can go."""
        found = []
        if self.journal.unfinished() or installing.Records(self.state).unfinished() or migrate.interrupted(self.state) \
                or uninstalling.unfinished(self.state):
            found.append(say("removing.a_change_was_interrupted"))
        if self.work and self._others_wait():
            found.append(say("removing.changes_to_steam_still_wait"))
        return found

    def _giving_back(self):
        """Return the Change that takes the app off every game, or None if there is nothing to do."""
        if self._links() or self.settings.vnsaves is not None and not self.settings.left:
            self.work.library = None  # look again
            return self.work.leave()
        return None

    def plan(self, everything=True, records=True, from_steam=True):
        """everything: False to remove only the program. records: also delete the settings and records.
        from_steam: also remove the app's own entry in Steam"""
        plan, change = Plan(), None
        if everything:
            try:
                if self.work is None and self._links():
                    plan.problems.append(say("removing.without_steam_the_saves_cant_go_back"))
                elif self.work:
                    change = self._giving_back()
                    if change:
                        plan.steps += change.steps
                        plan.problems += change.problems
                plan.problems += [text for text in self._unfinished() if text not in plan.problems]
            except (LinkError, vdf.VdfError, OSError) as error:
                plan.problems.append(str(error))
        if change is None and startup.state(self.state) != startup.OFF:
            plan.steps.append(say("changes_page.take_shiroha_chan_off_the_programs_that") if self.windows
                              else say("changes_page.stop_the_helper_and_dont_start_it"))
        try:
            if self.work and not self._others_wait():
                plan.entries = tuple(self._entries())
                plan.restarts = bool(plan.entries) and self.work.changes.client.is_open()
        except (LinkError, vdf.VdfError, OSError):
            pass  # then the entry stays, and the user is told
        if plan.entries and from_steam:
            plan.steps.append(sentences(say("removing.remove_it_from_steam"), say("removing.steam_restarts_for_it"))
                              if plan.restarts else say("removing.remove_it_from_steam"))
        plan.steps.append(say("removing.remove_the_program") if self.windows
                          else say("removing.remove_the_program_and_qt"))
        if everything and records:
            plan.steps.append(say("removing.delete_the_records", folder=short(self.folder)))
        if everything:
            plan.notes.append(say("removing.what_is_never_deleted"))
        else:
            plan.warning = say("removing.the_saves_stay_entrusted")
        return plan

    # ------------------------------------------------------------ the change

    def _quit_app(self):
        """Ask the app that is running to quit. It never stops in the middle of a change."""
        end = time.monotonic() + CLOSING
        if self.windows:
            from . import tray
            while tray.ask_to_quit(self.state) or startup.is_running() or deck.helper_runs(self.state):
                if time.monotonic() > end:
                    raise LinkError(say("removing.the_app_is_still_open"))
                time.sleep(0.2)
            return
        while _windows_of(self.folder / "app"):
            if time.monotonic() > end - CLOSING + 3:
                raise LinkError(say("removing.the_app_is_still_open"))
            time.sleep(0.2)

    def _remove_entry(self, app_id):
        changes = self.work.changes
        changes.remove(app_id)
        if changes.client.is_open():
            changes.ask()
        changes.work()
        record = changes.read()
        if app_id not in self._entries():
            changes.seen()
            return
        if not record["step"]:
            changes.drop(app_id)  # it can be tried again, or the entry stays
            changes.seen()
        raise LinkError(sentences(say("removing.it_is_still_in_steam"), record["message"],
                                  say("removing.try_again_or_leave_it_in_steam")))

    def carry_out(self, plan, everything=True, records=True, from_steam=True):
        """Do everything except deleting the app's files. plan: what the user has confirmed"""
        if self.preview:
            raise LinkError(say("changes_page.this_is_only_a_preview_nothing_was"))
        self._quit_app()
        with lock("changes", self.state, patience=10), \
                lock("transfer", self.state, say("changes_page.a_game_is_being_sent_or_installed")):
            now = self.plan(everything, records, from_steam)
            if now != plan:
                raise LinkError(say("removing.something_has_changed"))
            if now.problems:
                raise LinkError(now.problems[0])
            entries = now.entries if from_steam else ()
            if now.restarts and entries:  # before anything is changed
                busy = self.work.changes.client.busy()
                if busy:
                    raise LinkError(sentences(busy, say("removing.nothing_was_removed_yet")))
            change = self._giving_back() if everything and self.work else None
            if change:
                change.action()
                if self.settings.vnsaves and self.settings.vnsaves.is_dir():
                    self.work._send(self.settings.vnsaves)
            if self.work and not self._others_wait():
                for game in [game for game in self.work.changes.read()["games"] if game.get("app")]:
                    self.work.changes.drop(game["app_id"])  # it was only waiting to be added
            for app_id in entries:
                self._remove_entry(app_id)
            if startup.state(self.state) != startup.OFF:
                startup.disable()
        try:
            self.kept_in_steam = bool(self._entries())
        except (LinkError, vdf.VdfError, OSError):
            self.kept_in_steam = True

    # ------------------------------------------------------------ the app's files

    def _precious(self):
        """Folders that must stay, wherever they are."""
        found = [self.settings.vnsaves, self.settings.transfer, self.settings.games, self.folder / BACKUPS]
        try:
            for entry in self.journal.entries():
                found += [entry.get(key) for key in ("source", "target", "backup", "aside")]
        except LinkError:
            pass  # damaged. Then the records stay, and no save is ever in the folders of the program
        return [Path(place) for place in found if place]

    def delete(self, everything=True, records=True):
        """Delete the app's own files. Call it last: the app can't load anything after it. Returns what to tell."""
        told = self._what_stays(everything and records)
        files = [self.folder / name for name in RECORDS] if everything and records else []
        if not self.windows:
            files += [deck.menu_path(), deck.uninstall_path()]
        if files:  # on Windows, builds of the app that came from other devices
            files += [self.folder / name for name in PROGRAM]
        failed, precious = [], self._precious()
        for place in files:
            if not links.is_link(place) and any(uninstalling._reaches(keep, place) for keep in precious):
                failed.append(place)
                continue
            for wait in (0, 0.5, 2):  # on Windows, a virus scanner may just look at it
                time.sleep(wait)
                try:
                    deleting.delete(place)
                    break
                except OSError:
                    continue
            else:
                failed.append(place)
        if everything and records:
            for draft in self.folder.glob("*.draft"):
                draft.unlink(missing_ok=True)
            try:
                self.folder.rmdir()  # only if nothing is left in it
            except OSError:
                if not failed and any(place.name != BACKUPS for place in self.folder.glob("*")):
                    failed.append(self.folder)
        if failed:
            told.append(say("removing.could_not_be_deleted", files=ands([short(place) for place in failed])))
        return "\n\n".join(told)

    def _what_stays(self, records_go):
        """Say what is left, and where."""
        found, synced = [], [place for place in (self.settings.vnsaves, self.settings.transfer)
                             if place and place.is_dir()]
        found += [say("removing.synced_folder", folder=short(place)) for place in synced]
        backups = [linking.backups_folder(self.settings.vnsaves / "x")] if self.settings.vnsaves else []
        found += [say("removing.backups_of_saves", folder=short(place))
                  for place in (*backups, self.folder / BACKUPS) if place.is_dir() and any(place.iterdir())]
        if self._backups_beside_games():
            found.append(say("removing.backups_beside_your_games"))
        if not records_go:
            found.append(say("removing.settings_and_records", folder=short(self.folder)))
        if self.kept_in_steam:
            found.append(say("removing.its_entry_in_steam"))
        told = [say("removing.shiroha_chan_was_removed")]
        if found:
            told.append("\n".join([say("removing.this_is_still_here"), *("•  " + line for line in found)]))
        if synced and self._still_linked():
            told.append(say("removing.your_games_still_use_the_saves_there"))
        elif synced:
            told.append(say("removing.remove_it_in_syncthing_first"))
        return told

    def _backups_beside_games(self):
        """True if the original save folder of a game was kept beside the one that it uses."""
        try:
            return any(entry.get("backup") and Path(entry["backup"]).parent == Path(entry["source"]).parent
                       and os.path.lexists(entry["backup"]) for entry in self.journal.entries())
        except LinkError:
            return False

    def _still_linked(self):
        try:
            return bool(self._links())
        except LinkError:
            return True
