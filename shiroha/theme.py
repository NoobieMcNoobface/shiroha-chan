"""How the window looks: its colours in both themes, its fonts, and its pictures and icons.

Parts ask for a colour while they are drawn, so a window can change its theme at any time.
"""

import functools
import os
import sys

from PySide6 import QtCore, QtGui
from PySide6.QtCore import Qt

from . import look_art, text

LIGHT, DARK, SYSTEM = "light", "dark", "system"  # what the user can choose

_COLOURS = {  # name: (light, dark)
    "bg": ("#e9f5fb", "#0b1f2e"), "card": ("#ffffff", "#143246"), "menu": ("#0f5468", "#071622"),
    "onmenu": ("#ffffff", "#eaf6fb"), "chos": ("#ffffff", "#1f5f74"), "onchos": ("#0f5468", "#ffffff"),
    "text": ("#0f2f42", "#eaf6fb"), "sec": ("#456173", "#a9c7d6"), "pri": ("#0f6f8a", "#74d6e6"),
    "onpri": ("#ffffff", "#062130"), "btn": ("#ffffff", "#1f465e"), "bline": ("#5f8b9f", "#5c8ba3"),
    "line": ("#d3e6ef", "#244a60"), "ok": ("#0f6f8a", "#74d6e6"), "wait": ("#85560a", "#ffd27a"),
    "bad": ("#b3261e", "#ffaba3"), "focus": ("#b85c00", "#ffc845"), "menufocus": ("#ffc845", "#ffc845"),
    "speechfocus": ("#ffd166", "#ffd166"), "pin": ("#e0a63c", "#e0a63c"), "onpin": ("#1d1405", "#1d1405"),
    "sb": ("#bfe3ef", "#23566c"), "sf": ("#0f5468", "#d6f2f9"), "tb1": ("#0c566d", "#0f4a5f"),
    "tb2": ("#167189", "#14607a"), "edge": ("#7fe0ee", "#74d6e6"), "tag": ("#ffffff", "#74d6e6"),
    "ontag": ("#0c566d", "#062130"), "box": ("#176f86", "#12566a"), "warnbg": ("#fff4dc", "#3a2f14"),
    "errbg": ("#fde8e6", "#3d2222"), "white": ("#ffffff", "#ffffff"), "onwhite": ("#0f4456", "#0f4456"),
    "pripress": ("#0a5568", "#5bc3d4"), "press": ("#d3e9f2", "#2a5a74"), "badpress": ("#fde4e2", "#4a2626"),
}
_dark = [False]


def choose(wanted):
    """Use this theme from now on: LIGHT, DARK or SYSTEM. Returns True if that changes anything."""
    before, _dark[0] = _dark[0], wanted == DARK if wanted in (LIGHT, DARK) else system_is_dark()
    return _dark[0] != before


def system_is_dark():
    """Game Mode doesn't say what it is, so it gets the dark one that fits around it."""
    scheme = QtGui.QGuiApplication.styleHints().colorScheme()
    if scheme == Qt.ColorScheme.Unknown:
        return "gamescope" in os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    return scheme == Qt.ColorScheme.Dark


def is_dark():
    return _dark[0]


def name(colour):
    """Return a colour as "#rrggbb"."""
    return _COLOURS[colour][_dark[0]]


def colour(wanted):
    return QtGui.QColor(name(wanted))


# ---------------------------------------------------------------- fonts


def families():
    western, japanese = (("Segoe UI",), ("Yu Gothic UI",)) if sys.platform == "win32" else (
        ("Noto Sans",), ("Noto Sans CJK JP",))
    more = ("Noto Sans", "Noto Sans CJK JP") if sys.platform == "win32" else ()
    return [*japanese, *western, *more] if text.language() == "ja" else [*western, *japanese, *more]


def font(size=19, bold=False):
    """bold: semibold, or the nearest that the font has"""
    made = QtGui.QFont()
    made.setFamilies(families())
    made.setPixelSize(size)
    made.setWeight(QtGui.QFont.DemiBold if bold else QtGui.QFont.Normal)
    return made


# ---------------------------------------------------------------- icons and pictures


@functools.lru_cache(maxsize=None)
def _lines(icon):
    path, words = QtGui.QPainterPath(), look_art.ICONS[icon].split()
    while words:
        step = words.pop(0)
        if step == "Z":
            path.closeSubpath()
            continue
        numbers = [float(words.pop(0)) for _ in range(6 if step == "C" else 2)]
        {"M": path.moveTo, "L": path.lineTo, "C": path.cubicTo}[step](*numbers)
    return path


