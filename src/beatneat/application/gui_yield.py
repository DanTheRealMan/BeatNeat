"""Background Python work leaves the interpreter lock to a busy GUI thread (0.8.34, part SB).

The desktop's GUI thread takes the GIL for every call Qt makes into Python: a table's paint
calls its model thousands of times, a layout pass calls each wrapping widget's
``heightForWidth``. While a worker thread runs Python, each of those calls first waits for the
lock. Measured on a production-size library (a paint making 2,800 calls into Python, 11 ms
alone): 41 ms beside the Review index build, 32 ms (up to 416 ms) beside the Review queue read,
which run for about 30 s each; Qt's longer layout passes stretched to seconds the same way.
``time.sleep(0)`` between rows (0.8.33) did not help: it releases the lock, but the worker
takes it back before the waiting GUI thread wakes.

The desktop marks its GUI thread busy while the event loop handles events and idle when the
loop is about to wait for the next one (``ui/gui_thread_priority.track_gui_activity``). A
background loop calls :func:`pause_for_gui` between small pieces of work (a row): once it has
worked for :data:`WORK_SLICE_SECONDS`, and while the GUI thread is busy, it waits (the lock is
free while it waits) until the GUI thread is idle again, at most :data:`MAX_PAUSE_SECONDS` at a
time, so a worker still advances while the GUI thread stays busy for long. It waits on an event
the GUI thread sets when it goes idle: a worker that woke every millisecond to look took the lock
from the busy GUI thread each time. When the window is idle the worker runs at full speed.

Outside the desktop application (tests, the automation servers) nothing is tracked and the call
returns at once. On the GUI thread itself it never pauses. 0.8.65: an automation server has no
window, but its requests wait for the lock in the same way: a thread in
:func:`giving_way_to_requests` pauses in the same call while one is being answered.

:func:`imports_pause_for_gui`: a background import of many modules (the desktop's early import
of the automation service) pauses the same way before each module it imports.
"""

from __future__ import annotations

import heapq
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from functools import wraps
from importlib.machinery import ModuleSpec
from operator import itemgetter
from time import monotonic
from types import ModuleType
from typing import Any, Final

# How long a worker works between two looks at the GUI thread, and the longest it waits at a
# time (a busy GUI thread slows a worker to about a ninth of its speed, never to a stop).
WORK_SLICE_SECONDS: Final = 0.003
MAX_PAUSE_SECONDS: Final = 0.025
# 0.8.68: how long a read that the opening of a page starts waits for the window to draw it.
MAX_DRAWING_SECONDS: Final = 0.25

# [tracking, busy, the GUI thread's ident]: plain list cells, read without a lock (a stale read
# only shifts one pause).
_STATE: list[object] = [False, False, None]
# Set while the GUI thread is idle (or nothing is tracked): what a pausing worker waits for.
_IDLE = threading.Event()
_IDLE.set()
_SLICE = threading.local()


def track(gui_thread_ident: int) -> None:
    """Start honouring the GUI thread's busy state (the desktop application only)."""

    _STATE[2] = gui_thread_ident
    _STATE[1] = False
    _IDLE.set()
    _STATE[0] = True


def stop_tracking() -> None:
    """Back to never pausing (the window closed; tests)."""

    _STATE[0] = False
    _STATE[1] = False
    _STATE[2] = None
    _IDLE.set()


def tracking() -> bool:
    return bool(_STATE[0])


def set_gui_busy(busy: bool) -> None:
    """The GUI thread's event loop started (True) or is about to wait for events (False)."""

    if busy == _STATE[1]:
        return
    _STATE[1] = busy
    if busy:
        _IDLE.clear()
    elif not _FOREGROUND:
        _IDLE.set()


# 0.8.36 (part RB, U-01): the threads reading what the user just asked for (the Library's page
# of a filter), during which the other background loops pause as for a busy GUI thread.
_FOREGROUND: set[int] = set()
_FOREGROUND_LOCK = threading.Lock()
_DESKTOP_TASKS = 0
_LAST_DESKTOP_ACTIVITY = float("-inf")


