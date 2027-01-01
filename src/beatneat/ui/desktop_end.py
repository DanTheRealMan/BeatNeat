"""How the window ends its writing before it gives the role back (0.9.11).

Closing used to give the role back while a change of this window could still run: one on a thread
that outlived the close, or a run that did not reach its safe point within five seconds. The next
program then repaired the song that was half done and closed its batch, while this one still wrote.

Now closing asks every change to stop where a Pause stops it (``ui/close_policy``), says which one
it waits for, and waits up to ``CLOSE_WAIT_SECONDS`` in all. The role goes back only when none runs
any more (``end_window_writing``). If one still runs, the role is kept: the process ends with it in
its name (``ui/app.end_desktop_process``), and the next program repairs the change as after a crash.

What counts as a running change: an operation of the window's own services that writes, and a job on
a thread of its own from its first change of a file until it ends (``writing_authority.one_job``).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any, Final, Protocol

from beatneat.application.run_names import run_kind
from beatneat.automation.end_writing import CLOSE_WAIT_SECONDS
from beatneat.logging import diagnostic_event

if TYPE_CHECKING:
    from beatneat.automation.runs import OperationRunManager
    from beatneat.ui.desktop_writer import DesktopWriter
    from beatneat.ui.main_window import MainWindow

_LOOK_SECONDS: Final = 0.05
# Set on the window once its close waits for changes: the end of the program waits no longer.
_DEADLINE: Final = "_changes_end_by"
_KEPT: list[int] = []


class ChangesHere(Protocol):
    """What ``DesktopWriter`` says of this window's jobs that change files."""

    def changes_running(self) -> tuple[str, ...]: ...


def changes_running(
    managers: Iterable[OperationRunManager], writer: ChangesHere | None
) -> tuple[str, ...]:
    """The operations that write here now, then the jobs that change files (internal names)."""

    runs = [name for manager in managers for name in manager.writes_in_flight()]
    return (*runs, *(() if writer is None else writer.changes_running()))


def wait_for_changes(
    managers: Iterable[OperationRunManager],
    writer: ChangesHere | None,
    *,
    deadline: float,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[str, ...]:
    """Wait until nothing changes the library from here; what still runs at ``deadline``."""

    held = tuple(managers)
    while running := changes_running(held, writer):
        left = deadline - clock()
        if left <= 0:
            break
        sleep(min(left, _LOOK_SECONDS))
    return running


def waiting_words(
    window: MainWindow,
    managers: Iterable[OperationRunManager],
    writer: ChangesHere | None,
) -> str:
    """What the close waits for, as a person knows it ("" when no change runs). GUI thread."""

    from beatneat.ui import messages_pages as words
    from beatneat.ui.activity_jobs import job_name
    from beatneat.ui.home_running import run_label

    names = [
        run_label(run_kind(operation).name)
        for manager in managers
        for operation in manager.writes_in_flight()
    ]
    if writer is not None and writer.changes_running():
        names.extend(
            job_name(job.label)
            for job in (*window.controller_jobs(), *window.tool_jobs())
            if job.label and job.controls.writes_files and job.active()
        )
        # A run that a page waits for changes its files on that page's thread: one change.
        names = names or [words.CLOSE_CHANGE()]
    return ", ".join(dict.fromkeys(names))


def begin_waiting(window: Any) -> float:
    """The moment until which this close waits, set once for all its steps."""

    deadline = window.__dict__.setdefault(_DEADLINE, time.monotonic() + CLOSE_WAIT_SECONDS)
    return float(deadline)


def end_window_writing(
    window: Any, writer: DesktopWriter, *, after_release: Callable[[], None] | None = None
) -> bool:
    """After the event loop: end this window's changes, then give the role back.

    A close has waited already. This is the second look, and the only one on a way out without a
    close event (the end of a Windows session, a stopped event loop). False: the role is kept, and
    ``end_desktop_process`` ends the process with it.
    """

    find = getattr(window, "local_run_managers", None)
    managers = find().managers() if callable(find) else ()
    deadline = begin_waiting(window) if hasattr(window, "__dict__") else time.monotonic()
    if changes_running(managers, writer):
        for manager in managers:
            manager.pause_live_runs()
    running = wait_for_changes(managers, writer, deadline=deadline)
    given_back = writer.stop(after_release=after_release, release=not running)
    if not given_back and not running:
        # Its own check for interrupted work, which stops after the song it is at.
        given_back = writer.wait_until_stopped(deadline - time.monotonic())
    if not given_back:
        writer.keep_the_role()
        _KEPT.append(1)
        diagnostic_event(
            "desktop_ends_with_the_writer_role", running=", ".join(running) or "recovery"
        )
    return given_back


def role_kept() -> bool:
    """Whether this process must end now, because a change of it still runs with the role."""

    return bool(_KEPT)


__all__ = [
    "begin_waiting",
    "changes_running",
    "end_window_writing",
    "role_kept",
    "wait_for_changes",
    "waiting_words",
]
