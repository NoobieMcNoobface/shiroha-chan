"""Use the app with a controller in Game Mode.

    D-pad or left stick: go to the next part in that direction, A: press it, B: back
    L1 and R1: the part before and after, right stick: scroll

Steam turns every controller into one of its own, which programs can read like a file. Nothing of Steam is
changed. If the user chose a layout for the app that sends keys and the mouse, there is nothing to read here.
"""

import os
import struct
import sys
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

EVENT = struct.Struct("llHHi")  # Linux: when (two numbers), type, code, value
KEY, AXIS = 1, 3  # types
STEAMS_OWN = ("28de", "11ff")  # the maker and the kind of the controllers that Steam makes up
BUTTONS = {304: "press", 305: "back", 310: "before", 311: "after"}
ACROSS, DOWN, SCROLL, PAD_ACROSS, PAD_DOWN = 0, 1, 4, 16, 17  # axes: left stick, right stick, D-pad
FAR, NEAR = 20000, 12000  # of 32767. A stick counts from FAR on, until it is back within NEAR
# Milliseconds
FIRST, NEXT = 400, 130  # until a held direction repeats, and from then on
LOOK = 3000  # between looks for new controllers
SMOOTH = 16  # between steps while scrolling
KEYS = {"left": Qt.Key_Left, "right": Qt.Key_Right, "up": Qt.Key_Up, "down": Qt.Key_Down}


def controllers(system=Path("/sys/class/input"), devices=Path("/dev/input")):
    """Return the files of the controllers that Steam makes up."""
    found = []
    for folder in sorted(system.glob("event*")):
        try:
            kind = tuple((folder / "device/id" / name).read_text("ascii").strip() for name in ("vendor", "product"))
        except (OSError, ValueError):
            continue  # it is just going away
        if kind == STEAMS_OWN:
            found.append(devices / folder.name)
    return found


class Reader:
    """Turns what one controller sends into what to do. do: gets "left", "right", "up", "down", "" once no direction
    is held any more, or one of BUTTONS. scroll: gets how far the right stick is moved, from -1 to 1"""

    def __init__(self, do, scroll):
        self.do, self.scroll, self.rest = do, scroll, b""
        self.held = {}  # axis: -1 or 1

    def read(self, data):
        data = self.rest + data
        whole = len(data) - len(data) % EVENT.size
        self.rest = data[whole:]
        for _, _, kind, code, value in EVENT.iter_unpack(data[:whole]):
            if kind == KEY and value == 1 and code in BUTTONS:
                self.do(BUTTONS[code])
            elif kind == AXIS and code == SCROLL:
                self.scroll(max(-1.0, min(1.0, value / 32767)) if abs(value) > NEAR else 0.0)
            elif kind == AXIS and code in (PAD_ACROSS, PAD_DOWN):
                self._hold(code, (value > 0) - (value < 0))
            elif kind == AXIS and code in (ACROSS, DOWN):
                if abs(value) >= FAR:
                    # Held at an angle, the way that it was moved first counts.
                    if not self.held.get(DOWN if code == ACROSS else ACROSS):
                        self._hold(code, 1 if value > 0 else -1)
                elif abs(value) <= NEAR:
                    self._hold(code, 0)

    def _hold(self, axis, way):
        if self.held.get(axis, 0) == way:
            return
        self.held[axis] = way
        if way:
            self.do({ACROSS: ("left", "right"), PAD_ACROSS: ("left", "right")}.get(axis, ("up", "down"))[way > 0])
        elif not any(self.held.values()):
            self.do("")

    def let_go(self):
        """The controller is gone, so nothing is held any more."""
        self.held.clear()
        self.do("")
        self.scroll(0.0)


# ---------------------------------------------------------------- moving in a window


def _place(part):
    return QtCore.QRect(part.mapToGlobal(QtCore.QPoint(0, 0)), part.size())


def _apart(one, one_end, other, other_end):
    """How far two stretches are apart. 0 if they overlap."""
    return max(0, other - one_end, one - other_end)


def nearest(now, others, way):
    """Return which of the others comes next in this direction, or None. All of them are QRects."""
    def order(place):
        if way in ("left", "right"):
            ahead = now.left() - place.right() if way == "left" else place.left() - now.right()
            aside = _apart(now.top(), now.bottom(), place.top(), place.bottom())
            middle = abs(now.center().y() - place.center().y())
        else:
            ahead = now.top() - place.bottom() if way == "up" else place.top() - now.bottom()
            aside = _apart(now.left(), now.right(), place.left(), place.right())
            middle = abs(now.center().x() - place.center().x())
        return ahead, aside, middle

    found = [(*order(place), place) for place in others]
    found = [one for one in found if one[0] >= -4]  # some parts overlap a little
    if way in ("left", "right"):
        # Within the same line, else a press would jump to another part of the page. The menu at the left can
        # be reached from everywhere.
        found = [one for one in found if not one[1]] or (found if way == "left" else [])
    return min(found, key=lambda one: max(one[0], 0) + 3 * one[1] + one[2] / 100)[3] if found else None


def parts_of(window):
    """Everything in a window that can have the focus."""
    return [part for part in window.findChildren(QtWidgets.QWidget)
            if part.isVisible() and part.isEnabled() and part.focusPolicy() & Qt.TabFocus
            and not isinstance(part, QtWidgets.QScrollArea) and not part.size().isEmpty()]


def _area_of(window):
    return next((area for area in window.findChildren(QtWidgets.QScrollArea) if area.isVisible()), None)