def note_desktop_activity() -> None:
    """Mark input or a newly shown result for cooperative maintenance."""
    global _LAST_DESKTOP_ACTIVITY
    with _FOREGROUND_LOCK:
        _LAST_DESKTOP_ACTIVITY = monotonic()


def desktop_quiet_for(seconds: float) -> bool:
    """Whether the desktop has been quiet long enough for disposable maintenance."""
    with _FOREGROUND_LOCK:
        return (
            not _FOREGROUND
            and not _DESKTOP_TASKS
            and monotonic() - _LAST_DESKTOP_ACTIVITY >= seconds
        )


@contextmanager
def desktop_task() -> Iterator[None]:
    """Give a desktop worker priority over disposable maintenance."""
    global _DESKTOP_TASKS, _LAST_DESKTOP_ACTIVITY
    with _FOREGROUND_LOCK:
        _DESKTOP_TASKS += 1
    try:
        yield
    finally:
        with _FOREGROUND_LOCK:
            _DESKTOP_TASKS -= 1
            _LAST_DESKTOP_ACTIVITY = monotonic()


@contextmanager
def foreground_read() -> Iterator[None]:
    """While this thread reads in the block, background loops that call :func:`pause_for_gui`
    pause as they do for a busy GUI thread (the desktop application only; 0.8.36, part RB).

    A filter's page read beside the Albums index build and the Review queue read took 17 s at
    300,000 tracks (0.7 s alone): its rows were fetched a few at a time between theirs."""

    global _LAST_DESKTOP_ACTIVITY
    ident = threading.get_ident()
    with _FOREGROUND_LOCK:
        _FOREGROUND.add(ident)
        if _STATE[0]:
            _IDLE.clear()
    try:
        yield
    finally:
        with _FOREGROUND_LOCK:
            _FOREGROUND.discard(ident)
            _LAST_DESKTOP_ACTIVITY = monotonic()
            if not _FOREGROUND and not (_STATE[0] and _STATE[1]):
                _IDLE.set()


# 0.8.65: how long a server's background thread waits at a time, and altogether in one block.
REQUEST_PAUSE_SECONDS: Final = 0.002
MAX_GIVING_WAY_SECONDS: Final = 0.25
# It gives way to a request that began less than this long ago: a long one is nobody's wait.
NEW_REQUEST_SECONDS: Final = 0.25
# The threads in :func:`giving_way_to_requests`: empty almost always, so a loop in a server pays
# one look at a set.
_GIVING_WAY: set[int] = set()


@contextmanager
def giving_way_to_requests(answering: Callable[[], bool]) -> Iterator[None]:
    """While this thread works in the block, :func:`pause_for_gui` waits while ``answering()``
    says that a request is being answered (the automation servers; 0.8.65).

    A request makes a few dozen short statements and takes the interpreter lock back after each:
    beside a thread that runs Python throughout, it ended when that thread did. The index of
    Review in a browser (0.3 s at 3,000 tracks) held the next answer for 0.2 s that way. The
    thread waits for at most :data:`MAX_GIVING_WAY_SECONDS` altogether, so requests one after the
    other delay it by that much and no more."""

    ident = threading.get_ident()
    _SLICE.requests = [answering, MAX_GIVING_WAY_SECONDS]
    _SLICE.started = time.perf_counter()
    _GIVING_WAY.add(ident)
    try:
        yield
    finally:
        _GIVING_WAY.discard(ident)
        _SLICE.requests = None
        _SLICE.started = None


def _give_way_to_requests() -> None:
    giving = getattr(_SLICE, "requests", None)
    if giving is None:
        return
    now = time.perf_counter()
    if now - _SLICE.started < WORK_SLICE_SECONDS:
        return
    answering, left = giving
    while left > 0.0 and answering():
        time.sleep(REQUEST_PAUSE_SECONDS)
        waited, now = time.perf_counter() - now, time.perf_counter()
        left -= waited
    giving[1] = left
    _SLICE.started = time.perf_counter()


def gui_busy() -> bool:
    return bool(_STATE[0]) and bool(_STATE[1])


