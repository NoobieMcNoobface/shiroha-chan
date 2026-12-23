"""Pop-ups for choosing a file or a folder, and for typing a name.

Windows has its own for files. In Game Mode there is none that can be read there, so the app brings one.
"""

import fnmatch
import os
import re
import sys
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from . import formats, theme, widgets
from .text import say, tip

WINDOWS = sys.platform == "win32"
CARDS = "/run/media", "/media", "/mnt"  # where Linux puts SD cards and other drives
FOLDER = Qt.UserRole + 1


def file(parent, title, start, kinds):
    """Return the path of a file, or "". kinds: like "Programs (*.exe);;All files (*)"."""
    if WINDOWS:
        return QtWidgets.QFileDialog.getOpenFileName(parent, title, str(start), kinds)[0]
    return _ask(Chooser(parent, title, start, _kinds(kinds)))


def folder(parent, title, start=""):
    """Return the path of a folder, or ""."""
    if WINDOWS:
        return QtWidgets.QFileDialog.getExistingDirectory(parent, title, str(start))
    return _ask(Chooser(parent, title, start))


def name(parent, title, text):
    """Let the user type a name. Returns "" if they don't want to, or if it is empty."""
    return _ask(Name(parent, title, text))


def say_problem(title, text):
    """Say something before there is a window. Returns when the user has read it."""
    QtWidgets.QApplication.instance().setStyleSheet(theme.sheet())
    box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Warning, title, text)
    box.addButton(say("common.ok"), QtWidgets.QMessageBox.AcceptRole)
    box.exec()


def _ask(dialog):
    chosen = dialog.chosen if dialog.exec() else ""
    dialog.deleteLater()
    return chosen


def _kinds(text):
    """Return [(name with the endings, [pattern, ...]), ...]."""
    found = []
    for kind in text.split(";;"):
        before, endings = re.fullmatch(r"(.*)\(([^()]*)\)\s*", kind).groups()
        endings = list(dict.fromkeys(endings.lower().split()))  # Windows wants them in small and large letters
        found.append(("%s(%s)" % (before, " ".join(endings)), endings))
    return found


def _button(text, action, kind="", icon=""):
    made = widgets.Button(text, kind, icon)
    made.setAutoDefault(False)
    made.clicked.connect(lambda: action())
    return made


class _Dialog(QtWidgets.QDialog):
    def __init__(self, parent, title, size):
        super().__init__(parent)
        self.chosen = ""
        self.setWindowTitle(title)
        self.setObjectName("page")
        self.column = QtWidgets.QVBoxLayout(self)
        self.column.setContentsMargins(26, 22, 26, 22)
        self.column.setSpacing(14)
        self.column.addWidget(widgets.label(title, "question"))
        room = parent.size() if parent else QtCore.QSize(1280, 800)
        self.resize(min(size[0], room.width() - 40), min(size[1], room.height() - 40))
        self.ring = widgets.Ring(self)

    def end(self, *buttons):
        line = QtWidgets.QHBoxLayout()
        line.setSpacing(14)
        line.addStretch()
        for made in buttons:
            line.addWidget(made)
        self.column.addLayout(line)


class Name(_Dialog):
    def __init__(self, parent, title, text):
        super().__init__(parent, title, (640, 10))
        self.line = widgets.text_line(text, title)
        self.line.returnPressed.connect(self.take)
        self.column.addWidget(self.line)
        self.end(_button(say("common.cancel"), self.reject), _button(say("chooser.use_this_name"), self.take, "main"))
        self.line.selectAll()
        self.line.setFocus()

    def take(self):
        self.chosen = self.line.text().strip()
        self.accept()


