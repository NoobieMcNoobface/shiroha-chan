"""Find and download pictures for a game in Steam: from VNDB, Steam itself and SteamGridDB.

There is no Qt in here. Only titles and numbers of games are sent, and SteamGridDB also gets the
user's own key for it. The key is never part of an address, a message or a log.
"""

import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Optional

from . import saves, vndb
from .linking import LinkError
from .text import say

STEAM, GRID, VNDB = "Steam", "SteamGridDB", "VNDB"
GRID_PAGE = "https://www.steamgriddb.com/profile/preferences/api"  # where the user gets a key
_GRID = "https://www.steamgriddb.com/api/v2"
_STEAM = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1?input_json="
_STEAM_FILES = "https://shared.akamai.steamstatic.com/store_item_assets/"
_NAME = {"User-Agent": "visual-novel-art/1.0"}  # SteamGridDB refuses Python's usual name
EXPLICIT = 1.3  # from here on, VNDB calls a picture explicit. Its scale ends at 2
TIMEOUT = 20  # seconds
LIMIT = 30 << 20  # bytes of a picture


@dataclass(frozen=True)
class Slot:
    key: str
    ending: str  # of the file name, after the ID of the game
    size: tuple  # what Steam asks for. A logo has no fixed shape
    most: tuple  # bigger pictures are made smaller
    grid: tuple  # how SteamGridDB calls it, and what to ask for

    @property
    def ratio(self):
        return None if self.key == "logo" else self.size[0] / self.size[1]

    @property
    def name(self):
        return say("slots." + self.key)

    @property
    def in_text(self):
        """Its name inside a sentence."""
        return say("slots.%s_in_text" % self.key)


_ANY = "image/png,image/jpeg,image/webp"
SLOTS = (
    Slot("cover", "p", (600, 900), (1200, 1800), (
        "grids", {"dimensions": "600x900,342x482,660x930", "mimes": _ANY})),
    Slot("banner", "", (920, 430), (1840, 860), (
        "grids", {"dimensions": "460x215,920x430", "mimes": _ANY})),
    Slot("background", "_hero", (1920, 620), (3840, 1240), (
        "heroes", {"mimes": _ANY})),
    Slot("logo", "_logo", (640, 360), (1280, 720), (
        "logos", {"mimes": "image/png,image/webp"})),
)
SLOT = {slot.key: slot for slot in SLOTS}


@dataclass(frozen=True)
class Picture:
    source: str
    url: str
    thumb: str  # address of a small version
    size: Optional[tuple] = None
    explicit: bool = False
    text: str = ""


@dataclass(frozen=True)
class GridGame:
    """A game on SteamGridDB."""
    number: int
    name: str
    year: str = ""


class Missing(LinkError):
    """There is no picture at this address."""


