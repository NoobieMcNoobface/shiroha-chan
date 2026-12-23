"""Send this build of the app to the other devices, through the synced folder.

The user updates the PC with the installer from GitHub, and the PC sends its build to the Deck. Whoever can
write to the synced folder could offer a build. So nothing is ever installed without the user, who is told
before if it is the same as the release on GitHub. A version that is older than the installed one is refused.
"""

import functools
import http.client
import io
import os
import re
import urllib.error
import urllib.request
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from . import __version__, deck, notes, startup
from .linking import WAITING_FOLDER, LinkError
from .settings import lock
from .text import say

_NAME = re.compile(r"([0-9a-f]{12})\.build-([0-9a-f]{64})\.pyz")  # device, build
_MODULE = re.compile(r"shiroha/(?:(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py|strings/[A-Za-z0-9-]+\.toml)")
LARGEST = 20_000_000  # bytes, unpacked
_VERSION_FILE = "shiroha/__init__.py"
_VERSION = re.compile(rb'^__version__ = "([0-9]{1,4}(?:\.[0-9]{1,4}){2})"\r?$', re.MULTILINE)

REPOSITORY = "NoobieMcNoobface/shiroha-chan"  # on GitHub. Without it, no build can be compared with a release
RELEASE_FILE = "Shiroha-chan-build.txt"  # a file of each release, with its build. See tools/build_setup.py
OFFICIAL, OTHER, UNCHECKED = "official", "other", "unchecked"
TIMEOUT = 10  # seconds


@dataclass(frozen=True)
class Offer:
    path: Path
    build: str
    device: str  # name of the device that sent it
    when: float
    version: str


# ---------------------------------------------------------------- versions


def numbers(version):
    """"0.10.2" as (0, 10, 2), to compare it."""
    return tuple(int(part) for part in version.split("."))


def _version_in(content):
    match = _VERSION.search(content)
    return match.group(1).decode() if match else ""


