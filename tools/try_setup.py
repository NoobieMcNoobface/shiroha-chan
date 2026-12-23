"""Install a test copy with the Windows setup program, start it, update it and remove it again.

    python -B tools/try_setup.py PYTHON_ZIP INNO_COMPILER

The files are the same as in tools/build_setup.py. The test copy has its own name and ID and goes into a new
temporary folder. It runs on a mock Steam folder with its own records. It is never added to the programs that
start at login, and the entry of an installed app there has to stay as it is. Its code is changed so that it can't
even find the real records, Steam or Syncthing.
"""

import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import build_setup
from shiroha import links, startup
from shiroha.settings import Settings

NAME = "Shiroha-chan setup test"
# Instead of a window, for the uninstaller: the user agrees at once, or cancels
ANSWER = """
from pathlib import Path
from . import startup

def run(removal):
    place = removal.folder.with_name("answer.txt")
    answer = place.read_text()
    if startup.refuses_links():
        place.write_text("links can't be read")
        return None
    if answer == "broken":
        raise SystemExit(1)
    if answer == "cancel":
        return None
    plan = removal.plan()
    removal.carry_out(plan)
    place.write_text("done")
    return True, True
"""
RUNNING = "Shiroha-chan-setup-test-%s" % uuid.uuid4()  # so an installed app can go on running


def check(what, good):
    if not good:
        raise AssertionError(what)
    print("ok   " + what, flush=True)


def runs():
    """True if the setup program would see a running app."""
    found = ctypes.windll.kernel32.OpenMutexW(0x100000, False, RUNNING)
    if found:
        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(found))
    return bool(found)


def wait(look, seconds):
    end = time.monotonic() + seconds
    while not look() and time.monotonic() < end:
        time.sleep(0.2)
    return look()


