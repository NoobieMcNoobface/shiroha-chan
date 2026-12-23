"""Change the launch options of one game in the contents of a localconfig.vdf. This works on bytes and
opens no files.

Steam keeps private things in this file too, such as names of friends. So nothing else in it is ever
returned, and no error says what is in the file. Every other byte stays as Steam wrote it.
"""

from . import vdf
from .linking import LinkError
from .text import say

_APPS = ("userlocalconfigstore", "software", "valve", "steam", "apps")
_KEY = "launchoptions"


class ConfigError(LinkError):
    """The file is not changed. The text says why, without anything from the file."""


def _odd():
    return ConfigError(say("launch_options.steams_file_with_the_launch_options_is"))


def _text(data):
    text = data.decode("utf-8", "surrogateescape")
    if text.encode("utf-8", "surrogateescape") != data:
        raise _odd()
    return text


def _parts(text):
    """Return all parts of the file in order: (names from the top, start, end, value).

    value: the text of a setting, without its quotes and as it is written there. Its place is that of
    this text. None for a section, whose place is that of its closing brace.
    """
    parts, path, name, position = [], [], None, len(text) - len(text.lstrip("\ufeff"))
    while position < len(text):
        match = vdf._TOKEN.match(text, position)
        if not match:
            raise _odd()
        position = match.end()
        kind = match.lastgroup
        if kind is None:
            continue
        if match.group() == "{" and kind == "brace":
            if name is None:
                raise _odd()
            path.append(name)
            name = None
        elif kind == "brace":
            if name is not None or not path:
                raise _odd()
            parts.append((tuple(path), match.start(), match.start(), None))
            path.pop()
        elif name is None:
            name = vdf._unescape(match.group(kind)).lower()
        else:
            parts.append(((*path, name), match.start(kind), match.end(kind), match.group(kind)))
            name = None
    if name is not None or path:
        raise _odd()
    return parts


def _find(parts, app_id):
    """Return (the setting with the launch options, or None, the section of the game)."""
    game = (*_APPS, str(int(app_id)))
    sections = [part for part in parts if part[0] == game and part[3] is None]
    settings = [part for part in parts if part[0] == (*game, _KEY)]
    if not sections:
        if not any(part[0] == _APPS and part[3] is None for part in parts):
            raise _odd()
        raise ConfigError(say("launch_options.steam_has_no_settings_for_this_game"))
    if len(sections) > 1 or len(settings) > 1 or settings and settings[0][3] is None:
        raise _odd()
    return settings[0] if settings else None, sections[0]


def options(data, app_id):
    """Return the launch options of a game. Empty if it has none."""
    found, _ = _find(_parts(_text(data)), app_id)
    return vdf._unescape(found[3]) if found else ""


def change(data, app_id, new, was):
    """Return the contents with other launch options for a game. was: the ones that it has now."""
    if not new.isprintable():
        raise ConfigError(say("launch_options.the_launch_options_have_a_character_that"))
    text = _text(data)
    before = _parts(text)
    found, section = _find(before, app_id)
    now = vdf._unescape(found[3]) if found else ""
    if now == new:
        return data
    if now != was:
        raise ConfigError(say("launch_options.its_launch_options_were_changed_in_steam"))
    written = new.replace("\\", "\\\\").replace('"', '\\"')
    if found:
        start, end = found[1:3]
        if text[start - 1:start] != '"' or text[end:end + 1] != '"':
            raise _odd()  # Steam always writes quotes
        result = text[:start] + written + text[end:]
    else:
        brace = section[1]
        line = text.rfind("\n", 0, brace) + 1
        indent = text[line:brace]
        if indent.strip():
            raise _odd()
        ending = "\r\n" if text[:line].endswith("\r\n") else "\n"
        result = "%s%s\t\"LaunchOptions\"\t\t\"%s\"%s%s" % (text[:line], indent, written, ending, text[line:])

    key = (*_APPS, str(int(app_id)), _KEY)

    def others(parts):
        return [(path, value) for path, _, _, value in parts if path != key]

    after = _parts(result)
    if others(after) != others(before) or [value for path, _, _, value in after if path == key] != [written]:
        raise _odd()
    return result.encode("utf-8", "surrogateescape")
