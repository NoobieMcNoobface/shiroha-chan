"""Tests for the file that a Deck user double-clicks. It is started with sh, but never installs anything."""

import shlex
import shutil
import subprocess
import sys
import tarfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PROJECT / "tests"))
sys.path.insert(0, str(PROJECT / "tools"))

import build_deck  # noqa: E402
from shiroha import builds, startup  # noqa: E402
from test_notes import TempTest  # noqa: E402


class BuildDeckTest(TempTest):
    def setUp(self):
        super().setUp()
        self.packed = build_deck.build(self.base / "out/deck.tar.gz")
        with tarfile.open(self.packed) as packed:
            self.entries = packed.getmembers()
            for entry in self.entries:
                target = self.base / "Down loads" / entry.name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(packed.extractfile(entry).read())
        self.folder = self.base / "Down loads/Shiroha-chan"

    def test_what_is_in_it(self):
        self.assertEqual([(e.name, e.mode) for e in self.entries], [
            ("Shiroha-chan/Install Shiroha-chan.desktop", 0o755), ("Shiroha-chan/shiroha.pyz", 0o644),
            ("Shiroha-chan/LICENSE.txt", 0o644)])
        text = (self.folder / "LICENSE.txt").read_text("utf-8")
        self.assertIn("https://github.com/%s\n" % builds.REPOSITORY, text)
        self.assertTrue(text.endswith((PROJECT / "LICENSE").read_text("utf-8")))
        self.assertEqual({(e.uname, e.gname, e.uid) for e in self.entries}, {("", "", 0)})
        self.assertEqual(startup.build_id(startup.modules(self.folder / "shiroha.pyz/shiroha")),
                         startup.build_id(startup.modules(PROJECT / "shiroha")))
        first = self.packed.read_bytes()
        self.assertEqual([p.name for p in self.packed.parent.iterdir()], ["deck.tar.gz"])
        self.assertGreater(len(first), 100000)

    @unittest.skipUnless(shutil.which("sh"), "needs sh")
    def test_the_command(self):
        """Run the line as the desktop does, with small scripts in place of Python and kdialog."""
        file = self.folder / "Install Shiroha-chan.desktop"
        lines = dict(line.split("=", 1) for line in file.read_text("utf-8").splitlines() if "=" in line)
        self.assertEqual(lines["Terminal"], "true")
        for name in ("python3", "kdialog"):
            (self.base / name).write_text('echo "%s in $(basename "$PWD"): $*"\n' % name, newline="\n")

        def run():
            words = [file.as_posix() if word == "%k" else word for word in shlex.split(lines["Exec"])]
            words[2] = words[2].replace("exec /usr/bin/python3", 'sh "$TOOLS/python3"').replace(
                "kdialog", 'sh "$TOOLS/kdialog"')
            words[2] = "TOOLS='%s'; %s" % (self.base.as_posix(), words[2])
            words[0] = shutil.which("sh")
            done = subprocess.run(words, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=self.base)
            return done.stdout.decode().strip()

        self.assertEqual(run(), "python3 in Shiroha-chan: shiroha.pyz install --ask")
        (self.folder / "shiroha.pyz").unlink()  # opened inside the packed file
        self.assertEqual(run(), "kdialog in Shiroha-chan: --title Shiroha-chan --error "
                         "Extract the whole folder first, then open Install Shiroha-chan in it.")


if __name__ == "__main__":
    unittest.main()
