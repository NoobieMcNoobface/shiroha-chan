"""Pack a game for another device, and check a packed game that arrived.

pack:  copy the game to a waiting folder > write the list of its files > move both into the
       transfer folder in one go

A packed game is a folder in the transfer folder:

    <name>-<number>/game/...        a copy of the game's files
    <name>-<number>/package.json    what it is, and every file with its size and checksum

Syncthing delivers file by file and in any order. So the other device trusts only the list: the
game counts as arrived once every file in it is there, and as good once all checksums are right.

Every name stays as it is, Japanese ones too, also the name of the game's folder on the other device
unless the user gives it another one. The game itself is only read. Saves are never sent: no link is followed, and what looks like saves
is left out unless the user wants it. What comes from another device is not trusted: names that
could lead outside the package are refused, and so is anything that is reached through a link.
"""

import json
import os
import re
import shutil
import stat
import sys
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from . import copying, links, processes, saves, steam
from .linking import WAITING_FOLDER, LinkError
from .settings import lock, state_folder, write_json
from .syncthing import overlap
from .text import commas, listing, say, sentences

NOTE = "package.json"
FILES = "game"
ART = "art"  # the game's pictures in Steam on the sending device: <slot>.png
ART_SLOTS = ("cover", "banner", "background", "logo")  # pictures.SLOT, without loading that module
LARGEST_PICTURE = 50 << 20
FORMAT = 1
GAME, INSTALLER = "game", "installer"
REPAIR, REINSTALL = "repair", "reinstall"  # what a package is for, if it is sent again
GET = "get"  # a whole game that another device asked for, because it does not have it
DRAFT = "send-"  # start of the names in the waiting folder. Others there belong to linking.py
SPARE = 500_000_000  # bytes that have to stay free
LARGEST_NOTE = 100_000_000
MOST_FILES = 500_000

# Why something is left out
SAVES, MAYBE, PC_ONLY, LINK, SYNCTHING = "saves", "maybe saves", "only for the PC", "link", "syncthing"

_BACKUP = re.compile(r".+\.backup-\d{8}-\d{6}(-\d+)?")  # what linking.py leaves beside a link
_TEMPORARY = (".syncthing.", "~syncthing~")  # Syncthing never sends files with these names
_BROAD = {"desktop", "downloads", "documents"}


def checkpoint(name):
    """Does nothing. Tests replace it to stop the work at any point."""


@dataclass(frozen=True)
class LeftOut:
    path: str  # in the game folder, with /
    why: str
    files: int = 0
    size: int = 0
    newest: float = 0.0
    target: str = ""  # of a link


@dataclass
class Plan:
    title: str
    kind: str
    source: Path
    exe: str = ""  # in the game folder, with /
    folder: str = ""  # its name on the other device
    files: list = field(default_factory=list)  # (name, size, time in ns)
    folders: List[str] = field(default_factory=list)  # empty ones, which a game may need
    left_out: List[LeftOut] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)
    waiting: List[str] = field(default_factory=list)  # those of the problems that can go away by themselves
    warnings: List[str] = field(default_factory=list)
    include: List[str] = field(default_factory=list)  # what looks like saves, but is sent
    art: dict = field(default_factory=dict)  # {slot: contents of a PNG}: its pictures in Steam here
    sort_as: str = ""  # its sort name in Steam here

    @property
    def size(self):
        return sum(size for _, size, _ in self.files)


@dataclass(frozen=True)
class Package:
    path: Path
    title: str
    kind: str
    exe: str
    folder: str
    files: tuple  # (name, size, checksum)
    folders: tuple
    saves: tuple  # folders with saves that were left out
    sent: int
    device: str  # ID of the device that sent it
    purpose: Optional[dict] = None  # if sent again: {"mode", "install", "request", "device"}
    art: tuple = ()  # the slots of the pictures that came with it
    sort_as: str = ""  # its sort name in Steam on the sending device

    @property
    def number(self):
        """What the sending device knows it by."""
        return self.path.name.rpartition("-")[2]

    @property
    def size(self):
        return sum(size for _, size, _ in self.files)


def _nfc(name):
    """Syncthing brings every name into this form, so packed files have it from the start."""
    return unicodedata.normalize("NFC", name)


def _reach(path):
    """Return a path that also works if it is longer than Windows normally allows."""
    path = os.path.abspath(path)
    if sys.platform != "win32" or path.startswith("\\\\?\\"):
        return path
    return "\\\\?\\UNC\\" + path[2:] if path.startswith("\\\\") else "\\\\?\\" + path


