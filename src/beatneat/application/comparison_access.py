"""Let an in-place save release the comparison's long-lived read on this song only.

The Windows replace call can fail even if an open reader shares deletes. A drive
without file numbers needs a single open handle for both digests. A writer can
close that handle between blocks, even when the reader is waiting. Never wait for
a disk read in the writer, and never close a descriptor under an active read.
"""

from __future__ import annotations

import io
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from threading import Event, Lock


class NeededForWrite(Exception):
    """Discard this attempt. The comparison retries the whole file at the end."""


class Pinned:
    def __init__(self, stream: io.FileIO) -> None:
        self.stream = stream
        self.needed = Event()
        self._reading = Lock()

    @contextmanager
    def block(self) -> Iterator[io.FileIO]:
        with self._reading:
            if self.needed.is_set():
                raise NeededForWrite
            yield self.stream
            if self.needed.is_set():
                raise NeededForWrite

    def give_way(self) -> None:
        self.needed.set()
        if self._reading.acquire(blocking=False):
            try:
                with suppress(OSError):
                    self.stream.close()
            finally:
                self._reading.release()


_lock = Lock()
_readers: dict[Path, set[Pinned]] = {}
_writers: Counter[Path] = Counter()


@contextmanager
def pin(path: Path, opener: Callable[[Path], int]) -> Iterator[Pinned]:
    with _lock:
        if path in _writers:
            raise NeededForWrite
    with io.FileIO(opener(path), "rb") as stream:
        reader = Pinned(stream)
        with _lock:
            if path in _writers:
                raise NeededForWrite
            _readers.setdefault(path, set()).add(reader)
        try:
            yield reader
        finally:
            with _lock:
                _readers[path].remove(reader)
                if not _readers[path]:
                    del _readers[path]
        if reader.needed.is_set():
            raise NeededForWrite


@contextmanager
def replacing(path: Path) -> Iterator[None]:
    with _lock:
        _writers[path] += 1
        readers = tuple(_readers.get(path, ()))
    try:
        for reader in readers:
            reader.give_way()
        yield
    finally:
        with _lock:
            _writers[path] -= 1
            if not _writers[path]:
                del _writers[path]
