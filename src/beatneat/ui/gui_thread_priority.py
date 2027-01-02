"""Schedule desktop garbage collection around interactive work.

A collection of the oldest generation walks every tracked object and holds the GIL while it does:
on a production-size library (81,000 Review proposals) the desktop's full collections took
0.8-1.9 s each, on whatever thread allocated last, and stopped the GUI thread with them; reading
the Review queue made six of them in a row. In the desktop application only
(:func:`freeze_start_up_objects`, called by ``launch_app``):

* the start-up's objects are frozen (``gc.freeze``): later collections never walk them;
* a worker building a large result, such as the Review queue, pauses automatic full collections
  during the build (:func:`full_collections_paused`). Young collections still free short-lived
  reference cycles. The worker asks for another young collection when it finishes
  (:func:`long_lived_build`).

From its start to its end the application collects from one place only, a timer of the event loop
(:func:`collections_in_the_event_loop`, :class:`_IdleCollection`). The oldest generation is
collected after a quiet interval, when no long-lived build is active. Objects allocated after
start-up stay eligible for collection, including obsolete reference cycles.

0.9.10: the young generations wait for that timer too. An automatic collection starts wherever
Python code runs: in an event filter while Qt delivers an event, or on a worker thread. If it
found a window or table there that nobody held any more, it deleted the widget in the middle of its
own event, or off the GUI thread, and the program ended. In the timer's own event no other widget
has its turn.
``gc.get_freeze_count`` is never asked: it walks every frozen object while holding the GIL
(3.5-7 s stalls when it was). Desktop windows opened directly share a temporary collector
without freezing anything. The GIL's hand-over itself is ``launch_app``'s (a 1 ms switch
interval with a 1 ms timer resolution).

0.9.13: what a person does is seen on the windows, no longer on the whole application. There the
filter got every event of every widget: opening a page styles, lays out and paints its parts with
thousands of them, and each one went through Python and waited for the GIL while workers read.
"""

from __future__ import annotations

import gc
import threading
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from time import monotonic
from typing import Final, cast

import shiboken6
from PySide6.QtCore import (
    QAbstractEventDispatcher,
    QCoreApplication,
    QEvent,
    QObject,
    QThread,
    QTimer,
)
from PySide6.QtGui import QGuiApplication, QWindow
from PySide6.QtWidgets import QApplication

from beatneat.application import gui_yield, interpreter_lock

# Whether the desktop launcher has enabled collection scheduling.
_TUNED = [False]


def freeze_start_up_objects() -> None:
    """Leave the objects the start-up made out of every later cyclic garbage collection, and let
    large builds pause the full ones (the servers freeze alone:
    ``application/interpreter_lock.freeze_start_up_objects``).

    A collection of the oldest generation walks every tracked object and holds the GIL while it
    does: on a production-size library the desktop's collections took 0.8-1.9 s each, on
    whatever thread allocated last, and stopped the GUI thread with them. The modules, classes,
    widgets' wrappers and caches the start-up made live as long as the window. Called by the
    desktop application only."""

    _TUNED[0] = True
    interpreter_lock.freeze_start_up_objects()


# The oldest generation's threshold while full collections are paused: never reached.
_FULL_COLLECTIONS_PAUSED = 1_000_000_000

_PAUSE_LOCK = threading.RLock()
# Active pause scopes and the thresholds before the first scope.
_FULL_PAUSES: list[object] = [0, None]
_LAST_BUILD_END = 0.0


@contextmanager
def full_collections_paused(*, large_selection: bool = False) -> Iterator[None]:
    """No automatic full collection while a worker builds a large set of long-lived objects;
    young collections still run and free short-lived reference cycles as usual.

    Each time the survivors grew by a quarter the collector walked the whole heap, holding the
    GIL: six collections of 0.5-1.2 s during one production read of the Review queue. The
    oldest generation's threshold is raised for the read and restored after it."""

    global _LAST_BUILD_END

    if not _TUNED[0] and not _COLLECTOR and not large_selection:
        yield
        return
    with _PAUSE_LOCK:
        if _FULL_PAUSES[0] == 0:
            thresholds = gc.get_threshold()
            _FULL_PAUSES[1] = thresholds
            gc.set_threshold(thresholds[0], thresholds[1], _FULL_COLLECTIONS_PAUSED)
        _FULL_PAUSES[0] = cast(int, _FULL_PAUSES[0]) + 1
    try:
        yield
    finally:
        with _PAUSE_LOCK:
            _FULL_PAUSES[0] = cast(int, _FULL_PAUSES[0]) - 1
            if _FULL_PAUSES[0] == 0 and _FULL_PAUSES[1] is not None:
                gc.set_threshold(*cast(tuple[int, int, int], _FULL_PAUSES[1]))
            _LAST_BUILD_END = monotonic()


