"""Copy game files as fast as the drive allows, and work out their checksum on the way.

A hard disk that reads and writes the same game loses most of its time moving between the two
places. So the pieces are large, and the next piece is read while the last one is written and
added to the checksum. Only a few pieces are held at a time, so it needs little memory.
"""

import contextlib
import hashlib
import queue
import threading

BLOCK = 32 << 20  # bytes in a piece
AHEAD = 3  # pieces that are read before they are written
_END = object()


def checksum(path, report=None):
    """Return the checksum of a file. report(bytes): called for each piece that was read."""
    digest = hashlib.sha256()
    with open(path, "rb", buffering=0) as handle, contextlib.closing(_pieces(handle)) as pieces:
        for block in pieces:
            digest.update(block)
            if report:
                report(len(block))
    return digest.hexdigest()


def _pieces(handle):
    """Read a file in pieces, the next one while the last one is used."""
    first = handle.read(BLOCK)
    if len(first) < BLOCK:  # most files fit in one piece: no need for another thread
        if first:
            yield first
        return
    yield first
    waiting, stop = queue.Queue(AHEAD), threading.Event()

    def read():
        try:
            while not stop.is_set():
                block = handle.read(BLOCK)
                if not block:
                    break
                while not stop.is_set():
                    try:
                        waiting.put(block, timeout=0.1)
                        break
                    except queue.Full:
                        pass
        except BaseException as error:  # handed on, and raised where the pieces are used
            block = error
        else:
            block = _END
        while not stop.is_set():
            try:
                waiting.put(block, timeout=0.1)
                return
            except queue.Full:
                pass

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        while True:
            block = waiting.get()
            if block is _END:
                return
            if isinstance(block, BaseException):
                raise block
            yield block
    finally:
        stop.set()  # also if the one who uses the pieces stops early
        reader.join()


def copy(source, target, report=None, fingerprint=True):
    """Copy a file into a new one, and return the checksum of what was read.

    report(bytes): called for each piece that was written. If it raises an error, the copy stops
    there and the error is passed on. The new file is never one that existed before.
    fingerprint: False to skip the checksum, which is then None.
    """
    digest = hashlib.sha256() if fingerprint else None
    with open(source, "rb", buffering=0) as old, open(target, "xb", buffering=0) as new, \
            contextlib.closing(_pieces(old)) as pieces:  # its reader stops before the files close
        for block in pieces:
            view, written = memoryview(block), 0
            while written < len(block):  # a raw file may write less than it was given
                written += new.write(view[written:])
            if digest:
                digest.update(block)
            if report:
                report(len(block))
    return digest.hexdigest() if digest else None
