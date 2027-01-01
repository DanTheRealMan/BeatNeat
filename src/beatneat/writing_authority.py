"""Whether this program may still change files, asked at every file step (0.9.11).

Only one program writes to a library at a time. Its write guard (``db/writer_lease``) refuses
database writes once the role is given back, but a song's file is replaced between two of them: a
thread that was forgotten while the program closed could still replace a song which the next program
had already repaired.

So each time a program gets the role, there is one ``WritingAuthority``. The guard notes it on every
thread whose write it admits (``writes_with``). A file step runs inside ``changing_files``: it is
refused before it touches anything once that authority is closed, and one that runs already is
waited for before the role is given back.

A thread that never wrote through a guard is not asked: a script or a test without a writer lease.

A job on a thread of its own runs inside ``one_job`` (every job of the window does). From its first
change of a file on, the authority knows that a change runs until the job ends
(``changes_running``), also between two songs, where no file step runs.
"""

from __future__ import annotations

import functools
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

_THREAD = threading.local()


class _Job:
    """A job on a thread of its own, and the roles in which it has changed files."""

    __slots__ = ("authorities", "name")

    def __init__(self, name: str) -> None:
        self.name = name
        self.authorities: list[WritingAuthority] = []


class WritingAuthority:
    """One acquisition of the writer's role. It holds neither the lease nor the database."""

    def __init__(self, refusal: Callable[[], Exception]) -> None:
        self._refusal = refusal
        self._changed = threading.Condition()
        self._steps = 0
        self._jobs: list[_Job] = []
        self._closed = False
        self._given_back = False
        # Whether this program never writes again: its threads stay refused.
        self.for_good = False

    @property
    def given_back(self) -> bool:
        """Whether another program may write by now: a transaction that began before must not
        commit any more."""

        return self._given_back

    @given_back.setter
    def given_back(self, value: bool) -> None:
        self._given_back = value

    def close(self, wait_seconds: float = 0.0) -> bool:
        """Refuse every new file step, then wait for the running ones. False: one still runs.

        A step of the calling thread itself is not waited for, it could never end meanwhile.
        """

        own = 1 if getattr(_THREAD, "stepping", None) is self else 0
        with self._changed:
            self._closed = True
            return self._changed.wait_for(lambda: self._steps <= own, max(0.0, wait_seconds))

    def changes_running(self) -> tuple[str, ...]:
        """The jobs that change files in this role and have not ended yet, by name."""

        with self._changed:
            return tuple(job.name for job in self._jobs)

    def wait_for_changes(self, wait_seconds: float) -> bool:
        """Wait for those jobs, but not for the calling thread's own. False: one still runs."""

        own = getattr(_THREAD, "job", None)
        with self._changed:
            return self._changed.wait_for(
                lambda: all(job is own for job in self._jobs), max(0.0, wait_seconds)
            )

    def a_file_changes(self) -> None:
        """This thread's job writes the journal of a file change, or takes a file step."""

        job: _Job | None = getattr(_THREAD, "job", None)
        if job is not None and self not in job.authorities:
            job.authorities.append(self)
            with self._changed:
                self._jobs.append(job)

    def _job_ended(self, job: _Job) -> None:
        with self._changed:
            self._jobs.remove(job)
            self._changed.notify_all()

    def reopen(self) -> None:
        """The role was not given back after all: this program goes on writing."""

        with self._changed:
            self._closed = False
            self._given_back = False

    def refusal(self) -> Exception:
        return self._refusal()

    def _enter(self) -> bool:
        with self._changed:
            if self._closed:
                return False
            self._steps += 1
        self.a_file_changes()
        return True

    def _leave(self) -> None:
        with self._changed:
            self._steps -= 1
            self._changed.notify_all()


def this_job_changes_files() -> bool:
    """Whether the job on this thread has begun to change files. Before a hand-over it is waited
    for, so its next write is not a new change."""

    job: _Job | None = getattr(_THREAD, "job", None)
    return job is not None and bool(job.authorities)


def writes_with(authority: WritingAuthority | None) -> None:
    """This thread's writes, and the file steps between them, belong to ``authority`` from now on
    (None: to no writer's role, as in a script)."""

    _THREAD.authority = authority


@contextmanager
def one_job(name: str) -> Iterator[None]:
    """A job that has this thread for itself, so that its end is the end of its changes."""

    job, before = _Job(name), getattr(_THREAD, "job", None)
    _THREAD.job = job
    try:
        yield
    finally:
        _THREAD.job = before
        for authority in job.authorities:
            authority._job_ended(job)


@contextmanager
def changing_files() -> Iterator[None]:
    """A step that changes, moves or removes a file of the library. Steps inside a step belong to
    it, so one that has begun is never left half done by the end of the role."""

    authority: WritingAuthority | None = getattr(_THREAD, "authority", None)
    if authority is None or getattr(_THREAD, "stepping", None) is not None:
        yield
        return
    if not authority._enter():
        if not authority.for_good:
            # Said once: this thread's next write asks for the role again.
            _THREAD.authority = None
        raise authority.refusal()
    _THREAD.stepping = authority
    try:
        yield
    finally:
        _THREAD.stepping = None
        authority._leave()


def changes_files[**P, T](step: Callable[P, T]) -> Callable[P, T]:
    """``step`` as one step of ``changing_files``."""

    @functools.wraps(step)
    def run(*args: Any, **kwargs: Any) -> T:
        with changing_files():
            return step(*args, **kwargs)

    return run