@contextmanager
def long_lived_build() -> Iterator[None]:
    """Pause full collections during a large build, then collect the young generations.

    0.8.35 (part QB): the artist-name audit's model (144,000 library rows, 224,000 alias names
    and 9,000 identities on production, kept ten minutes) made full collections of 55-174 ms
    each on its worker, holding the interpreter lock while the window waited (a paint of 20 ms
    took 442 ms). Nothing changes outside the desktop application."""

    with full_collections_paused():
        try:
            yield
        finally:
            if _COLLECTOR:
                _COLLECTOR[-1].collect_young_soon()
            elif _TUNED[0]:
                gc.collect(1)


_IDLE_SECONDS: Final = 5.0
_MIN_FULL_COLLECTION_INTERVAL: Final = 30.0
# How often the timer looks (ms), and how many new objects make a young collection worth it.
_LOOK_EVERY: Final = 200
_YOUNG_OBJECTS: Final = 5_000
# During a large read, ten timer turns can leave hundreds of thousands of surviving
# rows for one middle collection. Include them on the third busy turn at the latest.
_BUILD_YOUNG_COLLECTIONS: Final = 2
# The event loop has not turned for so many new objects that memory matters more: Python collects by
# itself again, wherever it is.
_WITHOUT_A_TURN: Final = 3_000_000
# No quiet interval came for this long (s) and this many middle collections: collect everything now.
_OVERDUE_SECONDS: Final = 300.0
_OVERDUE_COLLECTIONS: Final = 100
# What reaches a window itself (a menu, an open list and a dialog are windows too), before the
# widget it is meant for.
_ACTIVITY_EVENTS: Final = frozenset(
    {
        QEvent.Type.DragMove,
        QEvent.Type.Drop,
        QEvent.Type.FocusIn,
        QEvent.Type.FocusOut,
        QEvent.Type.KeyPress,
        QEvent.Type.KeyRelease,
        QEvent.Type.MouseButtonDblClick,
        QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseButtonRelease,
        QEvent.Type.MouseMove,
        QEvent.Type.Show,
        QEvent.Type.TouchBegin,
        QEvent.Type.TouchUpdate,
        QEvent.Type.Wheel,
    }
)


class _IdleCollection(QObject):
    """The desktop's garbage collections, all of them in this object's own timer event: the young
    generations when enough new objects are there, everything while the desktop is quiet."""

    def __init__(self, application: QCoreApplication) -> None:
        super().__init__(application)
        self._last_activity = monotonic()
        self._last_collection = self._last_activity - _MIN_FULL_COLLECTION_INTERVAL
        _young, self._middle, self._threshold = gc.get_threshold()
        self._young_wanted = False
        self.windows = 0
        self._watched: list[QWindow] = []
        self._lifetime = ExitStack()
        _COLLECTOR.append(self)
        self._lifetime.enter_context(full_collections_paused())
        gc.set_threshold(_WITHOUT_A_TURN, self._middle, _FULL_COLLECTIONS_PAUSED)
        self._timer = QTimer(self)
        self._timer.setInterval(_LOOK_EVERY)
        self._timer.timeout.connect(self.look)
        self.watch_windows()
        self._timer.start()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in _ACTIVITY_EVENTS:
            self._note_activity()
        return False

    def _note_activity(self) -> None:
        self._last_activity = monotonic()
        gui_yield.note_desktop_activity()

    def watch_windows(self) -> None:
        """See what happens on each window from now on. One that came since the last turn (a menu
        opened a moment ago) counts as activity itself: its own Show was not seen."""

        self._watched = [window for window in self._watched if shiboken6.isValid(window)]
        for window in QGuiApplication.allWindows():
            if window not in self._watched:
                window.installEventFilter(self)
                self._watched.append(window)
                if window.isVisible():
                    self._note_activity()

    def look(self) -> None:
        """The timer's turn: the young generations if there is enough, and everything if quiet."""

        self.watch_windows()
        self.collect_young()
        self.collect_if_idle()

    def collect_young_soon(self) -> None:
        """At the timer's next turn (any thread): a large build has just ended."""

        self._young_wanted = True

    def collect_young(self) -> None:
        """Collect the youngest generation and include the middle one more often during builds."""

        new, middle, _old = gc.get_count()
        wanted, self._young_wanted = self._young_wanted, False
        if gc.isenabled() and (wanted or new > _YOUNG_OBJECTS):
            building = _FULL_PAUSES[0] != 1  # one pause belongs to this collector
            large_batch = building and middle >= _BUILD_YOUNG_COLLECTIONS
            _collect(1 if wanted or large_batch or middle > self._middle else 0)

    def collect_if_idle(self) -> None:
        # Reading a confirmation can look like idle time. Its nested event loop
        # must be ready to accept Cancel or the one confirmed action immediately.
        if QApplication.activeModalWidget() is not None:
            self._last_activity = monotonic()
            return
        now = monotonic()
        since = now - self._last_collection
        if since < _MIN_FULL_COLLECTION_INTERVAL:
            return
        with _PAUSE_LOCK:
            old = gc.get_count()[2]
            overdue = since >= _OVERDUE_SECONDS and old > _OVERDUE_COLLECTIONS
            quiet = now - max(self._last_activity, _LAST_BUILD_END) >= _IDLE_SECONDS
            # One pause belongs to this controller. A second means a build still owns one.
            if (
                _FULL_PAUSES[0] == 1
                and (quiet or overdue)
                and gc.isenabled()
                and old > self._threshold
            ):
                _collect(2)
                self._last_collection = monotonic()

    def stop(self) -> None:
        if self in _COLLECTOR:
            _COLLECTOR.remove(self)
        self._timer.stop()
        for window in QGuiApplication.allWindows():
            window.removeEventFilter(self)
        self._watched.clear()
        self._lifetime.close()
        self.deleteLater()


