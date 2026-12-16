"""A short message for a new failure in Needs you (0.8.62).

When a new problem appears while the user is on another page,
"also show a short message for a new failure". New warnings and notices only change the Needs you
button ("· 1 new"), as before, and screen readers still announce each new item.

* **When.** A failure that reaches the Needs you list while the window runs
  (``NeedsYouHub.failures_appeared``: a failed notice, again when it happens again, or a check
  that starts failing) shows a failure message, on every page, Home included. None shows while
  the list is open (it shows the failure itself), and none for what was there at start: the
  desktop arms the messages once start-up settled (``MainWindow._FAILURE_MESSAGES_DELAY_MS``),
  and the failures from before stay in the list without a message.
* **What.** In the completion messages' corner (``ui/toast.py``, bottom right above the activity
  strip), for ``FAILURE_MESSAGE_LIFETIME_MS`` (6 s): a cross on solid red, the failure's title
  in one plain line, "It stays in Needs you until you deal with it.", **Open** (the list at that
  failure, its first button focused) and Dismiss. The clock stops while the pointer is over it
  or the focus is inside it.
* **A burst.** A failure that comes while the message shows joins it: "3 new failures", whose
  Open opens the list at its most serious item, and the clock starts again. The message follows
  the list: a failure dealt with leaves it, and the message goes with the last one, or when the
  list opens.
* **Never in the way.** It takes no focus (``Ctrl+Shift+M`` moves the focus to the newest
  message, Tab reaches it, Esc dismisses it); a notice announced itself, so the message only
  announces a check (which has no notice of its own). Nothing here changes files: no amber.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Final

import shiboken6
from PySide6.QtCore import QObject, Signal

from beatneat.ui.needs_you import FailureItem, NeedsYouHub
from beatneat.ui.toast import CompletionMessage, Toast, ToastHost, announce

FAILURE_MESSAGE_LIFETIME_MS: Final = 6_000
OPEN_LABEL: Final = "Open"


def failure_message(
    items: tuple[FailureItem, ...], open_list: Callable[[], None]
) -> CompletionMessage:
    """The message for ``items`` (one failure by its title, several by their count)."""

    if len(items) == 1:
        title = items[0].title
        return CompletionMessage(
            title,
            "It stays in Needs you until you deal with it.",
            view=open_list,
            view_label=OPEN_LABEL,
            tone="danger",
            lifetime_ms=FAILURE_MESSAGE_LIFETIME_MS,
            accessible_name=f"New failure: {title}",
            announced_elsewhere=True,
        )
    count = f"{len(items):,} new failures"
    return CompletionMessage(
        count,
        "They stay in Needs you until you deal with them.",
        view=open_list,
        view_label=OPEN_LABEL,
        tone="danger",
        lifetime_ms=FAILURE_MESSAGE_LIFETIME_MS,
        accessible_name=count,
        announced_elsewhere=True,
    )


class FailureMessages(QObject):
    """The failure message of one window (see the module docstring)."""

    # The message, when it shows or names one more failure.
    shown = Signal(object)

    def __init__(self, hub: NeedsYouHub, host: ToastHost, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._hub = hub
        self._host = host
        self._armed = False
        self._shut_down = False
        self._toast: Toast | None = None
        self._items: tuple[FailureItem, ...] = ()
        hub.failures_appeared.connect(self._failures_appeared)
        hub.changed.connect(self._follow_list)
        hub.opened.connect(self.dismiss)

    @property
    def armed(self) -> bool:
        """Whether new failures show a message (start-up has settled)."""

        return self._armed

    @property
    def toast(self) -> Toast | None:
        """The failure message while it shows."""

        toast = self._toast
        return toast if toast is not None and shiboken6.isValid(toast) else None

    @property
    def items(self) -> tuple[FailureItem, ...]:
        """The failures the message names, oldest first."""

        return self._items

    def arm(self) -> None:
        """Start-up has settled: failures from now on show a message."""

        if not self._shut_down:
            self._armed = True

    def dismiss(self) -> None:
        toast = self.toast
        if toast is not None:
            toast.dismiss()

    def shutdown(self) -> None:
        """The window is closing: no more messages."""

        self._shut_down = True
        self._armed = False
        self.dismiss()

    # Following the list ---------------------------------------------------------------------

    def _failures_appeared(self, items: object) -> None:
        if not (self._armed and isinstance(items, tuple)) or self._shut_down or self._hub.is_open:
            return
        known = {item.key for item in self._items} if self.toast is not None else set()
        fresh = tuple(
            item for item in items if isinstance(item, FailureItem) and item.key not in known
        )
        if not fresh and self.toast is None:
            return
        self._items = (self._items if self.toast is not None else ()) + fresh
        toast = self._show()
        for item in fresh:
            if not item.announced:
                announce(toast, f"Failed: {item.title}")

    def _follow_list(self) -> None:
        """A failure dealt with leaves the message; the message goes with the last one."""

        if self.toast is None or not self._items:
            return
        live = self._hub.failure_items()
        kept = tuple(item for item in self._items if item.key in live)
        if len(kept) == len(self._items):
            return
        self._items = kept
        if not kept:
            self.dismiss()
            return
        toast = self.toast
        if toast is not None:
            self._host.update_message(toast, failure_message(kept, self._opener(kept)))

    def _show(self) -> Toast:
        message = failure_message(self._items, self._opener(self._items))
        toast = self.toast
        if toast is None:
            toast = self._host.show_message(message)
            toast.closed.connect(self._closed)
            self._toast = toast
        else:
            self._host.update_message(toast, message)
        self.shown.emit(toast)
        return toast

    def _opener(self, items: tuple[FailureItem, ...]) -> partial[None]:
        # Bound now: the message dismisses itself (and forgets its items) before Open runs.
        return partial(self._open_list, items[0].key if len(items) == 1 else "")

    def _open_list(self, item: str) -> None:
        if not self._shut_down:
            self._hub.open_panel(item=item)

    def _closed(self, toast: object) -> None:
        if toast is self._toast:
            self._toast = None
            self._items = ()


__all__ = [
    "FAILURE_MESSAGE_LIFETIME_MS",
    "OPEN_LABEL",
    "FailureMessages",
    "failure_message",
]
