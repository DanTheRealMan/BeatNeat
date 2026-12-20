"""A value read at most once at a time and refreshed while callers keep the old one (0.7.94).

F3: the Library's credit and album spellings (a full GROUP BY scan of the inventory, 397 ms in
a measured library) were kept for 300 s per process, but when they
expired every thread that asked read them again at once, and nothing ever invalidated them after
a write changed a spelling. :class:`SingleFlightCache`:

* a fresh value is returned at once;
* the first read (no value yet) is done by one caller while the others wait for it;
* an expired or invalidated value is returned while **one** background refresh reads the new
  one (stale while revalidating), at most every ``minimum_refresh_seconds``;
* :meth:`invalidate` marks the value stale (a write changed what it counts), so the next caller
  starts the background refresh.

A refresh that fails keeps the old value (the next caller tries again); without any value the
error reaches the caller that read.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Protocol


class SpellingSource[T](Protocol):
    def get(self) -> T: ...


class SingleFlightCache[T]:
    """See the module."""

    def __init__(
        self,
        read: Callable[[], T],
        *,
        seconds: float,
        clock: Callable[[], float] = time.monotonic,
        minimum_refresh_seconds: float = 30.0,
        background: bool = True,
        name: str = "mp3-cleaner-cache-refresh",
    ) -> None:
        self._read = read
        self._seconds = seconds
        self._clock = clock
        self._minimum_refresh_seconds = minimum_refresh_seconds
        self._background = background
        self._name = name
        self._lock = threading.Lock()
        self._loaded: tuple[float, T] | None = None
        self._stale = False
        self._generation = 0
        self._refreshing = False
        self._first_load = threading.Lock()
        self._last_refresh_started = float("-inf")
        self.reads = 0

    def _fresh(self, now: float) -> T | None:
        loaded = self._loaded
        if loaded is not None and not self._stale and now - loaded[0] < self._seconds:
            return loaded[1]
        return None

    def get(self) -> T:
        now = self._clock()
        refresh_here: int | None = None
        with self._lock:
            fresh = self._fresh(now)
            if fresh is not None:
                return fresh
            loaded = self._loaded
            if loaded is not None:
                due = (
                    not self._refreshing
                    and now - self._last_refresh_started >= self._minimum_refresh_seconds
                )
                if not due:
                    return loaded[1]
                self._refreshing = True
                self._last_refresh_started = now
                if self._background:
                    threading.Thread(
                        target=self._refresh_quietly,
                        args=(self._generation,),
                        name=self._name,
                        daemon=True,
                    ).start()
                    return loaded[1]
                refresh_here = self._generation
        if loaded is not None and refresh_here is not None:
            try:
                return self._refresh(refresh_here)
            except Exception:  # the old value stands; the next caller tries again
                return loaded[1]
        # No value yet: one caller reads, the others wait for it.
        with self._first_load:
            with self._lock:
                if self._loaded is not None:
                    return self._loaded[1]
                generation = self._generation
                self._refreshing = True
                self._last_refresh_started = now
            return self._refresh(generation)

    def _refresh_quietly(self, generation: int) -> None:
        try:
            self._refresh(generation)
        except Exception:  # the old value stands; the next caller tries again
            return

    def _refresh(self, generation: int) -> T:
        started = self._clock()
        try:
            value = self._read()
        except BaseException:
            with self._lock:
                self._refreshing = False
            raise
        with self._lock:
            self.reads += 1
            self._loaded = (started, value)
            # Invalidated while it read: the value may predate the write; refresh again later.
            self._stale = generation != self._generation
            self._refreshing = False
        return value

    def invalidate(self) -> None:
        """A write changed what the value counts: refresh it (in the background) next time."""

        with self._lock:
            self._generation += 1
            self._stale = True
            # The next caller may refresh at once, whatever the refresh interval.
            self._last_refresh_started = float("-inf")

    def clear(self) -> None:
        """Forget the value (the next caller reads it again, waiting)."""

        with self._lock:
            self._generation += 1
            self._loaded = None
            self._stale = False


__all__ = ["SingleFlightCache"]
