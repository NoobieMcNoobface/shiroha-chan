#!/usr/bin/env python3
"""Shiroha-chan: read-only check of a Steam Deck.

Run in Konsole (Desktop Mode):

    python3 -B deck_check.py

It only prints to the screen. It creates, changes and deletes nothing.

What it deliberately does not do:
  * open config.vdf, localconfig.vdf or any save file
  * open Syncthing's settings, or read or send its API key
  * print the command line of any process, because that can hold a key

The only Steam files it opens are libraryfolders.vdf (folder paths only) and
the one-line "version" file of each Proton build.
"""

import importlib.util
import os
import platform
import re
import shutil
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True

HOME = Path.home()
PROC = Path("/proc")
OS_RELEASE = Path("/etc/os-release")
MEDIA = Path("/run/media")
SYSTEM_COMPAT_TOOLS = Path("/usr/share/steam/compatibilitytools.d")
SYNCTHING_GUI_PORT = 8384  # Syncthing's default
SYNCTHING_SYNC_PORT = 22000  # device-to-device traffic, not the API

# Libraries that a Qt 6 window needs from the system.
QT_LIBRARIES = (
    "libEGL.so.1",
    "libGL.so.1",
    "libxkbcommon.so.0",
    "libxkbcommon-x11.so.0",
    "libxcb-cursor.so.0",
    "libwayland-client.so.0",
    "libfontconfig.so.1",
    "libdbus-1.so.3",
)


# ---------------------------------------------------------------- helpers


def redact(text):
    """Hide the user name in paths, so the output is safe to paste."""
    text = str(text)
    for home in {str(HOME), os.path.realpath(str(HOME))}:
        if len(home) > 1:
            text = text.replace(home, "~")
    return re.sub(r"(/run/media|/home)/[^/\s]+", r"\1/<user>", text)


def say(label, value=""):
    print(redact("  %-26s %s" % (label, value)).rstrip())


def run(*command):
    """Run a command that only reports something. Returns its output or None."""
    try:
        done = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=15,
            env=dict(os.environ, LC_ALL="C", PYTHONDONTWRITEBYTECODE="1"),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return done.stdout.decode("utf-8", "replace").strip()