class _SameSite(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # the key must never follow a redirect


def _web(url):
    """Return the address if it is one on the web, else an empty text."""
    if not isinstance(url, str) or not url.isprintable():
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
        return url if parts.scheme in ("http", "https") and parts.hostname else ""
    except ValueError:
        return ""


def _read(request, limit, key=""):
    """Do one request. Tests replace this."""
    opener = urllib.request.build_opener(*([_SameSite()] if key else []))
    if key:
        request.add_unredirected_header("Authorization", "Bearer " + key)
    try:
        with opener.open(request, timeout=TIMEOUT) as answer:
            return answer.read(limit + 1)
    except http.client.HTTPException:  # the answer was cut off, or is not one
        raise OSError(say("pictures.the_answer_could_not_be_read")) from None


@lru_cache(maxsize=96)
def download(url):
    """Return the bytes of a picture."""
    address = _web(urllib.parse.quote(url.strip(), safe="%/:=&?~#+!$,;'@()*[]"))
    if not address:
        raise LinkError(say("pictures.this_is_not_the_address_of_a"))
    try:
        data = _read(urllib.request.Request(address, headers=_NAME), LIMIT)
    except urllib.error.HTTPError as error:
        raise (Missing if error.code == 404 else LinkError)(
            say("pictures.the_picture_could_not_be_downloaded_error", code=error.code)) from None
    except (OSError, ValueError):
        raise LinkError(say("pictures.the_picture_could_not_be_downloaded_is")) from None
    if len(data) > LIMIT:
        raise LinkError(say("common.this_picture_is_too_big"))
    return data


def full(picture):
    """Return the bytes of a picture in its full size. Steam has some logos only in the normal size."""
    try:
        return download(picture.url)
    except Missing:
        if picture.source != STEAM or picture.thumb == picture.url:
            raise
        return download(picture.thumb)


def thumbnails(found):
    """Download the small versions at the same time. Returns {address: bytes}, without failures."""
    def load(url):
        try:
            return url, download(url)
        except LinkError:
            return url, None

    with ThreadPoolExecutor(6) as pool:
        return {url: data for url, data in pool.map(load, {p.thumb for p in found}) if data}


# ------------------------------------------------------------ VNDB and Steam


@dataclass(frozen=True)
class About:
    """What VNDB knows about a visual novel."""
    cover: tuple = ()
    screenshots: tuple = ()
    steam: tuple = ()  # its numbers in Steam's shop
    site: str = ""


def _size(value):
    return tuple(value) if isinstance(value, list) and len(value) == 2 \
        and all(isinstance(v, int) and v > 0 for v in value) else None


def _from_vndb(entry, text):
    entry = entry if isinstance(entry, dict) else {}
    url, rating = _web(entry.get("url")), entry.get("sexual")
    if not url:
        return ()
    # Without a rating, be careful
    explicit = not isinstance(rating, (int, float)) or rating > EXPLICIT
    return (Picture(VNDB, url, _web(entry.get("thumbnail")) or url, _size(entry.get("dims")),
                    explicit, text),)


def about(number):
    """Ask VNDB for the pictures, the numbers in Steam and the official site."""
    image = "url,dims,sexual,thumbnail"
    entry = next(iter(vndb.ask("vn", {"filters": ["id", "=", number], "fields":
                                      "image{%s}, screenshots{%s}" % (image, image)})), {})
    releases = vndb.ask("release", {
        "filters": ["vn", "=", ["id", "=", number]], "results": 100, "sort": "released",
        "fields": "official, extlinks{name,id,url}"})
    steam, sites = [], []
    for release in releases:
        for link in release.get("extlinks") or []:
            if link.get("name") == "steam" and str(link.get("id")).isdecimal():
                steam.append(int(link["id"]))
            elif link.get("name") == "website" and release.get("official") is True:
                sites.append(_web(link.get("url")))
    shots = [p for shot in entry.get("screenshots") or [] for p in _from_vndb(shot, say("pictures.screenshot"))]
    return About(_from_vndb(entry.get("image"), say("pictures.cover")), tuple(shots),
                 tuple(dict.fromkeys(steam))[:5], _usual(sites))


def _usual(sites):
    """Return the address that most releases name, and an archived copy only if there is no other."""
    sites = [site for site in sites if site]
    alive = [site for site in sites if "web.archive.org" not in site] or sites
    return max(alive, key=alive.count, default="")


def from_steam(numbers):
    """Return {slot: pictures} with the official art of games in Steam's shop."""
    found = {slot.key: [] for slot in SLOTS}
    if not numbers:
        return found
    question = {"ids": [{"appid": number} for number in numbers],
                "context": {"language": "english", "country_code": "US"},
                "data_request": {"include_assets": True}}
    try:
        answer = json.loads(_read(urllib.request.Request(
            _STEAM + urllib.parse.quote(json.dumps(question)), headers=_NAME), 4 << 20))
        for item in answer["response"].get("store_items", []):
            files, number = item.get("assets") or {}, item.get("appid")
            place, name = files.get("asset_url_format"), str(item.get("name") or "")
            if not isinstance(place, str) or number not in numbers:
                continue
            for slot, big, small in (("cover", "library_capsule_2x", "library_capsule"),
                                     ("banner", "header_2x", "header"),
                                     ("background", "library_hero_2x", "library_hero")):
                best, little = files.get(big) or files.get(small), files.get(small) or files.get(big)
                if best:
                    found[slot].append(Picture(STEAM, *(
                        _STEAM_FILES + place.replace("${FILENAME}", str(file))
                        for file in (best, little)), text=name))
            # Steam does not list the logo, but it has the same place for every game
            found["logo"].append(Picture(STEAM, *(
                _STEAM_FILES + "steam/apps/%d/%s.png" % (number, file)
                for file in ("logo_2x", "logo")), text=name))
    except (OSError, urllib.error.HTTPError):
        raise LinkError(say("pictures.steams_shop_cant_be_reached")) from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise LinkError(say("pictures.the_answer_of_steams_shop_could_not")) from None
    return found


# ------------------------------------------------------------ SteamGridDB


class WrongKey(LinkError):
    """SteamGridDB does not accept the key."""


class Grid:
    def __init__(self, key):
        self._key = key

    def __repr__(self):
        return "<SteamGridDB>"

    def _call(self, path, **values):
        address = _GRID + path + ("?" + urllib.parse.urlencode(values) if values else "")
        try:
            answer = json.loads(_read(urllib.request.Request(address, headers=_NAME), 8 << 20, self._key))
            return [entry for entry in answer["data"] if isinstance(entry, dict)]
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise WrongKey(say("pictures.steamgriddb_does_not_accept_this_key")) from None
            if error.code == 404:
                return []
            raise LinkError(say("pictures.steamgriddb_did_not_answer_error", code=error.code)) from None
        except (ValueError, KeyError, TypeError):  # also: the key has a character that can't be sent
            raise LinkError(say("pictures.steamgriddbs_answer_could_not_be_read")) from None
        except OSError:
            raise LinkError(say("pictures.steamgriddb_cant_be_reached")) from None

    def check(self):
        """Raise an error if the key does not work."""
        self._call("/search/autocomplete/test")

    def games(self, titles):
        """Search for every title. The games with exactly one of them as name come first."""
        found, wanted = {}, {saves.plain(title) for title in titles}
        for title in titles:
            for entry in self._call("/search/autocomplete/" + urllib.parse.quote(title, safe="")):
                number, name = entry.get("id"), entry.get("name")
                if not isinstance(number, int) or not isinstance(name, str):
                    continue
                day = entry.get("release_date")
                year = str(1970 + int(day // 31556952)) if isinstance(day, int) and day > 0 else ""
                found.setdefault(number, GridGame(number, name, year))
        return sorted(found.values(), key=lambda game: saves.plain(game.name) not in wanted)[:12]

    def pictures(self, number, slot):
        kind, values = slot.grid
        found = []
        for entry in self._call("/%s/game/%d" % (kind, number), types="static", nsfw="any", **values):
            url = _web(entry.get("url"))
            if url:
                found.append(Picture(
                    GRID, url, _web(entry.get("thumb")) or url,
                    _size([entry.get("width"), entry.get("height")]), entry.get("nsfw") is not False,
                    str(entry.get("style") or "").replace("_", " ").capitalize()))
        return found


# ------------------------------------------------------------ everything for one game


@dataclass
class Gallery:
    """The pictures that were found for one game. problems: {source: why it has none}"""
    titles: tuple
    novel: Optional[vndb.Novel] = None  # on VNDB
    about: About = About()
    steam: dict = field(default_factory=dict)
    games: list = field(default_factory=list)  # on SteamGridDB
    game: Optional[GridGame] = None  # the one that is shown
    problems: dict = field(default_factory=dict)
    _grid: Optional[Grid] = None
    _known: dict = field(default_factory=dict)

    def _try(self, source, work, instead):
        try:
            self.problems.pop(source, None)
            return work()
        except LinkError as error:
            self.problems[source] = str(error)
            return instead

    def look(self, key):
        """Ask VNDB and Steam. SteamGridDB only if there is a key."""
        if self.novel is None:
            self.novel = self._try(VNDB, self._same_title, None)
        if self.novel:
            self.titles = tuple(dict.fromkeys(self.titles + tuple(t.text for t in self.novel.titles)))
            self.about = self._try(VNDB, lambda: about(self.novel.number), About())
            self.steam = self._try(STEAM, lambda: from_steam(self.about.steam), {})
        self.use_key(key)
        return self

    def _same_title(self):
        """Look for a visual novel with exactly this title."""
        for title in self.titles:
            for novel in vndb.search(title):
                if saves.plain(title) in {saves.plain(t.text) for t in novel.titles}:
                    return novel
        return None

    def use_key(self, key):
        self._grid, self._known, self.games = Grid(key) if key else None, {}, []
        if key:
            self.games = self._try(GRID, lambda: self._grid.games(self.titles), [])
        self.game = self.games[0] if self.games else None

    @property
    def has_key(self):
        return self._grid is not None

    def of(self, source, slot):
        """Return the pictures of one source for one slot."""
        if source == STEAM:
            return self.steam.get(slot.key, [])
        if source == VNDB:
            if slot.key == "logo":
                return []
            cover, shots = list(self.about.cover), list(self.about.screenshots)
            return cover + shots if slot.key == "cover" else shots + cover
        if self.game is None:
            return []
        place = self.game.number, slot.key
        if place not in self._known:
            found = self._try(GRID, lambda: self._grid.pictures(self.game.number, slot), None)
            if found is None:
                return []
            self._known[place] = found
        return self._known[place]

    def suggestions(self, slot):
        """Return the best picture of each source, best first. None of them is explicit."""
        exact = self.game and saves.plain(self.game.name) in {saves.plain(t) for t in self.titles}
        for source in (STEAM, GRID, VNDB) if exact else (STEAM, VNDB):
            for picture in self.of(source, slot):
                if not picture.explicit:
                    yield picture
                    break
