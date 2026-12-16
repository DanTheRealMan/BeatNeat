"""The main window's construction in parts, for the start-up window (0.8.64).

``MainWindow`` names each part as it starts building it (:func:`window_part`). Only the desktop's
start observes the parts (:func:`observe_window_build`): it shows the part on the start-up
window and lets that window paint and answer between two parts (Cancel included). Everything
else that builds a window (tests, tools) observes nothing, and a part costs one lookup.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

# The parts in the order the window builds them; the start-up window counts them.
WINDOW_PARTS: tuple[str, ...] = (
    "the window's controls",
    "the top bar and menu",
    "Home",
    "the Library page",
    "the Review page",
    "the Activity page",
    "the Settings page",
    "Help",
    "the side panels and shortcuts",
    "the icons and menus",
    "the library view",
    "the background services",
    "the theme",
)

WindowBuildObserver = Callable[[object, str], None]
_OBSERVER: ContextVar[WindowBuildObserver | None] = ContextVar("window_build", default=None)


@contextmanager
def observe_window_build(observer: WindowBuildObserver | None) -> Iterator[None]:
    """Call ``observer(window, part)`` as each part of a window built here starts."""

    token = _OBSERVER.set(observer)
    try:
        yield
    finally:
        _OBSERVER.reset(token)


def window_part(window: object, part: str) -> None:
    """``window`` starts building ``part`` (one of :data:`WINDOW_PARTS`)."""

    observer = _OBSERVER.get()
    if observer is not None:
        observer(window, part)
