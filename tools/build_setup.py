"""Build the Windows setup program: dist/Shiroha-chan-Setup.exe

    python -B tools/build_setup.py PYTHON_ZIP INNO_COMPILER

PYTHON_ZIP: the "Windows embeddable package (64-bit)" of the version below, from python.org
INNO_COMPILER: ISCC.exe of Inno Setup 7

Qt comes from the PySide6 that is installed here. Every file is compared with the checksums that it came
with, and the program is tried before it is packed. Nothing is installed on this computer.
"""

import base64
import csv
import hashlib
import importlib.metadata
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tools"))

from shiroha import __version__, builds, deck, startup  # noqa: E402
from shiroha.text import say  # noqa: E402
from build_deck import licence  # noqa: E402

PYTHON = "3.14.11"
PYTHON_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"

# Only what the window uses. The whole of Qt is four times as large.
RUNTIME = ("msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcruntime140.dll", "vcruntime140_1.dll")
QT = {
    "PySide6-Essentials": [
        *("PySide6/" + name for name in (
            "__init__.py", "_config.py", "_git_pyside_version.py", "pyside6.abi3.dll", *RUNTIME,
            "QtCore.pyd", "QtGui.pyd", "QtNetwork.pyd", "QtWidgets.pyd",
            "Qt6Core.dll", "Qt6Gui.dll", "Qt6Network.dll", "Qt6Widgets.dll",
            "plugins/platforms/qwindows.dll", "plugins/platforms/qoffscreen.dll",
            "plugins/styles/qmodernwindowsstyle.dll",
            *("plugins/imageformats/q%s.dll" % kind for kind in ("gif", "ico", "jpeg", "tga", "webp"))))],
    "shiboken6": [*("shiboken6/" + name for name in (
        "__init__.py", "_config.py", "_git_shiboken_module_version.py", "Shiboken.pyd", "shiboken6.abi3.dll",
        *RUNTIME))],
}

TRY_WINDOW = """
import sys
sys.path.insert(0, sys.argv[1])
from PySide6 import QtGui, QtNetwork, QtWidgets
from shiroha import tray, window
app = QtWidgets.QApplication([])
kinds = {bytes(kind).decode() for kind in QtGui.QImageReader.supportedImageFormats()}
missing = {"png", "jpeg", "webp", "ico", "tga"} - kinds
assert not missing, missing
assert not window.icon().isNull()
"""


def unpack_python(source, target):
    if hashlib.sha256(Path(source).read_bytes()).hexdigest() != PYTHON_SHA256:
        raise SystemExit("This is not the official package of Python %s for 64-bit Windows." % PYTHON)
    with zipfile.ZipFile(source) as packed:
        packed.extractall(target)
    # This file is all that this Python looks at, so other Pythons on the computer can't get in its way.
    paths = next(target.glob("python*._pth"))
    paths.write_text("%s.zip\n.\n..\\qt\n" % paths.stem, encoding="utf-8")


def copy_qt(target):
    for package, names in QT.items():
        found = importlib.metadata.distribution(package)
        if found.version != deck.QT_VERSION:
            raise SystemExit("%s %s is needed, but %s is installed." % (package, deck.QT_VERSION, found.version))
        checksums = {row[0]: row[1] for row in csv.reader((found.read_text("RECORD") or "").splitlines())}
        for name in names:
            content = Path(found.locate_file(name)).read_bytes()
            digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode()
            if checksums.get(name) != "sha256=" + digest:
                raise SystemExit("%s is not the file that came with %s." % (name, package))
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            (target / name).write_bytes(content)