# The collector while the desktop's event loop runs.
_COLLECTOR: list[_IdleCollection] = []


def collect_for_window(window: QObject) -> Callable[[], None]:
    """Cover a directly opened desktop window until close or deletion, in either order.

    The launcher already owns a collector through shutdown. Otherwise the first desktop
    window starts one and the last restores the host's thresholds.
    """

    application = QApplication.instance()
    if application is None or (_COLLECTOR and not _COLLECTOR[-1].windows):
        return lambda: None
    collector = _COLLECTOR[-1] if _COLLECTOR else _IdleCollection(application)
    collector.windows += 1
    released = False

    def release() -> None:
        nonlocal released
        if released:
            return
        released = True
        collector.windows -= 1
        if not collector.windows:
            collector.stop()

    window.destroyed.connect(release)
    return release


def _collect(generation: int) -> None:
    """Collect in the timer's event. A dialog's own event loop can run inside another widget's
    event: every window is held meanwhile, so the one whose event waits is never deleted. In the
    main event loop only the windows on the screen are held."""

    nested = QThread.currentThread().loopLevel() > 1
    held = [each for each in QApplication.topLevelWidgets() if nested or each.isVisible()]
    gc.collect(generation)
    del held


@contextmanager
def collections_in_the_event_loop(application: object) -> Iterator[None]:
    """0.9.10: the desktop application's whole run, its start and its closing included: garbage is
    collected in the collector's timer event only. The start-up window gets events while a worker
    prepares the library, and the closing window waits for its workers: an automatic collection of
    a worker's could delete a widget there too. The servers and the command line never call this and
    keep Python's own collection. Nothing changes for an embedder's stand-in application."""

    if not isinstance(application, QCoreApplication):
        yield
        return
    tuned = _TUNED[0]
    _TUNED[0] = True
    collector = _IdleCollection(application)
    try:
        yield
    finally:
        collector.stop()
        _TUNED[0] = tuned


def track_gui_activity(application: QCoreApplication) -> Callable[[], None]:
    """0.8.34 (part SB): tell background workers when the GUI thread is busy, so their
    ``application.gui_yield.pause_for_gui`` leaves it the interpreter lock (see that module).

    The GUI thread is busy from the event loop's wake-up (``QAbstractEventDispatcher.awake``)
    until it is about to wait for the next event (``aboutToBlock``). Called by the desktop
    application before its event loop runs; the returned callable stops the tracking. Without
    an event dispatcher nothing is tracked."""

    thread = getattr(application, "thread", None)
    try:
        dispatcher = cast(
            QAbstractEventDispatcher | None,
            QAbstractEventDispatcher.instance(thread())
            if callable(thread)
            else QAbstractEventDispatcher.instance(),
        )
    except (RuntimeError, TypeError):  # no event loop (an embedder's stand-in application)
        dispatcher = None
    if dispatcher is None:
        return lambda: None

    def awake() -> None:
        gui_yield.set_gui_busy(True)

    def about_to_block() -> None:
        gui_yield.set_gui_busy(False)

    dispatcher.awake.connect(awake)
    dispatcher.aboutToBlock.connect(about_to_block)
    gui_yield.track(threading.get_ident())
    collector = (
        _IdleCollection(application)
        if _TUNED[0] and not _COLLECTOR and isinstance(application, QCoreApplication)
        else None
    )

    def stop() -> None:
        if collector is not None:
            collector.stop()
        gui_yield.stop_tracking()
        with suppress(RuntimeError, TypeError):
            dispatcher.awake.disconnect(awake)
            dispatcher.aboutToBlock.disconnect(about_to_block)

    return stop


__all__ = [
    "collect_for_window",
    "collections_in_the_event_loop",
    "freeze_start_up_objects",
    "full_collections_paused",
    "long_lived_build",
    "track_gui_activity",
]