def name_problem(name):
    """Say why a folder can't have this name on both devices. Empty if it can."""
    if not isinstance(name, str) or not name.strip():
        return say("sending.the_folder_needs_a_name")
    if re.search(r'[<>:"/\\|?*]', name) or not name.isprintable():
        return say("sending.a_folder_name_cant_have_any_of")
    if name.startswith(".") or name != name.rstrip(" ."):
        return say("sending.a_folder_name_cant_start_with_a")
    if len(_nfc(name).encode("utf-8")) > 240:  # with the number of the package, at most 255 bytes
        return say("sending.this_folder_name_is_too_long_for")
    return ""


# ---------------------------------------------------------------- what would be sent


def _loose_save(name):
    """True if a file beside the exe is most likely a save. Better strict: games need their data."""
    name = name.lower()
    if saves.is_picture(name) or name.endswith((".exe", ".dll")):
        return False
    return saves.like_a_save(name) and (
        name.endswith(saves._SAVE_FILES) or name.startswith(("save", "セーブ")))


def _suspects(folder, exe):
    """Return the names of what looks like saves in a game folder, in small letters."""
    game = steam.Game(0, folder.name, False, folder, exe, "exe", None)
    found = saves.find(game, windows=True, user_folders={})
    names = {path.name for path in found.loose}
    for candidate in found.candidates:
        if "still empty" in candidate.reasons:
            continue
        if "save-like name" in candidate.reasons and candidate.path not in exe.parents:
            names.add(candidate.path.relative_to(folder).as_posix())
        elif not links.is_link(candidate.path):
            # Saves among the data of the game. Without that data it could not start.
            names |= {path.relative_to(folder).as_posix() for path in candidate.path.rglob("*")
                      if path.name.lower().endswith(saves._SAVE_FILES)}
    for top in {folder, exe.parent}:
        names |= {(top / entry.name).relative_to(folder).as_posix() for entry in os.scandir(top)
                  if entry.is_file() and _loose_save(entry.name)}
    return {name.casefold() for name in names}


def _measure(path, name, why):
    """Describe a file or folder that is left out."""
    files, size, newest, waiting = 0, 0, 0.0, [path]
    if not os.path.isdir(path):
        facts = os.lstat(path)
        return LeftOut(name, why, 1, facts.st_size, facts.st_mtime)
    while waiting:
        with os.scandir(waiting.pop()) as listing:
            for entry in listing:
                if links.is_link(entry.path):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    waiting.append(entry.path)
                else:
                    facts = os.lstat(entry.path)
                    files, size = files + 1, size + facts.st_size
                    newest = max(newest, facts.st_mtime)
    return LeftOut(name, why, files, size, newest)


def _reason(entry, name, suspects, wanted):
    """Say why a file or folder is left out, or nothing if it is sent."""
    low, top = entry.name.lower(), "/" not in name
    if entry.is_dir(follow_symlinks=False):
        if low == ".stversions" or _BACKUP.fullmatch(low):
            return SAVES  # old saves
        if low == saves.MARKER:
            return SYNCTHING
        if os.path.exists(os.path.join(entry.path, saves.MARKER)):
            return SAVES  # the user syncs this folder with Syncthing already
        if low == "steam_appid.txt":
            return PC_ONLY
    elif low == "steam-launch.bat" or low.endswith(".le.config"):
        return PC_ONLY
    elif low.startswith(_TEMPORARY) or top and low == ".stignore":
        return SYNCTHING
    return MAYBE if name.casefold() in suspects and name.casefold() not in wanted else ""


def _look(plan, vnsaves, suspects, wanted):
    """Fill in what is sent and what is not."""
    waiting = [""]
    while waiting:
        inside = waiting.pop()
        here = _reach(plan.source / inside)
        with os.scandir(here) as listing:
            entries = sorted(listing, key=lambda entry: entry.name)
        if inside and not entries:
            plan.folders.append(inside)
        for entry in entries:
            name = inside + "/" + entry.name if inside else entry.name
            if links.is_link(entry.path):
                ours = vnsaves and overlap(plan.source / name, vnsaves)
                plan.left_out.append(LeftOut(name, SAVES if ours else LINK,
                                             target=links.link_target(entry.path)))
                continue
            why = _reason(entry, name, suspects, wanted)
            if why:
                plan.left_out.append(_measure(entry.path, name, why))
            elif entry.is_dir(follow_symlinks=False):
                waiting.append(name)
            else:
                facts = os.lstat(entry.path)
                if not stat.S_ISREG(facts.st_mode):
                    plan.problems.append(say("sending.this_is_not_a_normal_file", file=name))
                plan.files.append((name, facts.st_size, facts.st_mtime_ns))
    plan.files.sort()
    plan.folders.sort()
    plan.left_out.sort(key=lambda item: item.path)