class _Rows(QtWidgets.QStyledItemDelegate):
    """Draws a file or a folder: its icon, its name, its size and its day."""
    HIGH = 56

    def sizeHint(self, option, index):
        return QtCore.QSize(200, self.HIGH)

    def paint(self, painter, option, index):
        entry, place = index.data(Qt.UserRole), QtCore.QRectF(option.rect).adjusted(2, 2, -2, -2)
        view = option.widget
        painter.save()
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        chosen = entry["path"] == view.chosen
        if chosen:
            painter.setPen(QtGui.QPen(theme.colour("pri"), 3))
            painter.setBrush(theme.colour("sb"))
            painter.drawRoundedRect(place.adjusted(1, 1, -1, -1), 8, 8)
        ink = theme.colour("sf" if chosen else "text")
        middle = place.center().y() - 12
        theme.draw_icon(painter, "folder" if entry["folder"] else "file", place.x() + 14, middle, 24,
                        theme.colour("wait") if entry["folder"] else ink)
        right = place.right() - 16
        painter.setFont(theme.font())
        for text, wide in ((entry["day"], 130), (entry["size"], 96)):
            painter.setPen(ink if chosen else theme.colour("sec"))
            painter.drawText(QtCore.QRectF(right - wide, place.y(), wide, place.height()),
                             int(Qt.AlignVCenter | Qt.AlignRight), text)
            right -= wide + 14
        if chosen:
            text = say("chooser.chosen")
            painter.setFont(theme.font(bold=True))
            wide = painter.fontMetrics().horizontalAdvance(text) + 4
            painter.setPen(ink)
            painter.drawText(QtCore.QRectF(right - wide, place.y(), wide, place.height()), int(Qt.AlignVCenter), text)
            theme.draw_icon(painter, "check2", right - wide - 26, middle + 2, 20, ink)
            right -= wide + 40
        painter.setFont(theme.font(bold=chosen))
        painter.setPen(ink)
        room = QtCore.QRectF(place.x() + 52, place.y(), right - place.x() - 52, place.height())
        painter.drawText(room, int(Qt.AlignVCenter | Qt.AlignLeft), painter.fontMetrics().elidedText(
            entry["name"], Qt.ElideMiddle, int(room.width())))
        if view.hasFocus() and view.currentIndex() == index:
            painter.setPen(QtGui.QPen(theme.colour("focus"), 4))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(place, 9, 9)
        painter.restore()


class _List(QtWidgets.QListWidget):
    own_ring = True  # it goes around one row

    def __init__(self, action):
        super().__init__()
        self.chosen = None
        self.setItemDelegate(_Rows(self))
        self.setUniformItemSizes(True)
        self.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.itemClicked.connect(action)
        QtWidgets.QScroller.grabGesture(self.viewport(), QtWidgets.QScroller.TouchGesture)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and self.currentItem():
            self.itemClicked.emit(self.currentItem())
        else:
            super().keyPressEvent(event)