def draw_icon(target):
    """Put every size into one file. All but the largest aren't packed, so that every program can read them."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6 import QtGui, QtWidgets
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from shiroha import look_art, theme
    heads, images = [], []
    for size in theme.ICON_SIZES:
        content = look_art.picture("icon_%d" % size)
        if size < 256:
            image = QtGui.QImage.fromData(content).convertToFormat(QtGui.QImage.Format_ARGB32)
            if (image.width(), image.height()) != (size, size):
                raise SystemExit("The icon has the wrong size.")
            rows = [bytes(image.constScanLine(line))[:4 * size] for line in reversed(range(size))]
            mask = bytes(size * ((size + 31) // 32 * 4))  # not used, but it has to be there
            content = struct.pack("<IiiHHIIiiII", 40, size, 2 * size, 1, 32, 0, 0, 0, 0, 0, 0) + b"".join(rows) + mask
        heads.append((size % 256, size % 256, 0, 0, 1, 32, len(content)))
        images.append(content)
    at, table = 6 + 16 * len(images), struct.pack("<HHH", 0, 1, len(images))
    for head, content in zip(heads, images):
        table += struct.pack("<BBBBHHII", *head, at)
        at += len(content)
    target.write_bytes(table + b"".join(images))
    del app


def collect(python_zip, target):
    """Put everything that is installed into one folder."""
    unpack_python(python_zip, target / "python")
    copy_qt(target / "qt")
    files = startup.modules(PROJECT / "shiroha")
    startup.pack(target / "shiroha.pyz", files)
    draw_icon(target / "shiroha.ico")
    # The LGPL asks for its own text and that of the GPL, which it builds on.
    (target / "LICENSE.txt").write_text(licence(), encoding="utf-8")
    (target / "LGPL-3.0.txt").write_bytes((PROJECT / "licenses/LGPL-3.0.txt").read_bytes())
    (target / "licenses.txt").write_text(
        "Shiroha-chan %s: GPL version 3, see LICENSE.txt. Source: https://github.com/%s\n"
        "Python %s: python/LICENSE.txt, https://www.python.org\n"
        "Qt and PySide6 %s: Copyright (C) The Qt Company Ltd. and other contributors. This program uses them under\n"
        "the LGPL version 3, see LGPL-3.0.txt and LICENSE.txt. https://www.qt.io, source: https://code.qt.io\n"
        "The files of Qt in the qt folder are unchanged. You may replace them with your own build.\n"
        % (__version__, builds.REPOSITORY, PYTHON, deck.QT_VERSION), encoding="utf-8")
    return startup.build_id(files)


def try_out(folder):
    """Start the collected program as it will be installed, but only its self-test and an unseen window."""
    clean = {key: value for key, value in os.environ.items() if not key.startswith(("PYTHON", "QT_"))}
    clean["QT_QPA_PLATFORM"] = "offscreen"
    python, app = folder / "python/python.exe", folder / "shiroha.pyz"
    for what, words in (("The window", ["-c", TRY_WINDOW, app]), ("The self-test", [app, "selftest"])):
        done = subprocess.run([str(word) for word in (python, "-B", *words)], env=clean, cwd=folder,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        if done.returncode:
            raise SystemExit("%s did not work:\n%s" % (what, done.stdout.decode("utf-8", "replace")[-3000:]))


def texts():
    """What the setup program says, as Inno Setup writes it."""
    found = {"Running": say("setup_program.shiroha_chan_is_running"),
             "Uninstall": say("setup_program.remove_shiroha_chan"),
             "Login": say("setup_program.start_when_i_log_in"), "Adding": say("setup_program.adding_it_to_login"),
             "Open": say("setup_program.open_shiroha_chan_now"), "About": say("deck.syncs_the_saves_of_visual_novels")}
    return ["/DText%s=%s" % (name, text.replace("\n", "%n")) for name, text in found.items()]


def pack(compiler, source, output, *more):
    done = subprocess.run([str(compiler), "/Q", "/DSource=%s" % source, "/DOutput=%s" % output, "/DVersion=%s" % __version__,
                           *texts(), *more, str(PROJECT / "tools/setup.iss")])
    if done.returncode:
        raise SystemExit("Inno Setup could not build it.")


def build(python_zip, compiler, output=PROJECT / "dist"):
    """Returns the setup program and the build in it."""
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "files"
        source.mkdir()
        made = collect(python_zip, source)
        try_out(source)
        pack(Path(compiler).resolve(), source, output)  # Windows starts no relative path with /
    # Goes into the release on GitHub, beside the installers. The app compares a build that was sent with it.
    (output / builds.RELEASE_FILE).write_text(made + "\n", encoding="ascii", newline="\n")
    return output / "Shiroha-chan-Setup.exe", made


def main():
    if len(sys.argv) != 3 or not all(Path(name).is_file() for name in sys.argv[1:]):
        sys.exit(__doc__)
    setup, made = build(*sys.argv[1:])
    print("%s\n%.0f MB, version %s, build %s" % (setup, setup.stat().st_size / 1e6, __version__, made[:12]))


if __name__ == "__main__":
    main()