_NOT_ON_WINDOWS = re.compile(
    r'.*[<>:"\\|?*\x00-\x1f].*|.*[ .]|(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?', re.IGNORECASE | re.DOTALL)


def _case_problems(names):
    """Find files and folders whose names only differ in capital letters. Windows sees them as the same."""
    problems, seen = [], {}
    for name in names:
        for path in ["/".join(name.split("/")[:end]) for end in range(1, name.count("/") + 2)]:
            first = seen.setdefault(_nfc(path).casefold(), _nfc(path))
            if first != _nfc(path):
                seen[_nfc(path).casefold()] = _nfc(path)
                problems.append(say("sending.these_names_only_differ_in_capital_letters", file=first, file2=path))
                break  # else each file in the folder would be named
    return problems


def _name_problems(names):
    """Find names that can't exist on the other device, or would become the same there."""
    names = list(names)
    problems, seen = [], set()
    for name in names:
        if any(_NOT_ON_WINDOWS.fullmatch(part) for part in name.split("/")):
            problems.append(say("sending.windows_cant_have_this_name", file=ascii(name)) if not name.isprintable()
                            else say("sending.windows_cant_have_this_name", file=name))
            continue
        try:
            if max(len(_nfc(part).encode("utf-8")) for part in name.split("/")) > 255:
                problems.append(say("sending.this_name_is_too_long_for_a", file=name))
        except UnicodeEncodeError:
            problems.append(say("sending.this_name_has_a_damaged_character", file=ascii(name)))
            continue
        if _nfc(name) in seen:
            problems.append(say("sending.two_files_have_names_that_look_the", file=name))
        seen.add(_nfc(name))
    return problems + _case_problems(names)


def _folder_problem(folder, others):
    home = Path.home()
    if folder.parent == folder or folder == home or folder in home.parents \
            or folder.parent == home and folder.name.lower() in _BROAD:
        return say("sending.this_folder_holds_far_more_than_one", folder=folder)
    inside = sorted(game.name for game in others
                    if game.folder and game.folder != folder and folder in game.folder.parents)
    return say("sending.this_folder_holds_other_games_too", games=commas(inside[:5])) if inside else ""


def make_plan(title, folder, exe, transfer=None, vnsaves=None, installer=False, name="", send=(),
              others=(), programs=None):
    """Work out what would be sent. Only reads names, sizes and dates, and changes nothing.

    transfer: the transfer folder, if there is one yet. name: for its folder on the other device.
    send: what looks like saves, but has to be sent. others: the other games in Steam.
    """
    folder, exe = Path(os.path.abspath(folder)), Path(os.path.abspath(exe))
    plan = Plan(title.strip(), INSTALLER if installer else GAME, folder)
    plan.folder = name or folder.name
    plan.include = sorted({str(item).casefold() for item in send})
    problems = plan.problems
    problems += [text for text in [name_problem(plan.folder)] if text]
    if not plan.title or not plan.title.isprintable() or len(plan.title) > 500:
        problems.append(say("common.the_game_needs_a_name"))
    if not folder.is_dir():
        problems.append(say("sending.the_game_folder_does_not_exist", folder=folder))
    elif not exe.is_file():
        problems.append(say("common.this_file_does_not_exist", program=exe))
    elif folder not in exe.parents:
        problems.append(say("sending.is_not_in_the_folder", program=exe.name, folder=folder))
    elif exe.suffix.lower() != ".exe":
        problems.append(say("sending.choose_an_exe_is_none", program=exe.name))
    else:
        problems += [text for text in [_folder_problem(folder, others)] if text]
    for place, problem in (
            (transfer, say("sending.the_game_folder_and_the_transfer_folder")),
            (vnsaves, say("sending.the_game_folder_and_the_folder_with"))):
        if place and not problems and overlap(folder, place):
            problems.append(problem)
    if problems:
        return plan  # a folder that is wrong is not searched

    plan.exe = exe.relative_to(folder).as_posix()
    open_now = processes.running_in(folder, programs)
    if open_now:
        plan.waiting.append(say("common.close_the_game_first_still_open", programs=commas(open_now)))
        problems += plan.waiting
    try:
        _look(plan, vnsaves, _suspects(folder, exe), {str(item).casefold() for item in send})
    except OSError as error:
        problems.append(say("sending.the_game_folder_could_not_be_read", problem=error))
        return plan
    problems += _name_problems([file for file, _, _ in plan.files] + plan.folders)[:5]
    if plan.exe not in {file for file, _, _ in plan.files}:
        problems.append(say("sending.would_be_left_out_so_the_game", program=exe.name))
    if len(plan.files) > MOST_FILES:
        problems.append(say("sending.this_folder_has_too_many_files_for"))
    if os.path.exists(folder / saves.MARKER):
        plan.warnings.append(say("sending.syncthing_uses_this_folder_already_or_did"))
    plan.warnings += [say("sending.is_a_link_to_the_app_does", folder=item.path, folder2=item.target)
                      for item in plan.left_out if item.why == LINK]
    if transfer:
        problems += _transfer_problems(Path(transfer), plan.size, plan.waiting)
    return plan


