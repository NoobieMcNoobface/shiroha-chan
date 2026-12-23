"""Build everything that goes into a release on GitHub, into dist/<version>.

    python -B tools/release.py PYTHON_ZIP INNO_COMPILER

The files are the same as in tools/build_setup.py. It runs every test, and only builds from committed code, so
that a release can always be traced to its commit. If anything fails, no release is left. It puts nothing online.
"""

import hashlib
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

import build_deck
import build_setup
from shiroha import __version__, builds, startup

PROJECT = Path(__file__).resolve().parent.parent


def git(*words):
    return subprocess.run(["git", *words], cwd=PROJECT, stdout=subprocess.PIPE, check=True).stdout.decode().strip()


def build_in(packed):
    """Return the build that is in the file for the Deck."""
    with tempfile.TemporaryDirectory() as folder, tarfile.open(packed) as files:
        app = Path(folder) / build_deck.APP
        app.write_bytes(files.extractfile("%s/%s" % (build_deck.FOLDER, build_deck.APP)).read())
        return startup.build_id(startup.modules(app / "shiroha"))


def main():
    if len(sys.argv) != 3 or not all(Path(name).is_file() for name in sys.argv[1:]):
        sys.exit(__doc__)
    if git("status", "--porcelain"):
        sys.exit("Commit or undo the changes first.")
    commit, output = git("rev-parse", "HEAD"), PROJECT / "dist" / __version__
    if output.exists():
        sys.exit("%s is there already. A released version never changes: raise __version__." % output)
    tests = subprocess.Popen([sys.executable, "-B", str(PROJECT / "tools/test.py")])  # while it builds
    try:
        output.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output.parent) as folder:
            draft = Path(folder) / "release"
            setup, build = build_setup.build(*sys.argv[1:], draft)
            packed = build_deck.build(draft / "Shiroha-chan-Steam-Deck.tar.gz")
            names = (setup.name, packed.name, builds.RELEASE_FILE)
            (draft / "SHA256SUMS.txt").write_text("".join("%s  %s\n" % (
                hashlib.sha256((draft / name).read_bytes()).hexdigest(), name) for name in names),
                encoding="ascii", newline="\n")
            if tests.wait():
                sys.exit("No release, because a test failed.")
            if build_in(packed) != build or git("rev-parse", "HEAD") != commit or git("status", "--porcelain"):
                sys.exit("No release, because the code changed while it was built.")
            os.replace(draft, output)
    finally:
        tests.wait()
    print("\nVersion %s, commit %s, build %s\n%s" % (__version__, commit[:7], build[:12], output))


if __name__ == "__main__":
    main()
