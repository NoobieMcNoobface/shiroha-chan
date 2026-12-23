"""Steam as a program: is it open, is it busy, close it, start it again.

It only looks for the Steam in the given folder, and only starts programs from there. So with
a mock folder it can never find or close the real one.
"""

import os
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import deck, processes, steam
from .text import listing, say

RECENT = 60  # seconds. A download that is going on writes to its files all the time
MOST_FILES = 20000  # to look at, for each library

# Game Mode. There the system keeps this service running, and starts Steam again at once. While
# this file exists, the next start waits, but never longer than HOLD_FOR seconds: so Steam comes
# back whatever happens to this app. All of it is in memory, and gone after a reboot.
SESSION = "steam-launcher.service"
HOLD = "shiroha-chan-holds-steam"
HOLD_FOR = 20
DROP_IN = """# Made by Shiroha-chan, until the next reboot
[Service]
ExecStartPre=-/usr/bin/timeout %d /bin/sh -c "while [ -e %%t/%s ]; do sleep 0.1; done"
""" % (HOLD_FOR, HOLD)
SHORT = 70  # seconds. SteamOS repairs Steam after three sessions of less than a minute
INNER_WAIT = 40  # seconds for the real Steam to close, before the one around it


def _linux_numbers(names, inside, proc=Path("/proc")):
    """Return the processes whose program has one of these names, and is in this folder."""
    found = set()
    for folder in proc.iterdir():
        if folder.name.isdigit():
            try:
                # Linux adds that to a program that was replaced while it runs, as in an update of Steam.
                program = Path(os.readlink(folder / "exe").removesuffix(" (deleted)"))
            except OSError:
                continue  # it has ended, or belongs to the system
            if program.name in names and inside in program.parents:
                found.add(int(folder.name))
    return found


def _inside_others(numbers, proc=Path("/proc")):
    """Return those of these processes that were started by another one of them."""
    found = set()
    for number in numbers:
        above = number
        try:
            while above > 1 and number not in found:
                text = (proc / str(above) / "stat").read_text("utf-8", "replace")
                above = int(text.rpartition(")")[2].split()[1])
                if above in numbers:
                    found.add(number)
        except (OSError, IndexError, ValueError):
            continue  # it has just ended
    return found


def _end(numbers):
    for number in sorted(numbers):
        try:
            os.kill(number, signal.SIGTERM)
        except ProcessLookupError:
            pass  # it has just ended


def _linux_names(proc=Path("/proc")):
    """Return the names of all processes. Unlike their places, the system hides none of them."""
    found = set()
    for folder in proc.iterdir():
        if folder.name.isdigit():
            try:
                found.add((folder / "comm").read_text("utf-8", "replace").strip())
            except OSError:
                continue  # it has ended
    return found


def _updating_marks():
    """Return the app IDs that Steam on Windows marks as being updated."""
    import winreg

    found = set()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam\Apps") as apps:
            for place in range(winreg.QueryInfoKey(apps)[0]):
                try:
                    name = winreg.EnumKey(apps, place)
                    with winreg.OpenKey(apps, name) as app:
                        if winreg.QueryValueEx(app, "Updating")[0] and name.isdigit():
                            found.add(int(name))
                except OSError:
                    continue  # this game has no mark
    except OSError:
        pass
    return found


def _written_lately(folder, now):
    waiting, seen = [folder], 0
    while waiting and seen < MOST_FILES:
        try:
            with os.scandir(waiting.pop()) as listing:
                for entry in listing:
                    seen += 1
                    if entry.is_dir(follow_symlinks=False):
                        waiting.append(entry.path)
                    elif now - entry.stat(follow_symlinks=False).st_mtime < RECENT:
                        return True
        except OSError:
            continue  # being changed right now
    return False


