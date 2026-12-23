"""The pop-up for choosing games from the Steam library."""

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from . import saves, theme, widgets
from .text import say, sentences, tip

ROW_HEIGHT = 56


def _box(ticked):
    """Draw a tick box."""
    picture = QtGui.QPixmap(102, 102)  # sharp on every screen
    picture.setDevicePixelRatio(3)
    picture.fill(Qt.transparent)
    painter = QtGui.QPainter(picture)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.setPen(QtGui.QPen(theme.colour("pri" if ticked else "bline"), 3))
    painter.setBrush(theme.colour("pri" if ticked else "card"))
    painter.drawRoundedRect(QtCore.QRectF(1.5, 1.5, 31, 31), 6.5, 6.5)
    if ticked:
        theme.draw_icon(painter, "check2", 5, 5, 24, theme.colour("onpri"), 3.2)
    painter.end()
    return QtGui.QIcon(picture)


class _List(QtWidgets.QListWidget):
    """A list whose rows can also be ticked with the space bar."""

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter) and self.currentItem():
            self.itemClicked.emit(self.currentItem())
        else:
            super().keyPressEvent(event)


class Picker(QtWidgets.QDialog):
    """Nothing is added here. It only says which games were chosen: list(self.chosen)."""

    def __init__(self, picks, parent=None, preview=False):
        super().__init__(parent)
        self.setWindowTitle(say("common.add_games"))
        self.setObjectName("page")
        self.picks = {pick.app_id: pick for pick in picks}
        self.chosen, self.preview = {}, preview  # chosen: {app_id: pick}, in the order of choosing
        self.from_steam = not any(not pick.from_steam for pick in picks)
        self._icons = _box(False), _box(True)

        def button(text, action, name="", checkable=False):
            made = widgets.Button(text, name)
            made.setCheckable(checkable)
            made.setAutoDefault(False)  # Enter in the search bar must not confirm anything
            made.clicked.connect(lambda: action())
            return made

        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(24, 20, 24, 20)
        column.setSpacing(12)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText(say("common.search"))
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumHeight(ROW_HEIGHT)
        self.search.textChanged.connect(self.refresh)
        column.addWidget(self.search)

        line = QtWidgets.QHBoxLayout()
        line.setSpacing(12)
        self.tabs = {from_steam: button("", lambda f=from_steam: self.show_kind(f), "tab", True)
                     for from_steam in (False, True)}
        self.cloud = button("", self.refresh, "tab", True)
        line.addWidget(self.tabs[False])
        line.addWidget(self.tabs[True])
        line.addStretch()
        line.addWidget(self.cloud)
        column.addLayout(line)

        self.list = _List()
        self.list.setFocusPolicy(Qt.StrongFocus)
        self.list.own_ring = True  # it goes around one row
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.list.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.setUniformItemSizes(True)
        self.list.setIconSize(QtCore.QSize(34, 34))
        self.list.itemClicked.connect(lambda item: self.toggle(item.data(Qt.UserRole)))
        QtWidgets.QScroller.grabGesture(self.list.viewport(), QtWidgets.QScroller.TouchGesture)
        self.rows = {}
        for pick in picks:
            shown = {True: say("picker.uses_steam_cloud", game=pick.name), None: say(
                "picker.steam_cloud_not_known", game=pick.name)}.get(pick.cloud, pick.name)
            item = QtWidgets.QListWidgetItem(self._icons[0], shown, self.list)
            item.setData(Qt.UserRole, pick.app_id)
            item.setData(Qt.AccessibleTextRole, say("picker.not_selected", game=shown))
            item.setToolTip(tip(pick.name))
            item.setSizeHint(QtCore.QSize(0, ROW_HEIGHT))
            self.rows[pick.app_id] = item
        column.addWidget(self.list, 1)
        self.empty = QtWidgets.QLabel(objectName="quiet", wordWrap=True)
        column.addWidget(self.empty)

        self.summary = QtWidgets.QLabel(objectName="heading")
        column.addWidget(self.summary)
        self.strip = QtWidgets.QScrollArea()
        self.strip.setWidgetResizable(True)
        self.strip.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.strip.setFixedHeight(ROW_HEIGHT + 34)
        QtWidgets.QScroller.grabGesture(self.strip.viewport(), QtWidgets.QScroller.TouchGesture)
        column.addWidget(self.strip)

        line = QtWidgets.QHBoxLayout()
        line.setSpacing(14)
        line.addStretch()
        self.confirm = button("", self.accept, "main")
        self.cancel = button(say("common.cancel"), self.reject)
        line.addWidget(self.confirm)
        line.addWidget(self.cancel)
        column.addLayout(line)

        room = parent.size() if parent else QtCore.QSize(1280, 800)
        self.resize(min(1040, room.width() - 60), min(760, room.height() - 60))
        self.show_chosen()
        self.refresh()
        self.ring = widgets.Ring(self)
        self.search.setFocus()

    def show_kind(self, from_steam):
        self.from_steam = from_steam
        self.refresh()

    def refresh(self):
        """Show the rows that fit the search, the kind and the filter."""
        wanted = [saves.plain(word) for word in self.search.text().split()]
        fits = [pick for pick in self.picks.values()
                if all(word in saves.plain(pick.name) for word in wanted)]
        with_cloud = sum(pick.cloud is True for pick in fits)
        shown = [pick for pick in fits if pick.cloud is not True or self.cloud.isChecked()]
        visible = {pick.app_id for pick in shown if pick.from_steam == self.from_steam}
        for app_id, item in self.rows.items():
            item.setHidden(app_id not in visible)
        for from_steam in (False, True):
            number = sum(pick.from_steam == from_steam for pick in shown)
            self.tabs[from_steam].setText(say("picker.steam_games", count=number) if from_steam
                                          else say("picker.non_steam_games", count=number))
            self.tabs[from_steam].setChecked(from_steam == self.from_steam)
        self.cloud.setVisible(self.from_steam)
        self.cloud.setText(say("picker.hide_games_with_steam_cloud", count=with_cloud) if self.cloud.isChecked()
                           else say("picker.show_games_with_steam_cloud", count=with_cloud))
        text = ""
        if not visible:
            text = say("picker.no_game_here_fits_the_search") if wanted else say("picker.there_is_nothing_to_add_here")
            if len(shown) > 0:
                text = sentences(text, say("picker.there_are_under_non_steam_games", count=len(shown))
                                 if self.from_steam else say("picker.there_are_under_steam_games", count=len(shown)))
            if with_cloud and not self.cloud.isChecked():
                text = sentences(text, say("picker.hidden_because_steam_cloud_syncs_them", count=with_cloud))
        self.empty.setText(text)
        self.empty.setVisible(bool(text))

    def toggle(self, app_id):
        if app_id in self.chosen:
            del self.chosen[app_id]
        else:
            self.chosen[app_id] = self.picks[app_id]
        ticked, item = app_id in self.chosen, self.rows[app_id]
        item.setIcon(self._icons[ticked])
        item.setData(Qt.AccessibleTextRole, say("picker.selected", game=item.text()) if ticked
                     else say("picker.not_selected", game=item.text()))
        self.show_chosen()

    def show_chosen(self):
        """List what is chosen. Pressing one takes it out again, also if the search hides it."""
        number = len(self.chosen)
        self.summary.setText(say("picker.selected_games", count=number) if number
                             else say("picker.nothing_is_selected_yet"))
        inside = QtWidgets.QWidget(objectName="page")
        line = QtWidgets.QHBoxLayout(inside)
        line.setContentsMargins(8, 8, 8, 8)
        line.setSpacing(12)
        for app_id, pick in self.chosen.items():
            made = widgets.Button(QtGui.QFontMetrics(theme.font()).elidedText(pick.name, Qt.ElideMiddle, 320), "", "x")
            made.setAutoDefault(False)
            made.setAccessibleName(say("picker.take_out", game=pick.name))
            made.setToolTip(tip(pick.name))
            made.clicked.connect(lambda _=False, app_id=app_id: self.toggle(app_id))
            line.addWidget(made)
        line.addStretch()
        old = self.strip.takeWidget()
        if old:
            old.deleteLater()  # not at once: a button on it may be what brought us here
        self.strip.setWidget(inside)
        self.confirm.setText(say("picker.confirm_add_games", count=number) if number else say("picker.confirm"))
        self.confirm.setEnabled(bool(number) and not self.preview)


