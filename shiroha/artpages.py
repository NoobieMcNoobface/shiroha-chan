"""The pages for the pictures of a game: an overview, finding others, and cropping.

Nothing is saved here. The result is a PNG for each slot, exactly as the overview shows it.
"""

import math
from dataclasses import dataclass
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

from . import chooser, pictures, theme, widgets, window
from .linking import LinkError
from .text import commas, say, sentences, tip
from .widgets import text_line

BROWSE, PASTE = "browse", "paste"
ENDINGS = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
MOST_FILES = 500  # of one folder
SHOWN = 12  # pictures at a time
MOST = 12000  # pixels along one side
GRID = {"cover": (120, 180), "banner": (210, 98), "background": (210, 118),
        "logo": (180, 113)}  # the room for each picture
SMALLEST = 0.1  # a crop, as part of the biggest one that is possible



def _shown(place):
    """What people see of a place where pictures come from."""
    return {BROWSE: say("common.browse"), PASTE: say("pictures_page.paste")}.get(place, place)


def load(data):
    """Turn the bytes of a file into a picture."""
    buffer = QtCore.QBuffer()
    buffer.setData(data)
    buffer.open(QtCore.QIODevice.ReadOnly)
    reader = QtGui.QImageReader(buffer)
    reader.setAutoTransform(True)
    size = reader.size()
    if bytes(reader.format()).startswith(b"svg") or max(size.width(), size.height()) > MOST:
        raise LinkError(say("pictures_page.the_app_cant_use_this_kind_of"))
    image = reader.read()
    if image.isNull() or min(image.width(), image.height()) < 8:
        raise LinkError(say("pictures_page.this_is_not_a_picture_that_the"))
    return image


def whole(image, ratio):
    """Return the biggest part of a picture with this shape, from its middle."""
    width, height = image.width(), image.height()
    if ratio is None:
        return QtCore.QRectF(0, 0, width, height)
    wide, high = min(width, height * ratio), min(height, width / ratio)
    return QtCore.QRectF((width - wide) / 2, (height - high) / 2, wide, high)


def fits(image, slot):
    """True if a picture has the right shape already."""
    return slot.ratio is None or abs(image.width() / image.height() / slot.ratio - 1) < 0.015


def read_file(path):
    """Return the contents of a picture on this device."""
    if path.stat().st_size > pictures.LIMIT:
        raise LinkError(say("common.this_picture_is_too_big"))
    return path.read_bytes()


def files_for(folder, slot):
    """Return the pictures in a folder as [Picture], those that fit the slot best first."""
    found = []
    for path in sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in ENDINGS)[:MOST_FILES]:
        reader = QtGui.QImageReader(str(path))
        size = reader.size()  # only the start of the file is read for this
        if min(size.width(), size.height()) < 8 or max(size.width(), size.height()) > MOST:
            continue
        if slot.ratio:
            order = round(abs(math.log(size.width() / size.height() / slot.ratio)), 2)
        else:
            order = (slot.key not in path.stem.lower(), not QtGui.QImage(
                1, 1, reader.imageFormat()).hasAlphaChannel())
        found.append((order, path.name, pictures.Picture(
            BROWSE, str(path), "", (size.width(), size.height()), text=path.name)))
    return [picture for _, _, picture in sorted(found, key=lambda item: item[:2])]


def small_file(path, room):
    """Like small_version, but for a file. Big ones are made smaller while they are read."""
    reader = QtGui.QImageReader(path)
    reader.setAutoTransform(True)
    if reader.size().isValid():
        reader.setScaledSize(reader.size().scaled(QtCore.QSize(*room), Qt.KeepAspectRatio))
    image = reader.read()
    return None if image.isNull() else image


