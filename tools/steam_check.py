"""Shiroha-chan: read-only check of Steam on a Steam Deck.

    python3 -B steam-check.pyz start     watch in the background for 30 minutes
    python3 -B steam-check.pyz show      show what was noted down so far
    python3 -B steam-check.pyz stop      stop before the 30 minutes are over

It looks at Steam with the same code as the app, and notes down every change it sees. It goes on
while the Deck switches between Desktop Mode and Game Mode.

It never closes or starts Steam, and changes no file of Steam, of a game or of the app. The only
file it writes is steam-check.txt in the home folder.

It reads the list of running programs, Steam's list of library folders, the app manifests of the
games, and the list of games that were added by hand (shortcuts.vdf). It does not open config.vdf,
localconfig.vdf, saves or Syncthing's settings. What it notes down can hold names of games, but no
user name, account number or command line.
"""

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

if __name__ == "__main__" and not sys.path[0].endswith(".pyz"):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shiroha import deck, processes, shortcuts, steam, steamchanges, steamclient  # noqa: E402

TITLE = "Shiroha-chan: check of Steam on the Deck"
UNIT = "shiroha-steam-check"
MINUTES = 30
QUICK, SLOW = 1, 5  # seconds between two looks
PAUSE = 10  # seconds without a look that are worth a line
PROC = Path("/proc")


def log_path():
    return Path.home() / "steam-check.txt"


def redact(text):
    """Hide the user name and the numbers of accounts."""
    text = re.sub(r"(userdata[/\\]+)\d+", r"\1<account>", text)
    for home in {str(Path.home()), os.path.realpath(Path.home())}:
        text = text.replace(home, "~")
    return re.sub(r"(/run/media|/home)/[^/\s]+", r"\1/<user>", text)


def yes_no(value):
    return "yes" if value else "no"


def careful(look):
    """Return what a look gives. A problem is a result too."""
    try:
        return look()
    except Exception as error:  # whatever it is, the check has to go on
        return "PROBLEM: %s: %s" % (type(error).__name__, error)


# ---------------------------------------------------------------- what is looked at


def programs_named(start, root):
    """Return where the programs with this name are. The name can always be read, the place not."""
    found = set()
    for folder in PROC.iterdir():
        if not folder.name.isdigit():
            continue
        try:
            name = (folder / "comm").read_text("utf-8", "replace").strip()
        except OSError:
            continue
        if name != start and not name.startswith(start + "-"):
            continue
        try:
            program = Path(os.readlink(folder / "exe"))
        except OSError as error:
            found.add("%s (place can't be read: %s)" % (name, type(error).__name__))
            continue
        found.add("%s (%s)" % (name, program.relative_to(root).as_posix() + " in Steam's folder"
                               if root in program.parents else program.as_posix()))
    return ", ".join(sorted(found)) or "none"


def steam_unit(root):
    """Return what started Steam, in the words of the system."""
    for number in sorted(steamclient._linux_numbers({"steam"}, root)):
        try:
            lines = (PROC / str(number) / "cgroup").read_text("utf-8", "replace").split()
        except OSError:
            continue
        if lines:
            return lines[-1].rsplit("/", 1)[-1]
    return "not known"


def helper():
    """Return the state and the process number of the app's helper."""
    code, text = deck._run(["systemctl", "--user", "show", deck.SERVICE, "-p", "ActiveState",
                            "-p", "MainPID", "--value"])
    return "can't be asked" if code else " ".join(text.split())


def quick(client):
    return {
        "Steam is open": lambda: yes_no(client.is_open()),
        "Game Mode": lambda: yes_no(client.game_mode()),
        "Programs named steam": lambda: programs_named("steam", client.root),
        "Programs named gamescope": lambda: programs_named("gamescope", client.root),
        "Steam was started by": lambda: steam_unit(client.root),
    }


def slow(client):
    return {
        "Reason not to close Steam": lambda: client.busy() or "none",
        "Games running": lambda: len(processes.list_programs().games),
        "Helper": helper,
    }


