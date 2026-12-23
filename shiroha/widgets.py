"""The parts that every page is made of: buttons, tick boxes, cards, notices, bars and the ring around the focus.

Parts that Qt's style sheets can't draw as the design wants draw themselves, with the colours of theme.py.
"""

import re

import functools

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from . import theme
from .text import commas, say, tip

GAP = 14  # between buttons
WIDEST = 1100  # pages with much text don't get wider than this
LETTERS = int(Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignVCenter)

# Twelve letters of a word or path. Japanese is left out: it breaks anywhere by itself, but never before a "。".
LONG = re.compile(r"([^\s　-ヿ㐀-鿿＀-￯]{12})(?=\S)")


def breakable(text):
    """Let long words and paths break too, at an invisible space."""
    return LONG.sub("\\1​", text)


def label(text, name="", wrap=True):
    made = QtWidgets.QLabel(breakable(text) if wrap else text)
    made.setTextFormat(Qt.PlainText)  # texts can come from other devices
    made.setWordWrap(wrap)
    made.setObjectName(name)
    return made


def box(layout=QtWidgets.QVBoxLayout, *parts, gap=0, margins=(0, 0, 0, 0)):
    """A plain part that holds others."""
    made = QtWidgets.QWidget(objectName="inside")
    inside = layout(made)
    inside.setContentsMargins(*margins)
    inside.setSpacing(gap)
    for part in parts:
        inside.addWidget(part)
    return made


def _able(part):
    """True if a part can be used, or could be if the window were not busy. A short wait must not change its look."""
    window = part.window()
    whole = window.centralWidget() if isinstance(window, QtWidgets.QMainWindow) else None
    return part.isEnabled() or (whole is not None and part.isEnabledTo(whole) and whole.isAncestorOf(part))


def _height(text, font, width):
    """How high a text gets in this width."""
    return QtGui.QFontMetrics(font).boundingRect(QtCore.QRect(0, 0, max(width, 1), 100000), LETTERS, text).height()


def _wide(text, font):
    return max((QtGui.QFontMetrics(font).horizontalAdvance(line) for line in text.split("\n")), default=0) + 1


# ---------------------------------------------------------------- layouts