def pause_for_gui() -> None:
    """Sleep while the GUI thread is busy, once per :data:`WORK_SLICE_SECONDS` of work (see the
    module). Cheap enough to call for every row of a loop."""

    if not _STATE[0]:
        if _GIVING_WAY:
            _give_way_to_requests()
        return
    now = time.perf_counter()
    started = getattr(_SLICE, "started", None)
    if started is None:
        _SLICE.started = now
        return
    if now - started < WORK_SLICE_SECONDS:
        return
    ident = threading.get_ident()
    # 0.8.37 (part SC, U-01): the GUI thread itself never pauses, a foreground read running or
    # not. It paused for one (0.8.36): a loop on the GUI thread (the Review queue's display)
    # waited 25 ms a turn while a Library page was read, and the window stood still for up to
    # 1.2 s at 300,000 tracks after a write.
    if ident == _STATE[2]:
        _SLICE.started = time.perf_counter()
        return
    if _STATE[1] or (_FOREGROUND and ident not in _FOREGROUND):
        _IDLE.wait(MAX_PAUSE_SECONDS)
    _SLICE.started = time.perf_counter()


def giving_way[T](rows: Iterable[T]) -> Iterator[T]:
    """``rows``, with :func:`pause_for_gui` before each one."""

    for row in rows:
        pause_for_gui()
        yield row


def wait_for_drawing() -> None:
    """Before a background read that the opening of a page starts, and that the page does not
    wait for: let the window draw the page first, at most :data:`MAX_DRAWING_SECONDS` (0.8.68).

    :func:`pause_for_gui` works a slice before its first pause, so such a read began at the very
    moment the window drew: Activity opened again was drawn in 35 ms instead of 15, beside the
    read of its folded journal. Returns at once outside the desktop application, on the GUI
    thread, and when the window is idle."""

    ident = threading.get_ident()
    if not _STATE[0] or ident == _STATE[2]:
        return
    if _STATE[1] or (_FOREGROUND and ident not in _FOREGROUND):
        _IDLE.wait(MAX_DRAWING_SECONDS)
    _SLICE.started = time.perf_counter()


_SQL_READS = threading.local()


@contextmanager
def sql_functions_pause() -> Iterator[None]:
    """While this thread reads in the block, the application's SQL functions that SQLite calls
    row by row (``mp3_cleaner_document``, which decodes a compressed document) pause for a busy
    GUI thread as a loop does (0.8.35, part QB).

    A query that decodes every row of a journal (a WHERE on a compressed payload's JSON: 290,000
    rows on production) calls back into Python for each row and takes the interpreter lock back
    each time, all inside one ``execute``, where no loop of ours can pause: the window waited up
    to 0.16 s. Only read-only readers use this; a write never waits in a SQL function."""

    previous = getattr(_SQL_READS, "active", False)
    _SQL_READS.active = True
    try:
        yield
    finally:
        _SQL_READS.active = previous


def pausing_sql_reads[**P, R](function: Callable[P, R]) -> Callable[P, R]:
    """A read-only reader runs under :func:`sql_functions_pause` (0.8.35, part QB)."""

    @wraps(function)
    def reader(*args: P.args, **kwargs: P.kwargs) -> R:
        with sql_functions_pause():
            return function(*args, **kwargs)

    return reader


def pause_in_sql_function() -> None:
    """:func:`pause_for_gui` inside a SQL function, on a thread in :func:`sql_functions_pause`."""

    if _STATE[0] and getattr(_SQL_READS, "active", False):
        pause_for_gui()


# How many items one ``sorted`` call of :func:`sort_pausing` sorts at a time (about 2 ms).
SORT_RUN_ITEMS: Final = 4_096


