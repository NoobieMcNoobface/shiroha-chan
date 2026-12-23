"""The window. Made for 1280 x 800, for touch and for a controller: big targets, no small menus.

All work runs in one background thread, so the window never freezes and two
changes never overlap. Every change is shown in full before it can be confirmed.
"""

import re
import dataclasses
import sys
import time
import traceback
from pathlib import Path

import shiboken6
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from . import (__version__, addgame, attention, backend, chooser, controller, deleting, editgame, firstrun,
               formats, packing, pairing, pairpages, picker, resend, saves, startup, storage, switcheroo, syncthing,
               text, theme, transfers, widgets)
from .linking import LinkError
from .settings import BusyError
from .syncthing import SyncthingError
from .text import ands, commas, count, listing, say, sentences, short, short_text
from .widgets import OneLine, button, card, label

REFRESH = 30000  # milliseconds between two full looks for news
NEWS = 1000  # milliseconds between two quick looks at what the other devices and the helper wrote
MOVING = 2.5  # seconds between two looks at how far games on their way are

STORED = {storage.BACKUPS: "history", storage.VERSIONS: "history", storage.TRANSFER: "send", storage.INSTALLERS: "file",
          storage.STEAM: "steam", storage.NOTES: "file", storage.LEFTOVERS: "bin"}  # the icons of what storage.py finds

SLOW = 400  # milliseconds until the menu says that the app is working
SMALLEST = (1024, 700)  # the window


def id_label(device, large=True):
    """A device's ID, with the part to compare in bold on a colour."""
    device = pairing.full_id(device)
    return widgets.DeviceId(device, pairing.COMPARE, large)


def device_sign(name):
    """The icon of another device. Only its name tells what it is."""
    if backend.is_phone(name):
        return "phone"
    if re.search("deck", name, re.IGNORECASE):
        return "deck"
    return "server" if re.search(r"raspberry|server|\bnas\b|\bpi\b", name, re.IGNORECASE) else "monitor"


def ages():
    """How old something has to be: [(days, text), ...]"""
    return [(7, say("window.older_than_a_week")), (30, say("window.older_than_a_month")),
            (91, say("window.older_than_3_months")),
            (182, say("window.older_than_6_months")), (365, say("window.older_than_a_year"))]


def start_in(path):
    """The folder itself if it exists, else the nearest folder above it that does. "" for none."""
    path = Path(path).expanduser() if path else None
    while path is not None and not path.is_dir():
        path = path.parent if path.parent != path else None
    return path or ""


def row(title, state, action, name="row"):
    """A button as wide as the page, with a title and what is chosen now. Without that, a long title gets more lines."""
    if state:
        inside = widgets.beside(OneLine(title, "strong"), label(state, "quiet", False), least=200)
    else:
        inside = label(title, "strong")
    made = widgets.Panel(inside, name)
    made.clicked.connect(lambda: action())
    made.setAccessibleName(commas((title, state)) if state else title)
    return made


SHOWN = 200  # lines of a file list, until the user wants all
COMPARED = 12  # the same for two lists beside each other, so what is under them stays near


def file_list(title, lines, problem="", action=None, shown=SHOWN, place=""):
    """A card with the names and times of save files. Long lists show all of them on request.

    action: (text, function) for a button on each line that has a third value which is true.
    place: the folder that they are in
    """
    head = [label(title, "choice_title"), *([label(place, "quiet")] if place else [])]
    if problem:
        return card(*head, widgets.rule(), label(problem, "problem"), margins=(24, 14, 24, 18))
    if not lines:
        return card(*head, widgets.rule(), label(say("window.none_yet"), "strong"),
                    label(say("window.they_show_up_here_after_you_play"), "quiet"), margins=(24, 14, 24, 18))
    made = card(*head, gap=0, margins=(24, 14, 14, 2))
    head[-1].setContentsMargins(0, 0, 0, 12)

    def add(start, end):
        for name, when, *more in lines[start:end]:
            buttons = []
            if action and any(more):
                buttons.append(button(action[0], lambda name=name: action[1](name)))
                buttons[0].setAccessibleName(say("window.about", text=action[0], name=name))
            made.layout().addWidget(widgets.rule())
            made.layout().addWidget(widgets.file_row(name, formats.shown(when), *buttons))

    add(0, shown)
    if len(lines) > shown:
        rest = button(say("window.show_all_files", count=len(lines)), lambda: (add(shown, len(lines)), rest.hide()))
        made.layout().addWidget(rest)
    return made


def request_status(who, status, asked):
    """Labels that say how far another device is with a request of this device."""
    clock = formats.clock
    if status is None:
        return [label(say("window.asked_at_has_not_seen_it_yet", time=clock(asked), device=who), "quiet")]
    if status["state"] == resend.WAITING:
        return [widgets.state_line("wait", say("window.got_it_but_has_to_wait", device=who, text=status["text"]),
                                   "wait")]
    if status["state"] == resend.RECEIVED:
        return [label(say("window.got_it_at_and_is_starting", device=who, time=clock(status["at"])), "quiet")]
    return [label(say("window.is_copying_it_into_the_transfer_folder", device=who,
                      size=amount(status["done"], status["size"]), time=clock(status["at"])), "quiet"),
        bar(status["done"], status["size"])]


def pictures_slots():
    from .pictures import SLOTS
    return SLOTS


def bar(done, size, state=""):
    return widgets.Bar(done, size, state)


def amount(done, size):
    if not size:
        return say("window.so_far", done=transfers.gb(done))
    return say("window.of", percent=100 * done // size, done=transfers.gb(done), size=transfers.gb(size))


def side_by_side(files, icons=(), buttons=()):
    """Two lists of save files beside each other, to compare them. icons, buttons: one for each of them"""
    made = widgets.box(QtWidgets.QHBoxLayout, gap=20)
    newest = [formats.seconds(lines[0][1]) if lines else None for _, lines in files]
    known = [time for time in newest if time is not None]
    for number, (title, lines) in enumerate(files):
        words = [label(title, "heading")]
        if not lines:
            words.append(label(say("window.none_yet"), "quiet"))
        elif newest[number] is not None and all(formats.seconds(when) is not None for _, when in lines):
            words.append(label(say("common.files_newest", count=len(lines), time=formats.full(newest[number])), "quiet"))
        head = widgets.box(QtWidgets.QVBoxLayout, *words)
        side = card(widgets.with_sign(widgets.tile(icons[number]), head, gap=14) if icons else head, gap=8)
        best = len(known) > 1 and newest[number] == max(known) and known.count(max(known)) == 1

        def add(start, end, side=side, lines=lines, best=best):
            for name, when in lines[start:end]:
                line = [label(formats.shown(when), "quiet", False)]
                if best and when == lines[0][1]:
                    line.append(widgets.state_line("check", say("window.newest"), "newest", False))
                about = widgets.buttons_line(line)
                side.layout().addWidget(widgets.rule())
                side.layout().addWidget(widgets.box(QtWidgets.QVBoxLayout, label(name), *([about] if when else [])))

        add(0, COMPARED)
        if len(lines) > COMPARED:
            rest = button(say("window.show_all_files", count=len(lines)), lambda: None)

            def show_all(rest=rest, side=side, lines=lines, add=add):
                rest.hide()
                side.layout().removeWidget(rest)
                below = [side.layout().takeAt(side.layout().count() - 1) for _ in range(1 + bool(buttons))]
                add(COMPARED, len(lines))
                for part in reversed(below):
                    side.layout().addItem(part)

            rest.clicked.connect(lambda _=False, show_all=show_all: show_all())
            side.layout().addWidget(rest)
        side.layout().addStretch()
        if buttons:
            side.layout().addWidget(buttons[number])
        made.layout().addWidget(side, 1)
    return made


def icon(waiting=False):
    """The icon of the app. The dot means that something needs attention."""
    return theme.app_icon(waiting)


class Scene(QtWidgets.QWidget):
    """The picture under the menu: the sea, the bird on her rock, and what she likes to eat."""
    WIDE, HIGH, SCALE = 268, 209, 1.0984

    def __init__(self):
        super().__init__()
        self.setFixedSize(self.WIDE, self.HIGH)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        sharp = self.devicePixelRatioF() * self.SCALE  # the small pictures would be scaled up already without it
        whole, bird = QtCore.QRectF(self.rect()), 104 * self.SCALE
        for name, place in (("sidebar", whole),
                            ("bird", QtCore.QRectF(18 * self.SCALE, 84 * self.SCALE, bird, bird)), ("food", whole)):
            picture = theme.scene(name, sharp)
            painter.drawPixmap(place, picture, QtCore.QRectF(picture.rect()))


class Quiet(QtWidgets.QWidget):
    """What the page Needs attention shows if there is nothing: the same picture, but larger, and what Shiroha says."""
    WIDE, HIGH = 420, 300

    def __init__(self):
        super().__init__(objectName="inside")
        self.fills = True
        speech = widgets.Speech(label(say("window.nothing_needs_your_attention"), "says"), label(
            say("window.new_questions_appear_here_after_you_play")), margins=(24, 14, 24, 20), gap=4)
        speech.setFixedWidth(640)
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 36)
        column.setSpacing(18)
        column.addStretch()
        column.addSpacing(self.HIGH)
        middle = QtWidgets.QHBoxLayout()  # an alignment would take the height for the width of the page, which is too low
        middle.addStretch()
        middle.addWidget(speech)
        middle.addStretch()
        column.addLayout(middle)
        column.addStretch()
        self.speech = speech

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform)
        place = QtCore.QRectF((self.width() - self.WIDE) / 2, self.speech.y() - 18 - self.HIGH, self.WIDE, self.HIGH)
        shape = QtGui.QPainterPath()
        shape.addRoundedRect(place, 16, 16)
        painter.setClipPath(shape)
        whole = QtCore.QRectF(place.x(), place.y() - 14, 420, 327)
        for name, where in (("sidebar", whole), ("bird", QtCore.QRectF(place.x() + 30, place.y() + 130, 180, 180)),
                            ("food", whole)):
            picture = theme.scene(name, 2)
            painter.drawPixmap(where, picture, QtCore.QRectF(picture.rect()))


class Side(QtWidgets.QFrame):
    """The menu. Without enough room, it leaves out the picture."""

    def __init__(self):
        super().__init__(objectName="side")
        self.setFixedWidth(268)
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        brand = QtWidgets.QWidget(objectName="inside")
        line = QtWidgets.QHBoxLayout(brand)
        line.setContentsMargins(14, 0, 14, 18)
        line.setSpacing(12)
        dot = QtWidgets.QFrame(objectName="pin")
        dot.setFixedSize(12, 12)
        line.addWidget(dot)
        line.addWidget(label(say("common.shiroha_chan"), "name", False), 1)
        self.menu = widgets.box(QtWidgets.QVBoxLayout, brand, gap=8, margins=(12, 24, 12, 0))
        self.scene, self.status = Scene(), label("", "status")
        column.addWidget(self.menu)
        column.addStretch()
        column.addWidget(self.scene)
        column.addWidget(self.status)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        needed = self.menu.sizeHint().height() + self.status.heightForWidth(self.width()) + self.scene.HIGH
        self.scene.setVisible(self.height() >= needed)


class Page(QtWidgets.QWidget):
    """What is beside the menu. Texts don't get wider than they can be read well, unless it is wide."""

    def __init__(self, wide=False, above=None):
        super().__init__(objectName="page")
        self.wide = wide
        whole = QtWidgets.QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        if above:
            whole.addWidget(above)
        self.column = QtWidgets.QVBoxLayout()
        self.column.setContentsMargins(30, 18 if above else 24, 34, 24)
        self.column.setSpacing(18)
        whole.addLayout(self.column, 1)
        self.ring = widgets.Ring(self)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.wide:
            self.column.setContentsMargins(30, self.column.contentsMargins().top(), max(34, self.width() - 30 - widgets.WIDEST), 24)


class _Signals(QtCore.QObject):
    done = QtCore.Signal(object)
    failed = QtCore.Signal(str)


class _Moved(QtCore.QObject):
    moved = QtCore.Signal(object, object)


class _Task(QtCore.QRunnable):
    def __init__(self, work, change=False):
        super().__init__()
        self.setAutoDelete(False)
        self.work, self.signals = work, _Signals()
        self.change, self.failed = change, False

    def fail(self, text):
        self.failed = True
        self.signals.failed.emit(text)

    def run(self):
        try:
            result = self.work()
        except (LinkError, SyncthingError, BusyError, OSError) as error:
            self.fail(str(error))
        except Exception as error:
            traceback.print_exc()
            self.fail(say("window.something_unexpected_went_wrong", error=type(error).__name__))
        else:
            self.signals.done.emit(result)


