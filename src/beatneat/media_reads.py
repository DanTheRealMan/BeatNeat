"""The host's shared file read budget for inline, threaded and process work."""

import contextlib
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Final

DEFAULT_READ_LANES: Final = 8


class _ReadLanes:
    """One live limit in the host. Resizing never forgets reads that are still running."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._limit = DEFAULT_READ_LANES
        self._busy = 0

    def configure(self, limit: int) -> None:
        with self._condition:
            if self._limit != limit:
                self._limit = limit
                self._condition.notify_all()

    def take(self, should_stop: Callable[[], bool] | None) -> bool:
        while True:
            with self._condition:
                if self._busy < self._limit:
                    self._busy += 1
                    return True
                self._condition.wait(0.05)
            if should_stop is not None and should_stop():
                return False

    def release(self, _done: Future[Any] | None = None) -> None:
        with self._condition:
            self._busy -= 1
            self._condition.notify()


_READS: Final = _ReadLanes()
_local = threading.local()


@contextlib.contextmanager
def read_slot(should_stop: Callable[[], bool] | None = None) -> Iterator[bool]:
    """Count an inline read only while it is running, never while yielding its result."""
    # Higher-level checks may call another reader (e.g. a digest or FFmpeg) on
    # this same thread. They still read only one file at a time. A submitted
    # future, by contrast, always needs its own slot.
    if getattr(_local, "reading", False):
        yield True
        return
    if not _READS.take(should_stop):
        yield False
        return
    _local.reading = True
    try:
        yield True
    finally:
        _local.reading = False
        _READS.release()


@read_slot()
def read_song_bytes(path: Path) -> bytes:
    """Whole-file reads for repairs that need the encoded song in memory."""
    return path.read_bytes()


@contextlib.contextmanager
def paired_verification() -> Iterator[ThreadPoolExecutor]:
    """Compare one song to its stage under a single reservation.

    The source and stage decoders drain each other's bounded buffers. Neither
    can wait for a second slot. Join this dedicated thread before releasing.
    """

    def join_song() -> None:
        _local.reading = True

    with (
        read_slot(),
        ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="song-proof", initializer=join_song
        ) as decoder,
    ):
        yield decoder


def submit_read[T](
    submit: Callable[[], Future[T]], should_stop: Callable[[], bool] | None = None
) -> Future[T] | None:
    """A worker owns its lane until completion, even when the consumer closes early."""
    if not _READS.take(should_stop):
        return None
    try:
        future = submit()
    except BaseException:
        _READS.release()
        raise
    future.add_done_callback(_READS.release)
    return future
