"""Start the app when the user logs in, and pack the app into one file.

At login a copy in the app's own folder is started. Newer builds are only used
after the user updates that copy. How it works on the Deck is in deck.py.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from . import deck
from .linking import LinkError
from .settings import state_folder
from .text import say

RUNNING = "Shiroha-chan-is-running"  # also in tools/setup.iss
ON, OFF, OLD = "on", "off", "old"  # OLD: on, but with another build than this one

START = b"from shiroha.__main__ import start\n\nstart()\n"

# Windows' management service writes the entry. It always uses the user's real
# registry, while a program that was started from a Store app may get a private one.
_SCRIPT = """
$ErrorActionPreference = 'Stop'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$where = @{hDefKey = [uint32]2147483651; sSubKeyName = "$user\\$env:SHIROHA_KEY"; sValueName = $env:SHIROHA_NAME}
if ($env:SHIROHA_METHOD -eq 'SetStringValue') { $where.sValue = $env:SHIROHA_VALUE }
$done = Invoke-CimMethod -Namespace root/cimv2 -ClassName StdRegProv -MethodName $env:SHIROHA_METHOD -Arguments $where
[Console]::OutputEncoding = New-Object Text.UTF8Encoding $false
[Console]::Write("$($done.ReturnValue)|$($done.sValue)")
"""
_KEY, _NAME = r"Software\Microsoft\Windows\CurrentVersion\Run", "Shiroha-chan"


def _registry(method, value="", key=_KEY, name=_NAME):
    """Get, set or delete one text in the user's part of the registry."""
    surroundings = dict(os.environ, SHIROHA_KEY=key, SHIROHA_NAME=name, SHIROHA_VALUE=value,
                        SHIROHA_METHOD=method)
    try:
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
            env=surroundings, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        raise LinkError(say("startup.windows_did_not_answer_try_again_in")) from None
    code, _, text = done.stdout.decode("utf-8", "replace").partition("|")
    if done.returncode or not code.isdigit():
        raise LinkError(say("startup.windows_did_not_let_the_app_look"))
    if method != "GetStringValue" and code != "0":
        raise LinkError(say("startup.windows_refused_the_change_error", code=code))
    return text


# ---------------------------------------------------------------- the app in one file


def modules(package=None):
    """Return {name in the packed app: content} for the app that is running, or a folder."""
    package = Path(package or Path(__file__).parent)
    if package.is_dir():
        return {"shiroha/" + path.relative_to(package).as_posix(): path.read_bytes()
                for path in (*package.rglob("*.py"), *package.glob("strings/*.toml"))}
    with zipfile.ZipFile(package.parent) as packed:
        return {name: packed.read(name) for name in packed.namelist() if name.startswith("shiroha/")}


def pack(target, files):
    """Write the packed app. The same files always give the same result."""
    target.parent.mkdir(parents=True, exist_ok=True)
    draft = target.with_suffix(".draft")
    with zipfile.ZipFile(draft, "w") as packed:
        for name, content in sorted(dict(files, **{"__main__.py": START}).items()):
            packed.writestr(zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0)), content,
                            zipfile.ZIP_DEFLATED)
    os.replace(draft, target)
    return target


def build_id(files):
    """Stands for exactly these files, however they are packed."""
    whole = hashlib.sha256()
    for name, content in sorted(files.items()):
        whole.update(b"%s %d\n" % (name.encode("utf-8"), len(content)) + content)
    return whole.hexdigest()


def app_path(folder, build):
    return Path(folder or state_folder()) / "app" / ("shiroha-%s.pyz" % build[:12])


def _app(folder, files):
    return app_path(folder, build_id(files))


def _python():
    python = Path(sys.executable).with_name("pythonw.exe")  # shows no black window
    return python if python.is_file() else sys.executable


def _command(app):
    return '"%s" "%s" tray' % (_python(), app)


# ---------------------------------------------------------------- start at login


def system():
    return sys.platform


def mark_running():
    """Let the Windows setup program see that the app runs, so it asks to quit it first."""
    if system() == "win32":
        import ctypes
        ctypes.windll.kernel32.CreateMutexW(None, False, RUNNING)  # Windows removes it when the app ends


def is_running():
    """True if the app runs in another program, or in this one. Only Windows can tell."""
    if system() != "win32":
        return False
    import ctypes
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenMutexW.restype = ctypes.c_void_p
    found = kernel.OpenMutexW(0x100000, False, RUNNING)  # SYNCHRONIZE
    if found:
        kernel.CloseHandle(ctypes.c_void_p(found))
    return bool(found)


def refuses_links():
    """True if Windows keeps this program from following links that were made without admin rights.

    A setup program can pass that on to what it starts. The saves of linked games can't be read then, and
    Steam and its games would get it from the app too.
    """
    if system() != "win32":
        return False
    import ctypes
    flags, kernel = ctypes.c_uint32(), ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.GetProcessMitigationPolicy.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t]
    trust = 16  # ProcessRedirectionTrustPolicy. Older versions of Windows don't know it, and return 0
    return bool(kernel.GetProcessMitigationPolicy(
        kernel.GetCurrentProcess(), trust, ctypes.byref(flags), ctypes.sizeof(flags)) and flags.value & 1)


def supported():
    return system() == "win32" or (system() == "linux" and shutil.which("systemctl") is not None)


def state(folder=None):
    if system() != "win32":
        this_build = deck.service_state(_app(folder, modules()))
        return OFF if this_build is None else ON if this_build else OLD
    command = _registry("GetStringValue")
    if not command:
        return OFF
    return ON if command == _command(_app(folder, modules())) else OLD


def enable(folder=None):
    files = modules()
    app = _app(folder, files)
    if not app.is_file():  # the name stands for the content, and it may be running
        pack(app, files)
    os.utime(app)  # builds that were sent before now are not newer than this one
    if system() != "win32":
        deck.enable(app, folder)
        _remove_old(app)
        return
    _registry("SetStringValue", _command(app))
    if state(folder) != ON:
        raise LinkError(say("startup.windows_did_not_keep_the_change"))
    _remove_old(app)


def _remove_old(app):
    """Remove old builds of the app, except the newest two: they may still be running, or be needed again."""
    running = Path(__file__).parent.parent  # the packed app, if this is one
    others = [path for path in app.parent.glob("shiroha-*.pyz") if path != app and not (
        running.is_file() and os.path.samefile(path, running))]
    for path in sorted(others, key=lambda path: path.stat().st_mtime_ns)[:-2]:
        try:
            path.unlink()
        except OSError:
            pass  # in use. It is tried again after the next update


def disable(only_own=False):
    """only_own: leave the entry alone if it starts the app with another Python, so another copy of the app."""
    if system() != "win32":
        deck.disable()
    elif only_own and not _registry("GetStringValue").lower().startswith('"%s"' % str(_python()).lower()):
        pass
    elif _registry("GetStringValue"):
        _registry("DeleteValue")