class Covers(QtCore.QObject):
    """Gets the covers of games from Steam's files in the background, once a page draws them."""
    arrived = QtCore.Signal(str, int, object)

    def __init__(self, window):
        super().__init__(window)
        self.window, self.found, self.asked = window, {}, set()
        self.pool = QtCore.QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.arrived.connect(self.keep)

    def get(self, item, high):
        """Return a QPixmap, an empty one while it is not known yet, or None if the game has no picture.

        item: a backend.Row. high: how high it is shown
        """
        if (item.key, high) not in self.asked:
            self.asked.add((item.key, high))
            pixels = round(high * self.window.devicePixelRatioF())

            def fetch():
                try:
                    image = QtGui.QImage.fromData(self.window.backend.cover(item))
                except Exception:  # a picture is never worth more than a tile
                    image = QtGui.QImage()
                if image.height() > pixels:
                    image = image.scaledToHeight(pixels, Qt.SmoothTransformation)
                self.arrived.emit(item.key, high, image)

            self.pool.start(fetch)
        return self.found.get((item.key, high), QtGui.QPixmap())

    def keep(self, key, high, image):
        self.found[key, high] = None if image.isNull() else QtGui.QPixmap.fromImage(image)
        self.window.page.update()

    def look_again(self):
        """Ask for all of them again when they are drawn next. Until then the old ones stay."""
        self.asked.clear()