class Chooser(QtWidgets.QDialog):
    """Choose one game. A click on it is enough. It is in "chosen" then."""

    def __init__(self, picks, parent=None):
        super().__init__(parent)
        self.setWindowTitle(say("picker.choose_a_game_from_steam"))
        self.setObjectName("page")
        self.picks, self.chosen = {pick.app_id: pick for pick in picks}, None
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(24, 20, 24, 20)
        column.setSpacing(12)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText(say("common.search"))
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumHeight(ROW_HEIGHT)
        self.search.textChanged.connect(self.refresh)
        column.addWidget(self.search)
        self.list = _List()
        self.list.setFocusPolicy(Qt.StrongFocus)
        self.list.own_ring = True  # it goes around one row
        self.list.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setTextElideMode(Qt.ElideMiddle)
        self.list.setUniformItemSizes(True)
        self.list.itemClicked.connect(self.choose)
        QtWidgets.QScroller.grabGesture(self.list.viewport(), QtWidgets.QScroller.TouchGesture)
        for pick in picks:
            item = QtWidgets.QListWidgetItem(pick.name, self.list)
            item.setData(Qt.UserRole, pick.app_id)
            item.setToolTip(tip(pick.name))
            item.setSizeHint(QtCore.QSize(0, ROW_HEIGHT))
        column.addWidget(self.list, 1)
        self.empty = QtWidgets.QLabel(say("picker.no_game_here_fits_the_search"), objectName="quiet")
        column.addWidget(self.empty)
        cancel = widgets.Button(say("common.cancel"))
        cancel.setAutoDefault(False)  # Enter in the search bar must not close it
        cancel.clicked.connect(self.reject)
        column.addWidget(cancel, 0, Qt.AlignRight)
        room = parent.size() if parent else QtCore.QSize(1280, 800)
        self.resize(min(900, room.width() - 60), min(760, room.height() - 60))
        self.refresh()
        self.ring = widgets.Ring(self)
        self.search.setFocus()

    def refresh(self):
        wanted, fits = [saves.plain(word) for word in self.search.text().split()], 0
        for number in range(self.list.count()):
            item = self.list.item(number)
            shown = all(word in saves.plain(item.text()) for word in wanted)
            item.setHidden(not shown)
            fits += shown
        self.empty.setVisible(not fits)

    def choose(self, item):
        self.chosen = self.picks[item.data(Qt.UserRole)]
        self.accept()