class Client:
    def __init__(self, root, windows=None):
        self.root = Path(os.path.realpath(root))
        self.windows = sys.platform == "win32" if windows is None else windows

    def active_account(self):
        """Return the number of the account that is logged in, if the system can tell."""
        if not self.windows:
            return ""
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Valve\Steam\ActiveProcess") as key:
                return str(winreg.QueryValueEx(key, "ActiveUser")[0] or "")
        except OSError:
            return ""

    def is_open(self):
        if not self.windows:
            return bool(self._numbers())
        wanted = os.path.normcase(self.root / "steam.exe")
        return any(os.path.normcase(path) == wanted for _, path in processes._windows_programs())

    def game_mode(self):
        """True if Steam is the whole screen of a Deck, so that the system starts it again."""
        return not self.windows and not _linux_names().isdisjoint({"gamescope", "gamescope-wl"})

    def busy(self):
        """Say why Steam must not be closed now, or return an empty text."""
        library = steam.scan(self.root, self.windows)
        names = {game.app_id: game.name for game in library.games}
        running = sorted(set(processes.list_programs().games) - library.this_app)
        if running:
            return say("steam_client.is_running", game=names.get(running[0], say("steam_client.a_game")))
        updating = sorted(_updating_marks()) if self.windows else []
        if updating:
            return say("steam_client.steam_is_downloading", game=names.get(updating[0], say("steam_client.something")))
        if any(_written_lately(folder / "steamapps" / "downloading", time.time())
               for folder in library.folders):
            return say("steam_client.steam_is_downloading_something")
        return ""

    def close(self):
        """Ask Steam to close, like Exit in its menu. It takes a moment."""
        if self.windows:
            self._run([self._program(), "-shutdown"])
            return
        # A Deck runs two of them: the outer one starts the real one in a container. -shutdown
        # reaches only the inner one, and the outer one starts it again at once. So both get the
        # usual signal to end, and Steam closes in the normal way. Never SIGKILL: that is by force.
        numbers = self._numbers()
        if self.game_mode():
            # There the system kills what is left as soon as the outer one has ended. So the inner
            # one has to be done first.
            inner, end = _inside_others(numbers), time.monotonic() + INNER_WAIT
            _end(inner)
            while inner & self._numbers():
                if time.monotonic() > end:
                    return  # then it stays open
                time.sleep(0.02)
            numbers = (numbers - inner) & self._numbers()
        _end(numbers)

    def _numbers(self):
        return _linux_numbers({"steam"}, self.root)

    def hold(self):
        """Get ready to close Steam. Returns why that is not possible, or an empty text."""
        if not self.game_mode():
            return ""
        not_here = say("steam_client.steam_cant_be_restarted_from_game_mode")
        if self.root != steam.find_steam():
            return not_here  # a mock folder
        now = self._session("ActiveState", "UpheldBy", "ActiveEnterTimestampMonotonic")
        if now.get("ActiveState") != "active" or not now.get("UpheldBy"):
            return not_here  # nobody would start it again
        if time.monotonic() - int(now.get("ActiveEnterTimestampMonotonic") or 0) / 1e6 < SHORT:
            return say("steam_client.steam_has_only_just_started_wait_a")
        drop_in = self._runtime() / "systemd/user" / (SESSION + ".d") / "shiroha-chan.conf"
        if not drop_in.is_file() or drop_in.read_text("utf-8") != DROP_IN:
            drop_in.parent.mkdir(parents=True, exist_ok=True)
            drop_in.write_text(DROP_IN, "utf-8")
        deck.must(say("steam_client.getting_ready"), ["systemctl", "--user", "daemon-reload"])
        if HOLD not in self._session("ExecStartPre").get("ExecStartPre", ""):
            return not_here
        (self._runtime() / HOLD).touch()
        return ""

    def release(self):
        """Let the system start Steam again."""
        if not self.windows:
            (self._runtime() / HOLD).unlink(missing_ok=True)

    @staticmethod
    def _runtime():
        return Path(os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % os.getuid())

    @staticmethod
    def _session(*names):
        text = deck.must(say("steam_client.looking_at_steams_service"), [
            "systemctl", "--user", "show", SESSION, "--property=" + ",".join(names)])
        return dict(line.partition("=")[::2] for line in text.splitlines())

    def start(self):
        self.release()
        if self.game_mode():
            # The system does it by itself. This only makes sure of it, and never starts a second.
            deck._run(["systemctl", "--user", "start", "--no-block", SESSION])
            return
        command = [self._program()]
        if not self.windows:
            # Like the system's own icon. On a Deck this command adds -steamdeck -pipewire, and
            # without them Remote Play shows no picture. Never for a mock folder.
            if shutil.which("steam") and self.root == steam.find_steam():
                command = [shutil.which("steam")]
            if shutil.which("systemd-run"):
                # Else Steam would be a part of the helper's service, and be stopped with it. It
                # ends with the desktop, so that it is not in the way of Game Mode. The name is like
                # the one the desktop gives it: from that the system can tell which app it is, and
                # what the user has allowed it, such as sharing the screen.
                command = ["systemd-run", "--user", "--collect", "--quiet",
                           "--unit=app-steam@%s.service" % uuid.uuid4().hex,
                           "--property=PartOf=graphical-session.target", *command]
        self._run(command)

    def show(self, what):
        """Let the Steam that is open show something. what: such as "openurl/https://..." Returns False if it can't."""
        if self.windows or not self.is_open():
            return False
        program = shutil.which("steam") if self.root == steam.find_steam() else None
        try:
            self._run([program or self._program(), "steam://" + what])
        except OSError:
            return False
        return True

    def _program(self):
        return str(self.root / ("steam.exe" if self.windows else "steam.sh"))

    def _run(self, command):
        apart = {"creationflags": 0x00000008 | 0x00000200} if self.windows \
            else {"start_new_session": True}  # it goes on if the app is closed
        subprocess.Popen(command, cwd=self.root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, **apart)
