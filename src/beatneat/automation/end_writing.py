"""How a background server ends its writing before it gives the role back (0.9.11).

A server that closes (``automation api``, ``automation mcp``, a drained one, one whose installation
changed) used to give the role back first. The next program took it, repaired the change that was
half done and closed its batch, while the closing server still wrote the next song.

Now, in this order:

1. new changes are refused (``WriterReadiness.refuse_new_writes``);
2. the running ones are asked to stop where a Pause or a drain stops them: after a whole song, so
   that each finished song has its Undo and the batch says how far it came;
3. they are waited for, at most ``CLOSE_WAIT_SECONDS``, or ``SIGNAL_WAIT_SECONDS`` after a stop
   signal (``automation/stop_signal``), all steps together;
4. the caller closes the service, whose last notes are still written with the role;
5. only then the caller gives the role back (``WriterLease.stop``).

A change that does not end in time keeps the role: the process ends with the role in its name
(``end_with_the_role``), and the next program repairs the change as after a crash.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any, Final

from beatneat.process_alive import end_process_now

# One song's copy, check, replacement and record take well under a second on a local drive and a
# few seconds on a slow share (measured for 0.9.11), and a batch stops after the song it is at.
CLOSE_WAIT_SECONDS: Final = 20.0
# Docker kills a container ten seconds after its stop signal. The other closing steps need part of
# that time.
SIGNAL_WAIT_SECONDS: Final = 8.0
POLL_SECONDS: Final = 0.05


def _stderr(message: str) -> None:
    with suppress(OSError, ValueError):  # the app that read it can be gone already
        print(message, file=sys.stderr, flush=True)


def writes_running(service: Any) -> tuple[str, ...]:
    """What still writes in this server, by operation (interrupted work being repaired too)."""

    activity, readiness = (
        getattr(service, name, None) for name in ("activity", "writer_readiness")
    )
    writing = getattr(activity, "writing_operations", None)
    names: list[str] = list(writing()) if callable(writing) else []
    if bool(getattr(readiness, "recovering", False)):
        names.append("the repair of interrupted work")
    return tuple(dict.fromkeys(names))


def begin_to_end(
    service: Any,
    wait_seconds: float = CLOSE_WAIT_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> float:
    """Take no more changes and ask the running ones to stop. The moment until which this server
    waits for them: the first call sets it, for every later step."""

    readiness = getattr(service, "writer_readiness", None)
    refuse = getattr(readiness, "refuse_new_writes", None)
    deadline = clock() + max(0.0, wait_seconds)
    if callable(refuse):
        deadline = float(refuse(deadline))
    if writes_running(service):
        _ask_runs_to_stop(service)
    return deadline


def time_left(service: Any) -> float:
    """How long the last step, giving the role back, may still wait for a file step."""

    ends_by = getattr(getattr(service, "writer_readiness", None), "ends_by", None)
    left = CLOSE_WAIT_SECONDS if ends_by is None else ends_by - time.monotonic()
    return max(0.0, left)


def finish_writes(
    service: Any,
    *,
    label: str,
    wait_seconds: float = CLOSE_WAIT_SECONDS,
    report: Callable[[str], None] = _stderr,
    clock: Callable[[], float] = time.monotonic,
) -> bool:
    """Take no more changes, ask the running ones to stop and wait for them (see the module).

    False: one still runs, so the role must not be given back. Nothing is waited for when nothing
    writes: reads end with the process, as before."""

    began = clock()
    deadline = begin_to_end(service, wait_seconds, clock)
    running = writes_running(service)
    if not running:
        return True
    report(f"{label}: closing once {', '.join(running)} has reached a safe point")
    while running:
        ask_recovery_to_stop(service)
        left = deadline - clock()
        if left <= 0:
            report(
                f"{label}: {', '.join(running)} did not stop in time ({clock() - began:.0f} s). "
                "This server ends without giving writing back; the next program that writes "
                "repairs what is half done."
            )
            return False
        wait = getattr(getattr(service, "activity", None), "wait_for_change", None)
        if callable(wait):
            wait(min(left, POLL_SECONDS))
        else:
            time.sleep(min(left, POLL_SECONDS))
        running = writes_running(service)
    return True


def _ask_runs_to_stop(service: Any) -> None:
    pause = getattr(getattr(service, "operation_runs", None), "pause_live_runs", None)
    if callable(pause):
        pause()


def ask_recovery_to_stop(service: Any) -> None:
    """Asked at each look: a recovery that only now begins forgets an earlier request."""

    if bool(getattr(getattr(service, "writer_readiness", None), "recovering", False)):
        from beatneat.application import recovery_availability

        recovery_availability.ask_to_stop()


def end_with_the_role(exit_code: int = 0) -> None:
    """End this process now, while a change still runs, with the writer's role in its name."""

    for stream in (sys.stdout, sys.stderr):
        with suppress(Exception):
            if stream is not None:
                stream.flush()
    end_process_now(exit_code)