@dataclass(frozen=True)
class Art:
    """A picture for one slot. final: exactly what Steam gets"""
    image: QtGui.QImage
    area: QtCore.QRectF  # the part that is used
    source: str
    final: QtGui.QImage

    @property
    def png(self):
        buffer = QtCore.QBuffer()
        buffer.open(QtCore.QIODevice.WriteOnly)
        if not self.final.save(buffer, "PNG"):
            raise LinkError(say("pictures_page.the_picture_could_not_be_turned_into"))
        return bytes(buffer.data())


def make(image, slot, source, area=None):
    """Cut out the area, and make it smaller if it is bigger than Steam needs."""
    area = area or whole(image, slot.ratio)
    final = image.copy(area.toRect().intersected(image.rect()))
    if slot.ratio:
        width = min(final.width(), slot.most[0])
        final = final.scaled(QtCore.QSize(width, round(width / slot.ratio)),
                             Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    elif final.width() > slot.most[0] or final.height() > slot.most[1]:
        final = final.scaled(QtCore.QSize(*slot.most), Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return Art(image, area, source, final)


def draw_checks(painter, place):
    """What shows through a transparent picture."""
    painter.fillRect(place, theme.colour("card"))
    painter.save()
    painter.setClipRect(place)
    for down in range(math.ceil(place.height() / 8)):
        for across in range(down % 2, math.ceil(place.width() / 8), 2):
            painter.fillRect(QtCore.QRectF(place.x() + across * 8, place.y() + down * 8, 8, 8), theme.colour("line"))
    painter.restore()


class PictureButton(QtWidgets.QPushButton):
    """A picture to choose."""

    def __init__(self, image, room, action):
        """image: small already"""
        super().__init__()
        self.image = image
        self.setFixedSize(*room)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(lambda: action())

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHints(QtGui.QPainter.Antialiasing | QtGui.QPainter.SmoothPixmapTransform)
        shape = QtGui.QPainterPath()
        shape.addRoundedRect(QtCore.QRectF(self.rect()), 8, 8)
        painter.setClipPath(shape)
        painter.fillRect(self.rect(), theme.colour("line"))
        size = QtCore.QSizeF(self.image.size()).scaled(QtCore.QSizeF(self.size()), Qt.KeepAspectRatio)
        place = QtCore.QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                              size.width(), size.height())
        if self.image.hasAlphaChannel():
            draw_checks(painter, place)
        painter.drawImage(place, self.image)
        if self.isDown():
            painter.fillRect(self.rect(), QtGui.QColor(0, 0, 0, 70))


class View(QtWidgets.QWidget):
    """Shows a picture as big as there is room. A pattern shows through where it is transparent."""

    def __init__(self, image, height, name):
        super().__init__()
        self.image = image
        self.setFixedHeight(height)
        self.setAccessibleName(name)

    def place(self):
        size = QtCore.QSizeF(self.image.size()).scaled(QtCore.QSizeF(self.size()), Qt.KeepAspectRatio)
        return QtCore.QRectF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2,
                             size.width(), size.height())

    def paintEvent(self, event):
        self.draw(QtGui.QPainter(self))

    def draw(self, painter):
        place = self.place()
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        if self.image.hasAlphaChannel():
            draw_checks(painter, place)
        painter.drawImage(place, self.image)


