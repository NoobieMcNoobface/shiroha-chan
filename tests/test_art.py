"""Tests for the pictures of a new game: the sources, cropping, the pages, and Steam's folder.

Made-up answers and mock folders only. Nothing is sent anywhere.
"""

import io
import json
import os
import sys
import unittest
import urllib.error
import urllib.parse
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))
sys.path.insert(0, str(PROJECT / "tools"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    from PySide6.QtCore import Qt
except ImportError:
    raise unittest.SkipTest("the window needs PySide6")

import test_addgame  # noqa: E402
from shiroha import artpages, pictures, shortcuts, steamchanges, vndb  # noqa: E402
from shiroha.linking import LinkError  # noqa: E402
from shiroha.settings import Settings  # noqa: E402
from test_notes import TempTest  # noqa: E402

KEY = "made-up-key-0123456789"
COVER, BANNER, BACKGROUND, LOGO = pictures.SLOTS


def picture(width, height, color="#336699", kind="PNG"):
    image = QtGui.QImage(width, height, QtGui.QImage.Format_RGB32)
    image.fill(QtGui.QColor(color))
    buffer = QtCore.QBuffer()
    buffer.open(QtCore.QIODevice.WriteOnly)
    image.save(buffer, kind)
    return bytes(buffer.data())


def error(code):
    return urllib.error.HTTPError("https://example.com", code, "", {}, io.BytesIO())


class Web:
    """The internet, as far as the app asks for it."""

    def __init__(self):
        self.asked, self.files, self.grid_key = [], {}, KEY
        self.novels = [test_addgame.BLUE]
        self.image = {"url": "https://t.vndb.org/cover.jpg", "dims": [700, 1000], "sexual": 0,
                      "thumbnail": "https://t.vndb.org/cover.t.jpg"}
        self.shots = [{"url": "https://t.vndb.org/shot1.jpg", "dims": [1280, 720], "sexual": 1.9},
                      {"url": "https://t.vndb.org/shot2.jpg", "dims": [1280, 720], "sexual": 0.1},
                      {"url": "file:///c:/secret.png", "sexual": 0}]
        self.links = [{"name": "steam", "id": "777"}, {"name": "website", "url": "https://blue.example/"}]
        self.assets = {"asset_url_format": "steam/apps/777/${FILENAME}?t=1", "header": "header.jpg",
                       "library_capsule": "c.jpg", "library_capsule_2x": "c2.jpg",
                       "library_hero": "h.jpg", "library_hero_2x": "h2.jpg"}
        for name, size in (("cover.jpg", (700, 1000)), ("cover.t.jpg", (70, 100)),
                           ("shot1.jpg", (1280, 720)), ("shot2.jpg", (1280, 720)), ("c.jpg", (300, 450)),
                           ("c2.jpg", (600, 900)), ("header.jpg", (920, 430)), ("h.jpg", (1920, 620)),
                           ("h2.jpg", (3840, 1240)), ("logo.png", (300, 100)), ("logo_2x.png", (600, 200)),
                           ("grid.png", (600, 900)), ("other.png", (600, 900))):
            self.files[name] = picture(*size)

    def ask(self, kind, body):
        if kind == "release":
            found = [{"official": True, "extlinks": self.links}]
        elif body["filters"][0] == "id":
            found = [{"image": self.image, "screenshots": self.shots}]
        else:
            found = self.novels
        return json.dumps({"results": found}).encode()

    def read(self, request, limit, key=""):
        url = urllib.parse.urlsplit(request.full_url)
        self.asked.append((request.full_url, key))
        if url.hostname == "api.steampowered.com":
            return json.dumps({"response": {"store_items": [
                {"appid": 777, "name": "Blue Novel", "assets": self.assets}]}}).encode()
        if url.hostname == "www.steamgriddb.com":
            if key != self.grid_key:
                raise error(401)
            if "/search/" in url.path:
                return json.dumps({"success": True, "data": [
                    {"id": 1, "name": "Blue Novel Fan Disc"},
                    {"id": 2, "name": "Blue Novel", "release_date": 1556236800}]}).encode()
            kind, number = url.path.split("/")[3], url.path.split("/")[-1]
            return json.dumps({"success": True, "data": [
                {"url": "https://cdn.example/grid.png", "thumb": "https://cdn.example/grid.png",
                 "width": 600, "height": 900, "nsfw": False, "style": "alternate"},
                {"url": "https://cdn.example/other.png", "nsfw": True}]
                if kind == "grids" and number == "2" else []}).encode()
        name = url.path.split("/")[-1]
        if name not in self.files:
            raise error(404)
        return self.files[name]


class WebTest(TempTest):
    def setUp(self):
        super().setUp()
        self.web = Web()
        pictures.download.cache_clear()
        self.addCleanup(pictures.download.cache_clear)
        for place, name, answer in ((vndb, "_ask", self.web.ask), (pictures, "_read", self.web.read)):
            patch = mock.patch.object(place, name, side_effect=answer)
            patch.start()
            self.addCleanup(patch.stop)

    def gallery(self, name="Blue Novel", key=""):
        return pictures.Gallery((name,)).look(key)


class SourceTest(WebTest):
    def test_vndb_and_steam(self):
        found = self.gallery()
        self.assertEqual((found.novel.number, found.about.steam, found.about.site),
                         ("v123", (777,), "https://blue.example/"))
        self.assertEqual([p.explicit for p in found.about.screenshots], [True, False])  # no file:
        self.assertIn("青い小説", found.titles)
        self.assertEqual([p.url.split("/")[-1] for s in pictures.SLOTS for p in found.of(pictures.STEAM, s)],
                         ["c2.jpg?t=1", "header.jpg?t=1", "h2.jpg?t=1", "logo_2x.png"])
        self.assertEqual([key for _, key in self.web.asked], [""])  # SteamGridDB was not asked
        self.assertFalse(found.problems)

    def test_only_an_exact_title_counts(self):
        self.assertIsNone(self.gallery("Blue").novel)
        self.assertEqual(self.gallery("Blue").of(pictures.VNDB, COVER), [])

    def test_no_explicit_picture_is_suggested(self):
        self.web.links = []
        found = self.gallery()
        self.assertEqual([p.url for p in found.suggestions(BACKGROUND)], ["https://t.vndb.org/shot2.jpg"])
        self.web.image["sexual"] = None  # nobody has rated it
        self.web.shots = []
        self.assertEqual(list(self.gallery().suggestions(COVER)), [])

    def test_official_site(self):
        self.assertEqual(pictures._usual(["", "https://web.archive.org/a", "https://b", "https://c",
                                          "https://c"]), "https://c")
        self.assertEqual(pictures._usual(["https://web.archive.org/a"]), "https://web.archive.org/a")
        self.assertEqual(pictures._usual([]), "")

    def test_one_source_is_down(self):
        self.web.assets = None
        self.web.grid_key = "another"
        found = self.gallery(key=KEY)
        self.assertEqual(found.problems, {pictures.GRID: "SteamGridDB doesn’t accept this key."})
        self.assertEqual(len(list(found.suggestions(COVER))), 1)  # still the one from VNDB
        with mock.patch.object(pictures, "_read", side_effect=OSError):
            self.assertEqual(set(self.gallery(key=KEY).problems), {pictures.STEAM, pictures.GRID})
        for wrong in (b"", b"[]", b'{"response": {"store_items": [{"assets": 5}]}}'):
            with mock.patch.object(pictures, "_read", return_value=wrong), \
                    self.assertRaises(LinkError):
                pictures.from_steam((777,))

    def test_steamgriddb(self):
        found = self.gallery(key=KEY)
        self.assertEqual([(g.name, g.year) for g in found.games],
                         [("Blue Novel", "2019"), ("Blue Novel Fan Disc", "")])
        asked = [url for url, key in self.web.asked if key]
        self.assertTrue(any(urllib.parse.quote("青い小説") in url for url in asked))  # both titles
        self.assertEqual([p.explicit for p in found.of(pictures.GRID, COVER)], [False, True])
        before = len(self.web.asked)
        found.of(pictures.GRID, COVER)
        self.assertEqual(len(self.web.asked), before)  # remembered
        self.assertEqual([p.source for p in found.suggestions(COVER)],
                         [pictures.STEAM, pictures.GRID, pictures.VNDB])

    def test_the_key_stays_secret(self):
        self.gallery(key=KEY)
        for url, key in self.web.asked:
            self.assertNotIn(KEY, url)
            self.assertEqual(bool(key), url.startswith("https://www.steamgriddb.com/api/"))
        self.assertNotIn(KEY, repr(self.gallery(key=KEY)))
        settings = Settings(self.base / "state")
        settings.grid_key = KEY
        self.assertEqual(settings.grid_key, KEY)
        self.assertFalse(settings.path.exists())
        place = settings.path.with_name("steamgriddb.json")
        if sys.platform != "win32":
            self.assertEqual(place.stat().st_mode & 0o77, 0)
        settings.grid_key = ""
        self.assertFalse(place.exists())
        self.assertEqual(settings.grid_key, "")

    def test_the_key_never_follows_a_redirect(self):
        handler = pictures._SameSite()
        self.assertIsNone(handler.redirect_request(None, None, 302, "", {}, "https://elsewhere.example"))

    def test_downloads(self):
        for wrong in ("", "file:///etc/passwd", "ftp://a/b.png", "c:\\x.png", "https://", "blue"):
            with self.assertRaisesRegex(LinkError, "isn’t the address"):
                pictures.download(wrong)
        self.assertEqual(self.web.asked, [])
        pictures.download("https://blue.example/cover.jpg?name=青い 小説")
        self.assertTrue(self.web.asked[-1][0].isascii())
        with self.assertRaisesRegex(LinkError, "error 404"):
            pictures.download("https://blue.example/none.jpg")
        self.web.files["big.png"] = bytes(pictures.LIMIT + 1)
        with self.assertRaisesRegex(LinkError, "too big"):
            pictures.download("https://blue.example/big.png")


class CropTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_what_can_be_loaded(self):
        for kind in ("PNG", "JPEG", "WEBP"):
            image = artpages.load(picture(40, 30, kind=kind))
            self.assertEqual((image.width(), image.height()), (40, 30))
        for wrong in (b"", b"<html>", picture(40, 30)[:60], picture(4, 4),
                      b'<svg xmlns="http://www.w3.org/2000/svg" width="50" height="50"></svg>'):
            with self.assertRaises(LinkError):
                artpages.load(wrong)

    def test_shapes_and_sizes(self):
        for size, slot, wanted in (((700, 1000), COVER, (667, 1000)), ((2400, 3600), COVER, (1200, 1800)),
                                   ((1280, 720), BANNER, (1280, 598)), ((300, 2000), BACKGROUND, (300, 97)),
                                   ((600, 200), LOGO, (600, 200)), ((4000, 1000), LOGO, (1280, 320))):
            final = artpages.make(artpages.load(picture(*size)), slot, "x").final
            self.assertLessEqual(abs(final.width() - wanted[0]), 1)
            self.assertLessEqual(abs(final.height() - wanted[1]), 1)
            if slot.ratio:
                self.assertAlmostEqual(final.width() / final.height(), slot.ratio, delta=0.04)

    def test_the_right_part_is_cut_out(self):
        image = QtGui.QImage(900, 300, QtGui.QImage.Format_RGB32)
        for number, color in enumerate(("red", "green", "blue")):
            painter = QtGui.QPainter(image)
            painter.fillRect(number * 300, 0, 300, 300, QtGui.QColor(color))
            painter.end()
        for left, color in ((0, "red"), (350, "green"), (700, "blue")):
            art = artpages.make(image, COVER, "x", QtCore.QRectF(left, 0, 200, 300))
            final = artpages.load(art.png)
            for x, y in ((2, 2), (final.width() - 3, final.height() - 3)):
                self.assertEqual(final.pixelColor(x, y), QtGui.QColor(color))

    def test_frame(self):
        image = artpages.load(picture(1280, 720))
        view = artpages.CropView(image, COVER.ratio, artpages.whole(image, COVER.ratio), 360)
        view.resize(900, 360)  # so half the size of the picture
        self.addCleanup(view.deleteLater)
        view.show()
        start = view.area.x()
        QtTest.QTest.mousePress(view, Qt.LeftButton, pos=QtCore.QPoint(450, 100))
        QtTest.QTest.mouseMove(view, QtCore.QPoint(500, 100))
        QtTest.QTest.mouseRelease(view, Qt.LeftButton, pos=QtCore.QPoint(500, 100))
        self.assertAlmostEqual(view.area.x(), start + 100, delta=2)
        QtTest.QTest.keyClick(view, Qt.Key_Left)
        self.assertLess(view.area.x(), start + 100)
        for way in ((-9999, -9999), (9999, 9999)):  # never outside the picture
            view.resize_by(0.5)
            view.move_by(*way)
            self.assertTrue(QtCore.QRectF(image.rect()).contains(view.area))
            self.assertAlmostEqual(view.area.width() / view.area.height(), COVER.ratio, places=3)
        for factor in (0.0001, 10000):
            view.resize_by(factor)
            self.assertTrue(QtCore.QRectF(image.rect()).contains(view.area))
        self.assertAlmostEqual(view.area.height(), 720, places=3)


class SteamFolderTest(WebTest):
    """Putting the pictures into the folder of the pretend Steam."""

    def setUp(self):
        super().setUp()
        self.steam = test_addgame.PretendSteam(self.base / "Steam")
        self.windows = sys.platform == "win32"
        self.changes = steamchanges.SteamChanges(self.steam.root, self.base / "state", self.steam)
        exe = "D:\\Blue\\blue.exe" if self.windows else "/games/blue.exe"
        self.game = shortcuts.make("Blue Novel", exe, 0x80000123, self.windows)
        self.grid = self.steam.file.parent / "grid"
        self.art = tuple((slot.key, picture(20, 20 + n)) for n, slot in enumerate(pictures.SLOTS))
        self.wanted = dict(zip(("%dp.png", "%d.png", "%d_hero.png", "%d_logo.png"),
                               (data for _, data in self.art)))
        self.wanted = {name % 0x80000123: data for name, data in self.wanted.items()}

    def there(self):
        return {place.name: place.read_bytes() for place in self.grid.glob("*")}

    def test_names(self):
        self.changes.add("1001", self.game, self.art)
        self.assertFalse(self.grid.exists())  # nothing before Steam is closed
        self.changes.work()
        self.assertEqual(self.there(), self.wanted)
        self.assertEqual(shortcuts.names(self.steam.file.read_bytes()), ["Blue Novel"])

    def test_interrupted_anywhere(self):
        class PowerCut(BaseException):
            pass

        for stop in ("backed up", "art", "written", "changed"):
            with self.subTest(stop):
                self.steam.file.unlink(missing_ok=True)
                for place in self.grid.glob("*"):
                    place.unlink()
                self.changes.path.unlink(missing_ok=True)
                self.changes.add("1001", self.game, self.art)

                def cut(name):
                    if name == stop:
                        raise PowerCut

                with mock.patch.object(steamchanges, "checkpoint", cut), self.assertRaises(PowerCut):
                    self.changes.work()
                if shortcuts.names(steamchanges._contents(self.steam.file) or shortcuts.EMPTY):
                    self.assertEqual(self.there(), self.wanted)  # a game is never there without them
                self.changes.work()
                self.assertEqual(self.there(), self.wanted)
                self.assertEqual(self.changes.read()["message"], "Added to Steam: Blue Novel.")

    def test_other_files_stay(self):
        self.grid.mkdir()
        mine = {"5p.png": b"mine", "%d.png" % 0x80000123: b"not expected"}
        for name, data in mine.items():
            (self.grid / name).write_bytes(data)
        self.changes.add("1001", self.game, self.art)
        self.changes.work()
        self.assertEqual(self.there(), dict(self.wanted, **{"5p.png": b"mine"}))
        kept, = self.changes.backups_folder.glob("*/grid/*")
        self.assertEqual((kept.name, kept.read_bytes()), ("%d.png" % 0x80000123, b"not expected"))

    def test_missing_picture_does_not_stop_the_game(self):
        self.changes.add("1001", self.game, self.art[:2])
        (self.changes.art_folder / str(0x80000123) / "cover.png").unlink()
        self.changes.work()
        self.assertIn("The cover of Blue Novel is missing.", self.changes.read()["message"])
        self.assertEqual(shortcuts.names(self.steam.file.read_bytes()), ["Blue Novel"])
        self.assertEqual(len(self.there()), 1)

    def test_dropped_game(self):
        self.changes.add("1001", self.game, self.art)
        self.changes.drop(0x80000123)
        self.assertEqual(list(self.changes.art_folder.glob("*")), [])


class ArtPageTest(test_addgame.PageTest):
    """The pages, pressed one after another."""

    def setUp(self):
        super().setUp()
        self.web = Web()
        pictures.download.cache_clear()
        self.addCleanup(pictures.download.cache_clear)
        for place, name, answer in ((vndb, "_ask", self.web.ask), (pictures, "_read", self.web.read)):
            patch = mock.patch.object(place, name, side_effect=answer)
            patch.start()
            self.addCleanup(patch.stop)

    def buttons(self):
        page = self.window.area.widget()
        return {b.accessibleName() or b.text(): b
                for b in page.findChildren(QtWidgets.QPushButton) if not b.isHidden()}

    def art(self, **options):
        self.open(**options)
        self.press("Put a new game into Steam", "Search VNDB", "Aoi Shousetsu, 2019",
                   "青い小説, Japanese title", "Continue", "Continue", "Yes")

    def in_steam(self):
        sizes = {}
        for place in (self.steam.file.parent / "grid").glob("*.png"):
            image = QtGui.QImage(str(place))
            sizes[place.stem.lstrip("0123456789") or "banner"] = image.width(), image.height()
        return sizes

    def test_suggested_pictures_go_into_steam(self):
        self.art()
        for text in ("Steam, 600 × 900", "Steam, 920 × 430", "Steam, 3840 × 1240", "Steam, 600 × 200"):
            self.assertIn(text, self.text())
        self.press("Logo: Remove")
        self.assertIn("No logo", self.text())
        self.press("Continue")
        self.assertIn("Pictures: cover, wide cover and background", self.text())
        self.press("Back")
        self.assertIn("No logo", self.text())  # what was chosen is still there
        self.press("Continue", "Add it")
        self.assertEqual(self.in_steam(), {})
        self.press("Restart now")
        self.assertIn("Added to Steam: 青い小説.", self.text())
        self.assertEqual(self.in_steam(), {"p": (600, 900), "banner": (920, 430), "_hero": (3840, 1240)})

    def test_a_logo_that_steam_has_only_in_the_normal_size(self):
        del self.web.files["logo_2x.png"]
        self.art()
        self.assertIn("Steam, 300 × 100", self.text())  # suggested
        self.press("Logo: Remove", "Logo: Find one", "Steam 1")
        self.assertIn("Steam, 300 × 100", self.text())  # and chosen
        self.assertNotIn("404", self.text())

    def test_a_game_without_a_logo(self):
        del self.web.files["logo_2x.png"], self.web.files["logo.png"]
        self.art()
        self.assertIn("No logo", self.text())
        with self.assertRaisesRegex(LinkError, "error 404"):
            pictures.full(pictures.from_steam((777,))["logo"][0])

    def test_search_under_another_name(self):
        self.art()
        search = next(line for line in self.window.area.widget().findChildren(QtWidgets.QLineEdit)
                      if line.accessibleName() == "Search for")
        self.assertEqual(search.text(), "青い小説")
        search.setText("Nothing like it")
        self.press("Search")
        self.assertIn("Nothing was found for Nothing like it.", self.text())
        search = next(line for line in self.window.area.widget().findChildren(QtWidgets.QLineEdit)
                      if line.accessibleName() == "Search for")
        self.assertEqual(search.text(), "Nothing like it")
        search.setText("Blue Novel")
        self.press("Search")
        self.assertIn("Open its VNDB page", self.buttons())
        self.press("Continue")
        self.assertIn("青い小説", self.text())  # the name stays

    def test_crop_a_screenshot(self):
        self.art()
        self.press("Background: Change", "VNDB")
        self.assertIn("Show 1 explicit picture", self.buttons())
        self.assertNotIn("VNDB 3", self.buttons())
        self.press("Show 1 explicit picture")
        self.assertIn("VNDB 3", self.buttons())
        self.press("Hide explicit pictures", "VNDB 1")
        self.assertIn("Drag the frame", self.text())
        self.press("Smaller", "Use this picture")
        self.assertIn("VNDB, 1152 × 372", self.text())
        self.press("Background: Crop", "Larger", "Cancel")
        self.assertIn("VNDB, 1152 × 372", self.text())  # Cancel changes nothing

    def test_key(self):
        self.art()
        self.press("Cover: Change", "SteamGridDB")
        line = self.line()
        self.assertEqual(line.echoMode(), QtWidgets.QLineEdit.Password)
        line.setText("a-wrong-key")
        self.press("Use this key")
        self.assertIn("doesn’t accept this key", self.text())
        self.assertEqual(self.window.backend.settings.grid_key, "")
        self.line().setText(" %s " % KEY)
        self.press("Use this key")
        self.assertEqual(self.window.backend.settings.grid_key, KEY)
        self.assertIn("Pictures of Blue Novel (2019)", self.text())
        self.press("Choose another game", "Blue Novel Fan Disc")
        self.assertIn("SteamGridDB has no cover for this game", self.text())
        self.press("Choose another game", "Blue Novel, 2019", "SteamGridDB 1")
        self.assertIn("SteamGridDB, 600 × 900", self.text())
        everything = "".join(p.read_text("utf-8", "replace") for p in self.state.rglob("*")
                             if p.is_file() and p.name != "steamgriddb.json" and p.suffix != ".lock")
        self.assertNotIn(KEY, everything)

    def test_paste(self):
        self.art()
        clipboard = QtGui.QGuiApplication.clipboard()
        self.addCleanup(clipboard.clear)
        clipboard.setText("just words")
        self.press("Cover: Change", "Paste", "Paste from the clipboard")
        self.assertIn("There is no picture in the clipboard", self.text())
        clipboard.setImage(artpages.load(picture(400, 600)))
        self.press("Paste from the clipboard")
        self.assertIn("Pasted, 400 × 600", self.text())
        clipboard.setText("https://blue.example/cover.jpg")
        self.press("Cover: Change", "Paste", "Paste from the clipboard", "Use this picture")
        self.assertIn("Pasted, 667 × 1000", self.text())
        file = self.base / "mine.png"
        file.write_bytes(picture(920, 430))
        data = QtCore.QMimeData()
        data.setUrls([QtCore.QUrl.fromLocalFile(str(file))])
        clipboard.setMimeData(data)
        self.press("Wide cover: Change", "Paste", "Paste from the clipboard")
        self.assertIn("Pasted, 920 × 430", self.text())
        self.press("Logo: Change", "Paste")
        self.line().setText("https://blue.example/none.png")
        self.press("Load this picture")
        self.assertIn("error 404", self.text())
        self.assertEqual(self.line().text(), "https://blue.example/none.png")

    def own_pictures(self):
        folder = self.exe.parent / "New folder"
        folder.mkdir()
        for name, size in (("紅_cover_600x900.png", (600, 900)), ("紅_wide_920x430.PNG", (920, 430)),
                           ("紅_background_1920x620.jpg", (1920, 620)), ("紅_logo.png", (500, 200)),
                           ("a screenshot.png", (1280, 720))):
            (folder / name).write_bytes(picture(*size, kind="JPG" if name.endswith("jpg") else "PNG"))
        (folder / "broken.png").write_bytes(b"not a picture")
        (folder / "readme.txt").write_text("words")
        return folder

    def choose(self, path, *buttons):
        """Choose a file in the pop-up. Returns the folder where the pop-up started."""
        with mock.patch.object(QtWidgets.QFileDialog, "getOpenFileName",
                               return_value=(str(path), "")) as dialog:
            self.press(*buttons, "Browse", "Choose a file")
        return Path(dialog.call_args.args[2])

    def test_browse(self):
        folder = self.own_pictures()
        self.art()
        started = self.choose(folder / "紅_cover_600x900.png", "Cover: Change")
        self.assertEqual(started, self.exe.parent)  # the folder of the game
        self.assertIn("Your file, 600 × 900", self.text())

        # For the other places, the same folder is shown at once, and what fits best comes first.
        for name, size in (("Wide cover", "920 × 430"), ("Background", "1920 × 620"), ("Logo", "500 × 200")):
            self.press("%s: Change" % name)
            self.assertIn("New folder", self.text())
            self.assertIn("Browse 5", self.buttons())  # not the broken one
            self.assertNotIn("Browse 6", self.buttons())
            self.press("Browse 1")
            self.assertIn("Your file, " + size, self.text())

        self.assertEqual(self.choose("", "Cover: Change"), folder)  # closed without choosing
        self.assertIn("Browse 5", self.buttons())
        self.choose(folder / "broken.png", "Back", "Cover: Change")
        self.assertIn("isn’t a picture that the app can read", self.text())
        self.press("Back")
        self.assertIn("Your file, 600 × 900", self.text())  # nothing was lost

        self.choose(folder / "a screenshot.png", "Cover: Change")
        self.assertIn("Drag the frame", self.text())  # another shape has to be cropped
        self.press("Use this picture", "Continue", "Add it", "Restart now")
        self.assertEqual(self.in_steam(), {"p": (480, 720), "banner": (920, 430),
                                           "_hero": (1920, 620), "_logo": (500, 200)})

    def test_files_of_a_folder(self):
        folder = self.own_pictures()
        for slot, first in zip(pictures.SLOTS, ("cover", "wide", "background", "logo")):
            found = artpages.files_for(folder, slot)
            self.assertEqual((len(found), first in found[0].text), (5, True), slot.name)
        image = artpages.small_file(str(folder / "a screenshot.png"), (160, 240))
        self.assertEqual((image.width(), image.height()), (160, 90))
        self.assertIsNone(artpages.small_file(str(folder / "broken.png"), (160, 240)))
        with mock.patch.object(pictures, "LIMIT", 10), self.assertRaises(LinkError):
            artpages.read_file(folder / "a screenshot.png")

    def test_nothing_is_lost_without_internet(self):
        self.open()
        self.press("Put a new game into Steam", "Use this title as it is")
        with mock.patch.object(vndb, "_ask", side_effect=OSError), \
                mock.patch.object(pictures, "_read", side_effect=OSError):
            self.press("Continue", "Continue", "Yes")
            self.assertIn("No cover", self.text())
            self.press("Cover: Find one")
            self.assertIn("Choose a picture on this device", self.text())  # no source has any
        self.press("Back", "Continue", "Add it", "Restart now")
        self.assertEqual((self.names(), self.in_steam()), (["Old One", "Blue Novel"], {}))

    def test_preview_keeps_no_key(self):
        self.art(preview=True)
        self.press("Cover: Change", "SteamGridDB")
        self.assertFalse(self.buttons()["Use this key (not in preview)"].isEnabled())
        with self.assertRaises(LinkError):
            self.window.backend.set_grid_key(KEY)
        self.assertEqual(list(self.state.rglob("*.json")) + list(self.state.rglob("*.png")), [])

    def test_everything_fits(self):
        self.web.shots = [dict(self.web.shots[1], url="https://t.vndb.org/shot2.jpg?%d" % n)
                          for n in range(30)]
        self.web.novels[0] = dict(test_addgame.BLUE)
        self.art()
        self.window.resize(1280, 800)
        self.choose(self.own_pictures() / "紅_cover_600x900.png", "Cover: Change")
        room = self.window.area.viewport().width

        def check(step):
            self.app.processEvents()
            self.assertLessEqual(self.window.area.widget().minimumSizeHint().width(), room(), step)

        check("overview")
        for slot in pictures.SLOTS:
            self.press("%s: Change" % slot.name)
            for source in ("Steam", "SteamGridDB", "VNDB", "Browse", "Paste"):
                self.press(source)
                check(slot.name + source)
            self.press("Back")
        self.press("Wide cover: Change", "VNDB", "Show more")
        self.assertIn("VNDB 24", self.buttons())
        self.press("VNDB 20")
        check("crop")
        self.assertLessEqual(self.window.area.widget().sizeHint().height(), 800)  # no need to scroll


# The tests of the class above are in their own file already
for name in [name for name in dir(test_addgame.PageTest) if name.startswith("test_")]:
    if name not in vars(ArtPageTest):
        setattr(ArtPageTest, name, None)
del name


if __name__ == "__main__":
    unittest.main()
