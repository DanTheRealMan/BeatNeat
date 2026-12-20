"""Distinguish missing evidence on an answering drive from a drive we cannot read.

A recovery runs on a worker (the start, or Try again now). It gives each drive up to
``START_SECONDS`` to answer, once per run: a sleeping disk or a share takes a moment. It looks
once more before it gives a change up for good (``before_judgement``).

A write that is about to start looks for ``WRITE_SECONDS`` only. It remembers a drive that did not
answer for half a minute, so that a batch does not ask a dead share before every song.

A library that another program keeps locked is a reason to wait too, like a file in use.
"""

from __future__ import annotations

import errno
import json
import os
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from beatneat.application import volume_reachability
from beatneat.db.engine import SessionFactory
from beatneat.db.operation_run_repository import is_busy
from beatneat.db.pending_file_recovery import defer_recovery
from beatneat.logging import diagnostic_event

START_SECONDS: Final = 5.0
WRITE_SECONDS: Final = 0.1

# One recovery at a time: the start, Try again now, and the look before another write.
settling: Final = threading.RLock()
# The Renames this process is writing. Any other open Rename was interrupted.
_running: set[str] = set()


@contextmanager
def running(operation_id: str) -> Iterator[None]:
    _running.add(operation_id)
    try:
        yield
    finally:
        _running.discard(operation_id)


_stopping = threading.Event()


def ask_to_stop() -> None:
    """The window closes: stop before the next song. What is left stays waiting."""
    _stopping.set()


def allow_again() -> None:
    _stopping.clear()


def stop_if_asked() -> None:
    if _stopping.is_set():
        raise RecoveryUnavailable


def is_running(operation_id: str) -> bool:
    return operation_id in _running


class RecoveryUnavailable(Exception):
    """A read failed without establishing what the file contains."""


@dataclass(slots=True)
class RecoveryRun:
    """What one recovery run has seen: each drive's answer, and whether the library was busy."""

    answers: dict[str, bool] = field(default_factory=dict)
    library_busy: bool = False

    @property
    def drive_away(self) -> bool:
        return not all(self.answers.values())


_run: ContextVar[RecoveryRun | None] = ContextVar("recovery_run", default=None)


@contextmanager
def recovery_run() -> Iterator[RecoveryRun]:
    """Ask each drive once in this run. A run inside another one shares its answers."""
    current = _run.get()
    if current is not None:
        yield current
        return
    current = RecoveryRun()
    token = _run.set(current)
    try:
        yield current
    finally:
        _run.reset(token)


def unavailable(error: BaseException) -> bool:
    """Preserve transient filesystem failures even when a reader wraps the original error."""
    seen: set[int] = set()
    while id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, (RecoveryUnavailable, PermissionError, TimeoutError, ConnectionError)):
            return True
        if is_busy(error):
            if (run := _run.get()) is not None:
                run.library_busy = True
            return True
        if isinstance(error, OSError):
            if getattr(error, "winerror", None) in {
                5,
                21,
                32,
                33,
                53,
                54,
                55,
                59,
                64,
                65,
                67,
                121,
                995,
                1117,
                1167,
                1203,
                1222,
                1231,
                1232,
                1236,
                2250,
            }:
                return True
            if error.errno in {
                errno.EIO,
                errno.EBUSY,
                errno.EAGAIN,
                errno.ENXIO,
                errno.ENODEV,
                errno.EACCES,
                errno.EPERM,
                errno.ETIMEDOUT,
                errno.ENETDOWN,
                errno.ENETUNREACH,
                errno.ENETRESET,
                errno.ECONNABORTED,
                errno.ECONNRESET,
                errno.ENOTCONN,
                errno.EHOSTUNREACH,
                errno.ESTALE,
            }:
                return True
        cause = error.__cause__ or error.__context__
        if cause is None:
            break
        error = cause
    return False


@dataclass(frozen=True, slots=True)
class _Checked:
    paths: tuple[Path, ...]
    folders: tuple[Path, ...]
    deadline: float | None