def _send(part, key):
    for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
        QtWidgets.QApplication.sendEvent(part, QtGui.QKeyEvent(kind, key, Qt.NoModifier))


def move(window, way):
    """Go to the next part in this direction. Lists and the crop tool use the direction themselves."""
    now, parts = window.focusWidget(), parts_of(window)
    if now is None or not now.isVisible() or not now.isEnabled():
        if parts:
            _go_to(window, parts[0])
        return
    if isinstance(now, QtWidgets.QAbstractItemView):
        before = now.currentIndex()
        _send(now, KEYS[way])
        if now.currentIndex() != before:
            return  # else it is at its end
    elif getattr(now, "own_arrows", False):
        _send(now, KEYS[way])
        return
    places = {part: _place(part) for part in parts if part is not now}
    best = nearest(_place(now), places.values(), way)
    if best is not None:
        _go_to(window, next(part for part, place in places.items() if place == best))
    elif way in ("up", "down"):
        scroll(window, -120 if way == "up" else 120)  # there may be text to read


def _go_to(window, part):
    part.setFocus(Qt.TabFocusReason)
    area = _area_of(window)
    if area and area.isAncestorOf(part):
        area.ensureWidgetVisible(part, 20, 90)


def step(window, back):
    """Go to the part before or after, whatever is in between."""
    parts, now = parts_of(window), window.focusWidget()
    if not parts:
        return
    # In the order of the page, which is the order they are read in.
    parts.sort(key=lambda part: (_place(part).top(), _place(part).left()))
    at = parts.index(now) if now in parts else (0 if back else -1)
    _go_to(window, parts[(at + (-1 if back else 1)) % len(parts)])


def scroll(window, far):
    area = _area_of(window)
    if area:
        area.verticalScrollBar().setValue(area.verticalScrollBar().value() + round(far))


def go_back(window):
    if isinstance(window, QtWidgets.QDialog):
        window.reject()
        return
    back = next((part for part in window.findChildren(QtWidgets.QPushButton, "back")
                 if part.isVisible() and part.isEnabled()), None)
    if back:
        back.click()


# ---------------------------------------------------------------- reading


class Controls(QtCore.QObject):
    """Moves in whatever window of the app is in front. Does nothing while another program is, such as a game.

    keyboard: opens the keyboard of Steam, for a field to type in
    """

    def __init__(self, parent, keyboard=lambda: None):
        super().__init__(parent)
        self.keyboard, self.open, self.way, self.speed = keyboard, {}, "", 0.0
        self.again = QtCore.QTimer(self)
        self.again.timeout.connect(self.repeat)
        self.rolling = QtCore.QTimer(self, interval=SMOOTH)
        self.rolling.timeout.connect(self.roll)
        self.looking = QtCore.QTimer(self, interval=LOOK)
        self.looking.timeout.connect(self.look)

    def start(self):
        self.looking.start()
        self.look()

    def look(self):
        """Controllers come and go, such as after sleep."""
        for path in controllers():
            if path in self.open:
                continue
            try:
                number = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            notice = QtCore.QSocketNotifier(number, QtCore.QSocketNotifier.Read, self)
            self.open[path] = (number, notice, Reader(self.do, self.set_speed))
            notice.activated.connect(lambda *_, path=path: self.arrived(path))

    def arrived(self, path):
        number, notice, reader = self.open[path]
        try:
            data = os.read(number, 64 * EVENT.size)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if data:
            reader.read(data)
            return
        notice.setEnabled(False)
        notice.deleteLater()
        os.close(number)
        del self.open[path]
        reader.let_go()

    @staticmethod
    def window():
        """Return the window that is in front, or None if that is not one of this app."""
        return QtWidgets.QApplication.activeWindow()

    def do(self, what):
        """A page may open another window that waits for an answer, so never do it while reading the controller."""
        if what in KEYS or not what:
            self.way = what
            self.again.stop()
            if what:
                self.again.start(FIRST)
        if what:
            QtCore.QTimer.singleShot(0, self, lambda: self.carry_out(what))

    def repeat(self):
        self.again.setInterval(NEXT)
        self.carry_out(self.way)

    def carry_out(self, what):
        window, popup = self.window(), QtWidgets.QApplication.activePopupWidget()
        if window is None:
            return
        if popup:  # an open list of choices
            inside = popup.focusWidget() or popup
            key = KEYS.get(what) or {"press": Qt.Key_Return, "back": Qt.Key_Escape}.get(what)
            if key:
                _send(inside, key)
        elif what in KEYS:
            move(window, what)
        elif what in ("before", "after"):
            step(window, what == "before")
        elif what == "back":
            go_back(window)
        elif what == "press":
            self.press(window)

    def press(self, window):
        now = window.focusWidget()
        if now is None or not now.isVisible() or not now.isEnabled():
            return
        if isinstance(now, QtWidgets.QLineEdit):
            self.keyboard()
        elif isinstance(now, QtWidgets.QAbstractItemView):
            _send(now, Qt.Key_Return)
        elif isinstance(now, QtWidgets.QAbstractButton):
            now.click()
        else:
            _send(now, Qt.Key_Space)

    def set_speed(self, speed):
        self.speed = speed
        self.rolling.start() if speed else self.rolling.stop()

    def roll(self):
        window = self.window()
        if window is not None:
            scroll(window, self.speed * 22)


def use(window, client):
    """Read the controllers for the windows of this app, if it is in Game Mode. client: steamclient.Client"""
    if sys.platform != "linux" or not client.game_mode():
        return None
    made = Controls(window, lambda: client.show("open/keyboard"))
    made.start()
    return made