class CropView(View):
    """Shows a picture with a frame of a fixed shape. Drag it, or use the arrow keys and the wheel."""
    own_arrows = True  # a controller moves the frame, not the focus

    def __init__(self, image, ratio, area, height):
        super().__init__(image, height, say("pictures_page.crop_drag_to_move_and_change_the"))
        self.ratio, self.area, self.most = ratio, QtCore.QRectF(area), whole(image, ratio).width()
        self.held = None
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.SizeAllCursor)

    def put(self, middle, width):
        """Put the frame there, as far as the picture goes."""
        width = min(max(width, self.most * SMALLEST), self.most)
        height = width / self.ratio
        left = min(max(middle.x() - width / 2, 0), self.image.width() - width)
        top = min(max(middle.y() - height / 2, 0), self.image.height() - height)
        self.area = QtCore.QRectF(left, top, width, height)
        self.update()

    def resize_by(self, factor):
        self.put(self.area.center(), self.area.width() * factor)

    def move_by(self, across, down):
        self.put(self.area.center() + QtCore.QPointF(across, down), self.area.width())

    def scale(self):
        return self.place().width() / self.image.width()

    def mousePressEvent(self, event):
        self.held = event.position()

    def mouseMoveEvent(self, event):
        if self.held is not None:
            way = (event.position() - self.held) / self.scale()
            self.held = event.position()
            self.move_by(way.x(), way.y())

    def mouseReleaseEvent(self, event):
        self.held = None

    def wheelEvent(self, event):
        self.resize_by(0.95 if event.angleDelta().y() > 0 else 1 / 0.95)
        event.accept()

    def keyPressEvent(self, event):
        step = self.area.width() / 50
        ways = {Qt.Key_Left: (-step, 0), Qt.Key_Right: (step, 0), Qt.Key_Up: (0, -step),
                Qt.Key_Down: (0, step)}
        if event.key() in ways:
            self.move_by(*ways[event.key()])
        elif event.key() in (Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Minus):
            self.resize_by(0.95 if event.key() == Qt.Key_Minus else 1 / 0.95)
        else:
            super().keyPressEvent(event)

    def draw(self, painter):
        super().draw(painter)
        place, scale = self.place(), self.scale()
        frame = QtCore.QRectF(place.x() + self.area.x() * scale, place.y() + self.area.y() * scale,
                              self.area.width() * scale, self.area.height() * scale)
        outside, inside = QtGui.QPainterPath(), QtGui.QPainterPath()
        outside.addRect(place)
        inside.addRect(frame)
        painter.fillPath(outside.subtracted(inside), QtGui.QColor(10, 16, 22, 190))
        painter.setPen(QtGui.QPen(theme.colour("edge"), 3))
        painter.drawRect(frame)


def small_version(data, room):
    """Return a picture for a button, or None if it can't be read."""
    try:
        return load(data).scaled(QtCore.QSize(*room), Qt.KeepAspectRatio, Qt.SmoothTransformation)
    except LinkError:
        return None