def draw_icon(painter, icon, x, y, size, ink, width=2.2):
    """Draw an icon in this colour, a QColor."""
    painter.save()
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.translate(x, y)
    painter.scale(size / 24, size / 24)
    painter.setPen(QtGui.QPen(ink, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(_lines(icon))
    painter.restore()


def mono(size):
    """The font for an ID or a command, where every letter has the same width."""
    made = QtGui.QFont()
    made.setFamilies(["Consolas", "Noto Sans Mono", "Hack", "monospace"])
    made.setStyleHint(QtGui.QFont.Monospace)
    made.setPixelSize(size)
    return made


def icon(wanted, ink="text", size=24):
    """Return an icon for a part that Qt draws itself."""
    picture = QtGui.QPixmap(size * 2, size * 2)
    picture.fill(Qt.transparent)
    painter = QtGui.QPainter(picture)
    draw_icon(painter, wanted, 0, 0, size * 2, colour(ink))
    painter.end()
    picture.setDevicePixelRatio(2)
    return QtGui.QIcon(picture)


@functools.lru_cache(maxsize=None)
def picture(wanted):
    made = QtGui.QPixmap()
    made.loadFromData(look_art.picture(wanted), "PNG")
    return made


def scene(wanted, sharp=1):
    """Return a picture for the time of day of this theme. sharp: how many pixels of the screen are one of Qt's"""
    wanted += "_night" if _dark[0] else "_day"
    return picture(wanted + "@2x" if sharp > 1.05 and wanted + "@2x" in look_art._PICTURES else wanted)


ICON_SIZES = (16, 24, 32, 48, 64, 256)


def app_icon(waiting=False):
    """The icon of the app. The dot means that something needs attention."""
    made = QtGui.QIcon()
    for size in ICON_SIZES:
        made.addPixmap(picture("icon_%d%s" % (size, "_dot" if waiting else "")))
    return made


# ---------------------------------------------------------------- the rest


_SHEET = """
* { font-family: %(families)s; font-size: 19px; color: @text; }
QMainWindow, QScrollArea, QDialog, QMessageBox, #page { background: @bg; border: none; }
QScrollArea > QWidget > QScrollArea { background: transparent; }
#inside { background: transparent; }
#side { background: @menu; border: none; }
#side #name { font-size: 24px; font-weight: 600; color: @onmenu; }
#side #status { background: @tb1; border: none; border-top: 3px solid @edge; color: @white; padding: 12px 24px 18px 24px; }
#pin { background: @pin; border: none; border-radius: 6px; }
#step_done { background: @ok; border: none; }
#step_later { background: @line; border: none; }
#heading { font-size: 22px; font-weight: 600; }
#question { font-size: 24px; font-weight: 600; }
#choice_title { font-size: 21px; font-weight: 600; }
#strong { font-weight: 600; }
#group { font-weight: 600; color: @sec; }
#number { font-size: 28px; font-weight: 600; }
#quiet { color: @sec; }
#problem, #bad { color: @bad; }
#ok, #newest { color: @ok; }
#newest { font-weight: 600; }
#wait { color: @wait; }
#command { background: @bg; border: 2px solid @line; border-radius: 10px; padding: 12px 14px;
    font-family: "Consolas", "Noto Sans Mono", "Hack", monospace; font-size: 17px; }
#card, #chosen, #off, #option { background: @card; border: 2px solid @line; border-radius: 12px; }
#chosen { border: 3px solid @pri; }
#off { background: @bg; border: 2px dashed @bline; }
#off QLabel { color: @sec; }
#warning, #error, #preview { background: @warnbg; border: 2px solid @wait; border-radius: 12px; }
#error { background: @errbg; border-color: @bad; }
#preview { background: @sb; border-color: @pri; }
#preview QLabel { font-weight: 600; }
#line { background: @line; border: none; }
#speech QLabel { color: @white; }
#speech #heading { font-size: 26px; }
#speech #says { font-size: 20px; }
QLineEdit, QComboBox, QAbstractSpinBox { background: @bg; border: 2px solid @bline; border-radius: 10px;
    padding: 0 14px; min-height: 52px; selection-background-color: @pri; selection-color: @onpri; }
QLineEdit:focus, QComboBox:focus { border: 3px solid @pri; padding: 0 13px; min-height: 50px; }
QLineEdit[wrong="true"] { border: 3px solid @bad; padding: 0 13px; min-height: 50px; }
QLineEdit:disabled, QComboBox:disabled { background: @card; border: 2px dashed @bline; color: @sec; }
QComboBox { background: @btn; padding-right: 8px; }
QComboBox::drop-down { border: none; width: 34px; }
QComboBox::down-arrow { image: none; }
QComboBox QAbstractItemView { background: @card; border: 2px solid @bline; outline: none;
    selection-background-color: @sb; selection-color: @text; }
QComboBox QAbstractItemView::item { min-height: 52px; padding-left: 12px; }
QListView, QTreeView { background: @bg; border: 2px solid @line; border-radius: 12px; outline: none; padding: 6px;
    selection-background-color: @sb; selection-color: @text; }
QListView::item, QTreeView::item { min-height: 40px; padding: 0 8px; border: 3px solid transparent; border-radius: 8px; }
QListView::item:selected, QTreeView::item:selected { background: @sb; color: @text; }
QListView::item:focus, QTreeView::item:focus { border-color: @focus; }
QHeaderView::section { background: @card; border: none; padding: 8px; }
QToolButton { background: @btn; border: 2px solid @bline; border-radius: 10px; min-width: 44px; min-height: 44px; }
QToolButton:focus { border-color: @focus; }
QMessageBox QPushButton, QFileDialog QPushButton { background: @btn; border: 2px solid @bline; border-radius: 10px;
    padding: 0 20px; min-height: 54px; }
QMessageBox QPushButton:focus, QFileDialog QPushButton:focus { border: 4px solid @focus; }
QToolTip { background: @card; color: @text; border: 2px solid @bline; padding: 4px 8px; }
QScrollBar { background: transparent; border: none; }
QScrollBar:vertical { width: 18px; }
QScrollBar:horizontal { height: 18px; }
QScrollBar::handle { background: @bline; border-radius: 5px; margin: 4px; }
QScrollBar::handle:vertical { min-height: 60px; }
QScrollBar::handle:horizontal { min-width: 60px; }
QScrollBar::add-line, QScrollBar::sub-line { height: 0; width: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
"""


def sheet():
    """The style sheet of a window in this theme."""
    made = _SHEET % {"families": ", ".join('"%s"' % family for family in families())}
    for wanted in sorted(_COLOURS, key=len, reverse=True):
        made = made.replace("@" + wanted, name(wanted))
    return made
