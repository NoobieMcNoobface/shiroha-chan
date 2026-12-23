"""Run every test file at the same time, each in its own process."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent

if __name__ == "__main__":
    # Syncthing's settings and the app's own records are looked up there, so no test can ever find the real ones.
    nowhere = tempfile.mkdtemp()
    safe = dict(os.environ, LOCALAPPDATA=nowhere, HOME=nowhere, USERPROFILE=nowhere)
    running = {
        path.name: subprocess.Popen(
            [sys.executable, "-B", "-X", "faulthandler", "-m", "unittest", "discover", "-s", "tests", "-p", path.name],
            cwd=PROJECT, env=safe, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for path in sorted((PROJECT / "tests").glob("test_*.py"))
    }
    failed = False
    for name, process in running.items():
        output = process.communicate()[0].decode("utf-8", "replace")
        if process.returncode:
            failed = True
            print("FAILED: %s (exit code %d)\n%s" % (name, process.returncode, output))
        else:
            print("ok: %s (%s)" % (name, output.strip().splitlines()[-3]))
    shutil.rmtree(nowhere, ignore_errors=True)
    sys.exit(failed)
