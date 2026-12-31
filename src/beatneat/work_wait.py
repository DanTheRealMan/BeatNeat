"""A worker can name an actual wait without passing request data to the UI."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Final

PLEX: Final = "Waiting for Plex"
DRIVE: Final = "Waiting for a drive to reconnect"
MUSICBRAINZ: Final = "MusicBrainz allows one question a second"
LIMIT: Final = "Waiting for the service to allow another request"


@dataclass(frozen=True, slots=True)
class Wait:
    reason: str
    since: float
    retry: float | None


class WaitWatch:
    """Publish one immutable value across threads. Independent jobs never share a watch."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock
        self.current: Wait | None = None
        # A UI poll can miss an entire stall. Keep its end for pace readers.
        self.last_stall: float | None = None

    @contextmanager
    def observe(self) -> Iterator[None]:
        token = _active.set(self)
        try:
            yield
        finally:
            _active.reset(token)


_active: ContextVar[WaitWatch | None] = ContextVar("work_wait", default=None)


@contextmanager
def waiting(reason: str, *, retry: float | None = None) -> Iterator[None]:
    """No observer on ordinary standalone calls. Preserve nested waits on exceptions."""
    watch = _active.get()
    if watch is None:
        yield
        return
    previous = watch.current
    start = watch.clock()
    since = previous.since if previous and previous.reason == reason else start
    watch.current = Wait(reason, since, start + retry if retry is not None else None)
    try:
        yield
    finally:
        if previous is None and (end := watch.clock()) - start >= 10:
            watch.last_stall = end
        watch.current = previous