def _transfer_problems(transfer, size, waiting):
    """waiting: also gets those that can go away by themselves"""
    if not transfer.is_dir():
        return [say("sending.the_transfer_folder_does_not_exist", folder=transfer)]
    if not os.path.exists(transfer / saves.MARKER):
        return [say("sending.syncthing_does_not_use_the_transfer_folder")]
    short_of = size + SPARE - shutil.disk_usage(transfer).free
    if short_of <= 0:
        return []
    waiting.append(say("sending.there_is_not_enough_free_space_for", size="%.1f GB" % (short_of / 1e9 + 0.05)))
    return waiting[-1:]


# ---------------------------------------------------------------- packing


def _waiting_folder(transfer):
    return Path(transfer).resolve().parent / WAITING_FOLDER  # on the same drive, and not synced


def _clean(transfer):
    """Remove what an interrupted packing left. These are only copies that the app made."""
    for draft in _waiting_folder(transfer).glob(DRAFT + "*"):
        if not links.is_link(draft):
            shutil.rmtree(_reach(draft))


def clean(transfer, state=None):
    with lock("transfer", state):
        _clean(transfer)


def _copy(source, target, report):
    """Copy a file, and return the checksum of what was read."""
    return copying.copy(source, target, report)


def _publish(draft, target):
    end = time.monotonic() + 5
    while True:
        try:
            os.rename(_reach(draft), _reach(target))
            return
        except PermissionError:  # on Windows, while a virus scanner looks at the new files
            if time.monotonic() > end:
                raise
            time.sleep(0.1)


