"""Every text that people see, and how paths are shown in it.

The texts are in strings/<language>.toml, one entry for each:

    [window.cancel]
    text = "Cancel"
    note = "where it appears"
    voice = "plain"

A text that depends on a number has "one" and "other" instead of "text". "one" is for exactly 1, and a language
that needs no difference leaves it out. {names} in braces are filled in by the code. An entry that is missing in
another language, or that has other names in braces than the English one, is shown in English. So is an empty one,
unless the English one is only a space: Japanese has nothing between two sentences.

The language is a setting of the app, see use_setting(). SHIROHA_LANGUAGE in the environment, such as "ja", goes
before it. That is only meant for trying a language out. Where nothing chooses one, the texts are in English.
"""

import functools
import html
import os
import pkgutil
import re
import sys
import tomllib
from pathlib import Path

ENGLISH, SYSTEM = "en", "system"
LANGUAGES = {"en": "English", "ja": "日本語"}  # each in its own words, whatever is shown now
_HOLE = re.compile(r"\{(\w+)\}")
_PLACES = {"game folder": "game_folder", "Documents": "documents", "Saved Games": "saved_games",
           "AppData Roaming": "appdata_roaming", "AppData Local": "appdata_local",
           "AppData LocalLow": "appdata_locallow", "VirtualStore": "virtualstore", "other folder": "other_folder"}
_chosen = [os.environ.get("SHIROHA_LANGUAGE") or ENGLISH]


def use(wanted):
    """Show the texts in this language from now on, such as "ja"."""
    _chosen[0] = wanted


def language():
    return _chosen[0]


def use_setting(wanted):
    """Follow the setting: one of LANGUAGES, or SYSTEM. Returns True if the texts are others now."""
    before = language()
    use(os.environ.get("SHIROHA_LANGUAGE") or (wanted if wanted in LANGUAGES else system_language()))
    return language() != before


def system_language():
    """Return the language of Windows or the Deck if the app has it, else English."""
    if sys.platform == "win32":
        import ctypes
        return "ja" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3ff == 0x11 else ENGLISH
    found = next((os.environ[name] for name in ("LC_ALL", "LC_MESSAGES", "LANG") if os.environ.get(name)), "")
    return found[:2].lower() if found[:2].lower() in LANGUAGES else ENGLISH


@functools.lru_cache(maxsize=None)
def entries(language):
    """Return {key: entry} of a language, or nothing if there is no usable file for it."""
    if not re.fullmatch("[A-Za-z]{2,3}(-[A-Za-z0-9]+)*", language):
        return {}
    try:  # this way it also works from inside the packed app
        areas = tomllib.loads(pkgutil.get_data(__package__, "strings/%s.toml" % language).decode("utf-8"))
    except (OSError, ValueError):
        return {}
    return {"%s.%s" % (area, name): entry for area, inside in areas.items() if isinstance(inside, dict)
            for name, entry in inside.items() if isinstance(entry, dict)}


def forms(entry):
    """Return the texts of an entry, by the names of their forms."""
    return {form: entry[form] for form in ("text", "one", "other") if isinstance(entry.get(form), str) and entry[form]}


def holes(text):
    return set(_HOLE.findall(text))


def _found(key, language):
    """Return the forms of a text in this language, or None if they can't be used."""
    english, made = (forms(entries(name).get(key, {})) for name in (ENGLISH, language))
    if english.get("text", "").isspace() and entries(language).get(key, {}).get("text") == "":
        return {"text": ""}
    if "text" in made and "text" in english:
        fits = holes(made["text"]) == holes(english["text"])
    else:  # "one" may do without the number
        fits = "other" in made and "other" in english and holes(made["other"]) == holes(english["other"]) \
            and holes(made.get("one", "")) <= holes(english["other"])
    return made if fits else None


def say(key, /, **values):
    """Return the text for this key, with the values in it. count: the number that decides about the plural."""
    texts = _found(key, _chosen[0]) or forms(entries(ENGLISH).get(key, {}))
    text = texts.get("one") if values.get("count") == 1 else None
    if text is None:
        text = texts.get("other", texts.get("text", key))
    return _HOLE.sub(lambda hole: str(values.get(hole[1], hole[0])), text)


def area(name):
    """Return {name: text} of all texts in one area, still with their {names}. Only for texts without a plural."""
    start = name + "."
    return {key[len(start):]: say(key) for key in entries(ENGLISH) if key.startswith(start)}


def commas(items):
    return say("joins.comma").join(items)


def about(name, text):
    """Something, and what there is to say about it."""
    return say("joins.about", name=name, text=text)


def with_more(text, more):
    """A text with an addition in brackets."""
    return say("joins.with", text=text, more=more)


def ands(items):
    """All of them with "and" between them."""
    return say("joins.and").join(items)


def listing(items):
    """Return "one, two and three"."""
    items = list(items)
    return ands(filter(None, (commas(items[:-1]), *items[-1:])))


def sentences(*texts):
    """Put whole sentences behind each other."""
    return say("joins.sentence").join(text for text in texts if text)


def short(path):
    """Return a path with ~ for the home folder, which hides the user name."""
    if path is None:
        return say("units.not_known")
    try:
        return str(Path("~") / Path(path).relative_to(Path.home()))
    except ValueError:
        return str(path)


def short_text(text):
    return text.replace(str(Path.home()), "~")


def tip(text):
    """Text for a tooltip. Qt takes one with tags in it for formatted text, and names can come from anywhere."""
    return "<qt>%s</qt>" % html.escape(text) if "<" in text or "&" in text else text


def count(number, unit):
    """Return "1 file" or "2 files". unit: its name under [units], such as "files"."""
    return say("units." + unit, count=number)


def place_name(place):
    """Return what people see of one of the places where saves can be. The names that the app uses itself, also
    between devices, are the same in every language."""
    return say("places." + _PLACES[place]) if place in _PLACES else place

