"""Tests for the fast copy. Temporary files only."""

import hashlib
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from shiroha import copying  # noqa: E402


class CopyTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        patch = mock.patch.object(copying, "BLOCK", 1000)  # many pieces, with small files
        patch.start()
        self.addCleanup(patch.stop)

    def file(self, size):
        path = self.base / ("source-%d" % size)
        path.write_bytes(os.urandom(size))
        return path

    def test_sizes(self):
        for size in (0, 1, 999, 1000, 1001, 2999, 3000, 3001, 25_000):
            source, target, seen = self.file(size), self.base / ("target-%d" % size), []
            digest = copying.copy(source, target, seen.append)
            self.assertEqual(target.read_bytes(), source.read_bytes(), size)
            self.assertEqual(digest, hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual(sum(seen), size)
            self.assertEqual(copying.checksum(target), digest)
            again = self.base / ("plain-%d" % size)
            self.assertIsNone(copying.copy(source, again, fingerprint=False))
            self.assertEqual(again.read_bytes(), source.read_bytes())

    def test_never_over_a_file(self):
        source, target = self.file(10), self.base / "there"
        target.write_bytes(b"mine")
        with self.assertRaises(FileExistsError):
            copying.copy(source, target)
        self.assertEqual(target.read_bytes(), b"mine")

    def test_stopping_halfway_ends_the_reader(self):
        source, target = self.file(50_000), self.base / "target"
        before = threading.active_count()

        def report(number):
            raise KeyboardInterrupt  # like the Stop button, which also raises in report

        with self.assertRaises(KeyboardInterrupt):
            copying.copy(source, target, report)
        self.assertEqual(threading.active_count(), before)
        os.remove(target)  # the file is closed, so it can be removed at once

    def test_a_read_error_is_passed_on(self):
        source, target = self.file(50_000), self.base / "target"
        real, calls = copying._pieces, []

        class Broken:
            def __init__(self, handle):
                self.handle = handle

            def read(self, size):
                calls.append(size)
                if len(calls) == 3:
                    raise OSError("the drive is gone")
                return self.handle.read(size)

        with mock.patch.object(copying, "_pieces", lambda handle: real(Broken(handle))), \
                self.assertRaisesRegex(OSError, "the drive is gone"):
            copying.copy(source, target)


if __name__ == "__main__":
    unittest.main()