def pack(plan, transfer, device, state=None, progress=None, purpose=None):
    """Put a copy of the game into the transfer folder. Returns its folder there.

    device: ID of this device. progress(done, size): called while it copies. If it raises an
    error, packing stops and nothing is sent. purpose: for files that another device asked for
    again, see Package.purpose. Otherwise, this device notes down what it sent, to send it again.
    """
    if plan.problems:
        raise LinkError(sentences(*plan.problems))
    transfer, done = Path(transfer), 0
    problems = _transfer_problems(transfer, plan.size, [])
    if problems:
        raise LinkError(sentences(*problems))

    def report(number):
        nonlocal done
        done += number
        if progress:
            progress(done, plan.size)

    number = uuid.uuid4().hex[:8]
    draft = _waiting_folder(transfer) / (DRAFT + number)
    with lock("transfer", state, say("sending.another_game_is_being_packed_try_again")):
        _clean(transfer)
        try:
            (draft / FILES).mkdir(parents=True)
            listed, made = [], set()
            checkpoint("started")
            for name, size, when in plan.files:
                source, target = _reach(plan.source / name), _reach(draft / FILES / _nfc(name))
                parent = os.path.dirname(target)
                if parent not in made:
                    os.makedirs(parent, exist_ok=True)
                    made.add(parent)
                digest = _copy(source, target, report)
                facts = os.lstat(source)
                if (facts.st_size, facts.st_mtime_ns) != (size, when):
                    raise LinkError(say("sending.the_game_changed_while_it_was_copied", file=name))
                os.utime(target, ns=(when, when))
                listed.append([name, size, digest])
                checkpoint("copied a file")
            for name in plan.folders:
                os.makedirs(_reach(draft / FILES / _nfc(name)), exist_ok=True)
            art = sorted(slot for slot, data in plan.art.items()
                         if slot in ART_SLOTS and data and len(data) <= LARGEST_PICTURE)
            if art:
                (draft / ART).mkdir()
                for slot in art:
                    (draft / ART / (slot + ".png")).write_bytes(plan.art[slot])
            write_json(draft / NOTE, {
                "format": FORMAT, "device": device, "sent": int(time.time()), "title": plan.title,
                "kind": plan.kind, "exe": plan.exe, "folder": plan.folder, "files": listed,
                "folders": plan.folders,
                "saves": [item.path for item in plan.left_out if item.why in (SAVES, MAYBE)
                          and not _BACKUP.fullmatch(item.path.lower().rpartition("/")[2])
                          and not item.path.lower().endswith(".stversions")],
                **({"for": purpose} if purpose else {}), **({"art": art} if art else {}),
                **({"sort_as": plan.sort_as} if _is_text(plan.sort_as) else {})})
            checkpoint("listed")
            target = transfer / _nfc("%s-%s" % (plan.folder, number))
            if not purpose or purpose["mode"] == GET:  # a whole game, which can be asked for again
                remember(state, number, plan)
            _publish(draft, target)
            checkpoint("published")
            return target
        except Exception as error:
            if draft.is_dir():
                shutil.rmtree(_reach(draft), ignore_errors=True)
            if isinstance(error, OSError):
                raise LinkError(say("common.the_game_could_not_be_copied", problem=error)) from error
            raise


def remember(state, number, plan):
    """Note down what was sent, so it can be sent again if the other device asks for it."""
    write_json(Path(state or state_folder()) / "sent" / (number + ".json"), {
        "number": number, "title": plan.title, "kind": plan.kind, "source": str(plan.source),
        "exe": plan.exe, "folder": plan.folder, "include": plan.include, "sent": int(time.time())})


def remember_installer(state, app_id, installer):
    """Note down the installer that a game in Steam was installed with, to send it if asked."""
    path = Path(state or state_folder()) / "installers.json"
    try:
        known = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        known = {}
    known = known if isinstance(known, dict) else {}
    known[str(int(app_id))] = str(installer)
    write_json(path, known)


def known_installer(state, game):
    """Return (folder, exe in it, its name there, what else was sent) of the installer of a game, or
    None. From the newest time it was sent as an installer, else from the one it was installed with.
    Only an installer that is still there."""
    from .saves import plain
    folder = Path(state or state_folder())
    found = []
    for path in (folder / "sent").glob("*.json"):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if value["kind"] == INSTALLER and plain(value["title"]) == plain(game.name):
                found.append((value["sent"], Path(value["source"]), value["exe"], value["folder"],
                              frozenset(value.get("include") or ())))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    for _, source, exe, name, include in sorted(found, key=lambda item: -item[0]):
        if (source / exe).is_file():
            return source, exe, name, include
    try:
        installer = Path(json.loads((folder / "installers.json").read_text(encoding="utf-8"))[
            str(int(game.app_id))].strip('"'))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return (installer.parent, installer.name, "", frozenset()) if installer.is_file() else None