_observing: ContextVar[_Checked | None] = ContextVar("recovering_file", default=None)


@contextmanager
def checking_files(
    paths: Iterable[Path] = (),
    *,
    folders: Iterable[Path] = (),
    deadline: float | None = None,
) -> Iterator[None]:
    """Only convert read failures while classifying an interrupted operation."""
    token = _observing.set(_Checked(tuple(paths), tuple(folders), deadline))
    try:
        yield
    finally:
        _observing.reset(token)


def check_read(error: BaseException) -> None:
    if _observing.get() is not None and unavailable(error):
        raise RecoveryUnavailable from error


def before_judgement() -> None:
    """Look at the drives once more before a change is recorded as needing a person.

    Windows reports a share that just went away as a missing file. Without this look such a file
    counts as gone, and the change is never tried again.
    """
    checked = _observing.get()
    if checked is not None and not accessible(
        checked.paths, folders=checked.folders, deadline=checked.deadline, again=True
    ):
        raise RecoveryUnavailable


def _answers(root: Path, deadline: float | None, again: bool) -> bool:
    if deadline is not None:
        if volume_reachability.was_away(root):
            return False
        timeout = min(WRITE_SECONDS, deadline - time.monotonic())
        if timeout <= 0:
            return False
        answer = volume_reachability.volume_answers(root, timeout=timeout, refusal=True)
        volume_reachability.remember_away(root, away=not answer)
        return answer
    run, key = _run.get(), os.path.normcase(str(root))
    if run is not None:
        known = run.answers.get(key)
        if known is False or (known and not again):
            return known
    answer = volume_reachability.volume_answers(root, timeout=START_SECONDS, refusal=True)
    if answer:
        volume_reachability.remember_away(root, away=False)
    if run is not None:
        run.answers[key] = answer
    return answer


def accessible(
    paths: Iterable[Path],
    *,
    folders: Iterable[Path] = (),
    deadline: float | None = None,
    again: bool = False,
) -> bool:
    """Whether every drive answers. Only a bounded read-only probe runs outside this thread.

    ``deadline`` belongs to a write that is about to start. ``again`` looks at a drive that has
    answered in this run, too. A drive that refuses to be listed is there. Whether the program may
    use a file is decided at that file, and a refusal there still waits.
    """
    roots = volume_reachability.volume_roots(paths)
    return all(_answers(root, deadline, again) for root in dict.fromkeys([*roots, *folders]))


def drives_answer(*documents: object, folders: Iterable[Path] = (), again: bool = False) -> bool:
    """Whether every drive a journal entry names and each required folder answer.

    For the changes without a waiting list of their own (removals, conversions, companion files,
    NFO files and artist images). Their recovery leaves an entry open while a drive is away.
    """
    found: dict[str, Path] = {}

    def walk(value: object) -> None:
        if isinstance(value, Mapping):
            for child in value.values():
                walk(child)
        elif isinstance(value, list | tuple):
            for child in value:
                walk(child)
        elif isinstance(value, Path):
            found.setdefault(str(value), value)
        elif isinstance(value, str) and "\0" not in value:
            if value.startswith(("{", "[")):
                with suppress(ValueError):
                    walk(json.loads(value))
            elif len(value) <= 32_768 and Path(value).is_absolute():
                found.setdefault(value, Path(value))

    walk(documents)
    return accessible(found.values(), folders=folders, again=again)


def defer(
    factory: SessionFactory, family: str, operation_id: str, sequence: int, paths: Iterable[Path]
) -> None:
    """Keep the operation waiting. If the library is locked, the next start finds it open."""
    try:
        defer_recovery(
            factory, family, operation_id, sequence, volume_reachability.volume_roots(paths)
        )
    except Exception as error:
        if not is_busy(error):
            raise
        diagnostic_event("recovery_wait_not_recorded", family=family, operation_id=operation_id)