def facts(client):
    """Return the lines about what does not change."""
    def by_hand():
        counts = []
        for account in steamchanges.accounts(client.root):
            try:
                data = (client.root / "userdata" / account / "config/shortcuts.vdf").read_bytes()
            except FileNotFoundError:
                data = b""
            counts.append(str(len(shortcuts.names(data or shortcuts.EMPTY))))
        return "%d, with this many games added by hand: %s" % (len(counts), ", ".join(counts) or "-")

    def library():
        found = steam.scan(client.root, False)
        return "%d games in %d library folders, %d problems" % (
            len(found.games), len(found.folders), len(found.problems))

    installed = careful(deck.installed_app)
    return ["%-26s %s" % (name, careful(look)) for name, look in (
        ("Steam's folder", lambda: client.root),
        ("steam.sh is there", lambda: yes_no((client.root / "steam.sh").is_file())),
        ("systemd-run is there", lambda: yes_no(shutil.which("systemd-run"))),
        ("Steam accounts", by_hand),
        ("Library", library),
        ("Installed build of the app", lambda: getattr(installed, "name", installed) or "none"),
    )]


# ---------------------------------------------------------------- watching


def watch(client, write, minutes=MINUTES):
    """Note down every change until the time is over."""
    def say(text):
        write(redact("%s  %s" % (time.strftime("%H:%M:%S"), text)))

    for line in facts(client):
        write(redact(line))
    say("Watching for %d minutes." % minutes)
    known, end = {}, time.monotonic() + minutes * 60
    looks = ((QUICK, quick(client)), (SLOW, slow(client)))
    due, last = [0] * len(looks), time.time()
    while time.monotonic() < end:
        if time.time() - last > PAUSE:
            say("Nothing was looked at for %d seconds." % (time.time() - last))
        last = time.time()
        for place, (pause, group) in enumerate(looks):
            if time.monotonic() < due[place]:
                continue
            due[place] = time.monotonic() + pause
            for name, look in group.items():
                value = str(careful(look))
                if known.get(name) != value:
                    known[name] = value
                    say("%s: %s" % (name, value))
        time.sleep(0.2)
    say("The check is over.")


def own_log(path):
    """True if there is no file yet, or it is from an earlier check."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.readline().startswith(TITLE)
    except FileNotFoundError:
        return True


def run_watch(root):
    path = log_path()
    if not own_log(path):
        sys.exit("%s is not from this check, so it was left alone. Rename it first." % path.name)
    with open(path, "w", encoding="utf-8") as handle:
        def write(line):
            handle.write(line + "\n")
            handle.flush()

        write("%s, %s" % (TITLE, time.strftime("%Y-%m-%d %H:%M")))
        watch(steamclient.Client(root, False), write)


# ---------------------------------------------------------------- commands


def running():
    return deck._run(["systemctl", "--user", "is-active", UNIT])[0] == 0


def start(program):
    if running():
        sys.exit("The check is running already. Use show or stop.")
    if not own_log(log_path()):
        sys.exit("%s is not from this check, so it was left alone. Rename it first."
                 % log_path().name)
    begun = time.time()
    code, text = deck._run(["systemd-run", "--user", "--collect", "--quiet", "--unit=" + UNIT,
                            deck.python(), "-B", program, "watch"])
    if code:
        sys.exit("The check did not start. %s" % redact(text))
    end = time.monotonic() + 15
    while time.monotonic() < end:
        time.sleep(0.5)
        fresh = log_path().is_file() and log_path().stat().st_mtime >= begun - 1
        if fresh and running() and "Helper: " in show_text():
            print(show_text())
            print("\nThe check is running. It goes on for %d minutes." % MINUTES)
            return
    sys.exit("The check did not get far. This is what it noted down:\n" + show_text())


def show_text():
    path = log_path()
    if not path.is_file() or not own_log(path):
        return "Nothing was noted down yet."
    return path.read_text("utf-8", "replace").rstrip()


def main(arguments, program):
    if arguments not in (["start"], ["show"], ["stop"], ["watch"]):
        sys.exit(__doc__)
    if arguments == ["show"]:
        print(show_text())
        return
    if not sys.platform.startswith("linux"):
        sys.exit("This check is for the Steam Deck.")
    if arguments == ["stop"]:
        subprocess.run(["systemctl", "--user", "stop", UNIT], check=False)
        print(show_text())
        return
    root = steam.find_steam()
    if root is None:
        sys.exit("Steam was not found.")
    if arguments == ["start"]:
        start(program)
    else:
        run_watch(root)


if __name__ == "__main__":
    main(sys.argv[1:], os.path.abspath(sys.argv[0]))
