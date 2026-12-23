"""Shiroha-chan: find out how Steam on a Steam Deck can be closed, and what starts it again.

    python3 -B steam-close-test.pyz            only says what it would do
    python3 -B steam-close-test.pyz --apply    closes the real Steam, up to two times

1. It asks Steam to close with steam.sh -shutdown, like the app did at first.
2. If Steam is open after that, it sends it the usual signal to end (SIGTERM), like the app
   does now. It never ends Steam by force (SIGKILL).

After each it watches what comes and goes. It does nothing if a game or a download is running, or
in Game Mode. It changes no file, and only prints. At the end it shows what Steam's own logs
(bootstrap_log.txt, and the lines of steam.sh in console-linux.txt) say about it.
Of the programs it watches it prints only the options, such as -silent.
"""

import os
import re
import sys
import time
from pathlib import Path

if __name__ == "__main__" and not sys.path[0].endswith(".pyz"):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shiroha import deck, steam, steamclient  # noqa: E402

PROC = Path("/proc")
LOOK = 0.05  # seconds between two looks
SETTLED = 25  # seconds without a change, until the result counts
PATIENCE = 90  # seconds for Steam to close


def redact(text):
    """Hide the user name and the numbers of accounts."""
    text = re.sub(r"(userdata[/\\]+)\d+", r"\1<account>", text)
    for home in {str(Path.home()), os.path.realpath(Path.home())}:
        text = text.replace(home, "~")
    text = re.sub(r"(/run/media|/home)/[^/\s]+", r"\1/<user>", text)
    return re.sub(r"\b7656\d{13}\b|\[U:\d+:\d+\]", "<account>", text)


# ---------------------------------------------------------------- what is running


def _stat(number):
    """Return (name, parent, when it started) of a process."""
    text = (PROC / str(number) / "stat").read_text("utf-8", "replace")
    name, _, rest = text.partition("(")[2].rpartition(")")
    fields = rest.split()
    return name, int(fields[1]), int(fields[19])


def look(root):
    """Return {(number, when it started): (kind, options)} of Steam and its start script."""
    found = {}
    for folder in PROC.iterdir():
        if not folder.name.isdigit():
            continue
        try:
            words = [os.fsdecode(w) for w in (folder / "cmdline").read_bytes().split(b"\0")]
            kind = "steam.sh" if any(w.endswith("/steam.sh") for w in words[:3]) else ""
            if not kind:
                program = Path(os.readlink(folder / "exe"))
                if program.name != "steam" or root not in program.parents:
                    continue
                kind = "steam"
            started = _stat(folder.name)[2]
        except (OSError, IndexError, ValueError):
            continue  # it has just ended, or belongs to the system
        found[int(folder.name), started] = kind, " ".join(
            w for w in words[1:] if re.fullmatch(r"-[\w-]+", w)) or "no options"
    return found


def origin(number):
    """Say which programs started a process, and to which unit of the system it belongs."""
    names, unit = [], "?"
    try:
        unit = (PROC / str(number) / "cgroup").read_text("utf-8", "replace").split()[-1]
        unit = unit.rsplit("/", 1)[-1]
        while number > 1 and len(names) < 7:
            number = _stat(number)[1]
            names.append(_stat(number)[0])
    except (OSError, IndexError, ValueError):
        pass
    return "from %s, in %s" % (" < ".join(names) or "?", unit)


# ---------------------------------------------------------------- watching


def follow(root, say):
    """Watch until nothing changes any more. Returns how it ended."""
    begin = time.monotonic()
    first = known = look(root)
    old = {key for key, (kind, _) in first.items() if kind == "steam"}
    changed, gone, gap = begin, None, None
    while True:
        now, time_ = look(root), time.monotonic()
        for key in known.keys() - now.keys():
            say("%6.2f  ended:   %s %d (%s)" % (time_ - begin, known[key][0], key[0], known[key][1]))
        for key in now.keys() - known.keys():
            say("%6.2f  started: %s %d (%s) %s" % (
                time_ - begin, now[key][0], key[0], now[key][1], origin(key[0])))
        if now.keys() != known.keys():
            changed = time_
        known = now
        open_ones = {key for key, (kind, _) in now.items() if kind == "steam"}
        if not open_ones and gone is None:
            gone = time_
        elif open_ones and gone is not None and gap is None:
            gap = time_ - gone
        calm = time_ - changed >= SETTLED
        if old & open_ones:  # the first Steam is still there
            if time_ - begin >= PATIENCE:
                return "It did not close within %d seconds." % PATIENCE
        elif calm:
            if not open_ones:
                return "It closed after %.1f seconds and stayed closed." % (gone - begin)
            return "It closed, and Steam was started again. " + (
                "There were %.2f seconds without any Steam." % gap if gap is not None
                else "There was no moment without any Steam.")
        time.sleep(LOOK)


def describe(root, say):
    for (number, _), (kind, options) in sorted(look(root).items()):
        say("        running: %s %d (%s) %s" % (kind, number, options, origin(number)))


def ready(client):
    """Return why the test can't be done now, or an empty text."""
    if not client.is_open():
        return "Steam is not open."
    if client.game_mode():
        return "This test is for Desktop Mode."
    return client.busy()


def logs(root, say):
    """Show what Steam itself wrote down."""
    for name, wanted, most in (("bootstrap_log.txt", "", 40), ("console-linux.txt", "steam.sh[", 40)):
        say("--- the end of %s" % name)
        try:
            with open(root / "logs" / name, "rb") as handle:
                handle.seek(max(0, os.path.getsize(handle.name) - 400000))
                lines = handle.read().decode("utf-8", "replace").splitlines()
        except OSError as error:
            say("It can't be read: %s" % type(error).__name__)
            continue
        for line in [line for line in lines if wanted in line][-most:]:
            say(line)


def test(client, say):
    steps = (("1. steam.sh -shutdown", lambda: client._run([client._program(), "-shutdown"])),
             ("2. The usual signal to end (SIGTERM), like the app", client.close))
    for title, close in steps:
        problem = ready(client)
        if problem:
            say("%s: not done. %s" % (title, problem))
            break
        say("%s, at %s" % (title, time.strftime("%H:%M:%S")))
        describe(client.root, say)
        close()
        say("Result: " + follow(client.root, say))
    logs(client.root, say)


def main(arguments):
    if arguments not in ([], ["--apply"]):
        sys.exit(__doc__)
    if not arguments:
        print(__doc__)
        print("Nothing was done. Add --apply to do it.")
        return
    if not sys.platform.startswith("linux"):
        sys.exit("This test is for the Steam Deck.")
    root = steam.find_steam()
    if root is None:
        sys.exit("Steam was not found.")
    if not os.environ.get("SHIROHA_TEST"):  # run it as a service, as the app's helper is one
        os.execvp("systemd-run", ["systemd-run", "--user", "--quiet", "--collect", "--pipe", "--wait",
                                  "--setenv=SHIROHA_TEST=1", str(deck.python()), "-B", os.path.abspath(sys.argv[0]), "--apply"])
    test(steamclient.Client(root, False), lambda text: print(redact(text), flush=True))


if __name__ == "__main__":
    main(sys.argv[1:])