def sort_pausing[T](items: list[T], key: Callable[[T], Any] | None = None) -> None:
    """``items.sort(key=key)``, pausing for a busy GUI thread throughout (0.8.35, part QB).

    ``list.sort`` never pauses: a Python key runs for every item, and the comparisons run in C
    holding the interpreter lock (sorting 175,000 ids or 100,000 paths by their text: 0.1-0.25 s
    at a time). The keys are worked out with a pause each, runs of :data:`SORT_RUN_ITEMS` are
    sorted in turn, and the runs are merged item by item with a pause each. Stable, as
    ``list.sort``: equal keys keep their order.

    0.8.64: the keyed copies are freed with pauses too (:func:`release_pausing`). Freed when
    this function returned, the keys of a whole library (188,753 paths) held the lock for 47 ms."""

    keyed: list[tuple[Any, T]] = []
    for item in items:
        pause_for_gui()
        keyed.append((item if key is None else key(item), item))
    first = itemgetter(0)
    runs: list[list[tuple[Any, T]]] = []
    for start in range(0, len(keyed), SORT_RUN_ITEMS):
        pause_for_gui()
        runs.append(sorted(keyed[start : start + SORT_RUN_ITEMS], key=first))
    merged: list[T] = []
    for _key, item in heapq.merge(*runs, key=first):
        pause_for_gui()
        merged.append(item)
    items[:] = merged
    release_pausing(*runs, keyed)


# How many items :func:`release_pausing` frees between two pauses (well under a millisecond).
RELEASE_RUN_ITEMS: Final = 1_024


def release_pausing(*containers: dict[Any, Any] | list[Any]) -> None:
    """Empty these dicts and lists :data:`RELEASE_RUN_ITEMS` items at a time, pausing for a busy
    GUI thread between runs (0.8.64).

    A large temporary freed when its function returns is freed in one stretch of C that holds
    the interpreter lock: the indexes Compare copies builds of a whole library (188,753 files on
    the synthetic library) took 129-171 ms to free, the window waiting throughout. Emptied first,
    a run at a time, the same objects are freed with the window answered between runs. Objects
    still referenced elsewhere are kept, as with any ``del``."""

    for container in containers:
        if isinstance(container, dict):
            pop = container.popitem
            while container:
                for _ in range(min(RELEASE_RUN_ITEMS, len(container))):
                    pop()
                pause_for_gui()
        else:
            while container:
                del container[-RELEASE_RUN_ITEMS:]
                pause_for_gui()


class _PausingFinder:
    """A meta path entry that finds nothing: before each module a registered thread imports,
    it pauses for a busy GUI thread (``pause_for_gui``); the next finders import the module."""

    def __init__(self) -> None:
        self.threads: set[int] = set()

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None,
        target: ModuleType | None = None,
    ) -> ModuleSpec | None:
        if threading.get_ident() in self.threads:
            pause_for_gui()
        return None


_FINDER = _PausingFinder()
_FINDER_LOCK = threading.Lock()


@contextmanager
def imports_pause_for_gui() -> Iterator[None]:
    """0.8.34 (part SB): while this thread imports in the block, it pauses before each module
    for a busy GUI thread (the early import of the automation service, some 300 modules, ran
    beside the window's first seconds)."""

    ident = threading.get_ident()
    with _FINDER_LOCK:
        _FINDER.threads.add(ident)
        if _FINDER not in sys.meta_path:
            sys.meta_path.insert(0, _FINDER)
    try:
        yield
    finally:
        with _FINDER_LOCK:
            _FINDER.threads.discard(ident)
            if not _FINDER.threads and _FINDER in sys.meta_path:
                sys.meta_path.remove(_FINDER)


__all__ = [
    "MAX_DRAWING_SECONDS",
    "MAX_GIVING_WAY_SECONDS",
    "MAX_PAUSE_SECONDS",
    "NEW_REQUEST_SECONDS",
    "RELEASE_RUN_ITEMS",
    "SORT_RUN_ITEMS",
    "WORK_SLICE_SECONDS",
    "giving_way_to_requests",
    "gui_busy",
    "imports_pause_for_gui",
    "pause_for_gui",
    "pause_in_sql_function",
    "pausing_sql_reads",
    "release_pausing",
    "set_gui_busy",
    "sort_pausing",
    "sql_functions_pause",
    "stop_tracking",
    "track",
    "tracking",
    "wait_for_drawing",
]
