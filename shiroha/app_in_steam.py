"""Put the app itself into Steam on a Deck, so that it opens in Game Mode too. The installer does this.

It waits for a restart of Steam and is backed up first, like a new game. But it is not a game: it is not on
the list, and nothing looks for its saves. An entry that is there already stays as it is. Only its background,
cover and wide cover are replaced when a newer version of the app brings other ones, and each only if it is
still the one from the app.
"""

import sys
import time
from pathlib import Path

from . import app_art, pictures, shortcuts, steam, steamchanges, vdf
from .linking import LinkError
from .settings import state_folder
from .text import say, sentences

NAME = "Shiroha-chan"
WAIT = 300  # seconds for Steam to close, start, and update itself
LOOK = 1
RENEWED = ("background", "cover", "banner")  # the pictures that an entry gets from a newer version of the app


def _by_hand(problem):
    return sentences(problem, say("app_in_steam.you_can_add_it_in_steam_yourself"))


def steam_folder():
    return steam.find_steam() if sys.platform == "linux" else None


class AppInSteam:
    def __init__(self, state=None):
        root, self.changes, self.account, self.problem = steam_folder(), None, "", ""
        self.folder = Path(state or state_folder()) / "app"
        self.start = (self.folder / "shiroha-chan").as_posix()  # the same after every update
        found = steamchanges.accounts(root) if root else []
        if len(found) == 1:
            self.changes, self.account = steamchanges.SteamChanges(root, state, windows=False), found[0]
        elif found:
            self.problem = _by_hand(say("app_in_steam.several_steam_accounts_were_used_on_this"))
        else:
            self.problem = _by_hand(say("app_in_steam.nobody_has_logged_in_to_steam_yet") if root
                                    else steam.not_found())

    def is_there(self):
        return self.changes.starts(self.account, self.start, NAME)

    def is_waiting(self):
        return any(self._waiting())

    def _waiting(self):
        """Return the app's own entry if it still waits to be added, in a list."""
        return [game for game in self.changes.read()["games"] if game.get("app") and not game.get("edit")]

    def is_missing(self):
        """True if the installer has something to do here. What is wrong is in "problem" then."""
        if self.problem:
            return False
        try:
            return not self.is_there()
        except (LinkError, vdf.VdfError, OSError) as error:
            self.problem = _by_hand(str(error))
            return False

    def old_pictures(self):
        """Return (ID of the app's entry, its pictures from an older version of the app), or None without any.

        One that the user chose is not from the app, and one that waits for a restart of Steam is not old.
        """
        if self.problem:
            return None
        try:
            data = steamchanges._contents(self.changes.file(self.account))
            for number in shortcuts.started_by(data, self.start):
                shown = self.changes.art(number)
                old = [slot for slot in RENEWED if self.changes.has_own_picture(self.account, number, slot)
                       and shown.get(slot) != app_art.get(slot)]
                if old:
                    return number, old
        except (LinkError, vdf.VdfError, OSError):
            pass  # they are only pictures
        return None

    def renew_pictures(self):
        """Let the new pictures wait for a restart of Steam. The caller holds the lock for changes."""
        found = self.old_pictures()
        if found:
            number, old = found
            self.changes.edit(number, art=[(slot, app_art.get(slot)) for slot in old], app=True)

    def add(self):
        """Let it wait. The caller holds the lock for changes, and has installed the app."""
        art = [(slot.key, app_art.get(slot.key)) for slot in pictures.SLOTS]
        for game in self.changes.read()["games"]:
            if game.get("app") and game.get("edit"):  # new pictures for an entry that is gone
                self.changes.drop(game["app_id"])
        for game in self._waiting():
            self.changes.put_art(game, art)  # it can wait since an older version of the app
            return
        made = shortcuts.Shortcut(self.changes.new_id(), NAME, '"%s"' % self.start, self.folder.as_posix() + "/",
                                  "window", icon=(self.folder / "icon.png").as_posix())
        self.changes.add(self.account, made, art, sync=False, app=True)

    def steam_is_open(self):
        return self.changes.client.is_open()

    def restart(self):
        """Ask the helper to restart Steam. The caller holds the lock for changes."""
        self.changes.ask()

    def outcome(self):
        """Wait for the helper, and say how it went."""
        end = time.monotonic() + WAIT
        while True:
            record = self.changes.read()
            working = record["now"] or record["step"]
            held = any(game.get("held") for game in self._waiting())
            if not working and (held or not self.is_waiting()) or not working and record["message"]:
                break
            if time.monotonic() > end:
                return say("app_in_steam.it_is_not_in_steam_yet_open")
            time.sleep(LOOK)
        if self.is_there():
            return say("app_in_steam.it_is_in_your_steam_library_now")
        return say("app_in_steam.it_is_not_in_steam_yet", problem=record["message"])