def sent(state, number):
    """Return what was sent as this number, or None."""
    if not re.fullmatch("[0-9a-f]{8}", str(number)):
        return None
    try:
        return json.loads((Path(state or state_folder()) / "sent" / (number + ".json")).read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _purpose_ok(purpose):
    return purpose is None or isinstance(purpose, dict) and purpose.get("mode") in (REPAIR, REINSTALL, GET) \
        and all(isinstance(purpose.get(key), str) and re.fullmatch("[0-9a-zA-Z-]{1,80}", purpose[key])
                for key in ("install", "request", "device"))


# ---------------------------------------------------------------- a game that arrived


def _safe(name):
    """Accept only the name of something inside the package."""
    return isinstance(name, str) and 0 < len(name) <= 4000 \
        and not re.search(r'[<>:"\\|?*\x00-\x1f]', name) \
        and all(part not in ("", ".", "..") for part in name.split("/"))


def _is_number(value):
    return type(value) is int and 0 <= value < 1 << 50


def _is_text(value):
    return isinstance(value, str) and value.isprintable() and 0 < len(value) <= 500


def read(path):
    """Return the Package in this folder, or None if its list has not arrived yet."""
    path = Path(path)
    damaged = LinkError(say("sending.the_list_of_files_in_is_damaged", file=path.name))
    note = path / NOTE
    if links.is_link(path) or links.is_link(note):
        raise damaged
    try:
        if note.stat().st_size > LARGEST_NOTE:
            raise damaged
        values = json.loads(note.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        raise damaged from None
    if isinstance(values, dict) and _is_number(values.get("format")) and values["format"] > FORMAT:
        raise LinkError(say("sending.was_sent_by_a_newer_version_of", file=path.name))
    try:
        files = tuple((name, size, digest) for name, size, digest in values["files"])
        found = Package(path, values["title"], values["kind"], values["exe"], values["folder"], files,
                        tuple(values["folders"]), tuple(values["saves"]), values["sent"],
                        values["device"], values.get("for"), tuple(values.get("art", ())),
                        values.get("sort_as", ""))
        names = [name for name, _, _ in files]
        # Files that are sent again for a repair may leave out the exe.
        good = values["format"] == FORMAT and 0 < len(files) <= MOST_FILES \
            and all(_safe(name) for name in (*names, *found.folders, *found.saves)) \
            and len({_nfc(name) for name in names}) == len(names) \
            and (found.exe in names or bool(values.get("for"))) \
            and all(_is_number(size) and isinstance(digest, str)
                    and re.fullmatch("[0-9a-f]{64}", digest) for _, size, digest in files) \
            and _is_text(found.title) and (found.sort_as == "" or _is_text(found.sort_as)) and found.kind in (GAME, INSTALLER) and _is_number(found.sent) \
            and isinstance(found.device, str) and re.fullmatch("[0-9a-f]{12}", found.device) \
            and not name_problem(found.folder) and _purpose_ok(found.purpose) \
            and len(set(found.art)) == len(found.art) and all(slot in ART_SLOTS for slot in found.art)
    except (KeyError, TypeError, ValueError):
        raise damaged from None
    if not good:
        raise damaged
    return found


def packages(transfer):
    """Return the folders of all packed games in the transfer folder, also of incomplete ones."""
    try:
        return [path for path in sorted(Path(transfer).iterdir())
                if not path.name.startswith(".") and path.is_dir() and not links.is_link(path)]
    except OSError:
        return []


def file_in(package, name):
    """Return where a file of the package is. The name in the list is the one that the game needs."""
    return _reach(package.path / FILES / _nfc(name))


def _missing(package):
    """Return the files that are not there yet, or not in their full size. Follows no links."""
    found, real = [], {}
    for name, size, _ in package.files:
        path = file_in(package, name)
        folder = os.path.dirname(name)
        if folder not in real:
            parts = folder.split("/") if folder else []
            real[folder] = not any(
                links.is_link(_reach(package.path / FILES / _nfc("/".join(parts[:number]))))
                for number in range(len(parts) + 1))
        try:
            facts = os.lstat(path)
            there = real[folder] and stat.S_ISREG(facts.st_mode) and facts.st_size == size
        except OSError:
            there = False
        if not there:
            found.append((name, size))
    return found


def arrived(package):
    """Return (bytes that are here, all bytes). Quick, because it does not open the files."""
    return package.size - sum(size for _, size in _missing(package)), package.size


def art_in(package):
    """Return {slot: contents} of the pictures that came with a package, as far as they are here."""
    found = {}
    for slot in package.art:
        place = package.path / ART / (slot + ".png")
        try:
            if not links.is_link(place) and place.stat().st_size <= LARGEST_PICTURE:
                found[slot] = place.read_bytes()
        except OSError:
            continue  # not here yet
    return found


def is_complete(package):
    return not _missing(package)


def check(package, progress=None):
    """Read every file and compare it with the list. Raises LinkError unless all are right."""
    missing = _missing(package)
    if missing:
        raise LinkError(say("sending.has_not_arrived_completely_yet_files_that", game=package.title,
                            count=len(missing)))
    done, wrong = 0, []

    def report(number):
        nonlocal done
        done += number
        if progress:
            progress(done, package.size)

    for name, _, expected in package.files:
        try:
            digest = copying.checksum(file_in(package, name), report)
        except OSError:
            digest = None
        if digest != expected:
            wrong.append(name)
    if wrong:
        raise LinkError(say("sending.did_not_arrive_correctly_so_it_cant", game=package.title, files=commas(wrong[:3])))
