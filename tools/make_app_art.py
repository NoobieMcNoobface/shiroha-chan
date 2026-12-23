"""Put the pictures that Shiroha-chan has in Steam, and its icon there, into the app: shiroha/app_art.py

    python -B tools/make_app_art.py FOLDER

FOLDER has the finished pictures, named cover.png, banner.png, background.png, logo.png and icon.png.
They are kept in a Python file, because a device only takes a build from another one if nothing else is in it.
"""

import base64
import sys
import textwrap
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tools"))
from make_look_art import bare  # noqa: E402
from shiroha import pictures  # noqa: E402

LARGEST = 60000  # bytes of one picture, because every build carries them


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    wanted = [slot.key for slot in pictures.SLOTS] + ["icon"]
    made = {key: bare((Path(sys.argv[1]) / (key + ".png")).read_bytes()) for key in wanted}
    text = ['"""The pictures of this app in Steam, as PNG files. Made by tools/make_app_art.py"""\n',
            "import base64\n", "_DATA = {"]
    for key in wanted:
        if not made[key].startswith(b"\x89PNG") or len(made[key]) > LARGEST:
            sys.exit("%s is not a PNG file, or is larger than %d bytes." % (key, LARGEST))
        lines = textwrap.wrap(base64.b64encode(made[key]).decode("ascii"), 108)
        text.append('    "%s": (\n%s),' % (key, "\n".join('        "%s"' % line for line in lines)))
        print("%-10s %6d bytes" % (key, len(made[key])))
    text += ["}\n\n", "def get(key):", '    """key: a slot of pictures.py, or "icon\"""',
             "    return base64.b64decode(_DATA[key])"]
    (PROJECT / "shiroha/app_art.py").write_text("\n".join(text) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