class Window(QtWidgets.QMainWindow):
    def __init__(self, work, preview=False):
        super().__init__()
        self.backend, self.preview = work, preview
        self.delete_for_good = True  # on the Storage page
        work.preview = preview
        self.overview, self.place, self.tasks, self.busy = None, "attention", set(), False
        self.follow = None  # looks if the page that is shown is still right
        self.stop_copy = None  # stops a copy that runs now
        self.looked = 0.0  # when the last look at games on their way was
        self.first_run = None  # firstrun.FirstRun while this device is being set up, else False
        self.focus_before = None  # what had the focus before the window was busy
        self.phones = set()  # IDs of devices that the user added as a phone
        self.game_mode = work.changes.client.game_mode()  # it can't change while the app is open
        self.pool = QtCore.QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.setWindowTitle(say("common.shiroha_chan"))
        self.setWindowIcon(icon())
        self.setMinimumSize(*SMALLEST)
        self.resize(1280, 800)

        whole = QtWidgets.QWidget()
        self.setCentralWidget(whole)
        line = QtWidgets.QHBoxLayout(whole)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(0)
        self.line, self.nav = line, {}
        self.area = QtWidgets.QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.area.setFocusPolicy(Qt.NoFocus)  # it has no ring. Page Up and Page Down scroll it from anywhere
        line.addWidget(self.area, 1)
        self.slow = QtCore.QTimer(self, interval=SLOW, singleShot=True)
        self.slow.timeout.connect(self.show_status)
        self.dress()
        QtGui.QGuiApplication.styleHints().colorSchemeChanged.connect(lambda _: self.dress(True))

        self.covers = Covers(self)
        self.timer = QtCore.QTimer(self, interval=REFRESH)
        self.timer.timeout.connect(self.look_for_news)
        self.timer.start()
        self.news_timer = QtCore.QTimer(self, interval=NEWS)
        self.news_timer.timeout.connect(self.quick_look)
        self.news_timer.start()
        self.show_page("", [label(say("window.looking_at_your_games"), "quiet")])
        self.reload(self.home)

    # ------------------------------------------------------------ how it looks

    def dress(self, only_if_changed=False):
        """Follow the settings for theme and language: put on the style, and make the menu again."""
        if not theme.choose(self.backend.settings.theme) and only_if_changed:
            return
        QtGui.QPixmapCache.clear()
        self.setStyleSheet(theme.sheet())
        chosen = next((key for key, made in self.nav.items() if made.isChecked()), self.place)
        old = self.line.itemAt(0).widget() if self.nav else None
        self.side = Side()
        for key, sign, words, action in (
                ("attention", "bell", say("window.needs_attention"), self.show_attention),
                ("games", "games", say("common.games"), self.show_games),
                ("devices", "devices", say("window.devices"), self.show_devices),
                ("storage", "storage", say("common.storage"), self.show_storage),
                ("settings", "settings", say("common.settings"), self.show_settings)):
            made = widgets.MenuEntry(words, sign)
            made.clicked.connect(lambda _=False, action=action: self.go(action))
            made.setChecked(key == chosen)
            self.nav[key] = made
            self.side.menu.layout().addWidget(made)
        self.line.insertWidget(0, self.side)
        if old:
            self.line.removeWidget(old)
            old.hide()
            old.deleteLater()
        self.show_count()
        self.show_status()
        self.update()

    def show_count(self):
        self.nav["attention"].set_number(self.overview.count if self.overview else 0)

    def show_status(self):
        """The line under the picture."""
        games = [item for item in self.overview.rows if item.state == backend.LINKED] if self.overview else []
        self.side.status.setText(
            say("window.working") if self.busy else " " if not self.overview else
            say("window.looking_after_games", count=len(games)) if games else say("window.no_saves_to_keep_yet"))

    def keyPressEvent(self, event):
        steps = {Qt.Key_PageUp: QtWidgets.QAbstractSlider.SliderPageStepSub,
                 Qt.Key_PageDown: QtWidgets.QAbstractSlider.SliderPageStepAdd}
        if event.key() in steps:
            self.area.verticalScrollBar().triggerAction(steps[event.key()])
        else:
            super().keyPressEvent(event)

    # ------------------------------------------------------------ work in the background

    def work(self, function, then, quiet=False, change=False):
        """Run function in the background, then call then(result) here.

        change: it changes something, so the user has to know if it failed, also while closing the window
        """
        if self.busy:
            return
        task = _Task(function, change)
        self.tasks.add(task)

        def finish(action, value):
            self.tasks.discard(task)
            if not quiet:
                self.stop_copy = None
                self.set_busy(False)
            elif self.busy:
                return  # the user started something else in the meantime
            action(value)

        task.signals.done.connect(lambda value: finish(then, value))
        task.signals.failed.connect(lambda text: finish(
            (lambda value: None) if quiet else self.show_error, text))
        if not quiet:
            self.set_busy(True)
        self.pool.start(task)

    def set_busy(self, busy):
        if busy:
            self.focus_before = self.focusWidget()
        self.busy = busy
        self.centralWidget().setEnabled(not busy)
        self.side.setEnabled(not busy)
        if busy:
            self.slow.start()
            return
        self.slow.stop()
        self.show_status()
        # Qt takes the focus away from what is switched off. Without it, a controller would start at the top again.
        before, self.focus_before = self.focus_before, None
        if before is not None and shiboken6.isValid(before) and self.isAncestorOf(before) and before.isEnabled():
            before.setFocus()

    def reload(self, then):
        def arrived(overview):
            self.set_overview(overview)
            then()

        self.work(self.backend.overview, arrived)

    def go(self, action):
        """Open a page of the menu. They all need the overview, so if there is none, try again to get it."""
        if self.overview:
            action()
        else:
            self.reload(action)

    def set_overview(self, overview):
        self.overview = overview
        self.covers.look_again()
        self.show_count()
        self.show_status()

    def quick_look(self):
        if self.tasks or not self.isVisible() or not self.overview:
            return
        if self.backend.has_news():
            self.look_for_news()
        elif self.follow:
            self.follow()

    def look_for_news(self):
        before = self.overview

        def arrived(overview):
            if overview == before or self.overview is not before or self.busy:
                return  # nothing new, or it was asked for again since
            show = {"attention": self.show_attention, "games": self.show_games}.get(self.place)
            if show and self.touched():
                QtCore.QTimer.singleShot(200, self, lambda: arrived(overview))
                return
            self.set_overview(overview)
            if show:
                self.show_in_place(show)

        if not self.tasks and self.isVisible():
            self.work(self.backend.overview, arrived, quiet=True)

    def touched(self):
        """True while the user presses or scrolls something, so the page must not change under it."""
        return QtWidgets.QApplication.mouseButtons() != Qt.NoButton \
            or QtWidgets.QScroller.scroller(self.area.viewport()).state() != QtWidgets.QScroller.Inactive

    def show_in_place(self, show):
        """Call show() to show the same page again, at the same place and with the same button chosen."""
        page, bar_now, focus = self.page, self.area.verticalScrollBar(), self.focusWidget()
        place, chosen = bar_now.value(), focus and (focus.accessibleName() or getattr(focus, "text", str)())
        inside = focus and page.isAncestorOf(focus)
        show()
        if inside:
            same = next((b for b in self.page.findChildren(QtWidgets.QPushButton)
                         if (b.accessibleName() or b.text()) == chosen), None)
            if same:
                same.setFocus()
        QtCore.QTimer.singleShot(0, self, lambda: bar_now.setValue(place))

    # ------------------------------------------------------------ pages

    def show_page(self, title, content, back=None, place="", still=False, wide=False, beside=(), above=None):
        """Show a page. Pages without a place are a step inside something.

        still: a finger does not scroll it, because something on it can be dragged
        wide: it uses all of a wide window
        beside: buttons at the right end of the title
        above: something as wide as the page, over the title
        """
        self.place, self.follow = place, None
        if place:
            for key, made in self.nav.items():
                made.setChecked(key == place)
        in_menu = self.focusWidget() in self.nav.values() or self.focus_before in self.nav.values()
        page = Page(wide, above)
        head = widgets.Title(title)
        if beside:
            head = widgets.beside(head, widgets.buttons_line(beside, gap=12), least=160)
        if back:
            line = QtWidgets.QWidget(objectName="inside")
            inside = QtWidgets.QHBoxLayout(line)
            inside.setContentsMargins(0, 0, 0, 0)
            inside.setSpacing(18)
            inside.addWidget(button(say("window.back"), back, "back"))
            inside.addWidget(head, 1)
            head = line
        head.setMinimumHeight(58)
        for part in [head] * bool(title) + [
                widgets.notice("preview", say("window.preview_nothing_can_be_changed"))] * self.preview + list(content):
            page.column.addWidget(part, 1 if getattr(part, "fills", False) else 0)
        page.column.addStretch()
        old = self.area.takeWidget()
        if old:
            old.deleteLater()  # not at once: a button on it may be what brought us here
        self.page = page
        self.area.setWidget(page)
        if still:
            QtWidgets.QScroller.ungrabGesture(self.area.viewport())
        else:
            QtWidgets.QScroller.grabGesture(self.area.viewport(), QtWidgets.QScroller.TouchGesture)
        if not (place and in_menu):
            self.focus_first()

    def focus_first(self):
        """Put the focus on the first part of the page that can have it. That is never a button that changes something,
        because those are under a way back or a choice."""
        first = next((part for part in self.page.findChildren(QtWidgets.QAbstractButton)
                      if part.isEnabled() and not part.isHidden() and part.focusPolicy() != Qt.NoFocus), None)
        if first:
            first.setFocus(Qt.OtherFocusReason)

    def show_error(self, text):
        self.show_page(say("window.that_did_not_work"), [
            widgets.notice("error", short_text(text)),
            card(buttons=[button(say("common.ok"), self.go_back, "main")])])

    def open_page(self, address):
        """Open a page on the web. Game Mode has no place for a browser, so there Steam shows it in its own."""
        address = QtCore.QUrl(address)
        plain = bytes(address.toEncoded()).decode("ascii")
        if not (self.game_mode and address.scheme() in ("http", "https")
                and self.backend.changes.client.show("openurl/" + plain)):
            QtGui.QDesktopServices.openUrl(address)

    def about_pages(self):
        """What to say beside buttons that open a page on the web."""
        return [label(say("window.web_pages_in_game_mode"), "quiet")] if self.game_mode else []

    def thumb(self, name, wide=46, high=68):
        """The cover of a game, for a card about it."""
        found = next((row for row in self.overview.rows if row.name == name), None)
        return widgets.Thumb(name, lambda: self.covers.get(found, high) if found else None, wide, high)

    def own_sign(self):
        """The icon of this device"""
        return "monitor" if self.backend.changes.windows else "deck"

    def show_outcome(self, title, heading, text, *buttons, back=None, sign="check"):
        """What came of something."""
        self.show_page(title, [widgets.picture_card(
            widgets.tile(sign), label(heading, "heading"), *([label(text)] if text else []), buttons=buttons)], back)

    def home(self):
        """The page to begin with, and to go back to."""
        if self.first_run is None:
            self.first_run = self.overview.first_run and firstrun.FirstRun(self)
        if self.first_run:
            self.first_run.start()
        else:
            self.show_attention()

    def go_on_with_setup(self):
        self.first_run = firstrun.FirstRun(self)
        self.first_run.start()

    def first_run_card(self):
        def stop():
            self.first_run = False
            self.work(self.backend.finish_first_run, lambda _: self.go_back())

        return widgets.picture_card(widgets.tile("wait"), label(say("window.the_setup_is_not_finished"), "heading"), label(
            say("window.a_few_steps_are_left_until_your"), "quiet"), buttons=[
            button(say("window.go_on_with_the_setup"), self.go_on_with_setup, "main"),
            button(say("window.dont_show_this_again"), stop)])

    def asking_cards(self, asking):
        """What other devices want from this one."""
        return [widgets.picture_card(widgets.tile("devices"), label(request.text, "heading"), label(
            say("window.compare_its_id_before_you_add_it"), "quiet"), buttons=[
            button(say("common.look_at_it"), self.add_device, "main")]) for request in asking.requests] \
            + [self.offer_card(offer) for offer in asking.offers]

    def show_attention(self):
        parts = [self.turned_off_card()] if self.overview.left else []
        if self.overview.missing:
            parts.append(self.missing_card())
        elif self.overview.first_run:
            parts.append(self.first_run_card())
        elif not self.overview.vnsaves:
            parts.append(self.setup_card())
        parts += self.asking_cards(self.overview.asking)
        for item in self.overview.waiting:
            parts.append(self.attention_card(item))
        parts += [self.incoming_card(item) for item in self.overview.incoming]
        quiet = not parts
        if quiet:
            parts.append(Quiet())
        self.show_page(say("window.needs_attention"), parts, place="attention", wide=quiet)  # in the middle of the window
        if self.overview.incoming:
            shown = self.overview.incoming

            def show(found):
                self.set_overview(dataclasses.replace(self.overview, incoming=tuple(found)))
                self.show_attention()
            self.follow = lambda: self.follow_moving(self.backend.incoming, list(shown), show)

    def turned_off_card(self):
        return widgets.picture_card(widgets.tile("power"), label(
            say("window.shiroha_chan_is_turned_off_on_this"), "heading"), label(
            say("window.it_does_nothing_here_and_your_saves"), "quiet"), buttons=[
                button(say("common.use_it_again"), lambda: self.propose(self.backend.come_back), "main")])

    def missing_card(self, *more):
        return widgets.notice("error", label(say("window.the_synced_folder_cant_be_found"), "heading"), label(
            say("window.it_should_be_at_is_the_drive", folder=self.overview.missing)), *[label(text) for text in more])

    def attention_card(self, item):
        name, buttons = item.game, []
        if item.device:
            return self.other_device_card(item)
        if item.kind == attention.INSTALLED:
            return addgame.AddGame(self).installer_card(int(item.asked), name, True)
        if item.kind == attention.RECOVER:
            buttons = [button(say("common.repair"), lambda: self.propose(self.backend.recover), "main")]
        elif item.kind == attention.RESUME:
            buttons = [button(say("common.repair"), lambda: self.propose(self.backend.recover_installs), "main")]
        elif item.kind in (attention.SENDING, attention.NEWER):
            buttons = []
        elif item.kind == attention.ON_ITS_WAY:
            buttons = [button(say("window.how_far_it_is"), self.show_sent)]
        elif item.kind == attention.INSTALLER_WANTED:
            choose = button(say("window.choose_the_installer"), lambda: self.send_again(item), "main")
            self.guard(choose)
            buttons = [choose]
        elif item.kind == attention.RESEND:
            send = button(say("window.send"), lambda: self.send_again(item), "main")
            self.guard(send)
            buttons = [send]
        elif item.kind in (attention.TROUBLE, attention.UNREAD):
            buttons = [button(say("window.look_again"), lambda: self.reload(self.show_attention), "main")]
        elif item.kind == attention.OFFER:
            buttons = [button(say("common.look_at_it"), lambda: self.propose(
                lambda: self.backend.accept(name)), "main")]
        elif item.kind == attention.SKIPPED:
            seen = button(say("common.ok"), lambda: self.work(lambda: self.backend.do(self.backend.skipped_seen(name)),
                                                  lambda text: self.reload(self.show_attention)))
            self.guard(seen)
            buttons = [button(say("common.look_at_it"), lambda: self.show_shared(name), "main"), seen]
        elif item.kind == attention.LOST:
            buttons = self.lost_buttons(name)
        elif item.kind == attention.UPDATE:
            buttons = [button(say("common.update"), lambda: self.propose(self.backend.install_build), "main")]
        elif item.kind == attention.SEND:
            later = button(say("window.dont_send_it"), lambda: self.work(
                self.backend.dont_send_build, lambda _: self.reload(self.show_attention)))
            self.guard(later)
            buttons = [button(say("common.send_this_build"), lambda: self.propose(self.backend.send_build), "main"),
                       later]
        elif item.kind == attention.CONFLICT:
            buttons = [button(say("common.choose"), lambda: self.show_conflicts(name), "main")]
        else:
            buttons = [button(say("common.link_the_saves"), lambda: self.show_folders(name), "main"),
                       button(say("common.dont_ask_again"), lambda: self.ignore(name))]
        sign = {attention.TROUBLE: "warn", attention.UNREAD: "warn", attention.NEWER: "down",
                attention.UPDATE: "down", attention.SEND: "send"}.get(item.kind)
        return widgets.picture_card(widgets.tile(sign) if sign else self.thumb(name), label(name, "heading"),
                                    label(item.text, "quiet"), buttons=buttons)

    def lost_buttons(self, name):
        return [button(say("window.link_again"), lambda: self.propose(lambda: self.backend.accept(name)), "main"),
                button(say("common.stop_entrusting"), lambda: self.propose(lambda: self.backend.unlink(name)))]

    def show_shared(self, name):
        row_of = next((row for row in self.overview.rows if row.name == name), None)
        self.show_game(row_of) if row_of else self.show_games()

    def other_device_card(self, item):
        parts = [label(item.game, "heading"), label(say("common.on", device=item.device, text=item.text), "quiet")]
        given, buttons = self.overview.answers.get(item.key), []
        if given:
            parts.append(label(say("window.your_answer_waiting_for", text=given["text"], device=item.device)))
            buttons = [button(say("window.take_it_back"), lambda: self.take_back(item))]
        elif item.files:
            buttons = [button(say("window.compare_the_saves"), lambda: self.show_comparison(item), "main")]
        else:
            parts += self.answers(item, item.options)
        return widgets.picture_card(self.thumb(item.game), *parts, buttons=buttons, gap=8 if buttons else 12)

    def answers(self, item, options):
        """What the user can answer for another device."""
        return [row(text, "", lambda name=name: self.propose(
            lambda: self.backend.answer(item, name)), "choice") for name, text in options]

    def use_these(self, title, action, text=""):
        """The button under one of two sides. title: of the side"""
        text = text or say("window.use_these_saves")
        made = button(text, action, "main")
        made.setAccessibleName(say("window.about", text=text, name=title))
        return made

    def show_comparison(self, item):
        """Two versions of a save on another device."""
        sides, rest, buttons = dict(item.options), item.options, []
        if len(item.files) == 2 and {"here", "synced"} <= set(sides):
            buttons = [self.use_these(title, lambda name=name: self.propose(lambda: self.backend.answer(item, name)))
                       for (title, _), name in zip(item.files, ("here", "synced"))]
            rest = [option for option in item.options if option[0] not in ("here", "synced")]
        self.show_page(say("common.on_2", game=item.game, device=item.device), [
            label(say("common.on", device=item.device, text=item.text)), label(say("window.the_other_ones_are_kept_as_a")),
            side_by_side(item.files, ("devices", "swap"), buttons), *self.answers(item, rest)], self.go_back)

    def take_back(self, item):
        if not self.preview:
            self.work(lambda: self.backend.do(self.backend.withdraw(item)),
                      lambda text: self.reload(self.show_attention))

    # ------------------------------------------------------------ games on their way

    def follow_moving(self, fetch, shown, show):
        """Look again how far games on their way are, every few seconds, and show it."""
        if time.monotonic() - self.looked < MOVING:
            return
        self.looked, page = time.monotonic(), self.page

        def arrived(found):
            if self.page is page and found != shown and not self.touched():
                self.show_in_place(lambda: show(found))

        self.work(fetch, arrived, quiet=True)

    def incoming_card(self, item):
        def made(title, text, *parts, buttons=(), problem=False):
            return widgets.picture_card(self.thumb(item.title) if item.title else widgets.tile("down"), label(
                title, "heading"), label(text, "problem" if problem else "quiet"), *parts, buttons=buttons)

        moving = () if item.complete else (bar(item.there, item.size), label(amount(item.there, item.size), "strong"))
        if item.problem:
            return made(item.title, item.problem, problem=True)
        if item.mode:
            what = say("window.files_for",
                       game=item.title) if item.mode == packing.REPAIR else say("window.all_of_it_again",
                                                                                game=item.title)
            if not item.complete:
                return made(what, say("window.sent_again_from_it_goes_on_by", device=item.sender), *moving)
            return made(what, say("window.sent_again_from_they_are_all_here", device=item.sender,
                                  size=transfers.gb(item.size)), buttons=[
                button(say("common.put_them_back"), lambda: self.show_put_back(item.path), "main")])
        title = item.title or say("window.a_game_is_arriving")
        if item.installer:
            title = say("common.its_installer", game=title)
        if not item.title:
            return made(title, say("window.from_another_device_its_list_of_files"), *moving)
        if not item.complete:
            return made(title, say("window.arriving_from_it_goes_on_by_itself", device=item.sender), *moving)
        return made(title, say("window.from_it_is_all_here_and_can", device=item.sender, size=transfers.gb(item.size)),
                    buttons=[button(say("common.install"), lambda: self.show_install(item.path, {}), "main")])

    def travel_card(self, out, stop=True):
        """A game that this device sent: how far it is on each device."""
        title = say("window.files_sent_again", game=out.title) if out.mode == packing.REPAIR else \
            say("window.sent_again", game=out.title) if out.mode == packing.REINSTALL else \
            say("common.its_installer", game=out.title) if out.installer else out.title
        parts = [label(title, "heading"),
                 label(say("window.sent_on", time=transfers.when(out.sent), size=transfers.gb(out.size)), "quiet")]
        if out.problem:
            parts.append(widgets.state_line("x", out.problem, "bad"))
        moving = []
        for travel in out.devices:
            if travel.safe:
                sign, ink, state = "check", "ok", widgets.Bar.DONE
            elif travel.accepted and travel.connected:
                sign, ink, state = "send", "quiet", widgets.Bar.RUNS
                moving.append(travel.device)
            else:
                sign, ink, state = "wait", "wait", widgets.Bar.WAITS
            parts += [widgets.state_line(sign, travel.text, ink), bar(travel.done, travel.size, state),
                      label(amount(travel.done, travel.size), "strong")]
        if moving:
            parts.append(widgets.state_line("history", say(
                "transfers.the_bar_counts_whole_files", device=ands(moving)), "quiet"))
        if not out.devices and not out.problem:
            parts.append(label(say("window.no_other_device_gets_games_so_it"), "quiet"))
        if all(travel.safe for travel in out.devices) and out.devices:
            parts.append(label(say("window.you_can_turn_this_device_off_its"), "quiet"))
        buttons = [button(say("window.stop_sending"), lambda: self.propose(
            lambda: self.backend.stop_sending(out.path)), icon="x")] if stop else []
        return widgets.picture_card(self.thumb(out.title, 64, 96), *parts, buttons=buttons)

    def run_copy(self, title, text, work, then):
        """Run a long copy in the background, with a progress bar and a Stop button.

        work(progress) does it. then(result) gets what it returns, or transfers.Stopped.
        """
        stop, check = transfers.stopper()
        what, made, numbers = label(text), bar(0, 0), label(say("common.starting"), "strong")

        def stopping():
            stop()
            stop_button.setEnabled(False)
            what.setText(say("window.stopping_what_was_copied_so_far_is"))

        stop_button = button(say("window.stop"), stopping, icon="x")
        self.show_page(title, [card(what, made, numbers, buttons=[stop_button])])
        self.page.setFocus()  # a button that is pressed by accident must not stop it
        moved, shown = _Moved(self), [-1]

        def show(done, size):
            made.show_amount(done, size)
            numbers.setText(amount(done, size))

        moved.moved.connect(show)

        def progress(done, size):
            check(say("window.stopped_nothing_was_changed"))
            step = 1000 * done // size if size else 0
            if step != shown[0]:
                shown[0] = step
                moved.moved.emit(done, size)

        def task():
            try:
                return work(progress)
            except transfers.Stopped as error:
                return error

        self.stop_copy = stopping
        self.work(task, then, change=True)
        self.centralWidget().setEnabled(True)  # only for the Stop button: the side stays off

    def show_send(self, game, installer="", as_name="", include=frozenset()):
        """What would be sent of a game. Each choice shows the page again, with it."""
        def arrived(sending):
            plan = sending.plan

            def again(**changes):
                choices = dict(installer=installer, as_name=as_name, include=include)
                choices.update(changes)
                self.show_send(game, **choices)

            def rename():
                text = chooser.name(self, say("window.its_folder_on_the_other_device"), plan.folder)
                if text:
                    again(as_name=text)

            def choose_installer():
                found = chooser.file(
                    self, say("window.choose_the_installer"), Path(sending.exe).parent, say("window.programs_exe"))
                if found:
                    again(installer=found)

            parts = [label(say("window.a_copy_goes_to_the_devices_that")), widgets.picture_card(
                self.thumb(game.name, 64, 96), label(say("window.it_sends_its_installer", file=Path(installer).name) if installer
                      else say("window.it_sends_the_installed_game"), "heading"),
                widgets.state_line("folder", say(
                    "window.from", files=transfers.summary(plan), folder=short(plan.source))),
                *([widgets.state_line("file", say("window.starts_with", program=plan.exe))] if plan.exe else []),
                buttons=[button(say("window.send_the_installed_game_instead"), lambda: again(installer=""))
                         if installer else button(say("window.send_its_installer_instead"), choose_installer)])]
            parts.append(card(label(say("window.its_folder_on_the_other_device"), "heading"),
                              label(plan.folder), buttons=[button(say("window.give_it_another_name"), rename)]))
            if sending.devices:
                parts.append(widgets.picture_card(widgets.tile("send"), label(
                    say("window.goes_to", devices=listing(sending.devices)), "heading"), label(
                    say("window.the_devices_that_get_games_you_choose"), "quiet")))
            maybe = [item for item in plan.left_out if item.why == packing.MAYBE]
            sent = [item for item in sorted(include) if all(i.path.casefold() != item for i in maybe)]
            if maybe or sent:
                lines = [card(label(say("window.these_look_like_saves_so_they_stay"), "heading"), label(
                    say("window.each_device_keeps_its_own_send_one"), "quiet"))]
                lines += [row(say("window.files_newest", count=item.files, folder=item.path,
                                  time=formats.full(item.newest)) if item.newest
                              else say("window.files", count=item.files, folder=item.path),
                              say("window.send_it_too"), lambda item=item: again(
                                  include=include | {item.path.casefold()}), "choice")
                          for item in maybe]
                lines += [row(path, say("window.sent_leave_it_out"), lambda path=path: again(
                    include=include - {path}), "choice") for path in sent]
                parts += lines
            for why, heading in ((packing.SAVES, say("common.saves_never_sent")),
                                 (packing.PC_ONLY, say("window.only_needed_on_this_device")),
                                 (packing.LINK, say("common.links_never_followed")),
                                 (packing.SYNCTHING, say("common.belongs_to_syncthing"))):
                items = [item for item in plan.left_out if item.why == why]
                if items:
                    parts.append(card(label(heading, "heading"), *[label(
                        say("window.files", count=item.files, folder=item.path)
                        if item.files > 1 else item.path,
                        "quiet") for item in items[:20]]))
            if plan.warnings:
                parts.append(widgets.notice("warning", *plan.warnings))
            if plan.problems:
                parts.append(widgets.notice("error", label(say("window.it_cant_be_sent_now"), "heading"),
                                            *plan.problems))
            confirm = button(say("window.send_it"), lambda: self.send(game, sending), "main", "send")
            self.guard(confirm, not plan.problems)
            parts.append(card(label(say("window.the_game_itself_is_not_changed_its"), "quiet"),
                              buttons=[confirm, button(say("common.cancel"), lambda: self.show_game(game))]))
            self.show_page(say("window.send_2", game=game.name), parts, lambda: self.show_game(game))

        self.work(lambda: self.backend.send_plan(game.name, installer, as_name, include), arrived)

    def send(self, game, sending):
        if self.preview:
            return

        def then(result):
            if isinstance(result, transfers.Stopped):
                self.show_outcome(say("window.send_2", game=game.name), say("window.stopped"), say(
                    "window.nothing_was_sent"), button(say("common.ok"), lambda: self.show_game(game), "main"), sign="x")
                return
            self.show_sent(game)

        self.run_copy(say("window.sending", game=game.name), say("window.copying_it_into_the_transfer_folder_and"),
                      lambda progress: self.backend.send(sending, progress), then)

    def show_sent(self, game=None):
        """The games that this device sent, and how far each is."""
        back = (lambda: self.show_game(game)) if game else self.show_devices

        def arrived(found):
            parts = [self.travel_card(out) for out in found] or [widgets.picture_card(
                widgets.tile("send"), label(say("window.no_games_are_on_their_way"), "heading"), label(
                    say("window.once_a_game_is_installed_on_the"), "quiet"))]
            self.show_page(say("window.games_on_their_way"), parts
                           + [card(buttons=[button(say("common.ok"), back, "main")])],
                           back)
            self.follow = lambda: self.follow_moving(self.backend.outgoing, found, arrived)

        self.work(self.backend.outgoing, arrived)

    # ------------------------------------------------------------ verify, repair and reinstall

    def from_other_card(self, item, info):
        """On the page of a game that came from another device."""
        parts = [label(say("window.from_2", device=info.sender), "heading"), widgets.state_line("down", say(
            "window.installed_on_files_verify_files_compares", time=transfers.when(info.installed),
            count=info.files))]
        buttons = []
        if info.arriving:
            parts.append(widgets.state_line("wait", say("window.files_that_were_sent_again_are_arriving"), "wait"))
        elif info.asked:
            parts.append(label(say("window.was_asked_for_files", device=info.sender, count=info.asked_files)
                               if info.asked == packing.REPAIR
                               else say("window.was_asked_for_the_whole_game", device=info.sender), "quiet"))
            parts += request_status(info.sender, info.status, info.asked_at)
            buttons.append(button(say("window.dont_ask_any_more"), lambda: self.forget_request(item, info.request)))
        elif info.problem:
            parts.append(widgets.state_line("x", say(
                "window.could_not_send_them_again", device=info.sender, problem=info.problem), "bad"))
            buttons.append(button(say("common.ok"), lambda: self.forget_request(item, info.request)))
        return card(*parts, buttons=buttons)

    def forget_request(self, item, request_id):
        if not self.preview:
            self.work(lambda: self.backend.forget_request(request_id), lambda _: self.show_game(item))

    def verify(self, item):
        title = say("window.verifying", game=item.name)

        def then(found):
            if isinstance(found, transfers.Stopped):
                self.show_game(item)
                return
            self.show_verified(item, found)

        self.run_copy(title, say("window.reading_every_file_that_was_sent_nothing"),
                      lambda progress: self.backend.verify(item.app_id, progress), then)

    def show_verified(self, item, found):
        back = lambda: self.show_game(item)  # noqa: E731
        if not found.wrong:
            self.show_outcome(item.name, say("window.all_files_are_as_they_were_sent"),
                              say("window.files_were_compared", count=found.total),
                              button(say("common.ok"), back, "main"), back=back)
            return

        def ask(mode):
            if self.preview:
                return
            self.work(lambda: self.backend.ask_again(item.app_id, mode, found.wrong), lambda text: self.show_outcome(
                item.name, say("window.asked"), text, button(say("common.ok"), back, "main"), back=back))

        lines = [widgets.state_line("x", say("window.missing", file=name)) if name in found.missing else
                 widgets.state_line("edit", say("window.changed", file=name))
                 for name in found.wrong[:30]]
        if len(found.wrong) > 30:
            lines.append(label(say("common.and_more", count=len(found.wrong) - 30), "quiet"))
        repair = button(say("window.repair_files", count=len(found.wrong)), lambda: ask(packing.REPAIR), "main")
        again = button(say("window.reinstall_the_whole_game"), lambda: ask(packing.REINSTALL))
        for made in (repair, again):
            self.guard(made)
        self.show_page(item.name, [
            card(widgets.with_sign(widgets.Sign("warn", "wait"), label(say(
                "window.files_of_differ_from_the_ones_that", count=len(found.wrong), total=found.total),
                "heading"), gap=14), *lines),
            card(label(say("window.repair_the_other_device_sends_only_these"),
                       "quiet"),
                 buttons=[repair, again, button(say("common.cancel"), back)])], back)

    def show_put_back(self, path):
        def arrived(change):
            if change.problems:
                self.show_change(change, lambda: change)
                return
            confirm = button(change.button, lambda: self.put_back(path, change.title), "main")
            self.guard(confirm)
            self.show_page(change.title, [
                *[card(*[label(note) for note in change.notes])] * bool(change.notes),
                widgets.steps_card(say("window.this_will_happen"), change.steps),
                card(buttons=[confirm, button(say("common.cancel"), self.go_back)])], self.go_back)

        self.work(lambda: self.backend.put_back_plan(path), arrived)

    def put_back(self, path, title):
        if self.preview:
            return

        def then(text):
            stopped = isinstance(text, transfers.Stopped)
            if stopped:
                text = say("window.nothing_was_changed_you_can_put_them")
            self.show_outcome(title, say("window.stopped") if stopped else say("window.done"), text,
                              button(say("common.ok"), self.go_back, "main"), sign="x" if stopped else "check")

        self.run_copy(say("window.putting_back", game=title), say("window.copying_the_files_that_were_sent_again"),
                      lambda progress: self.backend.put_back(path, progress), then)

    def send_again(self, item):
        if self.preview:
            return
        installer = None
        if self.backend.installer_wanted(item.asked):  # the other device asks for an installer
            installer = chooser.file(
                self, say("window.choose_the_installer_of", game=item.game), start_in(self.backend.settings.games),
                say("window.programs_exe_msi_bat_sh_all_files"))
            if not installer:
                return

        def then(result):
            if isinstance(result, transfers.Stopped):
                self.go_back()
                return
            self.show_sent()

        self.run_copy(say("window.sending_again", game=item.game), say("window.copying_it_into_the_transfer_folder"),
                      lambda progress: self.backend.send_again(item.asked, progress, installer), then)

    def show_install(self, path, choices):
        """How a game from another device would be installed. Each choice shows the page again."""
        def arrived(result):
            plan, chosen = result.plan, dict(choices)

            def again(**changes):
                chosen.update(changes)
                self.show_install(path, chosen)

            def browse():
                folder = chooser.folder(self, say("window.choose_the_folder_for_games"), result.place)
                if folder:
                    again(place=folder)

            def rename():
                text = chooser.name(self, say("window.its_name_in_steam"), plan.title)
                if text:
                    again(title=text)

            def next_account():
                accounts = result.accounts
                again(account=accounts[(accounts.index(plan.account) + 1) % len(accounts)])

            parts = [widgets.picture_card(
                         self.thumb(plan.title, 64, 96), label(say(
                             "window.from_3", device=result.sender, size=transfers.gb(plan.package.size)), "heading"),
                         widgets.state_line("folder", say("window.goes_to_2", folder=short(plan.target)))),
                     row(say("window.folder_for_games"), short(result.place), browse),
                     row(say("window.its_name_in_steam"), plan.title, rename)]
            if len(result.accounts) > 1:
                parts.append(row(say("window.steam_account"), plan.account, next_account))

            def switch():
                if plan.japanese or not self.backend.changes.windows:
                    again(japanese=not plan.japanese)
                else:
                    addgame.find_locale_emulator(self, lambda program: again(japanese=True, leproc=program),
                                                 lambda: self.show_install(path, chosen))

            windows = self.backend.changes.windows
            older = [] if windows else [addgame.older_row(plan.older, lambda: again(older=not plan.older))]
            parts += [label(say("common.should_it_start_with_a_japanese_locale"), "heading"), widgets.rows_card([
                addgame.locale_row(plan.japanese, switch, windows, plan.target / plan.package.exe), *older,
                widgets.Switch(say("window.sync_its_saves"), plan.sync, lambda: again(sync=not plan.sync))])]

            def pictures_chosen(changed):
                art = dict(plan.art)
                for slot, data in changed:
                    if data is None:
                        art.pop(slot, None)
                    else:
                        art[slot] = data
                again(art=art)

            def choose_pictures():
                from . import artpages
                artpages.ArtPages(self, plan.title, None, lambda: self.show_install(path, chosen),
                                  pictures_chosen, "", dict(plan.art)).start()

            names = [slot.in_text for slot in pictures_slots() if slot.key in plan.art]
            shown = commas(names).capitalize()
            parts.append(row(say("window.pictures_in_steam"), say("window.none_yet") if not names
                             else say("window.from_4", pictures=shown, device=result.sender) if "art" not in chosen
                             else say("window.chosen_here", pictures=shown), choose_pictures))
            if plan.notes:
                parts.append(card(*[label(note, "quiet") for note in plan.notes]))
            if plan.problems:
                parts.append(widgets.notice("error", label(say("window.it_cant_be_installed_now"), "heading"),
                                            *plan.problems))
            else:
                parts.append(widgets.steps_card(
                    say("window.this_will_happen"), [short_text(step) for step in plan.steps()]))
            confirm = button(say("window.install_it"), lambda: self.install(result), "main", "down")
            self.guard(confirm, not plan.problems)
            parts.append(card(buttons=[confirm, button(say("common.cancel"), self.go_back)]))
            self.show_page(say("window.install", game=plan.package.title), parts, self.go_back)

        self.work(lambda: self.backend.install_plan(path, **choices), arrived)

    def install(self, result):
        if self.preview:
            return
        title = say("window.installing", game=result.plan.title)

        def then(outcome):
            if isinstance(outcome, transfers.Stopped):
                self.show_outcome(title, say("window.stopped"), say("window.nothing_was_installed_you_can_install_it"),
                                  button(say("common.ok"), self.go_back, "main"), sign="x")
                return
            self.reload(addgame.AddGame(self).show_steam)

        self.run_copy(title, say("window.copying_it_out_of_the_transfer_folder"),
                      lambda progress: self.backend.install(result, progress), then)

    def state_of(self, item):
        """Return (the group that a game is listed in, its state in words, icon, colour)."""
        state = item.state
        # The app doesn't look after the saves of an ordinary Steam Cloud game. One with a stand-in needs it.
        if state == backend.NOT_LINKED and item.cloud is True and not item.switched:
            state = backend.SHARED
        words, sign, ink = {
            backend.LINKED: (say("window.linked"), "check", "ok"),
            backend.LOST: (say("window.link_missing"), "warn", "bad"),
            backend.GONE: (say("window.linked_but_not_in_steam"), "warn", "wait"),
            backend.SHARED: (say("window.synced_by_steam_cloud"), "cloud", "sec"),
            backend.NOT_LINKED: (say("window.not_linked"), "wait", "wait"),
            backend.IGNORED: (say("window.not_asked_about"), "left", "sec"),
            backend.MISSING: (say("window.not_on_this_device"), "away", "sec"),
            backend.ADDED: (say("window.saves_not_synced"), "steam", "sec")}[state]
        if state == backend.MISSING and self.overview.unread:
            words, sign = say("window.not_known"), "x"
        if state == backend.LINKED and self.overview.missing:
            words, sign, ink = say("window.synced_folder_not_found"), "warn", "bad"
        return state, words, sign, ink

    def games_header(self, every):
        """The picture over the list, with what goes on now. every: show all notes, not only the first one"""
        notes = addgame.AddGame(self).notes()
        if not notes and not self.overview.rows:
            notes = [(say("window.your_list_is_empty_add_the_games"), None)]
        if not notes:
            return widgets.Header()
        lines = []
        for number, (words, action) in enumerate(notes if every else notes[:1]):
            buttons = [button(say("common.look_at_it"), action, "main" if not number else "")] if action else []
            if len(notes) > 1 and not every:
                buttons.append(button(say("window.show_more_notes", count=len(notes) - 1),
                                      lambda: self.show_games(True)))
            lines.append(widgets.beside(label(words, "says"), widgets.buttons_line(buttons, gap=12), least=200)
                         if buttons else label(words, "says"))
        return widgets.Header(widgets.Speech(*lines, margins=(24, 10, 14, 14), gap=12))

    def show_games(self, every=False):
        groups = {}
        for item in self.overview.rows:
            state, *look = self.state_of(item)
            urgent = state in (backend.LOST, backend.GONE)
            groups.setdefault("" if urgent else state, []).append((item, *look))
        content = [self.attention_card(self.overview.unread)] if self.overview.unread else []
        for state in ("", backend.LINKED, backend.SHARED, backend.NOT_LINKED, backend.ADDED, backend.IGNORED,
                      backend.MISSING):
            rows = groups.get(state)
            if rows:
                under = [label(say("window.games_whose_saves_are_not_synced_are"), "quiet")] \
                    if state == backend.ADDED else []
                content.append(widgets.group(
                    rows[0][1] if state else say("window.needs_attention"), *under, widgets.games_card([
                        widgets.GameRow(item.name, *look, lambda item=item: self.covers.get(item, 68),
                                        lambda item=item: self.show_game(item)) for item, *look in rows])))
        self.show_page(say("common.games"), content, place="games", wide=True, above=self.games_header(every), beside=[
            button(say("common.add_games"), self.add_games, "main"),
            button(say("common.put_a_new_game_into_steam"), addgame.AddGame(self).choose_exe),
            button(say("window.more"), self.show_more)])

    def show_more(self):
        """What is needed rarely."""
        self.show_page(say("window.more"), [
            widgets.big_choice("swap", say("common.switcheroos"), say(
                "window.should_a_game_from_steam_start_another"), switcheroo.Switcheroos(self).show),
            widgets.big_choice("folder", say("window.move_older_syncthing_folders"), say(
                "window.saves_that_you_already_sync_with_syncthing"), self.show_older_folders),
            widgets.big_choice("history", say("add_game.restore_an_older_list"), say(
                "window.go_back_to_an_older_steam_list"), addgame.AddGame(self).show_backups)], self.show_games)

    def show_older_folders(self):
        """Folders that the user synced by hand before, and what can be done with them."""
        def arrived(result):
            folders, others = result
            parts = [label(say("window.saves_that_you_already_sync_with_syncthing"), "quiet")]
            for old in folders:
                parts.append(widgets.picture_card(
                    self.thumb(old.game.name) if old.game else widgets.tile("folder"),
                    label(old.game.name if old.game else old.name, "heading"),
                    label(say("window.syncthing_folder_in", name=old.name, folder=short(old.path)), "quiet"),
                    *([widgets.state_line("x", short_text(old.problem), "bad")] if old.problem else []),
                    buttons=[] if old.problem else [button(say("window.move_it"), lambda old=old: self.propose(
                        lambda: self.backend.move(old.id)), "main")]))
            if not folders:
                parts.append(widgets.picture_card(widgets.tile("folder"), label(
                    say("window.no_older_folder_was_found"), "heading"), label(
                    say("window.none_of_your_syncthing_folders_holds_the"), "quiet")))
            if others:
                parts.append(label(say("window.other_syncthing_folders_hold_no_saves_of", count=others), "quiet"))
            self.show_page(say("window.older_syncthing_folders"), parts, self.show_games)

        self.work(self.backend.older_folders, arrived)

    def add_games(self):
        """Let the user pick games in a pop-up. Nothing is added before they confirm it there."""
        def arrived(picks):
            self.picker = picker.Picker(picks, self, self.preview)
            self.picker.accepted.connect(add)
            self.picker.finished.connect(self.picker.deleteLater)
            self.picker.open()

        def add():
            chosen = list(self.picker.chosen)
            if self.preview or not chosen:
                return
            if self.tasks:  # a quiet look for news. Never lose what the user confirmed
                QtCore.QTimer.singleShot(50, self, lambda: start(chosen))
            else:
                start(chosen)

        def start(chosen):
            self.work(lambda: self.backend.do(self.backend.add_games(chosen)),
                      lambda text: self.reload(self.home if self.first_run else self.show_games))

        self.work(self.backend.picks, arrived)

    def follow_files(self, name, shown, show):
        """Show the save files of a game again if they changed, such as by another device."""
        page = self.page

        def arrived(found):
            # A problem is often only a folder that is just being replaced.
            if self.page is page and found != shown and not found.problem and not self.touched():
                self.show_in_place(lambda: show(found))

        self.work(lambda: self.backend.files(name), arrived, quiet=True)

    def show_game(self, item):
        if item.app_id and item.state != backend.MISSING:
            self.work(lambda: self.backend.from_other(item.app_id), lambda info: self._show_game(item, info))
        else:
            self._show_game(item, None)

    def guard(self, made, able=True):
        """Turn off a button that would change something, if this is only a preview. The main one says why."""
        if self.preview and made.objectName() == "main":
            made.setText(say("window.not_in_preview", action=made.text()))
        made.setEnabled(able and not self.preview)
        return made

    def saves_box(self, icon, heading, *texts, buttons=()):
        """The speech box that says how the saves of a game are."""
        head = widgets.with_sign(widgets.Sign(icon, "white", 34), label(heading, "heading"), gap=14)
        return widgets.Speech(head, *[label(words) for words in texts if words], buttons=buttons, margins=(24, 18, 24, 22))

    def _show_game(self, item, info):
        """info: a backend.FromOther, if the game came from another device"""
        name, here = item.name, item.app_id and item.state != backend.MISSING
        if item.state == backend.SHARED:
            switcheroo.Switcheroos(self).show_saves(int(item.key.partition("-")[2]), name, self.show_games)
            return

        def beside():
            left = []
            if item.app_id:
                left.append(button(say("edit_game.edit"), editgame.EditGame(self, item).show, icon="edit"))
            if here and self.overview.transfer:
                left.append(button(say("window.send_it"), lambda: self.show_send(item), icon="send"))
            if info:
                left.append(button(say("window.verify_files"), lambda: self.verify(item), icon="verify"))
            if item.app_id or item.state not in (backend.ADDED, backend.GONE) and not self.overview.unread:
                left.append(button(say("window.uninstall_or_remove"), lambda: self.show_uninstall(item), "delete"))
            for made in left:
                made.left = True
            return [widgets.Cover(name, lambda: self.covers.get(item, 386)), *left]

        def show(*right):
            more = [self.from_other_card(item, info)] if info else []
            if item.elsewhere and item.state not in (backend.LINKED, backend.LOST, backend.GONE):
                # A device that links the game would put it back.
                more.append(label(backend.stays_listed(item.elsewhere), "quiet"))
            self.show_page(name, [widgets.columns(beside(), [*right, *more])], self.show_games, wide=True)

        if item.state == backend.LOST:
            show(self.saves_box("warn", say("window.the_link_to_the_synced_saves_is"),
                                say("window.this_can_happen_after_a_reinstall_the"), item.saves,
                                buttons=self.lost_buttons(name)))
        elif item.state == backend.GONE:
            show(self.saves_box("warn", say("window.this_game_is_not_in_steam_here"),
                                say("window.its_saves_are_still_linked_if_you"), item.saves, buttons=[
                button(say("common.stop_entrusting"), lambda: self.propose(lambda: self.backend.let_go(item.link)),
                       "main")]))
        elif item.state == backend.LINKED and self.overview.missing:
            show(self.saves_box("warn", say("window.the_synced_folder_cant_be_found"),
                                say("window.it_should_be_at_is_the_drive", folder=self.overview.missing),
                                say("window.this_games_saves_are_in_there_so")))
        elif item.state == backend.LINKED:
            self.show_entrusted(item, show)
        elif item.installer:
            self.show_page(name, [addgame.AddGame(self).installer_card(*waits) for waits in
                                  self.overview.steam.installers if waits[0] == item.installer], self.show_games)
        elif item.state == backend.ADDED:
            add = button(say("window.add_it_to_your_list"), lambda: self.work(
                lambda: self.backend.do(self.backend.add_games([item.app_id])),
                lambda text: self.reload(self.show_games)), "main")
            self.guard(add)
            show(self.saves_box("steam", say("window.the_app_does_not_sync_its_saves"),
                                say("window.this_game_is_only_in_steam_on"), buttons=[add]))
        elif item.state == backend.MISSING and self.overview.unread:
            show(self.saves_box("x", say("window.the_app_cant_tell_if_this_game"),
                                say("window.it_cant_read_steams_list_of_games")))
        elif item.state == backend.MISSING:
            self.show_missing(item, show)
        else:
            self.show_not_entrusted(item, show)

    def show_entrusted(self, item, show):
        name, trouble = item.name, self.overview.trouble

        def arrived(found):
            def leave_out(file):
                self.propose(lambda: self.backend.leave_out(name, [file]))

            def sync_again(file):
                self.propose(lambda: self.backend.sync_again(name, file))

            right = [self.saves_box(
                "warn" if trouble else "check",
                say("window.the_saves_are_linked_but_not_syncing") if trouble else say("window.the_saves_are_synced"),
                "" if trouble else say("window.syncthing_is_syncing_them"), buttons=[
                    button(say("window.restore_an_older_save"), lambda: self.show_older(name), "main"),
                    button(say("window.take_the_saves_back"), lambda: self.propose(
                        lambda: self.backend.unlink(name)))]),
                file_list(say("window.save_files_newest_first"), found.synced, found.problem,
                          (say("window.dont_sync"), leave_out), place=item.saves)]
            if found.left_out:
                right.append(file_list(say("window.not_synced_each_device_keeps_its_own"), found.left_out,
                                       action=(say("window.sync_again"), sync_again)))
            show(*right)
            self.follow = lambda: self.follow_files(name, found, arrived)

        self.work(lambda: self.backend.files(name), arrived)

    def show_missing(self, item, show):
        """A game of the list that is not in Steam on this device."""
        name, buttons = item.name, []
        number = next((number for number, title, _ in self.overview.steam.installers
                       if saves.title(title) == saves.title(name)), None)
        if number is not None:
            self.show_page(name, [addgame.AddGame(self).installer_card(number, name, False)], self.show_games)
            return
        if item.key.startswith("name-"):  # not a game from Steam
            buttons.append(button(say("window.put_it_into_steam_here"), lambda: addgame.AddGame(
                self, name).choose_exe(), "main"))

        def arrived(asked):
            request, problem, arriving = asked
            right = [self.saves_box("away", say("window.this_game_is_not_in_steam_on"),
                                    say("window.it_is_on_the_list_because_of"), buttons=buttons)]
            if arriving:
                right.append(widgets.group(say("window.on_its_way"), self.incoming_card(arriving)))
            elif request:
                right.append(card(label(say("window.asked_for_it"), "heading"), *request_status(
                    request["to_name"], request["status"], request["asked"]), buttons=[
                    button(say("window.dont_ask_any_more"), lambda: self.work(
                        lambda: self.backend.forget_request(request["id"]), lambda _: self.show_game(item)))]))
            elif can_get:
                right.append(card(
                    label(say("window.get_it_from_another_device"), "heading"),
                    *([widgets.state_line("x", problem, "bad")] if problem else []),
                    label(say("window.the_other_device_sends_a_copy_of"), "quiet"),
                    buttons=[made for device in item.holders for made in (
                        button(say("window.get_it_from", device=device), lambda device=device: self.propose(
                            lambda: self.backend.ask_for_game(item.key, device))),
                        button(say("window.get_its_installer_from", device=device),
                               lambda device=device: self.propose(
                            lambda: self.backend.ask_for_game(item.key, device, installer=True))))]))
            show(*right)
            if request or arriving:  # show how far it is, as it goes
                self.follow = lambda: self.follow_moving(
                    lambda: self.backend.asked_for_game(item.key), asked, arrived)

        # Devices that have it in Steam say so in their notes. Games from Steam come from Steam.
        can_get = bool(self.overview.transfer and item.holders and item.key.startswith("name-"))
        if can_get:
            self.work(lambda: self.backend.asked_for_game(item.key), arrived)
        else:
            arrived((None, "", None))

    def show_not_entrusted(self, item, show):
        """A game whose saves only are on this device, or with Steam."""
        name, ignored = item.name, item.state == backend.IGNORED
        if item.cloud is True and item.switched:
            show(self.saves_box("cloud", say("window.the_app_does_not_sync_the_saves"),
                                say("window.steam_cloud_only_syncs_the_saves_of"), buttons=[
                button(say("common.its_saves"), lambda: switcheroo.Switcheroos(self).show_saves(
                    item.switched, name, lambda: self.show_game(item)), "main")]))
        elif item.cloud is not False:
            show(self.saves_box(
                "cloud" if item.cloud else "x", say("window.the_app_does_not_sync_the_saves"),
                say("window.this_game_uses_steam_cloud_so_steam") if item.cloud else
                say("window.the_app_cant_tell_if_this_game_2"),
                buttons=[button(say("common.link_the_saves"), lambda: self.show_folders(name))]))
        else:  # the app never asks about the others by itself
            entrust = button(say("common.use_the_entrusted_saves"), lambda: self.propose(
                lambda: self.backend.accept(name))) if item.elsewhere else button(
                say("common.link_the_saves"), lambda: self.show_folders(name))
            show(self.saves_box(
                "left" if ignored else "wait", say("window.not_asked_about") if ignored else say("window.not_linked"),
                say("window.the_app_does_not_ask_about_this") if ignored else
                say("window.link_them_to_share_them_with_your"), buttons=[entrust, button(
                    say("window.ask_about_it_again") if ignored else say("window.dont_ask_about_this_game"),
                    lambda: self.ignore(name, not ignored))]), file_list(say("window.save_files_newest_first"), ()))

    def show_devices(self):
        def arrived(devices, sent):
            offers = [self.offer_card(pairing.Offer(d.id, d.name, d.offers_saves, d.offers_games))
                      for d in devices.others if d.offers_saves or d.offers_games]
            others = [self.device_card(d, devices) for d in devices.others]
            if not self.overview.vnsaves:
                # If Syncthing has the folder, it only has to come back.
                top = offers + [self.missing_card()] * bool(self.overview.missing) \
                    + [self.setup_card()] * (not self.overview.missing or not devices.path)
                cards = others
            else:
                top = [widgets.notice("error", label(say("common.your_saves_are_not_syncing"), "heading"),
                                      devices.trouble)] * bool(devices.trouble) \
                    + [widgets.notice("warning", devices.warning)] * bool(devices.warning) + offers
                cards = [self.own_card(devices), *others, self.transfer_card(devices, sent)]
            self.show_page(say("window.devices"), top + [widgets.held(widgets.Tiles(), *cards)] * bool(cards),
                           place="devices", beside=[
                               button(say("common.add_a_device"), self.add_device, "main", "plus")])
            # Devices come and go, and get their saves, while the user looks at this page.
            self.follow = lambda: self.follow_moving(look, (devices, sent), lambda new: arrived(*new))

        def look():
            return self.backend.devices(), self.backend.outgoing()

        self.nav["devices"].setChecked(self.place == "devices")
        self.work(look, lambda result: arrived(*result))

    def own_card(self, devices):
        keeps = devices.keeps
        return widgets.facts_card(self.own_sign(), say("common.this_device"), [
            widgets.state_line("folder", say("window.saves_are_in", folder=devices.path)),
            widgets.state_line("history", say("window.keeps_old_versions") if keeps
                               else say("window.keeps_no_old_versions"), "ok" if keeps else "wait")], [
            button(say("window.stop_keeping_old_versions") if keeps else say("window.keep_old_versions"),
                   lambda: self.propose(lambda: self.backend.setup(keeps=not keeps)))])

    def add_device(self):
        pairpages.Pairing(self).start()

    def add_phone(self):
        pairpages.Phone(self).start()

    def add_always_on(self):
        pairpages.AlwaysOn(self).start()

    def show_uninstall(self, item):
        """Let the user choose: uninstall the game from this device, or take it off the list."""
        here = item.app_id and item.state != backend.MISSING  # a game from Steam is uninstalled in Steam
        listed = item.state != backend.ADDED
        # The backend refuses it then too, because a device that uses the entrusted saves needs the game listed.
        entrusted = item.state in (backend.LINKED, backend.LOST, backend.GONE) or item.elsewhere

        def arrived(result):
            ticks, details = {}, []

            def tick(key, words, place, why=""):
                ticks[key] = widgets.Tick(words, place is not None, say(
                    "window.folder_and_size", folder=short(place), size=storage.amount(plan.sizes[place])) if place else why)
                ticks[key].setEnabled(place is not None)
                return ticks[key]

            if result:
                plan = result[1]
                place = plan.installer.folder if plan.installer else None
                details.append(tick("folder", say("window.delete_the_games_folder"), plan.folder, plan.kept))
                prefix = tick("prefix", say("window.delete_its_proton_prefix"), plan.prefix)
                installer = tick("installer", say("window.delete_its_installer"), place, plan.installer_why)
                if place or plan.installer_why:
                    details.append(installer)
                if plan.prefix:
                    details.append(prefix)
                ticks["for_good"] = widgets.Tick(say("common.delete_for_good"), True, say(
                    "window.untick_it_to_move_them_to_the", bin=deleting.bin_name()))
                details.append(ticks["for_good"])
            ticked = widgets.box(QtWidgets.QVBoxLayout, *details)
            first = widgets.ChoiceCard(
                say("window.uninstall_from_this_device"), label(say("window.the_game_is_removed_from_steam_on")), ticked,
                label(say("window.what_looks_like_a_save_is_backed_up"), "quiet"))
            locked = [widgets.with_sign(widgets.Sign("lock", "sec"), label(
                say("window.take_its_saves_back_first"), "strong"))] if entrusted else []
            second = widgets.ChoiceCard(
                say("window.take_this_game_off_your_list"), label(say("window.the_game_leaves_your_list"), "quiet"), *locked)
            uninstall, remove = first.choice, second.choice
            both = QtWidgets.QButtonGroup(first)  # they are on two cards
            both.addButton(uninstall)
            both.addButton(remove)
            remove.setEnabled(not entrusted)
            uninstall.toggled.connect(ticked.setEnabled)
            parts = [first] * bool(result) + [second] * listed
            (uninstall if result else remove).setChecked(bool(result) or not entrusted)

            def make():
                if remove.isChecked():
                    return self.backend.remove_game(item.key)
                change = self.backend.uninstall(item.app_id, ticks["folder"].isChecked(),
                                                ticks["prefix"].isChecked(), ticks["for_good"].isChecked(),
                                                ticks["installer"].isChecked())
                change.row = item  # Cancel goes back to its page
                return change

            make.cards = first, second  # one that is not shown has to stay too

            go_on = button(say("common.continue"), lambda: self.propose(make), "main")
            go_on.setEnabled(bool(result) or not entrusted)
            parts.append(widgets.box(
                QtWidgets.QVBoxLayout, card(buttons=[go_on, button(say("common.cancel"), lambda: self.show_game(item))]),
                label(say("window.next_a_page_shows_each_step"), "quiet"), gap=10))
            self.show_page(say("window.about", text=say("window.uninstall_or_remove"), name=item.name),
                           parts, lambda: self.show_game(item))

        if here:
            self.work(lambda: self.backend.uninstall_choices(item.app_id), arrived)
        else:
            arrived(None)

    def show_storage(self, group=None):
        """The overview, or with group what one game takes ("" for what belongs to no game)."""
        def tick():
            made = widgets.Tick(say("common.delete_for_good"), self.delete_for_good, say(
                "window.untick_it_to_move_what_you_delete", bin=deleting.bin_name()))
            made.toggled.connect(lambda on: setattr(self, "delete_for_good", bool(on)))
            return made

        def arrived(result):
            groups, others, problem = result
            self.storage_back = lambda: self.show_storage(group)
            top = [widgets.notice("error", problem)] if problem else []
            if group is None:
                self.show_page(say("common.storage"), top + self.storage_overview(groups, others, tick()),
                               place="storage")
                return
            found = next((g for g in groups if g.key == group), None)
            if group == "":
                parts, title = self.storage_kinds("", others), say("window.not_about_one_game")
            elif found is None:
                parts, title = [card(label(say("window.nothing_is_kept_for_this_game_any"),
                                           "quiet"))], say("common.storage")
            else:
                parts, title = self.storage_game(found), found.label
            self.show_page(title, [*top, card(tick(), margins=(14, 10, 22, 10)), *parts],
                           self.show_storage, place="storage")

        self.work(self.backend.storage_page, arrived)

    def storage_overview(self, groups, others, tick):
        def of(kind):
            return sum(i.size for g in groups for i in g.items if i.kind == kind) \
                + sum(i.size for i in others if i.kind == kind)

        def about(title, size):
            return say("window.about", text=title, name=storage.amount(size))

        kinds = {kind: title for kind, (title, _) in storage.kinds().items()}
        totals = [("games", say("window.game_files"), sum(g.files for g in groups)),
                  ("storage", say("window.synced_saves"), sum(g.saves for g in groups))]
        totals += [(STORED[kind], title, of(kind)) for kind, title in kinds.items()]
        totals = [widgets.amount_card(icon, title, storage.amount(size)) for icon, title, size in totals if size]
        parts = [label(say("window.what_the_app_looks_after_on_this"), "quiet"),
                 widgets.held(widgets.Tiles(210, 3, 16), *totals) if totals
                 else card(label(say("window.nothing_yet"), "quiet"))]
        rows = []
        for g in groups:
            sizes = [about(say("window.game_files"), g.files)] * bool(g.files) \
                + [about(say("window.synced_saves"), g.saves)] * bool(g.saves)
            for kind, title in kinds.items():
                size = sum(i.size for i in g.items if i.kind == kind)
                sizes += [about(title, size)] * bool(size)
            rows.append(widgets.storage_row(self.thumb(g.title), g.label, sizes or [storage.amount(0)], button(
                say("window.delete"), lambda g=g: self.show_storage(g.key), "delete")))
        if others:
            rows.append(widgets.storage_row(
                widgets.tile("storage"), say("window.not_about_one_game"),
                [about(say("window.steam_backups_leftovers_and_the_apps_own"), sum(i.size for i in others))],
                button(say("window.delete"), lambda: self.show_storage(""), "delete")))
        if rows:
            parts.append(widgets.rows_card(rows, label(say("common.games"), "heading"), tick))
        return parts

    def storage_game(self, found):
        parts = []
        if found.folder or found.files or found.note:
            text = say("window.in", size=storage.amount(found.files), folder=short(found.folder)) if found.files \
                else found.note or say("window.not_counted")
            buttons = []
            if found.app_id and found.files:
                row_item = next((r for r in self.overview.rows if r.app_id == found.app_id), None)
                if row_item:
                    buttons.append(button(say("window.uninstall"), lambda: self.show_uninstall(row_item)))
            elif found.from_steam:
                text = sentences(text, say("window.it_is_from_steam_uninstall_it_there"))
            parts.append(card(label(say("window.game_files"), "heading"), label(text, "quiet"), buttons=buttons))
        if found.linked:
            parts.append(card(label(say("window.synced_saves"), "heading"), label(
                say("window.they_are_never_deleted_here_stop_syncing", size=storage.amount(found.saves)), "quiet")))
        return parts + self.storage_kinds(found.title, found.items)

    def storage_kinds(self, group, items):
        """A card for each kind of what can be deleted, with its items behind Show each."""
        def delete(**what):
            self.propose(lambda: self.backend.delete_plan(for_good=self.delete_for_good, group=group, **what))

        parts = []
        for kind, (title, text) in storage.kinds().items():
            found = sorted((item for item in items if item.kind == kind), key=lambda i: -i.when)
            if not found:
                continue
            at_once = kind in (storage.VERSIONS, storage.NOTES)  # one line per game says it all
            many = sum(len(i.parts) for i in found) if at_once else len(found)
            free = [item for item in found if not item.blocked]
            buttons = [button(say("window.delete_all"), lambda kind=kind: delete(kind=kind), "delete")] if free else []
            if free and kind not in (storage.TRANSFER, storage.INSTALLERS):
                age = widgets.DropDown()
                for days, words in ages():
                    age.addItem(words, days)
                age.setAccessibleName(say("window.older_than"))
                buttons += [age, button(say("window.delete_these"), lambda kind=kind, age=age: delete(
                    kind=kind, before=time.time() - age.currentData() * 86400), "delete")]
            lines = []
            for item in found:
                line = label(say("window.text", size=storage.amount(item.size),
                                 item=count(len(item.parts), "files") if at_once else item.title,
                                 date=formats.day(item.when), text=sentences(item.text, item.blocked)), "quiet")
                if not item.blocked:
                    one = button(say("window.delete"), lambda item=item: delete(keys=[item.key]), "delete")
                    one.setAccessibleName(say("window.delete_2", game=item.title, time=formats.full(item.when)))
                    line = widgets.beside(line, one)
                lines += [widgets.rule(), line]
            each = widgets.box(QtWidgets.QVBoxLayout, *lines, gap=10)
            each.hide()
            show = button(say("window.show_each"), lambda: None, "", "down")
            show.clicked.connect(lambda _=False, each=each, show=show: (
                each.show(), show.hide(), (each.findChild(QtWidgets.QPushButton) or self.page).setFocus()))
            show.setVisible(not at_once)
            parts.append(card(
                label(say("window.about", text=title, name=storage.amount(sum(i.size for i in found))), "heading"),
                label(say("window.files_2", count=many, text=text) if at_once
                      else say("window.items", count=many, text=text), "quiet"),
                each, buttons=buttons + [show] * (not at_once)))
        if not parts:
            parts.append(card(label(say("window.nothing_here_can_be_deleted"), "quiet")))
        return parts

    def show_settings(self):
        def line(title, text, *buttons):
            words = [label(title, "strong"), *([label(text, "quiet")] if text else [])]
            made = widgets.beside(widgets.box(QtWidgets.QVBoxLayout, *words),
                                  widgets.buttons_line(buttons, gap=12), least=250)
            made.layout().setContentsMargins(0, 10, 0, 10)
            return made

        def options(title, choices, now, choose):
            """choices: (value, text, icon)"""
            made = [widgets.option(words, lambda value=value: choose(value), value == now, sign)
                    for value, words, sign in choices]
            for one in made:
                one.setAccessibleName(commas((title, one.words())))
                one.setEnabled(not self.preview)
            return made

        def look(**changes):
            for name, value in changes.items():
                setattr(self.backend.settings, name, value)
            if "language" in changes:
                text.use_setting(changes["language"])
            self.dress()
            self.show_in_place(self.show_settings)

        def arrived(result):
            state, (can_send, sent), has_key, can_uninstall = result
            system, settings = say("window.same_as_the_system"), self.backend.settings
            lines = [
                line(say("window.theme"), "", *options(say("window.theme"), (
                    (theme.LIGHT, say("window.light"), "sun"), (theme.DARK, say("window.dark"), "moon"),
                    (theme.SYSTEM, system, "monitor")), settings.theme, lambda value: look(theme=value))),
                line(say("window.language"), say("window.this_is_the_language_of_the_app"), *options(
                    say("window.language"), (*((key, name, "") for key, name in text.LANGUAGES.items()),
                                             (text.SYSTEM, system, "monitor")),
                    settings.language, lambda value: look(language=value)))]
            if state is not None:
                def choose(words, on, name=""):
                    return button(words, lambda: self.propose(lambda: self.backend.start_at_login(on)), name)

                buttons = [choose(say("window.start_at_login"), True, "main")] if state == startup.OFF else [
                    choose(say("window.stop_starting_at_login"), False)]
                if state == startup.OLD:
                    buttons.insert(0, choose(say("window.use_this_version"), True, "main"))
                lines.append(line(say("window.start_when_you_log_in"), {
                    startup.ON: say("window.on_the_app_looks_after_your_saves"),
                    startup.OLD: say("window.on_but_with_another_version_of_the"),
                    startup.OFF: say("window.off_saves_are_only_looked_after_while")}[state], *buttons))
            lines.append(line(say("window.version_of_the_app"), __version__))
            if can_send:
                lines.append(line(say("window.send_this_build_to_your_other_devices"), sentences(
                    say("window.this_build_was_sent_on_at", date=formats.day(sent), time=formats.clock(sent))
                    if sent else say("window.not_sent_yet"), say("window.they_only_install_it_once_you_confirm")),
                    button(say("window.send_again") if sent else say("common.send_this_build"),
                           lambda: self.propose(self.backend.send_build))))
            if self.overview.transfer:
                ask, title = settings.ask_before_sending_again, say("window.files_that_another_device_asks_for_again")
                lines.append(line(title, sentences(
                    say("window.when_verify_files_on_another_device_finds"),
                    say("window.this_device_asks_you_first_under_needs") if ask else
                    say("window.this_device_sends_them_by_itself")), *options(title, (
                        (False, say("window.send_them_by_itself"), ""), (True, say("window.ask_me_first"), "")),
                        ask, lambda value: self.work(lambda: self.backend.set_ask_before_sending_again(value),
                                                     lambda _: self.show_in_place(self.show_settings)))))
            if has_key:
                forget = button(say("window.forget_the_key"), lambda: self.work(
                    lambda: self.backend.set_grid_key(""), lambda key: self.show_settings()))
                self.guard(forget)
                lines.append(line("SteamGridDB", say("window.your_key_for_pictures_is_kept_on"), forget))
            content = [widgets.rows_card(lines)]
            if settings.left:
                content.insert(0, self.turned_off_card())
            else:
                stop = button(say("window.stop_using_it_here"), lambda: self.propose(self.backend.leave), "delete", "power")
                content.append(card(widgets.beside(widgets.box(
                    QtWidgets.QVBoxLayout, label(say("window.stop_using_shiroha_chan_on_this_device"), "heading"),
                    label(say("window.every_linked_game_uses_its_own_save"), "quiet"), gap=6), stop)))
            if can_uninstall:
                remove = button(say("removing.uninstall_more"), lambda: self.work(
                    self.backend.start_uninstaller, lambda _: self.close()), "delete", "bin")
                self.guard(remove)
                content.append(card(widgets.beside(widgets.box(
                    QtWidgets.QVBoxLayout, label(say("removing.uninstall_shiroha_chan"), "heading"),
                    label(say("removing.saves_go_back_first"), "quiet"), gap=6), remove)))
            self.show_page(say("common.settings"), content, place="settings")

        self.nav["settings"].setChecked(self.place == "settings")
        self.work(lambda: (self.backend.login_state() if startup.supported() else None, self.backend.build_sent(),
                           bool(self.backend.settings.grid_key), self.backend.can_uninstall()), arrived)

    def transfer_card(self, devices, sent=()):
        if not devices.transfer:
            return widgets.facts_card("", say("window.sending_games"), [
                label(say("window.not_set_up_on_this_device_yet"), "quiet")], [
                button(say("window.set_up_sending_games"), self.start_transfer_setup)])
        lines = [widgets.state_line("folder", say("window.games_go_through", folder=devices.transfer)),
                 widgets.state_line("send", say("window.games_on_their_way_2", count=len(sent)))
                 if sent else widgets.state_line("check", say("window.no_games_are_on_their_way_2"))]
        buttons = [button(say("common.look_at_them"), self.show_sent)] if sent else []
        if devices.no_room:
            lines.append(widgets.state_line("warn", say("window.games_can_fill_this_drive_until_saves"), "wait"))
            buttons.append(button(say("window.keep_room_for_saves"),
                                  lambda: self.propose(self.backend.setup_transfer)))
        return widgets.facts_card("", say("window.sending_games"), lines, buttons)

    def choose_gets(self, device):
        """device: the ID of a paired device"""
        pairpages.Gets(self, device).start()

    def offer_card(self, offer):
        return widgets.picture_card(
            widgets.tile(device_sign(offer.name)), label(offer.text, "heading"),
            label(say("common.nothing_is_shared_until_you_agree"), "quiet"),
            buttons=[button(say("common.look_at_it"), lambda: self.choose_gets(offer.id), "main")])

    def device_card(self, device, devices):
        """How another device is: what it has, what it keeps and what it gets."""
        line = widgets.state_line
        choose = [button(say("common.choose_what_it_gets"), lambda: self.choose_gets(device.id))]
        if not device.shared:
            lines = [line("games", say("window.gets_games_but_not_the_saves"))] if device.games else [
                line("x", say("window.gets_nothing_yet"), "wait")]
        elif device.left:
            lines, choose = [line("x", say("window.stopped_using_shiroha_chan_its_games_use"))], []
        else:
            if device.missing is None:
                lines = [line("wait", say("window.the_app_cant_tell_if_it_has"))]
                if devices.path and devices.trouble:
                    lines.append(line("warn", say("window.saves_are_not_syncing_on_this_device"), "bad"))
            else:
                lines = [line("check", say("window.connected_now"), "ok") if device.connected else line(
                    "x", sentences(say("window.never_seen") if device.last_seen is None else say(
                        "window.last_seen", time=formats.when(device.last_seen)),
                        *[say("window.looking_for_it")] * (not device.paused)), "wait"),
                    line("send", say("window.changes_still_to_send", count=device.missing)) if device.missing
                    else line("check", say("window.has_all_saves"), "ok")]
            hint = backend.phone_hint([device.name])
            lines.append(line("phone", hint) if hint else {
                True: line("history", say("window.keeps_old_versions_you_can_change_that"), "ok"),
                False: line("history", say("window.keeps_no_old_versions_you_can_change")),
                None: line("history", say("window.the_app_does_not_know_if_it"))}[device.keeps])
            lines.append(line("games", say("window.gets_games") if device.games else say("window.does_not_get_games")))
            choose = [] if device.games else choose
        return widgets.facts_card(device_sign(device.name), device.name, lines, choose)

    # ------------------------------------------------------------ setting up the synced folder

    def setup_card(self):
        return card(label(say("window.the_synced_folder_is_not_set_up"), "heading"), label(
            say("window.it_is_the_folder_that_syncthing_shares"), "quiet"),
            buttons=[button(say("common.set_it_up"), self.start_setup, "main")])

    def place_card(self, title, path, browse, text=""):
        """Where a folder is or will be, and a way to choose another place."""
        return card(label(title, "heading"), widgets.state_line("folder", short(path), ""),
                    *[label(text, "quiet")] * bool(text),
                    buttons=[button(say("common.choose_another_place"), browse)])

    def which_devices(self, title, devices, share, action):
        """A card where the user says which devices get something. action: gets the new choice"""
        return widgets.rows_card(
            [widgets.Switch(d.name, d.id in share, lambda d=d: action(share ^ {d.id})) for d in devices.others]
            or [label(say("window.syncthing_does_not_know_any_other_device"), "quiet")], label(title, "heading"))

    def start_setup(self):
        def arrived(devices):
            if devices.path:  # Syncthing has it, only the app does not know it yet
                self.propose(self.backend.setup)
            else:
                self.show_setup(devices, self.backend.suggested_place(), frozenset(), True)

        self.work(self.backend.devices, arrived)

    def show_setup(self, devices, path, share, keeps):
        def browse():
            folder = chooser.folder(self, say("window.choose_where_the_synced_folder_goes"))
            if folder:
                place = Path(folder)
                if place.name.casefold() != syncthing.LABEL.casefold():
                    place = place / syncthing.LABEL
                self.show_setup(devices, place, share, keeps)

        parts = [
            self.place_card(say("window.where_the_saves_go"), path, browse),
            self.which_devices(say("window.which_devices_get_the_saves"), devices, share,
                               lambda new: self.show_setup(devices, path, new, keeps)),
            card(label(say("window.should_this_device_keep_old_versions_so"), "heading"), widgets.Switch(
                say("window.keep_old_versions"), keeps, lambda: self.show_setup(devices, path, share, not keeps))),
            card(buttons=[button(say("common.continue"), lambda: self.propose(
                lambda: self.backend.setup(path, sorted(share), keeps)), "main"),
                button(say("common.cancel"), self.go_back)])]
        self.show_page(say("window.set_up_the_synced_folder"), parts, self.go_back)

    def start_transfer_setup(self):
        def arrived(devices):
            if devices.transfer:  # Syncthing has it, only the app does not know it yet
                self.propose(self.backend.setup_transfer)
            else:
                self.show_transfer_setup(devices, self.backend.suggested_transfer(),
                                         self.backend.game_devices(devices))

        self.work(self.backend.devices, arrived)

    def show_transfer_setup(self, devices, path, share):
        def browse():
            folder = chooser.folder(self, say("window.choose_where_games_go_on_their_way"))
            if folder:
                place = Path(folder)
                if place.name.casefold() != syncthing.TRANSFER_LABEL.casefold():
                    place = place / syncthing.TRANSFER_LABEL
                self.show_transfer_setup(devices, place, share)

        parts = [
            self.place_card(say("common.where_games_wait_on_this_device"), path, browse,
                            say("common.use_a_drive_with_room_for_the")),
            self.which_devices(say("window.which_devices_get_games"), devices, share,
                               lambda new: self.show_transfer_setup(devices, path, new)),
            card(buttons=[button(say("common.continue"), lambda: self.propose(
                lambda: self.backend.setup_transfer(path, sorted(share))), "main"),
                button(say("common.cancel"), self.go_back)])]
        self.show_page(say("window.set_up_sending_games"), parts, self.go_back)

    # ------------------------------------------------------------ changes

    def go_back(self):
        self.reload(self.home)

    def leave_devices(self):
        """Back from a step with another device: to the first run, or to the Devices page."""
        if self.first_run:
            self.go_back()
        else:
            self.show_devices()

    def propose(self, make):
        """Show what a change would do. It only happens after the user confirms it."""
        self.work(make, lambda change: self.show_change(change, make))

    def wait_for_saves(self, change, make, page):
        """Ask again every second until the saves are here, unless the user went elsewhere."""
        def again():
            try:
                return make()
            except (LinkError, SyncthingError, BusyError, OSError) as error:
                return backend.Change(change.title, "", problems=[short_text(str(error))])

        def arrived(new):
            if self.page is not page:
                return
            if new == change:
                self.wait_for_saves(change, make, page)
            else:
                self.show_change(new, make)

        def look():
            if self.page is not page or not self.isVisible():
                return
            if self.tasks:
                self.wait_for_saves(change, make, page)
            else:
                self.work(again, arrived, quiet=True)

        QtCore.QTimer.singleShot(NEWS, self, look)

    def show_change(self, change, make, back=None, top=()):
        """back: the step before this one. Without it, the page that the change belongs to. top: goes over the rest"""
        parts = list(top)
        cancel = self.way_back(change)
        back = back or cancel
        if change.notes:  # what the user has to know first, such as what can happen to a save
            warnings = [note for note in change.notes if note in change.warned]
            others = [note for note in change.notes if note not in change.warned]
            parts += [widgets.notice("warning", *warnings)] * bool(warnings)
            parts += [card(*[label(note) for note in others], gap=6)] * bool(others)
        if change.device:
            parts.append(card(label(say("window.does_the_other_device_show_the_same"), "heading"),
                              id_label(change.device),
                              label(say("window.compare_at_least_the_bold_part"), "quiet")))
        if change.arriving:
            parts.append(card(
                label(say("window.the_saves_are_still_arriving"), "heading"),
                *[label(text) for text in change.problems],
                label(say("window.this_page_goes_on_by_itself"), "quiet"),
                buttons=[button(say("common.cancel"), self.go_back)]))
        elif change.problems:
            parts.append(widgets.notice("error", label(say("window.this_is_not_possible_now"), "heading"),
                                        *change.problems))
            parts.append(card(buttons=[button(say("common.ok"), back, "main")]))
        elif change.choice == "keep":
            name = change.game
            parts += [label(sentences(change.question or say("window.both_devices_have_saves_which_ones_do"),
                                      say("window.the_other_ones_are_kept_as_a"))),
                      side_by_side(change.files, (self.own_sign(), "devices"), [
                          self.use_these(title, lambda keep=keep: self.propose(
                              lambda: self.backend.accept(name, keep, folder=change.folder)))
                          for keep, (title, _) in zip(("here", "synced"), change.files)]),
                      card(buttons=[button(say("common.cancel"), self.go_back)])]
        elif change.choice == "create":
            name = change.game
            parts.append(card(label(say("window.is_this_the_right_place"), "heading"), buttons=[
                button(say("window.yes_create_it"), lambda: self.propose(
                    lambda: self.backend.accept(name, create=True, folder=change.folder)), "main"),
                button(say("common.cancel"), self.go_back)]))
        elif change.choice == "where":
            parts.append(card(label(say("window.where_are_the_saves_of_this_game"), "heading"), label(
                say("window.the_app_cant_tell_because_the_other"),
                "quiet")))
        elif change.options:
            parts.insert(len(top), label(change.question, "question"))
            if change.files and len(change.files) == len(change.options):
                parts.append(side_by_side(change.files, (), [
                    self.use_these(title, lambda next_one=next_one: self.propose(next_one), text)
                    for (title, _), (text, next_one) in zip(change.files, change.options)]))
            else:
                parts += [row(text, "", lambda next_one=next_one: self.propose(next_one), "choice")
                          for text, next_one in change.options]
                parts += [side_by_side(change.files)] if change.files else []
            parts.append(card(buttons=[button(say("common.cancel"), back)]))
        else:
            parts.append(widgets.steps_card(say("window.this_will_happen"), change.steps))
            confirm = button(change.button, lambda: self.carry_out(change), "main")
            self.guard(confirm)
            differ = [button(say("window.the_ids_are_different"), lambda: self.show_page(
                change.title, [card(label(say("window.this_is_a_different_device"), "heading"),
                                    label(say("window.dont_add_this_device_go_back")))], cancel))] \
                if change.page == "paired" else []
            parts.append(card(buttons=[confirm, *differ, button(say("common.cancel"), cancel)]))
        if change.browse and not change.arriving:
            parts.append(card(
                label(say("window.choose_the_save_folder_or_the_folder")
                      if change.choice == "where" else say("common.is_it_another_folder"), "quiet"),
                buttons=[button(say("common.browse"), lambda: self.browse_for_saves(change.game, change.start))]))
        self.show_page(change.title, parts, back)
        if change.arriving:
            self.wait_for_saves(change, make, self.page)

    def browse_for_saves(self, name, start=None):
        folder = self.choose_folder(say("common.choose_the_save_folder"), start)
        if folder:
            self.propose(lambda: self.backend.accept(name, folder=Path(folder)))

    def choose_folder(self, title, start=None):
        """Ask for a folder, starting at start or the nearest folder above it that exists."""
        return chooser.folder(self, title, start_in(start))

    def carry_out(self, change):
        if self.preview:
            return
        if change.steam:
            self.work(lambda: self.backend.do(change),
                      lambda text: self.reload(addgame.AddGame(self).show_steam), change=True)
            return
        buttons = [button(say("common.ok"), self.way_back(change, done=True), "main")]
        if change.page == "paired":
            buttons = [button(say("common.choose_what_it_gets"), lambda: self.choose_gets(change.device), "main"),
                       button(say("common.later"), self.leave_devices)]
        self.work(lambda: self.backend.do(change), lambda text: self.show_outcome(
            change.title, say("window.done"), text, *buttons), change=True)

    def way_back(self, change, done=False):
        """done: after the change, else instead of it."""
        if change.steam:
            return lambda: self.reload(self.show_games)
        if change.page == "storage":
            return getattr(self, "storage_back", None) or self.show_storage
        if change.page in ("pairing", "paired"):
            return self.leave_devices if done else self.add_device
        if change.page == "devices" and self.first_run:
            return self.go_back
        if change.page == "devices":
            return lambda: self.reload(self.show_devices)
        if change.page == "steam" and done:  # where Steam can be restarted
            return lambda: self.reload(addgame.AddGame(self).show_steam)
        return (lambda: self.show_game(change.row)) if change.row else self.go_back

    def ignore(self, name, ignored=True):
        if self.preview:
            return
        self.work(lambda: self.backend.do(self.backend.ignore(name, ignored)),
                  lambda text: self.reload(self.show_games))

    def show_folders(self, name):
        def choose(folder):
            self.propose(lambda: self.backend.link(name, folder))

        def browse():
            folder = self.choose_folder(say("common.choose_the_save_folder"), self.backend.browse_start(name))
            if folder:
                choose(Path(folder))

        def arrived(result):
            folders, remarks = result
            parts = [widgets.picture_card(widgets.tile("folder"), label(option.title, "strong"), label(
                option.text, "quiet"), buttons=[
                button(say("common.use_this_folder"), lambda option=option: choose(option.key), "main")])
                for option in folders]
            if not folders and remarks:
                parts.append(widgets.picture_card(widgets.tile("warn"), label(
                    say("window.no_save_folder_can_be_linked"), "heading"), label(
                    say("window.the_reason_is_below_if_the_saves"), "quiet")))
            elif not folders:
                parts.append(widgets.picture_card(widgets.tile("search"), label(
                    say("common.no_save_folder_was_found"), "heading"), label(
                    say("common.play_until_you_have_saved_once_or"), "quiet")))
            if remarks:
                parts.append(card(*[label(text, "quiet") for text in remarks]))
            parts.append(card(label(say("common.is_it_another_folder"), "quiet"),
                              buttons=[button(say("common.browse"), browse)]))
            self.show_page(name, parts, self.go_back)

        self.work(lambda: self.backend.save_folders(name), arrived)

    def show_older(self, name):
        def arrived(options):
            parts = [widgets.rows_card([widgets.version_row(
                option.title, option.text, button(say("common.restore_this"), lambda option=option: self.propose(
                    lambda: self.backend.restore(name, option.key)))) for option in options])] if options else [
                widgets.picture_card(widgets.tile("history"), label(
                    say("window.no_older_saves_were_kept_yet"), "heading"), label(
                    say("window.this_device_keeps_one_when_a_change"), "quiet"))]
            self.show_page(name, parts, self.go_back)

        self.work(lambda: self.backend.older_saves(name), arrived)

    def show_conflicts(self, folder):
        def arrived(choices):
            self.show_page(folder, [widgets.picture_card(
                widgets.tile("file"), label(choice.title, "heading"), label(choice.text, "quiet"),
                buttons=[button(text, lambda make=make: self.propose(make)) for text, make in choice.answers])
                for choice in choices] or [widgets.picture_card(
                    widgets.tile("check"), label(say("window.this_conflict_is_settled"), "heading"))], self.go_back)

        self.work(lambda: self.backend.conflicts(folder), arrived)

    def closeEvent(self, event):
        """Never stop in the middle of a change. A copy can be stopped, because it is only a copy.

        If the change failed, the window stays to say so. The error is on its way to the page already."""
        if self.stop_copy:
            self.stop_copy()
        self.pool.waitForDone()
        self.covers.pool.clear()
        self.covers.pool.waitForDone()
        if any(task.change and task.failed for task in self.tasks) \
                and not QtWidgets.QApplication.instance().isSavingSession():
            event.ignore()
            return
        self.timer.stop()
        self.news_timer.stop()
        event.accept()

    def show_on_screen(self):
        """Fill the screen if the window would not fit on it, like on the Deck or a small laptop."""
        room = self.screen().availableGeometry()
        if room.width() <= 1280 or room.height() <= 830:
            self.showMaximized()
        else:
            self.show()


def explain_refused_links():
    """The app was started in a way that keeps it from reading linked saves, so it must not go on."""
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName("Shiroha-chan")
    chooser.say_problem(say("common.shiroha_chan"), say("window.shiroha_chan_cant_open_your_linked_saves"))
    return 1


def run(steam_root, state=None, preview=False):
    from . import tray
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName("Shiroha-chan")
    if not preview and tray.show_running(state):
        return 0
    startup.mark_running()
    window = Window(backend.Backend(steam_root, state), preview)
    controller.use(window, window.backend.changes.client)
    window.show_on_screen()
    return app.exec()
