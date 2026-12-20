"""Schedule desktop garbage collection around interactive work.

A collection of the oldest generation walks every tracked object and holds the GIL while it does:
on a production-size library (81,000 Review proposals) the desktop's full collections took
0.8-1.9 s each, on whatever thread allocated last, and stopped the GUI thread with them; reading
the Review queue made six of them in a row. In the desktop application only
(:func:`freeze_start_up_objects`, called by ``launch_app``):

* the start-up's objects are frozen (``gc.freeze``): later collections never walk them;
* a worker building a large result, such as the Review queue, pauses automatic full collections
  during the build (:func:`full_collections_paused`). Young collections still free short-lived
  reference cycles. The worker collects the young generations once more before leaving the
  protected scope (:func:`long_lived_build`).

The application defers automatic full collections for the lifetime of its event loop. It
collects the oldest generation after a quiet interval, when no long-lived build is active.
Objects allocated after start-up stay eligible for collection, including obsolete reference
cycles. Young generations still have their ordinary automatic thresholds.
``gc.get_freeze_count`` is never asked: it walks every frozen object while holding the GIL
(3.5-7 s stalls when it was). Tests and embedders build windows over and over and are never
tuned. The GIL's hand-over itself is ``launch_app``'s (a 1 ms switch interval with a 1 ms timer
resolution).
"""

from __future__ import annotations

import gc
import threading
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from time import monotonic
from typing import Final, cast

from PySide6.QtCore import QAbstractEventDispatcher, QCoreApplication, QEvent, QObject, QTimer

from beatneat.application import gui_yield, interpreter_lock

# Whether this process is the desktop application (``freeze_start_up_objects`` was called): the
# collector is tuned only there, never in tests or embedders that build windows over and over.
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
def full_collections_paused() -> Iterator[None]:
    """No automatic full collection while a worker builds a large set of long-lived objects;
    young collections still run and free short-lived reference cycles as usual.

    Each time the survivors grew by a quarter the collector walked the whole heap, holding the
    GIL: six collections of 0.5-1.2 s during one production read of the Review queue. The
    oldest generation's threshold is raised for the read and restored after it."""

    global _LAST_BUILD_END

    if not _TUNED[0]:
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
            if _TUNED[0]:
                gc.collect(1)


_IDLE_SECONDS: Final = 5.0
_MIN_FULL_COLLECTION_INTERVAL: Final = 30.0
_ACTIVITY_EVENTS: Final = frozenset(
    {
        QEvent.Type.ActivationChange,
        QEvent.Type.DragMove,
        QEvent.Type.Drop,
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
    """Own the desktop's full-collection pause and reclaim old cycles while it is quiet."""

    def __init__(self, application: QCoreApplication) -> None:
        super().__init__(application)
        self._application = application
        self._last_activity = monotonic()
        self._last_collection = self._last_activity - _MIN_FULL_COLLECTION_INTERVAL
        self._threshold = gc.get_threshold()[2]
        self._lifetime = ExitStack()
        self._lifetime.enter_context(full_collections_paused())
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self.collect_if_idle)
        application.installEventFilter(self)
        self._timer.start()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in _ACTIVITY_EVENTS:
            self._last_activity = monotonic()
            gui_yield.note_desktop_activity()
        return False

    def collect_if_idle(self) -> None:
        now = monotonic()
        if now - self._last_collection < _MIN_FULL_COLLECTION_INTERVAL:
            return
        with _PAUSE_LOCK:
            # One pause belongs to this controller. A second means a build still owns one.
            if (
                _FULL_PAUSES[0] == 1
                and now - max(self._last_activity, _LAST_BUILD_END) >= _IDLE_SECONDS
                and gc.isenabled()
                and gc.get_count()[2] > self._threshold
            ):
                gc.collect(2)
                self._last_collection = monotonic()

    def stop(self) -> None:
        self._timer.stop()
        self._application.removeEventFilter(self)
        self._lifetime.close()
        self.deleteLater()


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
        if _TUNED[0] and isinstance(application, QCoreApplication)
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
    "freeze_start_up_objects",
    "full_collections_paused",
    "long_lived_build",
    "track_gui_activity",
]