def run(program, *words):
    return subprocess.run([str(program), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", *words], timeout=300).returncode


def try_it(base, compiler, python_zip):
    source, app, state = base / "files", base / "in stalled", base / "state"
    source.mkdir()
    build_setup.collect(python_zip, source)
    build_setup.try_out(source)
    check("the collected program passes its self-test and can open a window", True)
    packed = source / "shiroha.pyz"
    modules = startup.modules(packed / "shiroha")

    def change(module, old, new):
        name = "shiroha/%s.py" % module
        if old and modules[name].count(old.encode()) != 1:
            raise AssertionError("%s has no longer what this test has to change" % name)
        modules[name] = modules[name].replace(old.encode(), new.encode()) if old else modules[name] + new.encode()

    from pretend_steam import PretendSteam
    steam = PretendSteam(base / "Steam")
    change("startup", 'RUNNING = "%s"' % startup.RUNNING, 'RUNNING = "%s"' % RUNNING)
    change("startup", ', "Shiroha-chan"\n', ', "%s"\n' % NAME)  # its entry in the programs that start at login
    change("settings", 'Path.home() / ".shiroha-chan"', "Path(%r)" % str(state))
    change("steam", "", "\n\ndef find_steam():\n    return Path(%r)\n" % str(steam.root))
    change("syncthing", "", "\n\ndef connect(*_):\n    raise SyncthingError('Off.')\n")
    modules["shiroha/removing_window.py"] = ANSWER.encode()
    startup.pack(packed, modules)
    check("the test copy knows only mock folders", True)
    build_setup.pack(compiler, source, base, "/DName=" + NAME, "/DId=" + str(uuid.uuid4()).upper(),
                     "/DMutex=" + RUNNING)
    setup, files = base / (NAME + "-Setup.exe"), app / "shiroha-files"
    install = [setup, "/CURRENTUSER", "/DIR=%s" % app, "/TASKS=", "/LOG=%s" % (base / "log.txt")]
    entry = Path(os.environ["APPDATA"], "Microsoft/Windows/Start Menu/Programs", NAME + ".lnk")

    check("the setup installs without an admin password", run(*install) == 0)
    wanted = {p.relative_to(source): p.stat().st_size for p in source.rglob("*") if p.is_file()}
    check("every file arrived", wanted == {
        p.relative_to(files): p.stat().st_size for p in files.rglob("*") if p.is_file()})
    check("it is in the Start menu", entry.is_file())

    clean = {key: value for key, value in os.environ.items() if not key.startswith(("PYTHON", "QT_"))}
    clean.update(LOCALAPPDATA=str(base), HOME=str(base), QT_QPA_PLATFORM="offscreen")  # finds no real Syncthing
    process = subprocess.Popen([str(files / "python/pythonw.exe"), str(files / "shiroha.pyz"), "tray", "--open",
                                "--steam", str(steam.root), "--state", str(state)], env=clean, cwd=base)
    try:
        check("the installed app starts", wait(runs, 30) and process.poll() is None)
        check("its helper starts too", wait((state / "helper.lock").is_file, 30))
        check("the setup does nothing while the app runs", run(*install) != 0 and process.poll() is None)
    finally:
        process.kill()  # it only knows mock folders
        process.wait(10)
    check("the setup sees that the app has ended", wait(lambda: not runs(), 10))

    # An app that started after the setup looked for it: this one doesn't say that it runs
    before = {p: p.stat().st_mtime_ns for p in app.rglob("*") if p.is_file()}
    process = subprocess.Popen([str(files / "python/pythonw.exe"), "-c", "import time; time.sleep(120)"], cwd=base)
    try:
        for what, words in (("setup", install), ("uninstaller", [app / "unins000.exe"])):
            check("the %s changes nothing if the app starts after it" % what, run(*words) != 0 and before == {
                p: p.stat().st_mtime_ns for p in app.rglob("*") if p.is_file()} and process.poll() is None)
    finally:
        process.kill()
        process.wait(10)

    (files / "old file.txt").write_text("from the version before")
    (app / "own file.txt").write_text("of the user")
    records = sorted(p.relative_to(state) for p in state.rglob("*"))
    check("the setup can update it", run(*install) == 0)
    check("old files of the app are gone", not (files / "old file.txt").exists())
    check("the uninstaller works", run(app / "unins000.exe") == 0)
    check("the app is gone", wait(lambda: not files.exists() and not entry.exists(), 20))
    check("a file of the user in that folder stays", (app / "own file.txt").is_file())
    check("the app's records stay", records and records == sorted(p.relative_to(state) for p in state.rglob("*")))
    try_uninstalling(base, install, files, state, entry)


def try_uninstalling(base, install, files, state, entry):
    """The same as from the Settings of Windows: the app shows its own window first."""
    synced, source = base / "synced", base / "game/savedata"
    (synced / "Blue Novel").mkdir(parents=True)
    (synced / "Blue Novel/1.sav").write_bytes(b"played")
    source.parent.mkdir()
    links.make_link(source, synced / "Blue Novel")  # to see if the window can read links
    Settings(state).vnsaves, answer, log = synced, base / "answer.txt", base / "uninstall.txt"
    check("it can be installed again", run(*install) == 0)
    before = {p: p.stat().st_mtime_ns for p in files.rglob("*") if p.is_file()}
    uninstall = [str(max(files.parent.glob("unins*.exe"))), "/SUPPRESSMSGBOXES", "/LOG=%s" % log]
    answer.write_text("cancel")
    subprocess.run(uninstall, timeout=60)
    check("its window can read links", answer.read_text() == "cancel")
    check("nothing is removed if the user cancels", state.exists() and before == {
        p: p.stat().st_mtime_ns for p in files.rglob("*") if p.is_file()})
    answer.write_text("yes")
    subprocess.run(uninstall, timeout=60)
    check("the app has done its part", answer.read_text() == "done")
    check("the program goes", wait(lambda: not files.exists() and not entry.exists(), 30))
    check("its records go: %s" % (sorted(p.name for p in state.rglob("*")) or "none left"), not state.exists())
    check("the saves stay", (synced / "Blue Novel/1.sav").read_bytes() == b"played")
    said = wait(lambda: log.is_file() and "Syncthing" in log.read_text("utf-8-sig", "replace"), 10)
    check("it says at the end what is left", said and str(synced.name) in log.read_text("utf-8-sig", "replace"))
    check("it can be installed again after that", run(*install) == 0)
    uninstall[0] = str(max(files.parent.glob("unins*.exe")))
    (files / "shiroha.pyz").write_bytes(b"broken")
    subprocess.run(uninstall, timeout=60)  # it asks as usual then. /SUPPRESSMSGBOXES says no
    asked = "Remove Shiroha-chan from this PC?" in log.read_text("utf-8-sig", "replace")
    check("with a broken app it asks as usual", asked and files.exists())
    if not run(uninstall[0]) == 0:
        raise AssertionError(log.read_text("utf-8-sig", "replace"))
    check("a broken app can be uninstalled too", wait(lambda: not files.exists(), 30))


def main():
    if len(sys.argv) != 3 or not all(Path(name).is_file() for name in sys.argv[1:]):
        sys.exit(__doc__)
    before, failed = startup._registry("GetStringValue"), False
    base = Path(os.path.realpath(tempfile.mkdtemp(prefix="shiroha-setup-")))
    try:
        try_it(base, sys.argv[2], sys.argv[1])
        check("the programs that start at login are as before", startup._registry("GetStringValue") == before)
        print("Everything worked.")
    except (AssertionError, OSError, subprocess.SubprocessError) as error:
        failed = True
        print("FAILED: %s" % error)
        if (base / "uninstall.txt").is_file():
            print((base / "uninstall.txt").read_text("utf-8-sig", "replace")[-1500:])
        if (base / "log.txt").is_file():
            print((base / "log.txt").read_text("utf-8-sig", "replace")[-3000:])
        for left in base.glob("in stalled/unins*.exe"):
            run(left)
    finally:
        for _ in range(20):
            shutil.rmtree(base, ignore_errors=True)
            if not base.exists():
                break
            time.sleep(0.5)
    print("The folder of this test is %s." % ("still there: %s" % base if base.exists() else "deleted"))
    return failed


if __name__ == "__main__":
    sys.exit(main())
