"""Read Steam's two file formats: binary VDF (shortcuts.vdf) and text VDF.

Reading only. Keys are lower-cased, because Steam itself is not consistent
("AppName" in one version, "appname" in another).
"""

import re
import struct

from .text import say


class VdfError(ValueError):
    """The file is damaged or is not the expected format."""


_MAP, _STRING, _INT32, _FLOAT, _POINTER, _WSTRING, _COLOR, _UINT64, _END = range(9)
_INT64 = 10
_FIXED = {
    _INT32: struct.Struct("<i"),
    _FLOAT: struct.Struct("<f"),
    _POINTER: struct.Struct("<i"),
    _COLOR: struct.Struct("<i"),
    _UINT64: struct.Struct("<Q"),
    _INT64: struct.Struct("<q"),
}


def parse_binary(data, strings=None, places=None):
    """Parse binary VDF bytes into nested dicts. With strings, keys are numbers of those.

    places: a dict that gets where each text is: {its keys from the top: (start, end)}, and
    where each map is, from its type byte to after its end byte.
    """
    position = 0

    def take_string():
        nonlocal position
        end = data.find(b"\0", position)
        if end < 0:
            raise VdfError(say("steam_files.text_without_an_end_at_byte", position=position))
        raw = data[position:end]
        position = end + 1
        return raw.decode("utf-8", "surrogateescape")

    def take_key():
        nonlocal position
        if strings is None:
            return take_string().lower()
        if position + 4 > len(data):
            raise VdfError(say("steam_files.file_ends_too_early"))
        number, = struct.unpack_from("<I", data, position)
        if number >= len(strings):
            raise VdfError(say("steam_files.unknown_key_at_byte", position=position))
        position += 4
        return strings[number].lower()

    root, path, starts = {}, [], []
    stack = [root]
    while stack:
        if position >= len(data):
            raise VdfError(say("steam_files.file_ends_too_early"))
        kind = data[position]
        position += 1
        if kind == _END:
            if places is not None and len(stack) > 1:
                name, start = starts.pop()
                places[name] = (start, position)
            stack.pop()
            path = path[:-1]
            continue
        start = position - 1
        key = take_key()
        if kind == _MAP:
            starts.append((tuple(path + [key]), start))
            value = {}
            stack[-1][key] = value
            stack.append(value)
            path = path + [key]
        elif kind == _STRING:
            start = position
            stack[-1][key] = take_string()
            if places is not None:
                places[(*path, key)] = (start, position - 1)
        elif kind in _FIXED:
            layout = _FIXED[kind]
            if position + layout.size > len(data):
                raise VdfError(say("steam_files.file_ends_too_early"))
            stack[-1][key] = layout.unpack_from(data, position)[0]
            position += layout.size
        else:
            raise VdfError(say("steam_files.unknown_value_type_at_byte", kind=kind, position=position - 1))
    if data[position:].strip(b"\0"):
        raise VdfError(say("steam_files.unexpected_data_after_the_end"))
    return root


_TOKEN = re.compile(
    r'\s+|//[^\n]*|\[[^\]\n]*\]'      # skipped: space, comments, [$CONDITIONS]
    r'|"(?P<quoted>(?:[^"\\]|\\.)*)"'
    r'|(?P<brace>[{}])'
    r'|(?P<bare>[^\s{}"]+)',
    re.S,
)
_ESCAPES = {"n": "\n", "t": "\t"}


def _unescape(text):
    return re.sub(r"\\(.)", lambda m: _ESCAPES.get(m.group(1), m.group(1)), text, flags=re.S)


def parse_text(text):
    """Parse text VDF into nested dicts."""
    root = {}
    stack = [root]
    key = None
    position = 0
    text = text.lstrip("\ufeff")
    while position < len(text):
        match = _TOKEN.match(text, position)
        if not match:
            raise VdfError(say("steam_files.unexpected_text_at_character", position=position))
        position = match.end()
        brace = match.group("brace")
        if brace == "{":
            if key is None:
                raise VdfError(say("steam_files.a_block_without_a_name"))
            value = stack[-1].get(key)
            if not isinstance(value, dict):
                value = stack[-1][key] = {}
            stack.append(value)
            key = None
        elif brace == "}":
            if key is not None or len(stack) == 1:
                raise VdfError(say("steam_files.unexpected_end_of_a_block"))
            stack.pop()
        else:
            word = match.group("quoted")
            word = _unescape(word) if word is not None else match.group("bare")
            if word is None:
                continue
            if key is None:
                key = word.lower()
            else:
                stack[-1][key] = word
                key = None
    if key is not None or len(stack) != 1:
        raise VdfError(say("steam_files.file_ends_too_early"))
    return root