class Chooser(_Dialog):
    """One press opens a folder or marks a file. A second press on the same file takes it.

    kinds: see _kinds. Without them, it asks for a folder
    """

    def __init__(self, parent, title, start="", kinds=()):
        super().__init__(parent, title, (980, 740))
        self.kinds, self.place = kinds, None
        self.path = widgets.text_line("", say("chooser.folder"), 4000)
        self.path.returnPressed.connect(self.go_to_path)
        self.up = _button(say("chooser.up"), lambda: self.show_folder(self.place.parent, self.place), "", "back")
        line = QtWidgets.QHBoxLayout()
        line.setSpacing(12)
        line.addWidget(self.up)
        line.addWidget(self.path, 1)
        self.column.addLayout(line)

        places = QtWidgets.QWidget(objectName="inside")
        at_left = QtWidgets.QVBoxLayout(places)
        at_left.setContentsMargins(8, 8, 8, 8)
        at_left.setSpacing(8)
        self.places = []
        for text, icon, where in self.known_places():
            made = _button(QtGui.QFontMetrics(theme.font(bold=True)).elidedText(text, Qt.ElideMiddle, 150),
                           lambda where=where: self.show_folder(where), "place", icon)
            made.left = True
            made.setCheckable(True)
            made.setAccessibleName(text)
            made.setToolTip(tip(text))
            made.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            self.places.append((where, made))
            at_left.addWidget(made)
        at_left.addStretch()
        area = QtWidgets.QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        area.setFixedWidth(256)
        area.setFocusPolicy(Qt.NoFocus)
        area.setWidget(places)
        self.list = _List(self.press)
        self.empty = widgets.label("", "quiet")
        self.empty.setAlignment(Qt.AlignCenter)
        line = QtWidgets.QHBoxLayout()
        line.setSpacing(12)
        line.addWidget(area)
        line.addWidget(self.list, 1)
        line.addWidget(self.empty, 1)
        self.column.addLayout(line, 1)

        self.name, self.kind = widgets.text_line("", say("chooser.file_name"), 1000), widgets.DropDown()
        if kinds:
            self.name.returnPressed.connect(self.take)
            self.name.textChanged.connect(self.typed)
            self.kind.addItems([kind for kind, _ in kinds])
            self.kind.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
            self.kind.setMinimumContentsLength(14)
            self.kind.setAccessibleName(say("chooser.kind_of_file"))
            self.kind.currentIndexChanged.connect(lambda _: self.show_folder(self.place))
            line = QtWidgets.QHBoxLayout()
            line.setSpacing(12)
            line.addWidget(widgets.label(say("chooser.file_name"), "quiet", False))
            line.addWidget(self.name, 2)
            line.addWidget(self.kind, 1)
            self.column.addLayout(line)
        self.choose = _button(say("common.choose") if kinds else say("chooser.choose_this_folder"), self.take, "main")
        new = [] if kinds or getattr(parent, "preview", False) else [
            _button(say("chooser.new_folder"), self.make_folder)]
        self.end(*new, _button(say("common.cancel"), self.reject), self.choose)
        self.show_folder(Path(start) if start and Path(start).is_dir() else Path.home())
        self.list.setFocus()

    @staticmethod
    def known_places():
        """[(text, icon, path), ...]"""
        found = [(say("chooser.home"), "monitor", Path.home())]
        where = QtCore.QStandardPaths
        for wanted in (where.DownloadLocation, where.DesktopLocation, where.DocumentsLocation):
            path = Path(where.writableLocation(wanted) or Path.home())
            if path != Path.home() and path.is_dir():
                found.append((path.name, "folder", path))
        for volume in QtCore.QStorageInfo.mountedVolumes():
            path = Path(volume.rootPath())
            if volume.isReady() and any(Path(card) in path.parents for card in CARDS):
                found.append((path.name, "storage", path))
        return found

    def show_folder(self, place, now=None):
        """now: what to go on with there"""
        place, found, problem = Path(place), [], ""
        endings = self.kinds[self.kind.currentIndex()][1] if self.kinds else []
        try:
            with os.scandir(place) as entries:
                for entry in entries:
                    try:
                        is_folder, about = entry.is_dir(), entry.stat()
                    except OSError:
                        continue  # such as a link to something that is gone
                    if is_folder or any(fnmatch.fnmatch(entry.name.lower(), ending) for ending in endings):
                        found.append({"name": entry.name, "path": Path(entry.path), "folder": is_folder,
                                      "size": "" if is_folder else formats.size(about.st_size),
                                      "day": formats.day(about.st_mtime)})
        except OSError:
            problem = say("chooser.this_folder_cant_be_opened")
        found.sort(key=lambda entry: (not entry["folder"], entry["name"].startswith("."), entry["name"].casefold()))
        self.place = place
        self.path.setText(str(place))
        self.up.setEnabled(place.parent != place)
        for where, made in self.places:
            made.setChecked(where == place)
        self.list.clear()
        self.list.chosen = None
        self.name.clear()
        for entry in found:
            item = QtWidgets.QListWidgetItem(entry["name"], self.list)
            item.setData(Qt.UserRole, entry)
            item.setToolTip(tip(entry["name"]))
            if entry["path"] == now:
                self.list.setCurrentItem(item)
        if found and self.list.currentRow() < 0:
            self.list.setCurrentRow(0)
        if self.list.currentItem():
            self.list.scrollToItem(self.list.currentItem())
        self.list.setVisible(bool(found))
        self.empty.setVisible(not found)
        self.empty.setText(problem or (say("chooser.no_file_of_this_kind_is_here") if self.kinds
                                       else say("chooser.there_is_no_folder_in_here")))
        self.choose.setEnabled(not self.kinds and not problem)
        self.list.setFocus() if found else self.up.setFocus()

    def go_to_path(self):
        path = Path(self.path.text().strip()).expanduser()
        if path.is_file() and self.kinds:
            self.chosen = str(path)
            self.accept()
        else:
            self.show_folder(path)

    def press(self, item):
        entry = item.data(Qt.UserRole)
        if entry["folder"]:
            self.show_folder(entry["path"])
        elif self.list.chosen == entry["path"]:
            self.take()
        else:
            self.name.setText(entry["name"])

    def typed(self, text):
        """The name of a file was typed, or set by a press on it."""
        path = self.place / text.strip() if text.strip() else None
        self.list.chosen = path
        self.list.viewport().update()
        self.choose.setEnabled(bool(path) and path.is_file())

    def take(self):
        path = self.place / self.name.text().strip() if self.kinds else self.place
        if path.is_file() if self.kinds else path.is_dir():
            self.chosen = str(path)
            self.accept()

    def make_folder(self):
        wanted = name(self, say("chooser.name_of_the_new_folder"), "")
        if not wanted:
            return
        new = self.place / wanted
        try:
            if new.parent != self.place:
                raise OSError
            new.mkdir(exist_ok=True)
        except (OSError, ValueError):
            self.show_folder(self.place)
            self.empty.setText(say("chooser.this_folder_cant_be_made"))
            self.empty.show()
            self.list.hide()
            return
        self.show_folder(new)