class ButtonLine(QtWidgets.QLayout):
    """Buttons beside each other. Those that don't fit go to the next line."""

    def __init__(self, gap=GAP, right=False):
        super().__init__()
        self.setContentsMargins(0, 0, 0, 0)
        self.items, self.gap, self.right = [], gap, right

    def addItem(self, item):
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, index):
        return self.items[index] if 0 <= index < len(self.items) else None

    def takeAt(self, index):
        return self.items.pop(index) if 0 <= index < len(self.items) else None

    def expandingDirections(self):
        return Qt.Orientations()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        around = self.contentsMargins()
        across = width - around.left() - around.right()
        return self.place(QtCore.QRect(0, 0, across, 0), False) + around.top() + around.bottom()

    def setGeometry(self, area):
        super().setGeometry(area)
        self.place(self.contentsRect(), True)

    def sizeHint(self):
        sizes = [item.sizeHint() for item in self.items if not item.isEmpty()]
        return self.with_margins(QtCore.QSize(sum(s.width() for s in sizes) + self.gap * max(len(sizes) - 1, 0),
                                              max((s.height() for s in sizes), default=0)))

    def minimumSize(self):
        sizes = [item.minimumSize() for item in self.items if not item.isEmpty()]
        return self.with_margins(QtCore.QSize(max((s.width() for s in sizes), default=0),
                                              max((s.height() for s in sizes), default=0)))

    def with_margins(self, size):
        return size.grownBy(self.contentsMargins())

    def place(self, area, move):
        """Return the height that the buttons need. move: also put them there."""
        lines, x = [[]], 0
        for item in self.items:
            if item.isEmpty():
                continue  # it is hidden
            width = min(item.sizeHint().width(), max(area.width(), 1))
            if x and x + width > area.width():
                lines.append([])
                x = 0
            high = item.heightForWidth(width) if item.hasHeightForWidth() else item.sizeHint().height()
            lines[-1].append((item, x, width, high))
            x += width + self.gap
        y = 0
        for number, line in enumerate(filter(None, lines)):
            y += self.gap if number else 0
            high = max(part[3] for part in line)
            if move:
                free = area.width() - line[-1][1] - line[-1][2] if self.right else 0
                for item, x, width, own in line:
                    item.setGeometry(QtCore.QRect(area.x() + x + free, area.y() + y + (high - own) // 2, width, own))
            y += high
        return y


class Beside(ButtonLine):
    """Something on the left that takes the room, and something at the right end. If the left one would get less
    than least, the right one goes under it."""

    def __init__(self, left, right=None, least=320, gap=18, top=False):
        super().__init__(gap)
        self.least, self.top = least, top
        self.addWidget(left)
        if right is not None:
            self.addWidget(right)

    def expandingDirections(self):
        return Qt.Horizontal

    @staticmethod
    def _high(item, width):
        return item.heightForWidth(width) if item.hasHeightForWidth() else item.sizeHint().height()

    def place(self, area, move):
        if not self.items:
            return 0
        left, right = self.items[0], self.items[1] if len(self.items) > 1 else None
        if right is None or right.isEmpty():
            high = self._high(left, area.width())
            if move:
                left.setGeometry(area)
            return high
        width = right.sizeHint().width()
        rest = area.width() - width - self.gap
        if rest < min(self.least, left.sizeHint().width()):  # one under the other
            above, below = self._high(left, area.width()), self._high(right, area.width())
            if move:
                left.setGeometry(QtCore.QRect(area.x(), area.y(), area.width(), above))
                right.setGeometry(QtCore.QRect(area.x(), area.y() + above + 12, area.width(), below))
            return above + 12 + below
        highs = self._high(left, rest), self._high(right, width)
        high = max(highs)
        if move:
            room = max(area.height(), high)
            left.setGeometry(QtCore.QRect(area.x(), area.y() + (0 if self.top else (room - highs[0]) // 2),
                                          rest, highs[0]))
            right.setGeometry(QtCore.QRect(area.x() + area.width() - width,
                                           area.y() + (0 if self.top else (room - highs[1]) // 2), width, highs[1]))
        return high


class Tiles(ButtonLine):
    """Cards beside each other, all with the same width. Those in one row have the same height."""

    def __init__(self, least=310, most=2, gap=18):
        """most: how many go into one row, or the numbers that look good"""
        super().__init__(gap)
        self.steps = range(1, most + 1) if isinstance(most, int) else most
        self.least, self.most = least, max(self.steps)

    def expandingDirections(self):
        return Qt.Horizontal

    def sizeHint(self):
        return self.with_margins(QtCore.QSize(self.least * self.most + self.gap * (self.most - 1), 0))

    def minimumSize(self):
        return self.with_margins(QtCore.QSize(self.least, 0))

    def place(self, area, move):
        items = [item for item in self.items if not item.isEmpty()]
        fits = (area.width() + self.gap) // (self.least + self.gap)
        many = max(1, min(max((most for most in self.steps if most <= fits), default=1), max(len(items), 1)))
        wide, y = (area.width() - self.gap * (many - 1)) // many, 0
        for first in range(0, len(items), many):
            line = items[first:first + many]
            high = max(Beside._high(item, wide) for item in line)
            if move:
                for number, item in enumerate(line):
                    item.setGeometry(QtCore.QRect(area.x() + number * (wide + self.gap), area.y() + y, wide, high))
            y += high + self.gap
        return max(y - self.gap, 0)


class Aside(ButtonLine):
    """Something narrow on the left and the rest beside it, or under it if there is too little room."""
    WIDE, LEAST = 330, 480

    def __init__(self, left, right, gap=22):
        super().__init__(gap)
        self.addWidget(left)
        self.addWidget(right)

    def expandingDirections(self):
        return Qt.Horizontal

    def place(self, area, move):
        left, right = self.items
        rest = area.width() - self.WIDE - self.gap
        under = rest < self.LEAST
        wide, rest = (area.width(), area.width()) if under else (self.WIDE, rest)
        above, below = Beside._high(left, wide), Beside._high(right, rest)
        if move:
            left.setGeometry(QtCore.QRect(area.x(), area.y(), wide, above))
            right.setGeometry(QtCore.QRect(area.x() + (0 if under else wide + self.gap),
                                           area.y() + (above + self.gap if under else 0), rest, below))
        return above + self.gap + below if under else max(above, below)


def held(layout, *parts):
    """A plain part with this layout of ours."""
    made = QtWidgets.QWidget(objectName="inside")
    made.setLayout(layout)
    for part in parts:
        layout.addWidget(part)
    policy = made.sizePolicy()
    policy.setHeightForWidth(True)
    made.setSizePolicy(policy)
    return made


def beside(left, right, least=320, top=False):
    made = QtWidgets.QWidget(objectName="inside")
    made.setLayout(Beside(left, right, least, top=top))
    return made


# ---------------------------------------------------------------- buttons


class Button(QtWidgets.QPushButton):
    """kind: "" for an ordinary one, "main", "delete", "back", or one for a menu entry, a choice or an option."""
    HIGH, PAD, SPACE = 58, 20, 12
    ring_radius = 10

    def __init__(self, text, kind="", icon=""):
        super().__init__(text.replace("&", "&&"))
        self.setObjectName(kind)
        self.kind = kind
        if kind == "small":
            self.PAD = 14
        self.sign = icon or {"delete": "bin", "back": "back"}.get(kind, "")
        self.left = self.speech = False  # left: its text is not in the middle. speech: it is on a speech box
        policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setCursor(Qt.PointingHandCursor)

    # What is written on it. A locked one has a lock in place of its icon.

    def bold(self):
        return self.kind == "main" or self.kind in ("option", "nav", "place") and self.isChecked()

    def words(self):
        return self.text().replace("&&", "&")

    def _sign(self):
        return "lock" if not _able(self) and self.kind not in ("nav", "option", "place", "tab") else self.sign

    def _around(self):
        """Return the room for everything but the text."""
        return 2 * self.PAD + (24 + self.SPACE) * bool(self._sign()) + 32 * (self.kind == "option" and self.isChecked()) \
            - 8 * (self.kind == "back")

    def sizeHint(self):
        return QtCore.QSize(self._around() + _wide(self.words(), theme.font(bold=self.bold())) + 4, self.HIGH)

    def minimumSizeHint(self):
        return QtCore.QSize(min(self.sizeHint().width(), 90), self.HIGH)

    def heightForWidth(self, width):
        return max(self.HIGH, _height(self.words(), theme.font(bold=self.bold()), width - self._around()) + 28)

    def changeEvent(self, event):
        if event.type() == QtCore.QEvent.EnabledChange:
            self.updateGeometry()
        super().changeEvent(event)

    def colours(self):
        """Return the names of the colours of fill, border and text, and how wide the border is."""
        down, on = self.isDown(), self.isChecked()
        if not _able(self):
            return ("tb1", "white", "white", 2) if self.speech else ("bg", "bline", "sec", 2)
        if self.speech:
            return ("tag" if theme.is_dark() and down else "white", "white", "onwhite", 2) if self.kind == "main" else (
                "tb1" if down else "box", "white", "white", 2)
        if self.kind == "main":
            return ("pripress", "pripress", "onpri", 2) if down else ("pri", "pri", "onpri", 2)
        if self.kind == "delete":
            return "badpress" if down else "card", "bad", "bad", 2
        if self.kind == "place":  # like the menu
            fill = "press" if down else "sb" if on else "bg"
            return fill, fill, "sf" if on else "text", 2
        if on and self.kind in ("option", "tab"):
            return "press" if down else "sb", "pri", "text", 3
        return ("press", "pri", "text", 2) if down else ("btn", "bline", "text", 2)

    def paintEvent(self, event):
        fill, border, ink, width = self.colours()
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        pen = QtGui.QPen(theme.colour(border), width)
        if not _able(self):
            pen.setDashPattern([3, 2.5])
        painter.setPen(pen)
        painter.setBrush(theme.colour(fill))
        half = width / 2
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(half, half, -half, -half), 10 - half, 10 - half)
        self.write(painter, theme.colour(ink), self.PAD - 8 * (self.kind == "back"), self.PAD)

    def write(self, painter, ink, before, after):
        """Draw icon and text between these two margins."""
        font, words, sign = theme.font(bold=self.bold()), self.words(), self._sign()
        ticked = self.kind == "option" and self.isChecked()
        icon = (24 + self.SPACE) * bool(sign)
        room = self.width() - before - after - icon - 32 * ticked
        wide = min(_wide(words, font), room)
        x = before if self.left else before + max((room - wide) // 2, 0)
        if sign:
            theme.draw_icon(painter, sign, x, (self.height() - 24) / 2, 24, ink)
        painter.setFont(font)
        painter.setPen(ink)
        painter.drawText(QtCore.QRect(x + icon, 0, room if self.left else wide + 1, self.height()), LETTERS, words)
        if ticked:
            theme.draw_icon(painter, "check2", x + icon + wide + 10, (self.height() - 22) / 2, 22, theme.colour("pri"), 3)


class MenuEntry(Button):
    """An entry of the menu, with how many things wait there."""
    HIGH, PAD = 60, 14
    own_ring = True  # it draws its ring itself, inside

    def __init__(self, text, icon):
        super().__init__(text, "nav", icon)
        self.left, self.number, self.title = True, 0, text
        self.setCheckable(True)

    def set_number(self, number):
        self.number = number
        self.setText(say("window.needs_attention_2", count=number) if number else self.title)
        self.update()

    def words(self):
        return self.title  # the number is in a circle

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        chosen = self.isChecked()
        if chosen or self.isDown():
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.colour("chos" if chosen else "tb2"))
            painter.drawRoundedRect(self.rect(), 10, 10)
        self.write(painter, theme.colour("onchos" if chosen else "onmenu"), self.PAD, 46 if self.number else 10)
        if self.number:
            place = QtCore.QRect(self.width() - 40, (self.height() - 30) // 2, 30, 30)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.colour("pin"))
            painter.drawEllipse(place)
            font = theme.font(19 if self.number < 100 else 14)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(theme.colour("onpin"))
            painter.drawText(place, int(Qt.AlignCenter), str(self.number))
        if self.hasFocus():
            painter.setPen(QtGui.QPen(theme.colour("focus" if chosen and not theme.is_dark() else "menufocus"), 4))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(5, 5, -5, -5), 7, 7)


class Panel(QtWidgets.QPushButton):
    """A big button with parts of its own on it, such as an icon, a title and a line about it."""
    ring_radius = 12

    def __init__(self, content, kind="", margins=(18, 14, 18, 14)):
        super().__init__()
        self.setObjectName(kind)
        self.kind = kind
        line = QtWidgets.QVBoxLayout(self)
        line.setContentsMargins(*margins)
        line.addWidget(content)
        content.setMinimumHeight(max(content.minimumHeight(), 58 - margins[1] - margins[3]))  # a layout asks only this
        content.setAttribute(Qt.WA_TransparentForMouseEvents)
        policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setCursor(Qt.PointingHandCursor)

    def sizeHint(self):
        return self.layout().sizeHint().expandedTo(QtCore.QSize(0, 58))

    def minimumSizeHint(self):
        return self.layout().minimumSize().expandedTo(QtCore.QSize(0, 58))

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return max(self.layout().totalHeightForWidth(width), 58)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        chosen, down = self.isChecked(), self.isDown()
        width = 3 if chosen else 2
        pen = QtGui.QPen(theme.colour("pri" if chosen or down else "bline"), width)
        if not _able(self):
            pen.setDashPattern([3, 2.5])
        painter.setPen(pen)
        painter.setBrush(theme.colour("bg" if not _able(self) else "press" if down else "card" if self.kind == "answer" else "sb" if chosen else "btn"))
        half = width / 2
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(half, half, -half, -half), 12 - half, 12 - half)


def button(text, action, name="", icon=""):
    made = Button(text, name, icon)
    made.clicked.connect(lambda: action())
    return made


def option(text, action, chosen, icon=""):
    """One of several choices beside each other. The chosen one has a tick."""
    made = Button(text, "option", icon)
    made.setCheckable(True)
    made.setChecked(chosen)
    made.clicked.connect(lambda: (made.setChecked(chosen), action()))
    return made


def buttons_line(buttons, right=False, gap=GAP):
    made = QtWidgets.QWidget(objectName="inside")
    line = ButtonLine(gap, right)
    made.setLayout(line)
    for part in buttons:
        line.addWidget(part)
    policy = made.sizePolicy()
    policy.setHeightForWidth(True)
    made.setSizePolicy(policy)
    return made


# ---------------------------------------------------------------- tick boxes and choices


class _Ticked:
    """What a tick box, a choice and a yes-or-no button have in common: a sign, a text, and a line about it."""
    BEFORE, SPACE, AFTER = 8, 14, 12
    ring_radius, round, sign_size = 10, False, 19

    def _start(self, more):
        self.more, self.space = more, self.BEFORE + 34 + self.SPACE
        policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setCursor(Qt.PointingHandCursor)

    def words(self):
        return self.text().replace("&&", "&")

    def is_on(self):
        return self.isChecked()

    def _parts(self, width):
        room = width - self.space - self.AFTER
        first = _height(self.words(), theme.font(self.sign_size, True), room)
        return first, _height(self.more, theme.font(), room) if self.more else 0

    def sizeHint(self):
        wide = max(_wide(self.words(), theme.font(self.sign_size, True)), min(_wide(self.more, theme.font()), 900))
        return QtCore.QSize(self.space + wide + self.AFTER + 2, self.heightForWidth(self.space + wide + self.AFTER + 2))

    def minimumSizeHint(self):
        return QtCore.QSize(min(self.sizeHint().width(), 200), 56)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return max(56, sum(self._parts(width)) + 24)

    def hitButton(self, place):
        return self.rect().contains(place)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        on, able = self.is_on(), _able(self)
        first, second = self._parts(self.width())
        top = (self.height() - first - second) // 2
        if self.isDown():
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.colour("press"))
            painter.drawRoundedRect(self.rect(), 10, 10)
        size = 30 if self.round else 34
        place = QtCore.QRectF(self.BEFORE, top + (first - size) / 2 if self.more else (self.height() - size) / 2,
                              size, size).adjusted(1.5, 1.5, -1.5, -1.5)
        pen = QtGui.QPen(theme.colour("pri" if on and able else "bline"), 3)
        if not able and not on:
            pen.setDashPattern([2, 1.5])
        painter.setPen(pen)
        if self.round:
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(place)
            if on:
                painter.setPen(Qt.NoPen)
                painter.setBrush(theme.colour("pri" if able else "bline"))
                painter.drawEllipse(place.center(), 7, 7)
        else:
            painter.setBrush(theme.colour(("pri" if able else "bline") if on else "card"))
            painter.drawRoundedRect(place, 6.5, 6.5)
            if on:
                theme.draw_icon(painter, "check2", place.center().x() - 12, place.center().y() - 12, 24,
                                theme.colour("onpri"), 3.2)
        room = self.width() - self.space - self.AFTER
        painter.setPen(theme.colour("text" if able else "sec"))
        painter.setFont(theme.font(self.sign_size, True))
        painter.drawText(QtCore.QRect(self.space, top, room, first), LETTERS, self.words())
        if self.more:
            painter.setPen(theme.colour("sec"))
            painter.setFont(theme.font())
            painter.drawText(QtCore.QRect(self.space, top + first, room, second), LETTERS, self.more)


class Tick(_Ticked, QtWidgets.QCheckBox):
    def __init__(self, text, on=False, more=""):
        super().__init__(text.replace("&", "&&"))
        self._start(more)
        self.setChecked(on)


class Choice(_Ticked, QtWidgets.QRadioButton):
    round, sign_size = True, 22

    def __init__(self, text, more=""):
        super().__init__(text.replace("&", "&&"))
        self._start(more)


class Switch(_Ticked, QtWidgets.QPushButton):
    """A tick box that says yes or no, and shows the page again when it is pressed."""

    def __init__(self, title, on, action, more=""):
        super().__init__()
        self.title, self.on = title, on
        self._start(more)
        self.setAccessibleName(commas((title, say("common.yes") if on else say("common.no"))))
        self.clicked.connect(lambda: action())

    def words(self):
        return self.title

    def is_on(self):
        return self.on


# ---------------------------------------------------------------- cards, notices and the speech box


def card(*parts, buttons=(), name="card", gap=10, margins=(22, 18, 22, 20)):
    """Parts in a frame, with buttons under them. Buttons alone need no frame."""
    if not parts:
        return buttons_line(buttons)
    frame = QtWidgets.QFrame(objectName=name)
    layout = QtWidgets.QVBoxLayout(frame)
    layout.setContentsMargins(*margins)
    layout.setSpacing(gap)
    for part in parts:
        layout.addWidget(part)
    if buttons:
        line = buttons_line(buttons)
        line.layout().setContentsMargins(0, 6, 0, 0)
        layout.addWidget(line)
    return frame


def rule():
    """A line between two rows."""
    made = QtWidgets.QFrame(objectName="line")
    made.setFixedHeight(2)
    return made


def rows_card(rows, *above, margins=(22, 14, 22, 10), name="card"):
    """A card with rows under each other, with a line between them."""
    parts = list(above)
    for number, part in enumerate(rows):
        parts += [rule()] * (number > 0 or bool(above)) + [part]
    return card(*parts, gap=6, margins=margins, name=name)


class Sign(QtWidgets.QWidget):
    """An icon. tile: on a coloured square"""

    def __init__(self, icon, ink="text", size=24, tile=0):
        super().__init__()
        self.sign, self.ink, self.size_, self.tile = icon, ink, size, tile
        self.setFixedSize(tile or size, tile or size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        if self.tile:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.colour("sb"))
            painter.drawRoundedRect(self.rect(), 10, 10)
        away = (self.width() - self.size_) / 2
        theme.draw_icon(painter, self.sign, away, away, self.size_, theme.colour(self.ink))


def tile(icon):
    return Sign(icon, "sf", 26, 46)


def with_sign(sign, *parts, gap=10):
    """Parts under each other, with an icon on their left."""
    made = QtWidgets.QWidget(objectName="inside")
    line = QtWidgets.QHBoxLayout(made)
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(gap)
    line.addWidget(sign, 0, Qt.AlignTop)
    if len(parts) == 1:
        line.addWidget(parts[0], 1)
    else:
        line.addWidget(box(QtWidgets.QVBoxLayout, *parts, gap=4), 1)
    return made


def state_line(icon, text, ink="quiet", wrap=True):
    """A line with an icon in front, both in this colour: "ok", "wait", "bad" or "quiet"."""
    made = with_sign(Sign(icon, {"quiet": "sec", "": "text", "newest": "ok"}.get(ink, ink)), label(text, ink, wrap))
    made.layout().itemAt(0).widget().setFixedHeight(26)
    return made


def notice(kind, *texts, buttons=()):
    """kind: "warning", "error" or "preview" """
    icon, ink = {"warning": ("warn", "wait"), "error": ("x", "bad"), "preview": ("eye", "pri")}[kind]
    words = [label(text) if isinstance(text, str) else text for text in texts]
    return card(with_sign(Sign(icon, ink), *words, gap=14), buttons=buttons, name=kind, margins=(18, 13, 20, 13))


class Speech(QtWidgets.QWidget):
    """The box in which Shiroha-chan speaks, or which says how the saves of a game are."""
    ABOVE = 17  # the name tag stands out so far

    def __init__(self, *parts, buttons=(), margins=(24, 14, 22, 20), gap=8):
        super().__init__(objectName="speech")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(margins[0], margins[1] + self.ABOVE + 4, margins[2], margins[3])
        layout.setSpacing(gap)
        for part in parts:
            layout.addWidget(part)
        if buttons:
            line = buttons_line(buttons)
            line.layout().setContentsMargins(0, 8, 0, 0)
            layout.addWidget(line)
        for made in self.findChildren(Button):
            made.speech = True

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        body = QtCore.QRectF(self.rect()).adjusted(0, self.ABOVE, 0, 0)
        painter.setBrush(theme.colour("edge"))
        painter.drawRoundedRect(body, 10, 10)
        shade = QtGui.QLinearGradient(body.topLeft(), body.topRight())
        shade.setColorAt(0, theme.colour("tb1"))
        shade.setColorAt(1, theme.colour("tb2"))
        painter.setBrush(shade)
        inside = QtGui.QPainterPath()
        inside.addRoundedRect(body, 10, 10)
        painter.setClipPath(inside)
        painter.drawRoundedRect(body.adjusted(0, 4, 0, 6), 10, 8)
        painter.setClipping(False)
        font, name = theme.font(bold=True), say("common.shiroha_chan")
        tag = QtCore.QRectF(18, 0, _wide(name, font) + 28, 30)
        painter.setBrush(theme.colour("tag"))
        painter.drawRoundedRect(tag, 8, 8)
        painter.setFont(font)
        painter.setPen(theme.colour("ontag"))
        painter.drawText(tag, int(Qt.AlignCenter), name)


# ---------------------------------------------------------------- bars and steps


class Bar(QtWidgets.QProgressBar):
    """A progress bar. Its numbers are in a line under it, so they can be read on any screen."""
    RUNS, DONE, WAITS, STOPPED = "runs", "done", "waits", "stopped"

    def __init__(self, done, size, state=""):
        super().__init__()
        self.setRange(0, 1000)
        self.setTextVisible(False)
        self.setFixedHeight(22)
        self.state = state
        self.show_amount(done, size)

    def show_amount(self, done, size):
        self.setValue(min(int(1000 * done / size), 1000) if size else 0)
        self.setAccessibleName("%d%%" % (100 * done // size) if size else say("window.not_known_yet"))

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        shape = QtGui.QPainterPath()
        shape.addRoundedRect(QtCore.QRectF(self.rect()), 11, 11)
        painter.setClipPath(shape)
        painter.fillRect(self.rect(), theme.colour("line"))
        if self.state == self.WAITS:
            painter.setPen(QtGui.QPen(theme.colour("bg"), 10, Qt.SolidLine, Qt.FlatCap))
            for x in range(-20, self.width() + 40, 28):
                painter.drawLine(QtCore.QPointF(x - 15, 37), QtCore.QPointF(x + 37, -15))
        elif self.value():
            wide = max(self.width() * self.value() / 1000, 22)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.colour({self.DONE: "ok", self.STOPPED: "bline"}.get(self.state, "pri")))
            painter.drawRoundedRect(QtCore.QRectF(0, 0, wide, 22), 11, 11)


class Circle(QtWidgets.QWidget):
    """The number of a step. how: "done", "now", "later" or "small" for a list of what will happen"""

    def __init__(self, number, how):
        super().__init__()
        self.number, self.how = number, how
        self.setFixedSize(*((32, 32) if how == "small" else (40, 40)))

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        later = self.how == "later"
        painter.setPen(QtGui.QPen(theme.colour("bline"), 3) if later else Qt.NoPen)
        painter.setBrush(Qt.NoBrush if later else theme.colour({"done": "ok", "small": "sb"}.get(self.how, "pri")))
        away = 1.5 if later else 0
        painter.drawEllipse(QtCore.QRectF(self.rect()).adjusted(away, away, -away, -away))
        if self.how == "done":
            theme.draw_icon(painter, "check2", 8, 8, 24, theme.colour("onpri"), 3)
            return
        painter.setPen(theme.colour({"later": "sec", "small": "sf"}.get(self.how, "onpri")))
        painter.setFont(theme.font(bold=True))
        painter.drawText(self.rect(), int(Qt.AlignCenter), str(self.number))


def step_card(number, title, how, *parts, state="", buttons=()):
    """One step of setting something up. how: "done", "now" or "later". state: said at the right end"""
    head = label(title, "heading")
    head.setProperty("number", number)
    if state:
        head = beside(head, label(state, "wait" if how == "now" else "quiet", False), least=200)
    inside = box(QtWidgets.QVBoxLayout, head, *parts, gap=8)
    inside.layout().setContentsMargins(0, 5, 0, 0)
    if buttons:
        line = buttons_line(buttons)
        line.layout().setContentsMargins(0, 6, 0, 0)
        inside.layout().addWidget(line)
    return card(with_sign(Circle(number, how), inside, gap=16), name="chosen" if how == "now" else "card")


def listed(texts):
    """What to do, one numbered line for each."""
    lines = []
    for number, text in enumerate(texts, 1):
        sign = label("%d." % number, "", False)
        sign.setFixedWidth(24)
        lines.append(with_sign(sign, label(text), gap=2))
    return box(QtWidgets.QVBoxLayout, *lines, gap=6)


class Circled(QtWidgets.QWidget):
    """The circle of an answer. on: it is the chosen one"""

    def __init__(self, on):
        super().__init__()
        self.on = on
        self.setFixedSize(30, 30)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setPen(QtGui.QPen(theme.colour("pri" if self.on else "bline"), 3))
        painter.drawEllipse(QtCore.QRectF(1.5, 1.5, 27, 27))
        if self.on:
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.colour("pri"))
            painter.drawEllipse(QtCore.QPointF(15, 15), 7, 7)


def answers(*found):
    """The possible answers to a question beside each other. found: (title, text, chosen, action)"""
    cards = []
    for title, text, chosen, action in found:
        words = [label(title, "heading")] + [label(text, "quiet")] * bool(text)
        made = Panel(with_sign(Circled(chosen), *words, gap=14), "answer", (20, 16, 20, 18))
        made.setCheckable(True)
        made.setChecked(chosen)
        made.setAccessibleName(title)
        made.clicked.connect(lambda _=False, made=made, chosen=chosen, action=action: (
            made.setChecked(chosen), action()))
        cards.append(made)
    return held(Tiles(280), *cards)


class StepBar(QtWidgets.QWidget):
    """The steps of something longer, and where the user is. If there is little room, only that one has its name."""

    def __init__(self, names, now):
        super().__init__()
        self.others = []  # the names of the other steps
        line = QtWidgets.QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(10)
        for number, name in enumerate(names):
            how = "done" if number < now else "now" if number == now else "later"
            if number:
                between = QtWidgets.QFrame(objectName="step_done" if number <= now else "step_later")
                between.setFixedHeight(3)
                between.setMinimumWidth(12)
                line.addWidget(between, 1)
            line.addWidget(Circle(number + 1, how))
            text = label(name, {"done": "", "now": "strong", "later": "quiet"}[how], False)
            self.others += [text] * (number != now)
            line.addWidget(text)
        # Measured here, because the labels only get their font once they are on a page
        self.whole = sum(_wide(name, theme.font(bold=number == now)) + 4 for number, name in enumerate(names)) \
            + len(names) * (40 + 10) + (len(names) - 1) * (12 + 2 * 10)
        line.setSizeConstraint(QtWidgets.QLayout.SetNoConstraint)
        self.setFixedHeight(40)
        self.setAccessibleName("%d / %d, %s" % (now + 1, len(names), names[now]))

    def minimumSizeHint(self):
        return QtCore.QSize(400, 40)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for text in self.others:
            text.setVisible(self.width() >= self.whole)


def steps_card(title, steps, name="card"):
    """What will happen, one numbered row for each step."""
    rows = []
    for number, step in enumerate(steps, 1):
        words = label(step)
        words.setProperty("number", number)
        made = with_sign(Circle(number, "small"), words, gap=14)
        made.layout().setContentsMargins(0, 3, 0, 3)
        made.layout().itemAt(0).setAlignment(Qt.AlignTop)
        made.setAccessibleName("%d. %s" % (number, step))
        rows.append(made)
    parts = [label(title, "heading")]
    for number, part in enumerate(rows):
        parts += [rule()] * (number > 0) + [part]
    return card(*parts, gap=6, margins=(22, 16, 22, 14), name=name)


# ---------------------------------------------------------------- texts that have to fit


class OneLine(QtWidgets.QLabel):
    """A label that leaves out a part of its text if there is not enough room."""

    def __init__(self, text, name="", cut=Qt.ElideMiddle):
        super().__init__(text)
        self.cut = cut
        self.setObjectName(name)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.setToolTip(tip(text))

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setPen(self.palette().color(QtGui.QPalette.WindowText))
        text = self.fontMetrics().elidedText(self.text(), self.cut, self.width())
        painter.drawText(self.rect(), int(Qt.AlignVCenter | Qt.AlignLeft), text)


class DeviceId(QtWidgets.QLabel):
    """The ID of a device in blocks, with those to compare first in bold on a colour."""
    PAD = 10

    def __init__(self, device, compare, large=True):
        """compare: so many letters at the start are the ones to compare first"""
        super().__init__(device)
        self.setObjectName("id")
        self.first, self.large, self.high = device[:compare].strip("-").count("-") + 1, large, 50 if large else 38
        self.setTextFormat(Qt.PlainText)
        self.setAccessibleName(device)
        policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _font(self, bold):
        font = theme.mono(26 if self.large else 20)
        font.setBold(bold)
        font.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 2 if self.large else 1)
        return font

    def _fits(self, width):
        """Return (blocks in a line, the width of one, the space between two)."""
        wide = QtGui.QFontMetrics(self._font(True))
        one = max(wide.horizontalAdvance(block) for block in self.text().split("-"))
        for many in (4, 2, 1):
            gap = min(26, (width - 2 * self.PAD - many * one) // max(many - 1, 1))
            if gap >= 10:
                break
        return many, one, gap

    def sizeHint(self):
        return QtCore.QSize(560 if self.large else 460, self.heightForWidth(560))

    def minimumSizeHint(self):
        return QtCore.QSize(240, self.high)

    def heightForWidth(self, width):
        return self.high * -(-len(self.text().split("-")) // self._fits(width)[0])

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        many, one, gap = self._fits(self.width())
        places = [QtCore.QRect(self.PAD + number % many * (one + gap), number // many * self.high + 1, one, self.high - 2)
                  for number in range(len(self.text().split("-")))]
        painter.setPen(Qt.NoPen)
        painter.setBrush(theme.colour("sb"))
        for line in range(0, self.first, many):
            ends = places[line], places[min(line + many, self.first) - 1]
            painter.drawRoundedRect(ends[0].united(ends[1]).adjusted(-self.PAD, 0, self.PAD, 0), 8, 8)
        for number, (block, place) in enumerate(zip(self.text().split("-"), places)):
            painter.setFont(self._font(number < self.first))
            painter.setPen(theme.colour("text" if number < self.first else "sec"))
            painter.drawText(place, int(Qt.AlignLeft | Qt.AlignVCenter), block)


def text_line(text, name, most=200):
    """A field with one line. name: what a screen reader says"""
    line = QtWidgets.QLineEdit(text)
    line.setMaxLength(most)
    line.setAccessibleName(name)
    return line


class DropDown(QtWidgets.QComboBox):
    """A choice from a list, with an arrow that is drawn like the other icons."""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        theme.draw_icon(painter, "down", self.width() - 34, (self.height() - 20) / 2, 20, theme.colour("text"))


class Title(QtWidgets.QLabel):
    """The title of a page: large in one line, else smaller in two, and cut after that."""

    def __init__(self, text):
        super().__init__(text)
        self.setObjectName("title")
        self.setTextFormat(Qt.PlainText)
        self.setToolTip(tip(text))
        policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _lines(self, width):
        """Return the font and the lines for this width."""
        large, small = theme.font(32, True), theme.font(26, True)
        if _wide(self.text(), large) <= width:
            return large, [self.text()]
        layout = QtGui.QTextLayout(self.text(), small)
        layout.beginLayout()
        first = layout.createLine()
        first.setLineWidth(max(width, 1))
        layout.endLayout()
        cut = first.textLength() or len(self.text())
        rest = self.text()[cut:].strip()
        return small, [self.text()[:cut].rstrip(), *([QtGui.QFontMetrics(small).elidedText(
            rest, Qt.ElideRight, width)] if rest else [])]

    def sizeHint(self):
        return QtCore.QSize(_wide(self.text(), theme.font(32, True)), 40)

    def minimumSizeHint(self):
        return QtCore.QSize(120, 40)

    def heightForWidth(self, width):
        return max(34 * len(self._lines(width)[1]), 40)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        font, lines = self._lines(self.width())
        painter.setFont(font)
        painter.setPen(theme.colour("text"))
        high = 40 if len(lines) == 1 else 34
        top = (self.height() - high * len(lines)) // 2
        for number, line in enumerate(lines):
            painter.drawText(QtCore.QRect(0, top + number * high, self.width() + 2, high),
                             int(Qt.AlignVCenter | Qt.AlignLeft), line)


# ---------------------------------------------------------------- the focus


class Ring(QtWidgets.QWidget):
    """The ring around the part that the keyboard or the controller is on.

    It lies over a page, because a part can't draw outside itself. host: the page, or a dialog
    """
    AWAY, WIDE = 3, 4

    def __init__(self, host):
        super().__init__(host)
        self.host, self.target, self.watched = host, None, []
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self.hide()
        QtWidgets.QApplication.instance().focusChanged.connect(self.follow)

    def follow(self, before, now):
        if now is not None and now is not self.host and self.host.isAncestorOf(now) \
                and not getattr(now, "own_ring", False) and now.focusPolicy() != Qt.NoFocus:
            self.watch(now)
        elif now is not None:
            self.watch(None)

    def watch(self, target):
        for part in self.watched:
            try:
                part.removeEventFilter(self)
            except RuntimeError:
                pass  # it is gone
        self.target, self.watched = target, []
        while target is not None and target is not self.host:
            target.installEventFilter(self)
            self.watched.append(target)
            target = target.parentWidget()
        self.put()
        QtCore.QTimer.singleShot(0, self, self.put)

    def eventFilter(self, part, event):
        if event.type() in (QtCore.QEvent.Move, QtCore.QEvent.Resize, QtCore.QEvent.Show, QtCore.QEvent.Hide):
            QtCore.QTimer.singleShot(0, self, self.put)
        return False

    def put(self):
        try:
            if self.target is None or not self.target.isVisibleTo(self.host):
                self.hide()
                return
            place = QtCore.QRect(self.target.mapTo(self.host, QtCore.QPoint(0, 0)), self.target.size())
        except RuntimeError:  # it is gone
            self.target = None
            self.hide()
            return
        far = self.AWAY + self.WIDE
        self.setGeometry(place.adjusted(-far, -far, far, far))
        self.show()
        self.raise_()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        ink = "speechfocus" if getattr(self.target, "speech", False) else "focus"
        painter.setPen(QtGui.QPen(theme.colour(ink), self.WIDE))
        half, round_ = self.WIDE / 2, getattr(self.target, "ring_radius", 10) + self.AWAY + self.WIDE / 2
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(half, half, -half, -half), round_, round_)


# ---------------------------------------------------------------- games


def tile_of(name):
    """Return what stands for a game without a picture: the first letter of its title."""
    return next((letter for letter in name if letter.isalnum()), name[:1]).upper()


def draw_cover(painter, place, name, picture, corners, plant=False):
    """Draw the cover of a game in Steam, or a tile with its first letter. picture: a QPixmap, or None if there is none.

    plant: a small drawing in the corner of a tile that is big enough
    """
    shape = QtGui.QPainterPath()
    shape.addRoundedRect(QtCore.QRectF(place), corners, corners)
    painter.fillPath(shape, theme.colour("sb"))
    if picture is None:
        painter.setPen(theme.colour("sf"))
        painter.setFont(theme.font(96 if plant else 28, True))
        painter.drawText(place, int(Qt.AlignCenter), tile_of(name))
        if plant:
            painter.setPen(QtGui.QPen(theme.colour("sf"), 4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(Qt.NoBrush)
            painter.save()
            painter.translate(place.x() + place.width() - 58, place.y() + place.height() - 102)
            painter.scale(44 / 60, 44 / 60)
            leaf = QtGui.QPainterPath(QtCore.QPointF(30, 116))
            leaf.lineTo(30, 60)
            leaf.moveTo(30, 100)
            leaf.cubicTo(6, 84, 4, 40, 34, 4)
            leaf.cubicTo(54, 38, 52, 80, 30, 100)
            painter.drawPath(leaf)
            painter.restore()
    elif not picture.isNull():
        painter.save()
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        painter.setClipPath(shape)
        # Fill the place, and leave out what stands over at two sides
        size = QtCore.QSizeF(picture.size()).scaled(QtCore.QSizeF(place.size()), Qt.KeepAspectRatioByExpanding)
        painter.drawPixmap(QtCore.QRectF(place.x() - (size.width() - place.width()) / 2,
                                         place.y() - (size.height() - place.height()) / 2, size.width(), size.height()),
                           picture, QtCore.QRectF(picture.rect()))
        painter.restore()


class GameRow(QtWidgets.QPushButton):
    """One game in the list: its cover, its name and its state."""
    HIGH, own_ring = 84, True

    def __init__(self, name, state, icon, ink, cover, action):
        """cover: a function that returns the picture, see draw_cover"""
        super().__init__()
        self.name, self.state, self.sign, self.ink, self.cover = name, state, icon, ink, cover
        self.setFixedHeight(self.HIGH)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(commas((name, state)))
        self.setToolTip(tip(name))
        self.clicked.connect(lambda: action())

    def sizeHint(self):
        return QtCore.QSize(600, self.HIGH)

    def minimumSizeHint(self):
        return QtCore.QSize(300, self.HIGH)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        if self.isDown():
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.colour("press"))
            painter.drawRoundedRect(self.rect(), 10, 10)
        draw_cover(painter, QtCore.QRect(10, 8, 46, 68), self.name, self.cover(), 6)
        font = theme.font()
        wide = min(_wide(self.state, font), self.width() // 2)
        right = self.width() - 18 - wide
        painter.setFont(font)
        painter.setPen(theme.colour(self.ink))
        painter.drawText(QtCore.QRect(right, 0, wide + 1, self.HIGH), LETTERS, self.state)
        theme.draw_icon(painter, self.sign, right - 34, (self.HIGH - 24) / 2, 24, theme.colour(self.ink))
        font = theme.font(21, True)
        room = right - 34 - 18 - 74
        painter.setFont(font)
        painter.setPen(theme.colour("text"))
        painter.drawText(QtCore.QRect(74, 0, room, self.HIGH), int(Qt.AlignVCenter | Qt.AlignLeft),
                         QtGui.QFontMetrics(font).elidedText(self.name, Qt.ElideRight, room))
        if self.hasFocus():
            painter.setPen(QtGui.QPen(theme.colour("focus"), 4))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(2, 2, -2, -2), 10, 10)


class Cover(QtWidgets.QWidget):
    """The cover of a game on its page."""

    def __init__(self, name, cover):
        super().__init__()
        self.name, self.cover = name, cover
        self.setFixedSize(262, 386)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        draw_cover(painter, self.rect(), self.name, self.cover(), 10, True)


class Thumb(QtWidgets.QWidget):
    """A small cover, beside something about a game."""

    def __init__(self, name, cover, wide=46, high=68):
        super().__init__()
        self.name, self.cover = name, cover
        self.setFixedSize(wide, high)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        draw_cover(painter, self.rect(), self.name, self.cover(), 6)


def picture_card(sign, *parts, buttons=(), gap=8):
    """A card with a cover or an icon on the left, and everything else beside it."""
    parts = list(parts)
    if buttons:
        line = buttons_line(buttons)
        line.layout().setContentsMargins(0, 10, 0, 0)
        parts.append(line)
    words = box(QtWidgets.QVBoxLayout, *parts, gap=gap)
    words.layout().addStretch()  # beside a high cover, the lines stay together
    return card(with_sign(sign, words, gap=18))


def facts_card(icon, title, lines, buttons=()):
    """What is known about one thing, one line for each fact."""
    head = label(title, "heading")
    if icon:
        head = with_sign(tile(icon), head, gap=14)
        head.layout().itemAt(1).setAlignment(Qt.AlignVCenter)
    made = card(head, box(QtWidgets.QVBoxLayout, *lines, gap=8), buttons=buttons, gap=12)
    made.layout().addStretch()
    return made


def amount_card(icon, title, amount):
    """How much of one kind there is."""
    words = box(QtWidgets.QVBoxLayout, label(title, "quiet"), label(amount, "number", False))
    words.layout().insertStretch(0)
    words.layout().addStretch()
    inside = with_sign(tile(icon), words, gap=14)
    inside.layout().itemAt(0).setAlignment(Qt.AlignVCenter)
    return card(inside, margins=(20, 16, 20, 16))


def storage_row(sign, name, sizes, action):
    """What one game takes, with a button that leads to it. sizes: texts"""
    line = functools.reduce(lambda first, second: say("window.both", first=first, second=second), sizes)
    words = box(QtWidgets.QVBoxLayout, OneLine(name, "strong", Qt.ElideRight), label(line, "quiet"))
    words = with_sign(sign, words, gap=18)
    words.layout().itemAt(1).setAlignment(Qt.AlignVCenter)
    action.setAccessibleName(say("window.about", text=action.words(), name=name))
    made = beside(words, action, least=300)
    made.setContentsMargins(0, 4, 0, 4)
    return made


class Header(QtWidgets.QWidget):
    """The picture over the list of games, with the speech box on it if there is something to say."""
    HIGH, TOP, LEFT, RIGHT, SMALL = 214, 112, 30, 360, 900  # SMALL: under this width, the box gets all of it

    def __init__(self, speech=None):
        super().__init__()
        self.speech = speech
        if speech:
            speech.setParent(self)
        policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _box(self, width):
        across = width - self.LEFT - (34 if width < self.SMALL else self.RIGHT)
        high = max(self.speech.layout().totalHeightForWidth(across), 90 + Speech.ABOVE)
        return QtCore.QRect(self.LEFT, self.TOP - Speech.ABOVE, across, high)

    def sizeHint(self):
        return QtCore.QSize(600, self.HIGH)

    def heightForWidth(self, width):
        return max(self.HIGH, self._box(width).bottom() + 13) if self.speech else self.HIGH

    def resizeEvent(self, event):
        if self.speech:
            self.speech.setGeometry(self._box(self.width()))

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        picture = theme.scene("header")
        wide, left = picture.width(), self.width() - picture.width()
        if left <= 0:
            painter.drawPixmap(left, 0, picture)
        else:  # wider than the picture: as wide as the page, and cut off as much at the top as at the bottom
            high = self.HIGH * wide / self.width()
            painter.drawPixmap(QtCore.QRectF(0, 0, self.width(), self.HIGH), picture,
                               QtCore.QRectF(0, (self.HIGH - high) / 2, wide, high))
        if self.height() > self.HIGH:
            place = QtCore.QRect(0, self.HIGH, self.width(), self.height() - self.HIGH)
            painter.fillRect(place, picture.toImage().pixelColor(wide // 3, self.HIGH - 1))


def games_card(rows):
    """Rows of games in one card, with lines between them."""
    frame = QtWidgets.QFrame(objectName="card")
    layout = QtWidgets.QVBoxLayout(frame)
    layout.setContentsMargins(2, 2, 2, 2)
    layout.setSpacing(0)
    for number, part in enumerate(rows):
        if number:
            layout.addWidget(rule())
        layout.addWidget(part)
    return frame


def group(title, *under, gap=8):
    """A heading over a part of the page."""
    head = label(title, "group")
    head.setContentsMargins(2, 0, 2, 0)
    return box(QtWidgets.QVBoxLayout, head, *under, gap=gap)


def copy_button(text, wanted, kind=""):
    """A button that copies something. A tick on it says that it is done. wanted: a function that returns the text"""
    made = Button(text, kind, "file")

    def copy():
        QtWidgets.QApplication.clipboard().setText(wanted())
        made.sign = "check2"
        made.update()

    made.clicked.connect(lambda: copy())
    return made


def command(text):
    """A command to copy. It can be long, so it is cut into lines anywhere."""
    made = QtWidgets.QPlainTextEdit(text, objectName="command")
    made.setReadOnly(True)
    made.setFocusPolicy(Qt.NoFocus)
    made.setLineWrapMode(QtWidgets.QPlainTextEdit.WidgetWidth)
    made.setWordWrapMode(QtGui.QTextOption.WrapAnywhere)
    made.setFixedHeight(120)
    return made


def side_choice(icon, title, text, chosen, action):
    """One of a few choices under each other, beside what belongs to the chosen one."""
    words = box(QtWidgets.QVBoxLayout, label(title, "strong"), *([label(text, "quiet")] if text else []))
    inside = with_sign(tile(icon), words, gap=14)
    inside.layout().itemAt(0).setAlignment(Qt.AlignVCenter)
    made = Panel(inside, "", (16, 14, 16, 14))
    made.setCheckable(True)
    made.setChecked(chosen)
    made.setAccessibleName(title)
    made.clicked.connect(lambda: (made.setChecked(chosen), action()))
    return made


def big_choice(icon, title, text, action):
    """A wide button with an icon, a title, and a line about it."""
    words = box(QtWidgets.QVBoxLayout, label(title, "choice_title"), *([label(text, "quiet")] if text else []))
    inside = QtWidgets.QWidget(objectName="inside")
    line = QtWidgets.QHBoxLayout(inside)
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(18)
    line.addWidget(tile(icon))
    line.addWidget(words, 1)
    line.addWidget(Sign("chev"))
    made = Panel(inside, "", (20, 14, 20, 14))
    made.setMinimumHeight(96)
    made.setAccessibleName(title)
    made.clicked.connect(lambda: action())
    return made


def columns(left, right):
    """The cover and buttons of a game on the left, everything else on the right."""
    made = QtWidgets.QWidget(objectName="inside")
    line = QtWidgets.QHBoxLayout(made)
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(26)
    narrow = box(QtWidgets.QVBoxLayout, *left, gap=12)
    narrow.setFixedWidth(262)
    line.addWidget(narrow, 0, Qt.AlignTop)
    line.addWidget(box(QtWidgets.QVBoxLayout, *right, gap=18), 1, Qt.AlignTop)
    return made


def file_row(name, when, *buttons):
    """A save file: its name, when it was changed, and buttons."""
    when = label(when, "quiet", False)
    made = beside(beside(OneLine(name), when, least=180), buttons_line(buttons), least=120) if buttons \
        else beside(OneLine(name), when, least=180)
    made.setMinimumHeight(66)
    return made


def version_row(title, text, button):
    """Something older that can be restored, and what is known about it."""
    made = beside(box(QtWidgets.QVBoxLayout, label(title, "strong"), label(text, "quiet"), gap=2), button, least=300)
    made.setMinimumHeight(76)
    return made


class ChoiceCard(QtWidgets.QFrame):
    """One of a few big choices: a circle with a title, and what belongs to it under that."""

    def __init__(self, title, *under):
        super().__init__(objectName="inside")
        self.choice = Choice(title)
        column = QtWidgets.QVBoxLayout(self)
        column.setContentsMargins(14, 8, 22, 18)
        column.setSpacing(0)
        column.addWidget(self.choice)
        for part in under:
            if not part.findChild(Tick):  # those have this space themselves, for their ring
                part.setContentsMargins(_Ticked.BEFORE, 0, 0, 0)
        self.under = box(QtWidgets.QVBoxLayout, *under, gap=6, margins=(34 + _Ticked.SPACE, 0, 0, 0))
        column.addWidget(self.under)
        self.choice.toggled.connect(lambda _: self.update())

    def mouseReleaseEvent(self, event):
        if self.choice.isEnabled():
            self.choice.click()

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        able, chosen = _able(self.choice), self.choice.isChecked()
        width = 3 if chosen else 2
        pen = QtGui.QPen(theme.colour("pri" if chosen else "line" if able else "bline"), width)
        if not able:
            pen.setDashPattern([3, 2.5])
        painter.setPen(pen)
        painter.setBrush(theme.colour("card" if able else "bg"))
        half = width / 2
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(half, half, -half, -half), 12 - half, 12 - half)