@functools.lru_cache(maxsize=16)
def _version_at(path, *_):
    try:
        with zipfile.ZipFile(path) as packed:
            if packed.getinfo(_VERSION_FILE).file_size > 10_000:
                return ""
            return _version_in(packed.read(_VERSION_FILE))
    except (OSError, KeyError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
        return ""


def version_of(path):
    """Return the version of a packed app, or an empty text if it can't be read. Checks nothing else."""
    try:
        now = os.stat(path)
    except OSError:
        return ""
    return _version_at(str(path), now.st_mtime_ns, now.st_size)


def _is_older(version, installed):
    """installed: the packed app that is in use"""
    now = version_of(installed)
    return bool(now) and numbers(version) < numbers(now)


# ---------------------------------------------------------------- the releases on GitHub


def _download(address):
    """Tests replace this."""
    request = urllib.request.Request(address, headers={"User-Agent": "Shiroha-chan"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
        return answer.read(1000)


def official(found):
    """Compare an offer with the release of its version. Returns OFFICIAL, OTHER, or UNCHECKED if that can't be told."""
    if not REPOSITORY:
        return UNCHECKED
    try:
        text = _download("https://github.com/%s/releases/download/v%s/%s" % (REPOSITORY, found.version, RELEASE_FILE))
    except urllib.error.HTTPError as error:
        return OTHER if error.code == 404 else UNCHECKED
    except (OSError, http.client.HTTPException):
        return UNCHECKED
    match = re.fullmatch(rb"([0-9a-f]{64})\s*", text)
    if not match:
        return UNCHECKED
    return OFFICIAL if match.group(1).decode() == found.build else OTHER


def read(path, build):
    """Return the files in a build that arrived. Fails unless it is exactly the one that was sent."""
    damaged = LinkError(say("builds.the_new_build_did_not_arrive_complete"))
    try:
        if path.stat().st_size > LARGEST:
            raise damaged
        with zipfile.ZipFile(io.BytesIO(path.read_bytes())) as packed:
            names = packed.namelist()
            if len(set(names)) < len(names) or sum(i.file_size for i in packed.infolist()) > LARGEST:
                raise damaged
            files = {name: packed.read(name) for name in names}
    except (OSError, zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
        raise damaged from None
    if files.pop("__main__.py", None) != startup.START or "shiroha/__main__.py" not in files \
            or not all(_MODULE.fullmatch(name) for name in files) or startup.build_id(files) != build \
            or not _version_in(files.get(_VERSION_FILE, b"")):
        raise damaged
    return files


# ---------------------------------------------------------------- sending


def _in_folder(vnsaves):
    """Return [(device, build, path, when)] of all builds in the synced folder."""
    found = []
    try:
        for path in (Path(vnsaves) / notes.NOTES_FOLDER).iterdir():
            match = _NAME.fullmatch(path.name)
            if match:
                found.append((*match.groups(), path, path.stat().st_mtime))
    except OSError:
        pass  # no folder yet, or a file was just being replaced
    return found


def sent(settings):
    """Return when this build was sent from here, or None."""
    own = startup.build_id(startup.modules())
    return next((when for device, build, _, when in _in_folder(settings.vnsaves)
                 if device == settings.device_id and build == own), None)


def send(settings):
    """Put this build into the synced folder, in place of the one that was sent before."""
    vnsaves, device = Path(settings.vnsaves), settings.device()["id"]
    files = startup.modules()
    name = "%s.build-%s.pyz" % (device, startup.build_id(files))
    draft = startup.pack(vnsaves.resolve().parent / WAITING_FOLDER / name, files)  # not synced
    target = vnsaves / notes.NOTES_FOLDER / name
    target.parent.mkdir(exist_ok=True)
    os.replace(draft, target)
    for owner, _, path, _ in _in_folder(vnsaves):
        if owner == device and path != target:
            path.unlink()


def behind(settings):
    """Return the names of the Decks that still have an older version than this PC, if it was not sent to them yet."""
    vnsaves = settings.vnsaves
    if startup.system() != "win32" or vnsaves is None or settings.left or settings.not_sending == __version__:
        return []
    found = [note["device"] for note in notes.read_others(vnsaves, settings.device_id)
             if note["system"] == "SteamOS" and not note["left"] and note["app"]
             and numbers(note["app"]) < numbers(__version__)]
    return found if found and sent(settings) is None else []


# ---------------------------------------------------------------- installing


def offer(settings, state=None):
    """Return the newest build from another device, if it is newer than the installed one.

    The version decides. With the same version, as while building the app, the one that was sent later is newer.
    Only on devices where the app has installed itself, and the helper is on.
    """
    vnsaves = settings.vnsaves
    if startup.system() != "linux" or vnsaves is None:
        return None
    there = [found for found in _in_folder(vnsaves) if found[0] != settings.device_id]
    if not there:
        return None
    installed = deck.installed_app()
    if installed is None:
        return None
    names = {note["id"]: note["device"] for note in notes.read_others(vnsaves, settings.device_id)}
    since, now = installed.stat().st_mtime, version_of(installed)
    offers = []
    for device, build, path, when in there:
        version = version_of(path)
        if device in names and version and startup.app_path(state, build).name != installed.name \
                and not _is_older(version, installed) and (when > since or now and version != now):
            offers.append(Offer(path, build, names[device], when, version))
    return max(offers, key=lambda found: (numbers(found.version), found.when), default=None)


def install(found, state=None):
    """Try a build and install it. If anything fails, the build from before stays in use."""
    app, before = startup.app_path(state, found.build), deck.installed_app()
    if before is None:
        raise LinkError(say("builds.the_app_is_not_installed_on_this"))
    files = read(found.path, found.build)  # only what was checked is ever started
    if _version_in(files[_VERSION_FILE]) != found.version or _is_older(found.version, before):
        raise LinkError(say("builds.this_version_is_older"))
    with lock("changes", state):
        startup.pack(app, files)
    arguments = [deck.python(), app]
    try:
        deck.must(say("builds.the_self_test_of_the_new_build"), [*arguments, "selftest"])
        # The new build knows best what it needs.
        deck.must(say("builds.installing_the_new_build"), [*arguments, "install", "--apply",
                                               *(["--state", state] if state else [])])
        if deck.installed_app() != app:
            raise LinkError(say("builds.the_new_build_did_not_install_itself"))
    except LinkError as error:
        text = say("builds.the_build_from_before_is_still_in", problem=error)
        try:
            with lock("changes", state, patience=10):
                if deck.installed_app() != before or not deck.helper_runs(state):
                    deck.enable(before, state)
        except Exception as problem:
            text = say("builds.the_build_from_before_could_not_be", problem=error, problem2=problem)
        raise LinkError(text) from error
    return app
