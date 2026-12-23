"""Put the pictures and icons of the window into the app: shiroha/look_art.py

    python -B tools/make_look_art.py FOLDER

FOLDER has app-icon/*.png, in-app/*.png and icons/*.svg. They are kept in a Python file, because a device only
takes a build from another one if nothing else is in it. Everything in the files that is not the picture itself is
left out, such as who made it. Icons become plain lines, because the Windows setup brings no part of Qt that reads SVG.
"""

import base64
import math
import re
import struct
import sys
import textwrap
import xml.etree.ElementTree
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
TARGET = PROJECT / "shiroha" / "look_art.py"
LARGEST = 60000  # bytes of one picture, because every build carries them
KEEP = (b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND")
ROUND = 0.5522847498  # how far the handles of a curve are, for a quarter of a circle
TOKENS = re.compile(r"[A-Za-z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def bare(data):
    """Return a PNG with nothing in it but the picture."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    out, at = [data[:8]], 8
    while at < len(data):
        size = struct.unpack(">I", data[at:at + 4])[0] + 12
        if data[at + 4:at + 8] in KEEP:
            out.append(data[at:at + size])
        at += size
    return b"".join(out)


def arc(x, y, rx, ry, turn, large, sweep, to_x, to_y):
    """Return the curves of an SVG arc. Only for arcs that are not turned."""
    if turn and rx != ry:
        raise ValueError("a turned arc")
    half_x, half_y = (x - to_x) / 2, (y - to_y) / 2
    grow = math.sqrt(max((half_x / rx) ** 2 + (half_y / ry) ** 2, 1))
    rx, ry = rx * grow, ry * grow
    rest = max(rx * rx * ry * ry - rx * rx * half_y * half_y - ry * ry * half_x * half_x, 0)
    far = math.sqrt(rest / (rx * rx * half_y * half_y + ry * ry * half_x * half_x)) * (-1 if large == sweep else 1)
    in_x, in_y = far * rx * half_y / ry, -far * ry * half_x / rx
    middle_x, middle_y = in_x + (x + to_x) / 2, in_y + (y + to_y) / 2
    start = math.atan2((half_y - in_y) / ry, (half_x - in_x) / rx)
    way = math.atan2((-half_y - in_y) / ry, (-half_x - in_x) / rx) - start
    way += 2 * math.pi * ((way < 0 and bool(sweep)) - (way > 0 and not sweep))
    parts = max(math.ceil(abs(way) / (math.pi / 2) - 1e-9), 1)
    step = way / parts
    handle = 4 / 3 * math.tan(step / 4)
    for number in range(parts):
        a, b = start + number * step, start + (number + 1) * step
        yield ("C", middle_x + rx * (math.cos(a) - handle * math.sin(a)),
               middle_y + ry * (math.sin(a) + handle * math.cos(a)),
               middle_x + rx * (math.cos(b) + handle * math.sin(b)),
               middle_y + ry * (math.sin(b) - handle * math.cos(b)),
               middle_x + rx * math.cos(b), middle_y + ry * math.sin(b))


def path(text):
    """Return the steps of an SVG path, only with M, L, C and Z, and never relative."""
    words, at = TOKENS.findall(text), 0
    x = y = first_x = first_y = 0
    last, handle = "", (0, 0)

    def take(count):
        nonlocal at
        found = [float(word) for word in words[at:at + count]]
        at += count
        return found

    command = ""
    while at < len(words):
        if words[at].isalpha():
            command = words[at]
            at += 1
        kind, dx, dy = command.upper(), *((x, y) if command.islower() else (0, 0))
        if kind == "Z":
            yield ("Z",)
            x, y = first_x, first_y
        elif kind in "ML":
            to_x, to_y = take(2)
            x, y = to_x + dx, to_y + dy
            yield kind, x, y
            if kind == "M":
                first_x, first_y, command = x, y, "l" if command == "m" else "L"
        elif kind in "HV":
            to = take(1)[0]
            x, y = (to + dx, y) if kind == "H" else (x, to + dy)
            yield "L", x, y
        elif kind in "CS":
            near = (2 * x - handle[0], 2 * y - handle[1]) if last in ("C", "S") else (x, y)
            a, b = near if kind == "S" else (lambda p: (p[0] + dx, p[1] + dy))(take(2))
            c, d, e, f = take(4)
            handle = c + dx, d + dy
            x, y = e + dx, f + dy
            yield "C", a, b, *handle, x, y
        elif kind == "A":
            rx, ry, turn, large, sweep, to_x, to_y = take(7)
            yield from arc(x, y, rx, ry, turn, large, sweep, to_x + dx, to_y + dy)
            x, y = to_x + dx, to_y + dy
        else:
            raise ValueError("unknown step " + command)
        last = kind


def oval(x, y, rx, ry):
    a, b = rx * ROUND, ry * ROUND
    return [("M", x + rx, y), ("C", x + rx, y + b, x + a, y + ry, x, y + ry),
            ("C", x - a, y + ry, x - rx, y + b, x - rx, y), ("C", x - rx, y - b, x - a, y - ry, x, y - ry),
            ("C", x + a, y - ry, x + rx, y - b, x + rx, y), ("Z",)]


def box(x, y, width, height, r):
    right, bottom, k = x + width, y + height, r * (1 - ROUND)
    return [("M", x + r, y), ("L", right - r, y), ("C", right - k, y, right, y + k, right, y + r),
            ("L", right, bottom - r), ("C", right, bottom - k, right - k, bottom, right - r, bottom),
            ("L", x + r, bottom), ("C", x + k, bottom, x, bottom - k, x, bottom - r),
            ("L", x, y + r), ("C", x, y + k, x + k, y, x + r, y), ("Z",)]


def lines(file):
    """Return an icon as text: steps such as "M6 16.5", all on a grid of 24 x 24."""
    steps = []
    for shape in xml.etree.ElementTree.parse(file).getroot():
        kind = shape.tag.rpartition("}")[2]
        value = lambda name, other=0: float(shape.get(name, other))  # noqa: E731
        if kind == "path":
            steps += path(shape.get("d"))
        elif kind == "circle":
            steps += oval(value("cx"), value("cy"), value("r"), value("r"))
        elif kind == "ellipse":
            steps += oval(value("cx"), value("cy"), value("rx"), value("ry"))
        elif kind == "rect":
            steps += box(value("x"), value("y"), value("width"), value("height"), value("rx"))
        elif kind != "metadata":
            raise ValueError("%s: unknown shape %s" % (file.name, kind))
    return " ".join(" ".join([name, *("%g" % round(number, 3) for number in numbers)]) for name, *numbers in steps)


def write(folder, target=TARGET):
    pictures = {}
    for file in sorted([*(folder / "app-icon").glob("*.png"), *(folder / "in-app").glob("*.png")]):
        data = bare(file.read_bytes())
        if len(data) > LARGEST:
            raise SystemExit("%s is too large." % file.name)
        pictures[file.stem] = base64.b64encode(data).decode()
    icons = {file.stem: lines(file) for file in sorted((folder / "icons").glob("*.svg"))}
    if not pictures or not icons:
        raise SystemExit("There are no pictures or no icons in this folder.")
    out = ['"""The pictures and icons of the window. Made by tools/make_look_art.py"""', "", "import base64", "",
           "ICONS = {  # on a grid of 24 x 24: M x y, L x y, C with two handles, Z"]
    for name, text in icons.items():
        parts = textwrap.wrap(text, 100)
        out += ["    %r: (" % name, *('        "%s%s"' % (part, " " * (part is not parts[-1])) for part in parts), "    ),"]
    out += ["}", "", "_PICTURES = {"]
    for name, text in pictures.items():
        out += ["    %r: (" % name, *('        "%s"' % text[at:at + 108] for at in range(0, len(text), 108)), "    ),"]
    out += ["}", "", "", "def picture(name):", '    """Return the contents of a PNG file."""',
            "    return base64.b64decode(_PICTURES[name])", ""]
    target.write_text("\n".join(out).replace("'", '"'), encoding="utf-8", newline="\n")
    return target


if __name__ == "__main__":
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_dir():
        sys.exit(__doc__)
    print(write(Path(sys.argv[1])))
