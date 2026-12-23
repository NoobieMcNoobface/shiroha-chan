"""Try adding a game to a copy of shortcuts.vdf. It never touches Steam.

    python -B tools/try_shortcut.py COPY EXE NAME [--deck] [--japanese] [--out NEW]

Without --out nothing is written. The copy itself is never changed, and files in
Steam's own folders are refused.
"""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shiroha import shortcuts, steam, vdf  # noqa: E402
from shiroha.text import count, short_text  # noqa: E402


def in_steam(path):
    """True for a file where Steam keeps its own, whatever the way there looks like."""
    return any("userdata" in (part.lower() for part in Path(p).parts)
               for p in (os.path.abspath(path), os.path.realpath(path)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("copy", type=Path)
    parser.add_argument("exe")
    parser.add_argument("name")
    parser.add_argument("--deck", action="store_true", help="as on the Steam Deck")
    parser.add_argument("--japanese", action="store_true", help="with a Japanese locale (Deck)")
    parser.add_argument("--out", type=Path, help="write the result to this new file")
    arguments = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    if in_steam(arguments.copy) or arguments.out and in_steam(arguments.out):
        print("Not done. This is one of Steam's own folders. Use a copy somewhere else.")
        return 1
    try:
        data = arguments.copy.read_bytes()
        taken = {steam.shortcut_id(entry)
                 for entry in vdf.parse_binary(data or shortcuts.EMPTY)["shortcuts"].values()}
        made = shortcuts.make(arguments.name, arguments.exe, shortcuts.new_id(taken),
                              not arguments.deck, arguments.japanese)
        result = shortcuts.add(data, made, not arguments.deck)
        if arguments.out:
            with open(arguments.out, "xb") as handle:  # never over another file
                handle.write(result)
    except (shortcuts.ShortcutError, vdf.VdfError, KeyError, OSError) as error:
        print("Not done. %s" % short_text(str(error)))
        return 1

    same = 0
    while same < len(data) and data[same] == result[same]:
        same += 1
    kept = data[:same] + data[same:] == result[:same] + result[len(result) - (len(data) - same):]
    print("In the copy: %s" % count(len(taken), "games"))
    print("Added:")
    for label, value in (("Name", made.name), ("Target", made.exe), ("Start In", made.start_in),
                         ("Launch Options", made.options or "(none)"), ("ID", made.app_id)):
        print("  %-15s %s" % (label, short_text(str(value))))
    print("Everything that was in the copy is unchanged, byte for byte: %s" % ("yes" if kept else "NO"))
    print("Written to %s" % short_text(str(arguments.out)) if arguments.out
          else "This was a preview. Nothing was written.")
    return 0 if kept else 1


if __name__ == "__main__":
    sys.exit(main())
