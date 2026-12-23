"""Look up visual novels on VNDB. Only the search text, or the number of a novel, is sent."""

import http.client
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from . import saves
from .linking import LinkError
from .text import say

ADDRESS = "https://api.vndb.org/kana/"
PAGE = "https://vndb.org/"
FIELDS = "title, olang, released, titles{lang,title,latin,official,main}"
MOST = 12  # results
TIMEOUT = 15  # seconds
_LIMIT = 1 << 20  # bytes of an answer
_JAPANESE = re.compile("[\u3040-\u30ff\u3400-\u9fff]")
# Folder names that say nothing about the game inside
_PLAIN = saves.COMMON_WORDS | {"bin", "win", "win32", "win64", "x64", "x86", "release", "windows"}


@dataclass(frozen=True)
class Title:
    kind: str  # one of those below
    text: str
    japanese: bool  # on the Deck, such a game usually needs a Japanese locale

    @property
    def shown(self):
        """What kind of title it is."""
        return {"japanese": say("vndb.japanese_title"), "original": say("vndb.original_title"),
                "romanized": say("vndb.romanized_title"),
                "english": say("vndb.english_title"), "vndb": say("vndb.title_on_vndb")}[self.kind]


@dataclass(frozen=True)
class Novel:
    number: str  # such as v17
    title: str  # as VNDB shows it
    year: str
    titles: tuple

    @property
    def page(self):
        return PAGE + self.number

    def sort_name(self, name):
        """Suggest what Steam sorts the game by, if its name there is Japanese. Else nothing."""
        if not looks_japanese(name):
            return ""
        known = {title.kind: title.text for title in reversed(self.titles)}  # the first of a kind counts
        found = (known.get("english"), known.get("romanized"), self.title)
        return next((text for text in found if text and not looks_japanese(text)), "")


def looks_japanese(text):
    return _JAPANESE.search(text) is not None


def words_for(folders):
    """Suggest what to search for. folders: names of the game's folder and those around it."""
    for name in folders:
        text = re.sub(r"[\[\(【（].*?[\]\)】）]", " ", name)
        text = " ".join(re.sub(r"[_\s]+", " ", text).split())
        if text and saves.plain(text) not in _PLAIN:
            return text
    return ""


def _text(value):
    return value.strip() if isinstance(value, str) and value.isprintable() else ""


def _novel(entry):
    """Turn one result into a Novel, or None if it looks wrong."""
    number, shown, language = (_text(entry.get(key)) for key in ("id", "title", "olang"))
    if not re.fullmatch("v[0-9]{1,9}", number) or not shown:
        return None
    found, japanese = [], language == "ja"

    def note(kind, text, needs):
        if text and all(text != title.text for title in found):
            found.append(Title(kind, text, needs))

    titles = [t for t in entry.get("titles") or [] if isinstance(t, dict)]
    for title in titles:
        if title.get("main") is True:
            note("japanese" if japanese else "original", _text(title.get("title")), japanese)
            note("romanized", _text(title.get("latin")), japanese)
    for title in titles:
        if title.get("lang") == "en" and title.get("official") is True:
            note("english", _text(title.get("title")), False)
    note("vndb", shown, japanese)
    year = re.match("[0-9]{4}", _text(entry.get("released")))
    return Novel(number, shown, year.group() if year else "", tuple(found))


def _ask(kind, body):
    request = urllib.request.Request(ADDRESS + kind, json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
        return answer.read(_LIMIT)


def ask(kind, body):
    """Return the results of a question. kind: vn or release"""
    try:
        results = json.loads(_ask(kind, body))["results"]
        if not all(isinstance(entry, dict) for entry in results):
            raise ValueError
        return results
    except urllib.error.HTTPError as error:
        raise LinkError(say("vndb.vndb_is_too_busy_try_again_in") if error.code == 429
                        else say("vndb.vndb_did_not_answer_error", code=error.code)) from None
    except (OSError, http.client.HTTPException):
        raise LinkError(say("vndb.vndb_cant_be_reached_is_there_an")) from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise LinkError(say("vndb.vndbs_answer_could_not_be_read")) from None


def search(text):
    """Return the visual novels that fit, best first."""
    text = " ".join(text.split())[:200]
    if not text:
        return []
    found = ask("vn", {"filters": ["search", "=", text], "fields": FIELDS, "sort": "searchrank",
                       "results": MOST})
    return [novel for novel in map(_novel, found) if novel]
