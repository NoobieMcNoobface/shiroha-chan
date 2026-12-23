"""The icon beside the clock. It runs the helper, shows notices and opens the window.

The helper runs in its own thread. Both sides only share files, which are locked
during every change, and Qt signals. Only one tray icon runs at a time: starting
the app again opens the window of the one that is there.
"""

import hashlib
import json
import os
import sys
import threading
import time
import traceback
from functools import partial
from pathlib import Path

from PySide6 import QtCore, QtNetwork, QtWidgets

from . import attention, backend, helper, startup, steam, window
from .settings import BusyError, lock, state_folder, write_json
from .text import commas, say, short_text

RETRY = 60  # seconds before the helper is started again after a problem
LOG_SIZE = 500000  # bytes
QUIT = b"quit"  # what the uninstaller says to the app. Without a word, the app opens its window


def _address(state):
    """A name that only this user's app uses, to reach the one that is running."""
    place = os.path.normcase(os.path.abspath(state or state_folder()))
    return "shiroha-chan-" + hashlib.sha256(place.encode("utf-8")).hexdigest()[:16]


def show_running(state=None):
    """Open the window of the app that is already running. Returns False if there is none."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # else it opens behind the others
    socket = QtNetwork.QLocalSocket()
    socket.connectToServer(_address(state))
    if not socket.waitForConnected(1000):
        return False
    socket.disconnectFromServer()
    return True


def ask_to_quit(state=None):
    """Ask the app that is running to quit. Returns False if there is none."""
    socket = QtNetwork.QLocalSocket()
    socket.connectToServer(_address(state))
    if not socket.waitForConnected(1000):
        return False
    socket.write(QUIT)
    socket.waitForBytesWritten(100)
    end = time.monotonic() + 5  # the app hangs up once it has heard it. Else the word could get lost
    while socket.state() != QtNetwork.QLocalSocket.UnconnectedState and time.monotonic() < end:
        socket.waitForDisconnected(20)
        time.sleep(0.01)
    return True


class Tray(QtCore.QObject):
    found = QtCore.Signal(object, bool)  # the whole list, and if a game is open
    said = QtCore.Signal(object)  # a function that returns the text, in the language of that moment

    def __init__(self, steam_root=None, state=None, preview=False):
        super().__init__()
        self.root, self.state, self.preview = steam_root, state, preview
        self.folder = Path(state or state_folder())
        self.store = attention.Store(state)
        self.window = self._hold = None
        self._noticed = self._read_noticed()

        self.menu = QtWidgets.QMenu()
        self.opens = self.menu.addAction("", self.open)
        self.line = self.menu.addAction("")
        self.line.setEnabled(False)
        self.menu.addSeparator()
        self.quits = self.menu.addAction("", self.quit)
        self.menu.aboutToShow.connect(self.write_menu)
        self.status = str
        self.icon = QtWidgets.QSystemTrayIcon(window.icon(), self)
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._clicked)
        self.icon.messageClicked.connect(self.open)
        self.server = QtNetwork.QLocalServer(self)
        self.server.setSocketOptions(QtNetwork.QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self._started_again)
        self.found.connect(self.show_waiting)
        self.said.connect(self.show_status)
        self.show_status(lambda: say("common.starting"))
        self.show_waiting([], True)

    def start(self):
        if not self.preview:
            QtNetwork.QLocalServer.removeServer(_address(self.state))  # left by a crash
            self.server.listen(_address(self.state))
        self.icon.show()
        threading.Thread(target=self._watch, daemon=True).start()

    # ------------------------------------------------------------ the helper's thread

    def find_steam(self):
        root = self.root or steam.find_steam()
        return root if root and Path(root).is_dir() else None

    def _watch(self):
        while True:
            try:
                root = self.find_steam()
                if root is None:
                    self.said.emit(steam.not_found)
                else:
                    tool = helper.Helper(root, self.state, not self.preview, self.log,
                                         waiting=self.found.emit)
                    self.said.emit(lambda: say("tray.preview_nothing_is_changed") if self.preview
                                   else say("tray.watching_for_games_that_close"))
                    tool.run()
            except BusyError as error:
                self.said.emit(partial(str, error))
            except Exception:
                self.log(traceback.format_exc())
                self.said.emit(lambda: say("tray.the_helper_had_a_problem_it_starts"))
            time.sleep(RETRY)

    def log(self, text):
        """Keep a small log on this device."""
        line = "%s  %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), short_text(text))
        if self.preview:
            print(line, flush=True)
            return
        path = self.folder / "helper.log"
        try:
            if path.exists() and path.stat().st_size > LOG_SIZE:
                os.replace(path, self.folder / "helper.old.log")
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass  # saves matter more than the log

    # ------------------------------------------------------------ list and notices

    def _read_noticed(self):
        try:
            values = json.loads((self.folder / "noticed.json").read_text(encoding="utf-8"))
            return {tuple(value) for value in values}
        except (OSError, ValueError, TypeError):
            return set()

    def show_status(self, status):
        self.status = status
        self.write_menu()

    def write_menu(self):
        """The user can choose another language while it runs."""
        self.opens.setText(say("tray.open_shiroha_chan"))
        self.line.setText(self.status())
        self.quits.setText(say("tray.quit"))

    def show_waiting(self, items, playing):
        """Show how much is waiting. Say it once if something is new, but never during a game."""
        answers = self.store.answers()
        items = [item for item in items if item.key not in answers]
        self.icon.setIcon(window.icon(bool(items)))
        self.icon.setToolTip(say("tray.shiroha_chan_need_attention", count=len(items)) if items
                             else say("common.shiroha_chan"))
        if playing:
            return
        known = {(item.device, item.game, item.text, item.asked): item for item in items}
        new = [item for key, item in known.items() if key not in self._noticed]
        if set(known) != self._noticed:
            self._noticed = set(known)
            if not self.preview:
                write_json(self.folder / "noticed.json", sorted(known))
        if len(new) == 1:
            one = new[0]
            self.icon.showMessage(one.game, say("common.on", device=one.device, text=one.text)
                                  if one.device else one.text, window.icon())
        elif new:
            self.icon.showMessage(say("tray.things_need_your_attention", count=len(new)),
                                  commas(sorted({i.game for i in new})), window.icon())

    # ------------------------------------------------------------ window

    def _clicked(self, reason):
        if reason == QtWidgets.QSystemTrayIcon.Trigger:
            self.open()

    def _started_again(self):
        socket = self.server.nextPendingConnection()

        waiting = [True]

        def heard():
            if waiting:  # hanging up is heard here as well
                waiting.clear()
                wanted = self.quit if bytes(socket.readAll()) == QUIT else self.open
                socket.disconnectFromServer()
                socket.deleteLater()
                wanted()

        if socket.bytesAvailable() or socket.state() == QtNetwork.QLocalSocket.UnconnectedState:
            heard()
        else:
            socket.readyRead.connect(heard)
            socket.disconnected.connect(heard)

    def open(self):
        if self.window is None or not self.window.isVisible():
            root = self.find_steam()
            if root is None:
                self.icon.showMessage(say("common.shiroha_chan"), steam.not_found(), window.icon())
                return
            if self.window:
                self.window.deleteLater()
            self.window = window.Window(backend.Backend(root, self.state), self.preview)
            self.window.show_on_screen()
        self.window.setWindowState(self.window.windowState() & ~QtCore.Qt.WindowMinimized)
        self.window.raise_()
        self.window.activateWindow()

    def quit(self):
        """Stop, but never in the middle of a change."""
        if self.window and not self.window.close():  # it waits for its own change, and shows if that failed
            self.open()
            return
        while not self.preview:
            try:
                # Kept until the program ends, so the helper can't start a change now.
                self._hold = lock("changes", self.state)
                self._hold.__enter__()
                break
            except BusyError:
                QtCore.QThread.msleep(100)
        self.icon.hide()
        QtWidgets.QApplication.quit()


def run(steam_root=None, state=None, preview=False, opened=False):
    """opened: also open the window, for the entry in the Start menu"""
    app = QtWidgets.QApplication(sys.argv[:1])
    if not preview and show_running(state):
        print(say("tray.shiroha_chan_is_already_running_its_window"))
        return 0
    startup.mark_running()
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Shiroha-chan")
    app.setApplicationName("Shiroha-chan")
    app.setQuitOnLastWindowClosed(False)
    tray = Tray(steam_root, state, preview)
    tray.start()
    if opened:
        tray.open()
    app.exec()
    os._exit(0)  # the helper's thread never ends by itself
