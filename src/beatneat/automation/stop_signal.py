"""The stop signal of ``docker stop``, systemd and ``kill`` runs a server's closing steps (0.9.11).

Without this module SIGTERM ends the process where it is. uvicorn catches it and ends its requests,
but then it sends the signal to its own process again, so nothing of BeatNeat ran after it: the
writer's role stayed behind, and a new container could only read until the role had run out.

Two parts: ``ends_in_time`` from before a server takes the role until it has given it back, and
inside it ``ends_on_stop_signal`` while the server answers.

Linux and macOS only. Windows ends a program in other ways, which the servers know already.
"""

from __future__ import annotations

import signal
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from beatneat.automation.end_writing import (
    POLL_SECONDS,
    SIGNAL_WAIT_SECONDS,
    ask_recovery_to_stop,
    begin_to_end,
    end_with_the_role,
)

_SENT_HERE = sys.platform != "win32"


def _comes_here() -> bool:
    return _SENT_HERE and threading.current_thread() is threading.main_thread()


class _Answer:
    """The first SIGTERM starts ``end`` on a thread of its own: the signal can come in the middle
    of anything, also while the main thread holds a lock."""

    def __init__(self, end: Callable[[], object]) -> None:
        self._end = end
        self.asked = False

    def __call__(self, *_signal: object) -> None:
        if not self.asked:
            self.asked = True
            threading.Thread(target=self._end, name="beatneat-stop-signal").start()


@contextmanager
def _answered_once(end: Callable[[], object]) -> Iterator[_Answer]:
    answer = _Answer(end)
    before = signal.signal(signal.SIGTERM, answer)
    try:
        yield answer
    finally:
        signal.signal(signal.SIGTERM, before)


@contextmanager
def ends_in_time(service: Any) -> Iterator[Callable[[], bool]]:
    """While a server starts or closes: SIGTERM asks what it does to stop, and the process ends
    with the role in its name if that takes too long. Yields whether the signal came, which the
    start asks before it answers requests."""

    if not _comes_here():
        yield lambda: False
        return
    closed = threading.Event()

    def end() -> None:
        deadline = time.monotonic() + SIGNAL_WAIT_SECONDS
        while (left := deadline - time.monotonic()) > 0:
            begin_to_end(service, left)
            ask_recovery_to_stop(service)
            if closed.wait(POLL_SECONDS):
                return
        end_with_the_role()

    with _answered_once(end) as answer:
        try:
            yield lambda: answer.asked
        finally:
            closed.set()


@contextmanager
def ends_on_stop_signal(end: Callable[[], object]) -> Iterator[None]:
    """While a server answers here, the first SIGTERM starts ``end``."""

    if not _comes_here():
        yield
        return
    import uvicorn

    server_class: Any = uvicorn.Server
    uvicorn_stops = server_class.handle_exit
    with _answered_once(end) as answer:

        def ask_and_stop(server: Any, number: int, frame: Any) -> None:
            # uvicorn's own handler replaces ours while it serves; ours gets the signal it sends
            # again.
            if number == signal.SIGTERM:
                answer()
                left = int(SIGNAL_WAIT_SECONDS) - 1
                server.config.timeout_graceful_shutdown = min(
                    left, server.config.timeout_graceful_shutdown or left
                )
            uvicorn_stops(server, number, frame)

        server_class.handle_exit = ask_and_stop
        try:
            yield
        finally:
            server_class.handle_exit = uvicorn_stops
