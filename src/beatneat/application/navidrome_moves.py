"""Keep a selective scan and an incoming move out of each other's folders."""

from __future__ import annotations

import time
import weakref
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from pathlib import Path
from threading import Condition
from typing import Final

from sqlalchemy import Engine

from beatneat.db.engine import SessionFactory

_WAIT_SECONDS: Final = 10.0
_RETRY = "Navidrome is still checking this folder. Try again in a moment."
_GUARDS: weakref.WeakValueDictionary[Engine, MoveGuard] = weakref.WeakValueDictionary()
type Match = Callable[[str], bool]
type Resume = Callable[[tuple[str, ...], float], bool]


def move_intent(
    factory: SessionFactory,
    destinations: Iterable[Path],
    *,
    error: type[Exception] = ValueError,
) -> AbstractContextManager[None]:
    """Cover only the gap until durable intent. No settings, lock or SQL while off."""
    if _GUARDS and (gate := _GUARDS.get(factory.kw["bind"])) is not None:
        paths = tuple(str(path) for path in destinations)
        if paths:
            return gate.enter(paths, error)
    return nullcontext()


class MoveGuard:
    """One per writer. Never hold the condition during SQL, network or file I/O."""

    def __init__(self) -> None:
        self._changed = Condition()
        self._entering: dict[object, tuple[str, ...]] = {}
        self._active: Match | None = None
        self._resume: Resume | None = None

    @classmethod
    def for_writer(cls, factory: SessionFactory) -> MoveGuard:
        return _GUARDS.setdefault(factory.kw["bind"], cls())

    def interrupted(self, resume: Resume | None) -> None:
        with self._changed:
            self._resume = resume
            self._changed.notify_all()

    @contextmanager
    def reserve(self, includes: Match) -> Iterator[bool]:
        # Alert new moves before reading the journals. An intent in the
        # process of being recorded may still be invisible to SQLite readers.
        with self._changed:
            admitted = not any(includes(p) for paths in self._entering.values() for p in paths)
            if admitted:
                self._active = includes
        try:
            yield admitted
        finally:
            if admitted:
                with self._changed:
                    self._active = None
                    self._changed.notify_all()

    @contextmanager
    def enter(self, paths: tuple[str, ...], error: type[Exception]) -> Iterator[None]:
        token = object()
        deadline = time.monotonic() + _WAIT_SECONDS
        while True:
            with self._changed:
                while self._active is not None and any(self._active(path) for path in paths):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise error(_RETRY)
                    self._changed.wait(remaining)
                # A known live scope never needs a network check. A writer
                # that restarted knows only the time of the previous request.
                resume = self._resume if self._active is None else None
                if resume is None:
                    self._entering[token] = paths
                    break
            if not resume(paths, max(0, deadline - time.monotonic())):
                raise error(_RETRY)
            with self._changed:
                if resume is self._resume and self._active is None:
                    self._entering[token] = paths
                    break
        try:
            yield
        finally:
            with self._changed:
                self._entering.pop(token)
