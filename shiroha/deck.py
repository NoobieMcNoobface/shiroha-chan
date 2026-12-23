"""Install the app on a Steam Deck, all of it in the home folder and without a password.

SteamOS updates replace the system, but leave the home folder alone. The helper is
a service of the user, so it also runs in Game Mode. It needs only Python. Qt is
only for the window, and comes from PyPI with a fixed checksum.
"""

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import app_art
from .linking import LinkError
from .settings import BusyError, lock, state_folder
from .text import say

SERVICE = "shiroha-chan.service"
QT_VERSION = "6.12.1"
QT_FILES = (
    ("PySide6-Essentials", "a00502f8690532b30eb5a40fc2b9268cb43448c668030812f29b542c09f5cec2"),
    ("shiboken6", "d03e14ac31e1c14929ac3962120000165a14d87ffef518c6b06457786c1b6f03"),
)
NEEDED_SPACE = 1e9  # bytes, while Qt is being installed
WAIT = 15  # seconds for the helper to start

UNIT = """[Unit]
Description=Shiroha-chan, looks after the saves of visual novels
StartLimitIntervalSec=0

[Service]
ExecStart="%(python)s" "%(app)s" helper --apply
Restart=on-failure
RestartSec=60

[Install]
WantedBy=default.target
"""

MENU = """[Desktop Entry]
Type=Application
Name=Shiroha-chan
Comment=%(comment)s
Exec="%(start)s" window
Icon=%(icon)s
Terminal=false
Categories=Game;
"""

UNINSTALL = """[Desktop Entry]
Type=Application
Name=%(name)s
Comment=%(comment)s
Exec="%(start)s" uninstall --ask
Icon=%(icon)s
Terminal=false
Categories=Game;
"""

# Its name stays the same, so an entry in Steam still works after an update.
START = """#!/bin/sh
exec "%(python)s" "%(app)s" "$@"
"""

TRY_QT = ("import sys; sys.path.insert(0, sys.argv[1]); from PySide6 import QtNetwork, QtWidgets; "
          "QtWidgets.QApplication([])")


def _run(arguments, show=False, **surroundings):
    """Run a program. Returns (exit code, what it printed)."""
    try:
        done = subprocess.run([str(a) for a in arguments], env=dict(os.environ, **surroundings),
                              stdin=subprocess.DEVNULL, stdout=None if show else subprocess.PIPE,
                              stderr=None if show else subprocess.STDOUT)
    except OSError as error:
        return 127, str(error)
    return done.returncode, (done.stdout or b"").decode("utf-8", "replace").strip()


def must(what, arguments, **options):
    code, text = _run(arguments, **options)
    if code:
        raise LinkError(say("deck.did_not_work_code", step=what, code=code, text=text[-600:]))
    return text


def _dialog(*arguments):
    """Show a small window. Returns its answer, or None if this desktop can't show one."""
    code = _run(["kdialog", "--title", say("common.shiroha_chan"), *arguments])[0]
    return code if code in (0, 1, 2) else None  # 2: the window was closed


def ask(text, yes, no):
    """Ask with buttons, because typing on a Deck is a nuisance. Otherwise in the terminal."""
    answer = _dialog("--yes-label", yes, "--no-label", no, "--yesno", text)
    if answer is None:
        try:
            answer = 0 if input("\n%s\n\n%s  " % (text,
                                                  say("deck.type_y_and_press_enter_for",
                                                      yes=yes))).strip().lower() == "y" else 1
        except EOFError:
            answer = 1
    return answer == 0


def tell(text, wrong=False):
    print("\n" + text, flush=True)
    _dialog("--error" if wrong else "--msgbox", text)