def read_text(path):
    """Read a small text file, or return None."""
    try:
        with open(str(path), "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


def list_dir(path):
    try:
        return sorted(Path(path).iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []


def yes_no(value):
    return "yes" if value else "no"


# ---------------------------------------------------------------- system


def check_system():
    values = {}
    for line in (read_text(OS_RELEASE) or "").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            values[key] = value.strip().strip('"')
    say("OS", values.get("PRETTY_NAME") or values.get("NAME") or "unknown")
    say("Version", values.get("VERSION_ID", "unknown"))
    say("Build", values.get("BUILD_ID", "unknown"))
    say("Variant", values.get("VARIANT_ID", "unknown"))
    say("Kernel", platform.release())
    say("Processor type", platform.machine())


def check_python():
    say("Python", platform.python_version())
    say("Python program", sys.executable)
    say("C library", " ".join(platform.libc_ver()) or "unknown")
    for module in ("pip", "venv", "ensurepip", "sqlite3"):
        say("Has " + module, yes_no(importlib.util.find_spec(module)))


# ---------------------------------------------------------------- Qt


def check_qt():
    say("Session type", os.environ.get("XDG_SESSION_TYPE", "not set"))
    say("Desktop", os.environ.get("XDG_CURRENT_DESKTOP", "not set"))
    screen = bool(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"))
    say("Screen available", yes_no(screen))

    working = []
    for binding in ("PySide6", "PyQt6", "PyQt5"):
        if importlib.util.find_spec(binding) is None:
            say(binding, "not installed")
            continue
        version = run(
            sys.executable,
            "-B",
            "-c",
            "from %s import QtCore, QtWidgets; "
            "print(getattr(QtCore, 'qVersion')())" % binding,
        )
        say(binding, "loads, Qt " + version if version else "installed but fails to load")
        if version:
            working.append(binding)

    cache = None
    for program in ("ldconfig", "/sbin/ldconfig", "/usr/sbin/ldconfig"):
        cache = run(program, "-p")
        if cache:
            break
    missing = []
    if cache:
        present = {line.split()[0] for line in cache.splitlines() if line.split()}
        missing = [name for name in QT_LIBRARIES if name not in present]
        say("Qt system libraries", "missing: " + ", ".join(missing) if missing else "all found")
    else:
        say("Qt system libraries", "could not check")

    if not screen:
        verdict = "no screen here, run this in Konsole in Desktop Mode"
    elif missing:
        verdict = "maybe not, libraries are missing"
    elif not cache:
        verdict = "unknown"
    elif working:
        verdict = "should work with " + working[0]
    else:
        verdict = "should work once PySide6 is added in the home folder"
    say("Can a Qt window run?", verdict)
    print("  (No window was opened, because that can write cache files.)")


# ---------------------------------------------------------------- Steam


def steam_roots():
    """Return the real Steam folders, each once."""
    roots = []
    for candidate in (
        HOME / ".local/share/Steam",
        HOME / ".steam/steam",
        HOME / ".steam/root",
        HOME / ".var/app/com.valvesoftware.Steam/.local/share/Steam",
    ):
        if candidate.is_dir():
            real = Path(os.path.realpath(str(candidate)))
            if real not in roots:
                roots.append(real)
    return roots


def library_paths(vdf_text):
    """Return only the "path" values of libraryfolders.vdf."""
    found = re.findall(r'^\s*"path"\s+"((?:[^"\\]|\\.)*)"', vdf_text, re.M | re.I)
    return [re.sub(r"\\(.)", r"\1", path) for path in found]


def steam_libraries(roots):
    libraries = []
    for root in roots:
        listed = [str(root)]
        listed += library_paths(read_text(root / "steamapps/libraryfolders.vdf") or "")
        for path in listed:
            real = Path(os.path.realpath(path))
            if real not in libraries:
                libraries.append(real)
    return libraries


def check_steam():
    roots = steam_roots()
    if not roots:
        say("Steam folder", "not found")
    for root in roots:
        say("Steam folder", root)
    for link in (HOME / ".steam/steam", HOME / ".steam/root"):
        if link.is_symlink():
            say("~/.steam/" + link.name, "link to %s" % os.path.realpath(str(link)))
    for library in steam_libraries(roots):
        state = "" if (library / "steamapps").is_dir() else "  (not available now)"
        say("Library folder", "%s%s" % (library, state))
    games = HOME / "games"
    say("~/games folder", "exists" if games.is_dir() else "does not exist")


def proton_version(folder):
    """Return the build name from Proton's one-line version file."""
    lines = (read_text(folder / "version") or "").strip().splitlines()
    return lines[0].split()[-1] if lines and lines[0].split() else "unknown"


def check_proton():
    roots = steam_roots()
    count = 0
    for library in steam_libraries(roots):
        for folder in list_dir(library / "steamapps/common"):
            if folder.name.lower().startswith("proton") and folder.is_dir():
                say(folder.name, "version %s" % proton_version(folder))
                count += 1
    for tools in [root / "compatibilitytools.d" for root in roots] + [SYSTEM_COMPAT_TOOLS]:
        for folder in list_dir(tools):
            if folder.is_dir():
                say(folder.name, "version %s  (added tool)" % proton_version(folder))
                count += 1
    if not count:
        say("Proton", "none found")


# ---------------------------------------------------------------- locales


def check_locales():
    for name in ("LANG", "LC_ALL"):
        say(name, os.environ.get(name) or "not set")
    say("File name encoding", sys.getfilesystemencoding())
    output = run("locale", "-a")
    if output is None:
        say("Installed locales", "could not list")
        return
    names = output.split()
    say("Installed locales", "%d" % len(names))
    for start in range(0, min(len(names), 40), 4):
        print("    " + "  ".join(names[start:start + 4]))
    if len(names) > 40:
        print("    ... and %d more" % (len(names) - 40))
    japanese = [name for name in names if name.lower().startswith("ja")]
    say("Japanese locale", ", ".join(japanese) or "not installed")


# ---------------------------------------------------------------- Syncthing


def syncthing_processes():
    """Find running Syncthing processes without reading their command lines."""
    found = []
    for folder in list_dir(PROC):
        if not folder.name.isdigit():
            continue
        if (read_text(folder / "comm") or "").strip() != "syncthing":
            continue
        try:
            program = os.readlink(str(folder / "exe"))
        except OSError:
            program = None
        unit = "unknown"
        for line in (read_text(folder / "cgroup") or "").splitlines():
            last = line.rsplit("/", 1)[-1]
            if last.endswith((".service", ".scope")):
                unit = last
        try:
            mine = not hasattr(os, "getuid") or folder.stat().st_uid == os.getuid()
        except OSError:
            mine = False
        found.append({"program": program, "unit": unit, "mine": mine})
    return found


def syncthing_ports():
    """Return the likely API ports: the default, plus any others it listens on."""
    ports = [SYNCTHING_GUI_PORT]
    for line in (run("ss", "-Hltnp") or "").splitlines():
        fields = line.split()
        if '"syncthing"' not in line or len(fields) < 4:
            continue
        port = fields[3].rsplit(":", 1)[-1]
        if port.isdigit() and int(port) != SYNCTHING_SYNC_PORT and int(port) not in ports:
            ports.append(int(port))
    return ports


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def probe_api(port):
    """Ask Syncthing's public health address. No key is needed, read or sent."""
    context = ssl.create_default_context()
    context.check_hostname = False  # this computer only, self-signed certificate
    context.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=context),
        NoRedirect(),
    )
    for scheme in ("http", "https"):
        url = "%s://127.0.0.1:%d/rest/noauth/health" % (scheme, port)
        try:
            with opener.open(url, timeout=5) as reply:
                healthy = b'"OK"' in reply.read(200)
                version = reply.headers.get("X-Syncthing-Version")
                if healthy:
                    return {"scheme": scheme, "version": version}
        except (OSError, ValueError, urllib.error.URLError):
            continue
        except Exception:  # a port that does not speak HTTP
            continue
    return None


def show_units(scope_name, scope_args):
    listing = run("systemctl", *scope_args, "list-unit-files", "--no-legend", "--no-pager",
                  "syncthing*")
    if listing is None:
        return
    for line in listing.splitlines():
        unit = line.split()[0] if line.split() else ""
        if not unit:
            continue
        details = run("systemctl", *scope_args, "show", unit, "-p", "ActiveState",
                      "-p", "UnitFileState", "-p", "FragmentPath") or ""
        values = dict(item.split("=", 1) for item in details.splitlines() if "=" in item)
        say(scope_name + " service", "%s: %s, %s at startup, %s" % (
            unit,
            values.get("ActiveState") or "unknown",
            values.get("UnitFileState") or "unknown",
            values.get("FragmentPath") or "no file"))


def check_syncthing():
    processes = syncthing_processes()
    say("Running", yes_no(processes))
    seen = []
    for process in processes:
        if process in seen:
            continue
        seen.append(process)
        say("Started by", process["unit"])
        say("Program", process["program"] or "hidden (runs as another user)")
        say("Runs as this user", yes_no(process["mine"]))

    show_units("User", ["--user"])
    show_units("System", [])
    linger = run("loginctl", "show-user", str(os.getuid()) if hasattr(os, "getuid") else "",
                 "-p", "Linger", "--value")
    say("Runs without login", linger or "unknown")

    flatpaks = run("flatpak", "list", "--app", "--columns=application,version") or ""
    for line in flatpaks.splitlines():
        if "syncthing" in line.lower():
            say("Flatpak", " ".join(line.split()))

    version = None
    answered = False
    for port in syncthing_ports():
        reply = probe_api(port)
        if reply:
            answered = True
            version = version or reply["version"]
            say("API answers", "yes, %s on port %d" % (reply["scheme"], port))
    if not answered:
        say("API answers", "no")

    if not version:
        for process in processes:
            program = process["program"]
            # A path under /app is inside a Flatpak and can't be run from here.
            if program and not program.startswith("/app/") and os.access(program, os.X_OK):
                output = run(program, "--version")
                if output:
                    version = " ".join(output.splitlines()[0].split()[:2])
                    break
    say("Version", version or "unknown")


# ---------------------------------------------------------------- space


def check_space():
    places = [HOME] + steam_libraries(steam_roots())
    for user_folder in list_dir(MEDIA):
        places += [p for p in list_dir(user_folder) if os.path.ismount(str(p))]
    seen = set()
    for place in places:
        try:
            device = os.stat(str(place)).st_dev
            usage = shutil.disk_usage(str(place))
        except OSError:
            continue
        if device in seen:
            continue
        seen.add(device)
        say(str(place), "%.1f GB free of %.1f GB" % (usage.free / 1e9, usage.total / 1e9))


# ---------------------------------------------------------------- main


SECTIONS = (
    ("System", check_system),
    ("Python", check_python),
    ("Qt window", check_qt),
    ("Steam", check_steam),
    ("Proton", check_proton),
    ("Locales", check_locales),
    ("Syncthing", check_syncthing),
    ("Free space", check_space),
)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    print("===== Shiroha-chan Deck check 1 (read-only) =====")
    for title, check in SECTIONS:
        print("\n[%s]" % title)
        try:
            check()
        except Exception as error:  # one failed check must not hide the rest
            line = error.__traceback__
            while line.tb_next:
                line = line.tb_next
            say("CHECK FAILED", "%s at line %d" % (type(error).__name__, line.tb_lineno))
    print("\n===== End of check. Nothing was changed. =====")


if __name__ == "__main__":
    main()