class ArtPages:
    def __init__(self, main, name, novel, back, done, folder="", now=None, top=lambda: []):
        """novel: on VNDB, or None. done: gets the pictures as ((slot, contents of a PNG), ...).
        folder: where to start looking for a file of the user
        now: {slot: contents} of a game that is in Steam already. Then the app suggests no others, and
        done only gets what was changed, with None for a picture that was taken away.
        top: returns what is at the top of the first page
        """
        self.given, self.now, self.top = now, {}, top
        self.main, self.backend, self.name, self.novel = main, main.backend, name, novel
        self.back, self.done = back, done
        self.gallery, self.chosen, self.explicit = None, {}, False
        self.folder, self.browsed = folder, False  # browsed: the user chose a file in this folder
        self.words = name  # what is searched for. The game's name stays as it is

    def attempt(self, work, then):
        """Do something in the background, then call then(result, problem).

        A problem is shown on the page where it belongs, so nothing that was chosen gets lost.
        """
        def safely():
            try:
                return work(), ""
            except (LinkError, OSError) as error:
                return None, window.short_text(str(error))

        self.main.work(safely, lambda result: then(*result))

    # ------------------------------------------------------------ overview

    def start(self):
        """Look for pictures, and suggest one for each slot."""
        if self.gallery:  # the user came back
            self.overview()
            return
        def look():
            gallery = self.backend.gallery(self.name, self.novel)
            return gallery, self.suggest(gallery, pictures.SLOTS) if self.given is None else {}

        def arrived(result, problem):
            self.gallery, self.chosen = result or (pictures.Gallery((self.name,)), {})
            if self.given is not None:
                self.now, unread = self.load_now()
                self.chosen = dict(self.now)
                problem = sentences(problem, unread)
            self.overview(problem)

        self.attempt(look, arrived)

    def load_now(self):
        """Return the pictures that the game has now, and which of them can't be shown."""
        found, unread = {}, []
        for slot in pictures.SLOTS:
            if slot.key in self.given:
                try:
                    image = load(self.given[slot.key])
                    found[slot.key] = Art(image, whole(image, slot.ratio), say("pictures_page.in_steam_now"), image)
                except LinkError:
                    unread.append(slot.in_text)
        return found, say("pictures_page.the_app_cant_show_this_picture_that",
                          pictures=commas(unread)) if unread else ""

    @staticmethod
    def suggest(gallery, slots):
        found = {}
        for slot in slots:
            for picture in gallery.suggestions(slot):
                try:
                    found[slot.key] = make(load(pictures.full(picture)), slot, picture.source)
                    break
                except LinkError:
                    continue  # such as a game without a logo
        return found

    def search_as(self, words):
        """Look for pictures under other words, such as the Japanese title. The name stays."""
        words = words.strip()
        if not words:
            return
        self.words = words

        def arrived(result, problem):
            if result:
                self.gallery = result
            self.overview(problem or ("" if result and (result.novel or result.games) else
                                      say("pictures_page.nothing_was_found_for", words=words)))

        self.attempt(lambda: self.backend.gallery(words, None), arrived)

    def overview(self, problem=""):
        problems = [problem] if problem else []
        problems += [say("window.about", text=where, name=what) for where, what in self.gallery.problems.items()]
        links = []
        if self.gallery.novel:
            links.append(window.button(say("pictures_page.vndb_page"), lambda: self.browse(self.gallery.novel.page), "",
                                       "ext"))
        if self.gallery.about.site:
            links.append(window.button(say("pictures_page.official_site"),
                                       lambda: self.browse(self.gallery.about.site), "", "ext"))
        line = text_line(self.words, say("pictures_page.search_for"))
        line.returnPressed.connect(lambda: self.search_as(line.text()))
        self.main.show_page(say("pictures_page.pictures_for_steam"), [
            *self.top(),
            *([widgets.notice("error", *problems)] if problems else []),
            window.label(say("pictures_page.steam_gets_exactly_what_you_see_here"), "quiet"), self.slots(),
            window.card(*self.main.about_pages() * bool(links), buttons=[
                window.button(say("common.continue"), self.finish, "main"), *links]),
            window.card(window.label(say("pictures_page.search_under_another_name"), "heading"), window.label(
                say("pictures_page.such_as_its_japanese_title_the_games"), "quiet"), line,
                buttons=[window.button(say("common.search"), lambda: self.search_as(line.text()), "", "search")])],
            self.back)

    def slots(self, now=None):
        """The four places for pictures beside each other. now: the one that the user is changing"""
        return widgets.held(widgets.Tiles(215, (4, 2, 1), 12), *(
            self.slot_card(slot, slot is now) for slot in pictures.SLOTS))

    def slot_card(self, slot, now=False):
        art = self.chosen.get(slot.key)

        def empty():
            del self.chosen[slot.key]
            self.overview()

        def action(text, what):
            made = window.button(text, what, "small")  # three of them have to fit
            made.setAccessibleName(say("window.about", text=slot.name, name=text))
            return made

        buttons = [action(say("pictures_page.change") if art else say("pictures_page.find_one"),
                          lambda: self.find(slot))]
        if art is None:
            room = window.label(say("pictures_page.no", picture=slot.in_text), "quiet")
            room.setFixedHeight(130)
            room.setAlignment(Qt.AlignCenter)
            text = " "
        else:
            room = View(art.final, 130, slot.name)
            text = say("pictures_page.source_and_size", source=art.source, width=art.final.width(),
                       height=art.final.height())
            if slot.ratio and art.final.width() < slot.size[0] * 0.45:
                text = say("pictures_page.it_may_look_blurry", picture=text)
            if slot.ratio:
                buttons.append(action(say("pictures_page.crop"), lambda: self.crop(
                    slot, art.image, art.source, art.area, self.overview)))
            buttons.append(action(say("pictures_page.remove"), empty))
        made = widgets.card(window.label(slot.name, "strong"), window.label(text, "quiet"), room, gap=6,
                            name="chosen" if now else "card", margins=(16, 14, 14, 14))
        made.layout().addStretch()
        made.layout().addWidget(widgets.buttons_line(buttons, gap=8))
        return made

    def finish(self):
        art = [(slot.key, self.chosen[slot.key]) for slot in pictures.SLOTS if slot.key in self.chosen
               and self.chosen[slot.key] is not self.now.get(slot.key)]
        gone = tuple((key, None) for key in self.now if key not in self.chosen)
        self.attempt(lambda: tuple((key, picture.png) for key, picture in art) + gone,
                     lambda result, problem: self.overview(problem) if problem else self.done(result))

    def browse(self, address):
        self.main.open_page(address)

    # ------------------------------------------------------------ finding another picture

    def find(self, slot, source="", shown=SHOWN):
        """Show the pictures of one source. Without a source, the first one that has some."""
        def look():
            room = GRID[slot.key]
            place = source or (BROWSE if self.browsed else next((
                name for name in (pictures.STEAM, pictures.GRID, pictures.VNDB)
                if self.gallery.of(name, slot)), BROWSE))
            if place == BROWSE:
                found = files_for(self.folder, slot) if self.browsed else []
            else:
                found = [] if place == PASTE else self.gallery.of(place, slot)
            visible = [p for p in found if self.explicit or not p.explicit]
            small = {} if place == BROWSE else pictures.thumbnails(visible[:shown])
            buttons = []
            for picture in visible[:shown]:
                image = small_file(picture.url, room) if place == BROWSE else small_version(
                    small.get(picture.thumb, b""), room)
                if image:
                    buttons.append((picture, image))
            return place, buttons, len(visible) > shown, sum(p.explicit for p in found)

        self.attempt(look, lambda result, problem: self.overview(problem) if problem
                     else self.show_found(slot, shown, *result))

    def show_found(self, slot, shown, place, found, more, hidden):
        tabs = []
        for name in (pictures.STEAM, pictures.GRID, pictures.VNDB, BROWSE, PASTE):
            tabs.append(widgets.option(_shown(name), lambda name=name: self.find(slot, name), name == place))
        parts = [self.slots(slot), widgets.group(say("pictures_page.find_a_picture", picture=slot.name),
                                                 widgets.buttons_line(tabs, gap=10))]
        if place == PASTE:
            parts.append(self.paste_card(slot))
        elif place == BROWSE:
            parts.append(self.browse_card(slot))
            if self.browsed:
                parts += self.found_parts(slot, shown, place, found, more, hidden)
        elif place == pictures.GRID and not self.gallery.has_key:
            parts.append(self.key_card(slot))
        else:
            game = self.gallery.game if place == pictures.GRID else None
            if game:
                parts.append(window.card(
                    window.label(say("pictures_page.pictures_of", game=game.name, year=game.year) if game.year
                                 else say("pictures_page.pictures_of_2", game=game.name)),
                    buttons=[window.button(say("pictures_page.another_game"), lambda: self.show_games(slot))]
                    if len(self.gallery.games) > 1 else []))
            parts += self.found_parts(slot, shown, place, found, more, hidden)
        self.show_finding(parts)

    def show_finding(self, parts):
        """Show the four places with something under them, and go on with the first thing that can be chosen there."""
        self.main.show_page(say("pictures_page.pictures_for_steam"), [*self.top(), *parts], self.overview)
        found = [made for made in self.main.page.findChildren(QtWidgets.QAbstractButton) if made.objectName() == "option"]
        found = self.main.page.findChildren(PictureButton) or [made for made in found if made.isChecked()]
        if found:
            found[0].setFocus()

    def found_parts(self, slot, shown, place, found, more, hidden):
        parts, room = [], GRID[slot.key]
        if found:
            grid = []
            for number, (picture, image) in enumerate(found, 1):
                text = [picture.text, say("pictures_page.size", width=picture.size[0], height=picture.size[1])
                        if picture.size else ""]
                made = PictureButton(image, room, lambda picture=picture: self.use(slot, picture))
                made.setAccessibleName("%s %d" % (_shown(place), number))
                made.setToolTip(tip(commas(filter(None, text))))
                grid.append(made)
            parts.append(window.card(widgets.buttons_line(grid, gap=16)))
        else:
            text = say("pictures_page.there_is_no_picture_in_this_folder") if place == BROWSE else \
                self.gallery.problems.get(place) or say("pictures_page.has_no_for_this_game", place=_shown(place),
                                                        picture=slot.in_text)
            parts.append(window.card(window.label(text, "quiet")))
        buttons = []
        if more:
            buttons.append(window.button(say("pictures_page.show_more"), lambda: self.find(slot, place, shown + SHOWN)))
        if hidden:
            buttons.append(window.button(
                say("pictures_page.hide_explicit_pictures") if self.explicit
                                         else say("pictures_page.show_explicit_pictures", count=hidden),
                lambda: self.switch_explicit(slot, place, shown)))
        return parts + ([window.card(buttons=buttons)] if buttons else [])

    def switch_explicit(self, slot, place, shown):
        self.explicit = not self.explicit
        self.find(slot, place, shown)

    def show_games(self, slot):
        def choose(game):
            self.gallery.game = game
            self.find(slot, pictures.GRID)

        self.main.show_page(say("pictures_page.which_game_is_it_on_steamgriddb"), [
            window.row(game.name, game.year, lambda game=game: choose(game), "choice")
            for game in self.gallery.games], lambda: self.find(slot, pictures.GRID))

    def use(self, slot, picture):
        """Take a picture. If it has another shape, it has to be cropped first."""
        if picture.source == BROWSE:
            self.use_file(slot, picture.url)
            return
        self.attempt(
            lambda: load(pictures.full(picture)),
            lambda image, problem: self.overview(problem) if problem else self.take(
                slot, image, picture.source, lambda: self.find(slot, picture.source)))

    def take(self, slot, image, source, back):
        if fits(image, slot):
            self.chosen[slot.key] = make(image, slot, source)
            self.overview()
        else:
            self.crop(slot, image, source, whole(image, slot.ratio), back)

    # ------------------------------------------------------------ files of the user

    def browse_card(self, slot, problem=""):
        place = [window.label(say("pictures_page.in", folder=window.short(self.folder)),
                              "quiet")] if self.browsed else [
            window.label(say("pictures_page.for_the_other_places_the_app_then"),
                         "quiet")]
        return window.card(
            window.label(say("pictures_page.choose_a_picture_on_this_device"), "heading"),
            *([widgets.state_line("x", problem, "bad")] if problem else []), *place,
            buttons=[window.button(say("pictures_page.choose_a_file"), lambda: self.choose_file(slot), "main")])

    def choose_file(self, slot):
        kinds = " ".join("*%s *%s" % (ending, ending.upper()) for ending in ENDINGS)
        path = chooser.file(self.main, say("pictures_page.choose_a_picture"), self.folder,
                            say("pictures_page.pictures", kinds=kinds))
        if path:
            self.folder, self.browsed = Path(path).parent, True
            self.use_file(slot, path)

    def use_file(self, slot, path):
        def arrived(image, problem):
            if problem:
                self.show_finding([self.slots(slot), self.browse_card(slot, problem)])
            else:
                self.take(slot, image, say("pictures_page.your_file"), lambda: self.find(slot, BROWSE))

        self.attempt(lambda: load(read_file(Path(path))), arrived)

    # ------------------------------------------------------------ the key, and pasting

    def key_card(self, slot, problem=""):
        line = text_line("", say("pictures_page.steamgriddb_key"))
        line.setEchoMode(QtWidgets.QLineEdit.Password)
        line.setProperty("wrong", bool(problem))

        def work(key):
            self.gallery.use_key(self.backend.set_grid_key(key))
            if self.given is not None:
                return {}
            return self.suggest(self.gallery, [s for s in pictures.SLOTS if s.key not in self.chosen])

        def arrived(found, problem):
            if problem:
                self.show_finding([self.slots(slot), self.key_card(slot, problem)])
            else:
                self.chosen.update(found)
                self.find(slot, pictures.GRID)

        def keep():
            key = line.text()
            if key.strip() and not self.main.preview:
                self.attempt(lambda: work(key), arrived)

        line.returnPressed.connect(keep)
        use = window.button(say("pictures_page.use_this_key"), keep, "main")
        self.main.guard(use)
        return window.card(
            window.label(say("pictures_page.steamgriddb_needs_a_free_key"), "heading"),
            window.label(say("pictures_page.log_in_there_copy_your_api_key"),
                         "quiet"), *self.main.about_pages(), *([widgets.state_line("x", problem, "bad")] if problem else []), line,
            buttons=[use, window.button(say("pictures_page.get_a_key"), lambda: self.browse(pictures.GRID_PAGE))])

    def paste_card(self, slot, problem="", text=""):
        line = text_line(text, say("pictures_page.address_of_a_picture"), 2000)
        line.setPlaceholderText("https://")

        def arrived(image, problem, text=""):
            if problem:
                self.show_finding([self.slots(slot), self.paste_card(slot, problem, text)])
            else:
                self.take(slot, image, say("pictures_page.pasted"), lambda: self.find(slot, PASTE))

        def fetch(address):
            address = address.strip()
            if address:
                self.attempt(lambda: load(pictures.download(address)),
                             lambda image, problem: arrived(image, problem, address))

        def paste():
            data = QtGui.QGuiApplication.clipboard().mimeData()
            files = [url.toLocalFile() for url in data.urls() if url.isLocalFile()]
            image = QtGui.QImage(data.imageData()) if data.hasImage() else QtGui.QImage()
            if min(image.width(), image.height()) >= 8:
                arrived(image, "")
            elif files:
                self.attempt(lambda: load(read_file(Path(files[0]))), arrived)
            elif data.text().strip().startswith(("http://", "https://")):
                fetch(data.text())
            else:
                arrived(None, say("pictures_page.there_is_no_picture_in_the_clipboard"), line.text())

        line.returnPressed.connect(lambda: fetch(line.text()))
        return window.card(
            window.label(say("pictures_page.copy_a_picture_a_picture_file_or"), "heading"),
            *([widgets.state_line("x", problem, "bad")] if problem else []),
            window.card(buttons=[window.button(say("pictures_page.paste_from_the_clipboard"), paste, "main")]),
            window.label(say("pictures_page.or_type_the_address_of_a_picture"), "quiet"), line,
            buttons=[window.button(say("pictures_page.load_it"), lambda: fetch(line.text()))])

    # ------------------------------------------------------------ cropping

    def crop(self, slot, image, source, area, back):
        view = CropView(image, slot.ratio, area, 470)

        def use():
            self.chosen[slot.key] = make(image, slot, source, view.area)
            self.overview()

        self.main.show_page(say("pictures_page.crop_the_picture", picture=slot.name), [
            window.label(say("pictures_page.drag_the_frame_to_the_part_that"), "quiet"), view,
            window.card(buttons=[
                window.button(say("pictures_page.use_this"), use, "main"),
                                 window.button(say("pictures_page.smaller"), lambda: view.resize_by(0.9)),
                window.button(say("pictures_page.larger"), lambda: view.resize_by(1 / 0.9)),
                window.button(say("common.cancel"), self.overview)])], back, still=True)
        view.setFocus()