def open_app(state=None):
    """Open the window, so that it stays when the installer's terminal closes."""
    start = Path(state or state_folder()) / "app/shiroha-chan"
    subprocess.Popen([str(start), "window"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def syncthing_in_game_mode():
    """True if Syncthing runs as a service of the user, so in Game Mode too. None if that can't be told."""
    codes = [_run(["systemctl", "--user", "is-enabled", name])[0]
             for name in ("syncthingy.service", "syncthing.service")]
    return None if 127 in codes else 0 in codes


def python():
    return "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else Path(sys.executable).as_posix()


def _folder(home, variable, usual):
    given = None if home else os.environ.get(variable)
    return Path(given) if given else Path(home or Path.home()) / usual


def unit_path(home=None):
    return _folder(home, "XDG_CONFIG_HOME", ".config") / "systemd/user" / SERVICE


def menu_path(home=None):
    return _folder(home, "XDG_DATA_HOME", ".local/share") / "applications/shiroha-chan.desktop"


def uninstall_path(home=None):
    """The entry in the menu that opens the uninstaller."""
    return menu_path(home).with_name("shiroha-chan-uninstall.desktop")


def qt_folder(state=None):
    return Path(state or state_folder()) / "qt"


def has_qt(state=None):
    try:
        return (qt_folder(state) / "shiroha-version.txt").read_text() == QT_VERSION
    except OSError:
        return False


# ---------------------------------------------------------------- Qt


def install_qt(state=None):
    """Download Qt into the app's own folder. It is only used once it has been tried."""
    target = qt_folder(state)
    work = target.with_name("qt.work")
    shutil.rmtree(work, ignore_errors=True)  # left by an earlier try
    work.mkdir(parents=True)
    try:
        # SteamOS has no pip. A throw-away environment brings its own.
        must(say("deck.preparing_the_download"), [python(), "-m", "venv", work / "pip"])
        wanted = work / "wanted.txt"
        wanted.write_text("".join("%s==%s --hash=sha256:%s\n" % (name, QT_VERSION, checksum)
                                  for name, checksum in QT_FILES))
        must(say("deck.downloading_qt"), [
            work / "pip/bin/python", "-m", "pip", "install", "--isolated", "--no-deps",
            "--disable-pip-version-check", "--no-cache-dir", "--only-binary=:all:",
            "--require-hashes", "--index-url", "https://pypi.org/simple",
            "--target", work / "qt", "-r", wanted], show=True, TMPDIR=str(work))
        must(say("deck.starting_qt"), [python(), "-c", TRY_QT, work / "qt"], QT_QPA_PLATFORM="offscreen")
        (work / "qt/shiroha-version.txt").write_text(QT_VERSION)
        if target.exists():
            os.rename(target, work / "old")
        os.rename(work / "qt", target)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- the helper and the menu


def _texts(app, icon):
    places = {"python": python(), "app": Path(app).as_posix(), "icon": Path(icon).as_posix(),
              "start": Path(app).with_name("shiroha-chan").as_posix()}
    comment = say("deck.syncs_the_saves_of_visual_novels")
    if any(set(place) & set('"\\$`%\n') for place in places.values()):
        raise LinkError(say("deck.the_path_of_the_home_folder_has"))
    return UNIT % places, MENU % dict(places, comment=comment), START % places


def _write(path, text, runs=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(path.name + ".draft")
    draft.write_text(text, encoding="utf-8", newline="\n")
    if runs:
        draft.chmod(0o755)
    os.replace(draft, path)


def helper_runs(state=None):
    try:
        with lock("helper", state):
            return False
    except BusyError:
        return True


def service_state(app, home=None):
    """Return None if there is no service, else whether it starts this build."""
    try:
        text = unit_path(home).read_text(encoding="utf-8")
    except OSError:
        return None
    if _run(["systemctl", "--user", "is-enabled", SERVICE])[0]:
        return None
    return text == _texts(app, app)[0]


def installed_app(home=None):
    """Return the build that the helper runs from, or None if the app is not installed."""
    try:
        match = re.search(r'^ExecStart="[^"]*" "([^"]+)" helper', unit_path(home).read_text("utf-8"),
                          re.MULTILINE)
    except OSError:
        return None
    if not match or not Path(match.group(1)).is_file() \
            or _run(["systemctl", "--user", "is-enabled", SERVICE])[0]:
        return None
    return Path(match.group(1))


def enable(app, state=None, home=None):
    """Start the helper now and at every login, and put the window in the menu."""
    icon = Path(app).with_name("icon.png")
    unit, menu, start = _texts(app, icon)
    places = (Path(app).with_name("shiroha-chan"), menu_path(home), unit_path(home))
    before = [place.read_text(encoding="utf-8") for place in places] if all(p.is_file() for p in places) else None
    icon.parent.mkdir(parents=True, exist_ok=True)
    icon.write_bytes(app_art.get("icon"))  # for the menu, and for the app's entry in Steam
    try:
        _use(places, (start, menu, unit))
        _wait_for_helper(state)
    except (LinkError, OSError) as error:
        if before is None or before[-1] == unit:
            raise
        try:
            _use(places, before)
        except (LinkError, OSError) as problem:
            raise LinkError(say("deck.the_version_from_before_could_not_be", problem=error,
                                problem2=problem)) from error
        raise LinkError(say("deck.the_version_from_before_is_still_in", problem=error)) from error
    _write(uninstall_path(home), UNINSTALL % {
        "name": say("removing.uninstall_shiroha_chan"), "comment": say("removing.remove_it_from_this_device"),
        "start": Path(app).with_name("shiroha-chan").as_posix(), "icon": icon.as_posix()})


def _use(places, texts):
    for place, text in zip(places, texts):
        _write(place, text, runs=place.name == "shiroha-chan")
    for words in (["daemon-reload"], ["enable", SERVICE], ["restart", SERVICE]):
        must(say("deck.starting_the_helper"), ["systemctl", "--user", *words])


def _wait_for_helper(state):
    end = time.monotonic() + WAIT
    while not helper_runs(state):
        if time.monotonic() > end:
            text = _run(["journalctl", "--user", "-u", SERVICE, "-n", "5", "-o", "cat", "--no-pager"])[1]
            raise LinkError(say("deck.the_helper_did_not_start_it_says", problem=text) if text
                            else say("deck.the_helper_did_not_start_it_says_2"))
        time.sleep(0.2)


def disable(home=None):
    if unit_path(home).exists():
        must(say("deck.stopping_the_helper"), ["systemctl", "--user", "disable", "--now", SERVICE])
        unit_path(home).unlink()
        must(say("deck.stopping_the_helper"), ["systemctl", "--user", "daemon-reload"])


def problems(state=None, home=None):
    """Say why the app can't be installed now."""
    found = []
    if _run(["systemctl", "--user", "show-environment"])[0]:
        found.append(say("deck.the_users_services_cant_be_reached_run"))
    elif helper_runs(state) and _run(["systemctl", "--user", "is-active", SERVICE])[0]:
        found.append(say("deck.the_helper_is_already_running_in_a"))
    place = Path(state or state_folder())
    place = next(p for p in [place, *place.parents] if p.is_dir())
    if not has_qt(state) and shutil.disk_usage(place).free < NEEDED_SPACE:
        found.append(say("deck.there_is_less_than_1_gb_of"))
    return found
