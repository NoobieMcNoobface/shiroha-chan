"""This device's own settings, such as where the synced folder is. Never synced."""

import contextlib
import json
import os
import platform
import sys
import time
import uuid
from pathlib import Path

from . import text
from .text import say


# What the helper does with a game that is not linked yet. Without a choice, it asks.
LINK = "link"  # for games that the app added to Steam itself: link without asking
IGNORE = "ignore"  # the user said no


def state_folder():
    """Where this device keeps its own records."""
    if sys.platform == "win32":
        # Not in AppData: Windows gives Store apps, and everything started from
        # them, a private copy of it. The records would then differ by who asks.
        return Path.home() / ".shiroha-chan"
    base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(base) / "shiroha-chan"


def write_json(path, value, draft=None):
    """Write a file so that a power cut leaves either the old or the new one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = draft or path.with_suffix(".draft")
    draft.parent.mkdir(parents=True, exist_ok=True)
    with open(draft, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    end = time.monotonic() + 2
    while True:
        try:
            os.replace(draft, path)
            return
        except PermissionError:  # on Windows, while another part of the app reads the old one
            if time.monotonic() > end:
                raise
            time.sleep(0.02)


class BusyError(Exception):
    """Another part of the app holds the lock."""


@contextlib.contextmanager
def lock(name, folder=None, busy="", patience=0):
    """Hold a lock between programs. It also ends if the program is stopped."""
    end = time.monotonic() + patience
    path = Path(folder or state_folder()) / (name + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as handle:
        while True:
            handle.seek(0)
            try:
                if sys.platform == "win32":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= end:
                    raise BusyError(busy or say("settings.the_app_is_already_making_a_change")) from None
                time.sleep(0.05)
        try:
            yield
        finally:
            if sys.platform == "win32":
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


class Settings:
    def __init__(self, folder=None):
        self.path = Path(folder or state_folder()) / "settings.json"

    def _read(self):
        try:
            values = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}
        return values if isinstance(values, dict) else {}

    @property
    def vnsaves(self):
        place = self._read().get("vnsaves")
        return Path(place) if place else None

    @vnsaves.setter
    def vnsaves(self, place):
        write_json(self.path, dict(self._read(), vnsaves=str(place)))

    @property
    def transfer(self):
        """The folder through which games are sent, or None."""
        place = self._read().get("transfer")
        return Path(place) if place else None

    @transfer.setter
    def transfer(self, place):
        write_json(self.path, dict(self._read(), transfer=str(place)))

    @property
    def ask_before_sending_again(self):
        """True if files that another device asks for again are only sent once the user says so."""
        return bool(self._read().get("ask_before_sending_again", False))

    @ask_before_sending_again.setter
    def ask_before_sending_again(self, ask):
        write_json(self.path, dict(self._read(), ask_before_sending_again=bool(ask)))

    @property
    def left(self):
        """True if the user stopped using the app on this device. Then the helper does nothing."""
        return bool(self._read().get("left", False))

    @left.setter
    def left(self, left):
        write_json(self.path, dict(self._read(), left=bool(left)))

    @property
    def first_run_done(self):
        """True if the first-run screen is not to be shown again."""
        return bool(self._read().get("first_run_done", False))

    @first_run_done.setter
    def first_run_done(self, done):
        write_json(self.path, dict(self._read(), first_run_done=bool(done)))

    @property
    def not_sending(self):
        """The version of the app that the user does not want to send to the Deck, or an empty text."""
        return str(self._read().get("not_sending") or "")

    @not_sending.setter
    def not_sending(self, version):
        write_json(self.path, dict(self._read(), not_sending=str(version)))

    @property
    def locale_emulator(self):
        """LEProc.exe on this PC, once it was used for a game. Else nothing."""
        return str(self._read().get("locale_emulator") or "")

    @locale_emulator.setter
    def locale_emulator(self, program):
        write_json(self.path, dict(self._read(), locale_emulator=str(program)))

    @property
    def games(self):
        """The folder where games from other devices are installed, if the user chose one."""
        place = self._read().get("games")
        return Path(place) if place else None

    @games.setter
    def games(self, place):
        write_json(self.path, dict(self._read(), games=str(place)))

    @property
    def theme(self):
        """"light", "dark" or "system"."""
        found = self._read().get("theme")
        return found if found in ("light", "dark") else "system"

    @theme.setter
    def theme(self, theme):
        write_json(self.path, dict(self._read(), theme=str(theme)))

    @property
    def language(self):
        """One of text.LANGUAGES, or text.SYSTEM."""
        found = self._read().get("language")
        return found if found in text.LANGUAGES else text.SYSTEM

    @language.setter
    def language(self, language):
        write_json(self.path, dict(self._read(), language=str(language)))

    def choice(self, game):
        """Return LINK, IGNORE or None: what to do with a game that is not linked."""
        return self._read().get("choices", {}).get(str(game.app_id))

    def choose(self, game, choice):
        values = self._read()
        choices = dict(values.get("choices", {}), **{str(game.app_id): choice})
        values["choices"] = {key: value for key, value in choices.items() if value}
        write_json(self.path, values)

    @property
    def grid_key(self):
        """The user's key for SteamGridDB. In a file of its own, so that it is never shown by accident."""
        try:
            values = json.loads(self.path.with_name("steamgriddb.json").read_text(encoding="utf-8"))
            return str(values.get("key") or "")
        except (OSError, ValueError, AttributeError):
            return ""

    @grid_key.setter
    def grid_key(self, key):
        place = self.path.with_name("steamgriddb.json")
        if not key:
            place.unlink(missing_ok=True)
            return
        write_json(place, {})
        os.chmod(place, 0o600)  # on the Deck, before the key is in it
        with open(place, "w", encoding="utf-8") as handle:
            json.dump({"key": key}, handle)

    @property
    def device_id(self):
        """This device's id, or None if it has not been made up yet."""
        return self._read().get("device")

    def device(self):
        """Return this device's own id and name. The id is made up once, at random."""
        values = self._read()
        if not values.get("device"):
            values["device"] = uuid.uuid4().hex[:12]
            write_json(self.path, values)
        return dict(values.get("syncthing", {}), id=values["device"],
                    name=platform.node() or say("settings.unnamed_device"))

    def remember_syncthing(self, short_id, keeps_versions):
        """Note what the other devices should know about the Syncthing on this one."""
        values = self._read()
        facts = {"syncthing": short_id, "keeps_versions": keeps_versions}
        if values.get("syncthing") != facts:
            write_json(self.path, dict(values, syncthing=facts))
