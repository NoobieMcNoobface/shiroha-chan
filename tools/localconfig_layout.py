"""Shiroha-chan: show how a localconfig.vdf is laid out, without showing what is in it.

    python -B tools/localconfig_layout.py "path to localconfig.vdf"

It opens that one file for reading, and prints to the screen. It writes no file, makes no copy,
goes nowhere near the internet and starts no other program.

What it prints:
  - the names of sections and settings that are in the list KNOWN below. Every other name is
    printed as <number> or <other>, because a name can be a friend's or a game's ID
  - how often each one is there
  - how many games have launch options, and how many of those contain a quote mark
  - how many names or values look like a login or a token, and under which section

It never prints a value, such as your launch options, a token or a friend's name.
"""

import re
import sys
from collections import Counter

# Only these names are ever printed. Upper and lower case make no difference.
KNOWN = set("""
    userlocalconfigstore software valve steam apps launchoptions lastplayed playtime playtime2wks
    playtimedisconnected cloud last_sync_state quota_bytes quota_files used_bytes used_files
    autocloud lastlaunch lastexit badgedata viewedlaunchereula overlayappenable disablelaunchinvr
    friends name namehistory avatar personaname personastatedesired communitypreferences
    webstorage broadcast parentalsettings settings news system controller streaming streaming_v2
    sharedauth authdata id offline licenses depots music shadercache ugc library
    showcaseappids gameoverlayhomepage ptoken tokens
""".split())

# Names with one of these words in them are counted as "looks like a login or token".
SECRET = ("token", "auth", "login", "password", "passwd", "secret", "session", "cookie",
          "credential", "jwt", "apikey")
# A value in the usual form of a login token: three long pieces with dots between them.
# It only starts looking at the start of a word, else a very long word would take hours.
TOKEN_VALUE = re.compile(r"(?<![\w-])[\w-]{10,}\.[\w-]{20,}\.[\w-]{20,}")

LARGEST = 64 << 20  # bytes. No real file is this big
PIECE = re.compile(
    r'\s+|//[^\n]*|\[[^\]\n]*\]'  # skipped: space, comments, conditions
    r'|"(?P<quoted>(?:[^"\\]|\\.)*)"'
    r'|(?P<brace>[{}])'
    r'|(?P<bare>[^\s{}"]+)', re.S)


class NotReadable(Exception):
    """The file isn't as expected. The text never holds anything from the file."""


def mask(name):
    """Return the name if it is a known one, else only what kind of name it is."""
    if name.lower() in KNOWN:
        return name
    return "<number>" if re.fullmatch(r"-?[0-9]+", name) else "<other>"


def pieces(text):
    """Give each word or brace of the file: (what it is, its text)."""
    position = 0
    while position < len(text):
        match = PIECE.match(text, position)
        if not match:
            raise NotReadable("line %d is not as expected" % (text.count("\n", 0, position) + 1))
        position = match.end()
        if match.lastgroup:
            yield ("brace" if match.lastgroup == "brace" else "word"), match.group(match.lastgroup)


def look(text):
    """Return the counts to print. Every name in them is masked already."""
    sections, settings = Counter(), Counter()
    options, secret_names, secret_values = Counter(), Counter(), Counter()
    path, name, repeated = [], None, 0
    seen = [set()]  # the names in each open section, to notice one that is there twice
    for kind, word in pieces(text):
        if kind == "word" and name is None:
            name = word
            repeated += name.lower() in seen[-1]
            seen[-1].add(name.lower())
            continue
        if word == "}" and kind == "brace":
            if name is not None or not path:
                raise NotReadable("a section ends where none should")
            path.pop()
            seen.pop()
            continue
        if name is None:
            raise NotReadable("a section has no name")
        here = (*path, mask(name))
        secret = any(part in name.lower() for part in SECRET)
        if kind == "brace":
            sections[here] += 1
            path.append(mask(name))
            seen.append(set())
        else:
            settings[here] += 1
            if name.lower() == "launchoptions":
                options["all"] += 1
                options["filled in"] += bool(word.strip())
                options["with a quote mark"] += '"' in word
            if TOKEN_VALUE.search(word):
                secret_values[tuple(path)] += 1
        if secret:
            secret_names[(tuple(path[:-1] if kind == "brace" else path),
                          "section" if kind == "brace" else
                          "setting, filled in" if word.strip() else "setting, empty")] += 1
        name = None
    if name is not None or path:
        raise NotReadable("the file ends too early")
    return sections, settings, options, secret_names, secret_values, repeated


def report(data):
    """Return the lines to print."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise NotReadable("it is not UTF-8 text") from None
    sections, settings, options, secret_names, secret_values, repeated = look(text)
    windows = text.count("\r\n")
    longest = max(map(len, text.split("\n")))

    def where(path):
        return " > ".join(path) or "(top)"

    lines = ["THE FILE",
             "  size: about %d KB, %d lines" % (round(len(data) / 1024), text.count("\n") + 1),
             "  line ends: %s" % ("Windows" if windows == text.count("\n") and windows else
                                  "mixed" if windows else "Unix"),
             "  marker at the start (BOM): %s" % ("yes" if data[:3] == b"\xef\xbb\xbf" else "no"),
             "  longest line: about %d thousand characters" % round(longest / 1000),
             "  names that are twice in one section: %d" % repeated,
             "", "SECTIONS (how many of each)"]
    lines += ["  %s: %d" % (where(path), count) for path, count in sorted(sections.items())]
    lines += ["", "SETTINGS (how many of each)"]
    lines += ["  %s: %d" % (where(path), count) for path, count in sorted(settings.items())]
    lines += ["", "LAUNCH OPTIONS"]
    lines += ["  %s: %d" % (what, options[what]) for what in ("all", "filled in", "with a quote mark")]
    lines += ["", "NAMES THAT LOOK LIKE A LOGIN OR TOKEN"]
    lines += ["  %s: %d (%s)" % (where(path), count, kind)
              for (path, kind), count in sorted(secret_names.items())] or ["  none"]
    lines += ["", "VALUES THAT LOOK LIKE A LOGIN TOKEN"]
    lines += ["  %s: %d" % (where(path), count)
              for path, count in sorted(secret_values.items())] or ["  none"]
    return lines


def main(arguments):
    if len(arguments) != 1:
        print(__doc__)
        return 2
    try:
        with open(arguments[0], "rb") as file:
            data = file.read(LARGEST + 1)
        if len(data) > LARGEST:
            raise NotReadable("it is too big")
        lines = report(data)
    except OSError as error:
        print("The file can't be opened (%s)." % type(error).__name__)
        return 1
    except NotReadable as error:
        print("Stopped: %s. Nothing was changed." % error)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
