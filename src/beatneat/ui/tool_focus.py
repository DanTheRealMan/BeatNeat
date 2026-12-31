"""Where the keyboard is on a tool page, and what a screen reader hears of its steps (0.9.10).

A step hides or turns off the button that started it, and Qt then moves the focus on by itself:
to Back at the other end of the page, or nowhere. ``ToolFocus`` belongs to ``ToolShell``, so every
tool page follows the same rule:

- After a step that the person started, the focus goes to its result: the list after a check, the
  card after Apply, Undo and Cancel. While the step runs it is on Pause, Continue or Cancel.
- When the person went elsewhere meanwhile, or nobody pressed anything, the focus stays and the
  result is only announced. It never leaves a field while the person types.
- A control that comes back, such as the chips after the list was read, gets its focus back.

It looks at the page once the event that changed it is over. ``ToolShell.focus_later`` asks for
that; the status line and the card do so by themselves.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import shiboken6
from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtWidgets import QAbstractItemView, QApplication, QPushButton, QWidget

from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.focus_order import show_in_view
from beatneat.ui.review_keys import text_input_has_focus
from beatneat.ui.toast import announce

if TYPE_CHECKING:
    from beatneat.ui.tool_shell import ToolShell

Goal = Literal["results", "card"]


def _usable(widget: QWidget | None) -> bool:
    return widget is not None and widget.isVisible() and widget.isEnabled()


class ToolFocus(QObject):
    """See the module. A page of its own only calls ``began`` for a step that no button of the
    frame starts, and ``say`` for words outside the card and the running line."""

    def __init__(self, page: ToolShell) -> None:
        super().__init__(page)
        self._page = page
        self._goal: Goal = "card"
        # The person started a step and waits for its result.
        self._waits = False
        self._pressed: QWidget | None = None
        # Had the focus when the page hid it or turned it off.
        self._lost: QWidget | None = None
        # The last words of the card and of the running line that were said.
        self._card = ""
        self._step = ""
        self._note = ""
        self._watching = self._moving = False
        self._timer = deferred_layout_timer(page, self._settle)

    def watch(self, on: bool) -> None:
        """Follow the focus only while the page is shown."""

        if on != self._watching:
            self._watching = on
            changed = QApplication.instance().focusChanged  # type: ignore[union-attr]
            if on:
                changed.connect(self._focus_moved)
            else:
                changed.disconnect(self._focus_moved)
        if on:
            self._timer.start()

    def later(self) -> None:
        if self._watching:
            self._timer.start()

    def began(self, button: QWidget, goal: Goal | None = None) -> None:
        """The person pressed ``button`` and waits for what it does."""

        if goal is not None:
            self._goal = goal
        self._pressed = button
        self._waits = self._holds(self._page.window().focusWidget())
        self.later()

    def say(self, note: str) -> None:
        """Announce words that already stand on the page, such as "No files here"."""

        self._note = note
        self.later()

    def _holds(self, widget: QWidget | None) -> bool:
        return widget is not None and (widget is self._page or self._page.isAncestorOf(widget))

    @Slot(QWidget, QWidget)
    def _focus_moved(self, old: QWidget | None, new: QWidget | None) -> None:
        by_mouse = QApplication.mouseButtons() != Qt.MouseButton.NoButton
        if new is not None and self._holds(new) and not by_mouse:
            show_in_view(new)
        if self._moving or old is None or not shiboken6.isValid(old) or not self._holds(old):
            return
        if _usable(old):
            # The person went on, or the page chose a place itself. A question is no such move.
            if new is not None and new.window() is self._page.window():
                self._waits, self._lost = False, None
        elif self._page.isVisible():
            self._lost = old
            self._timer.start()

    # Once the page stands still ----------------------------------------------------------------

    def _settle(self) -> None:
        page = self._page
        if not page.isVisible():
            return
        card, line = page.outcome, page.run_line
        text = "" if card.isHidden() else card.message_label.text()
        news, self._card = text != self._card and bool(text), text
        step = "" if line.isHidden() else line.title_label.text()
        found = ""
        started, self._step = step != self._step and bool(step), step
        focus = page.window().focusWidget()
        lost = self._lost_now(focus)
        target: QWidget | None = None
        if text_input_has_focus(focus) and _usable(focus):
            self._lost = None  # they type: nothing takes the field away
        elif page.step_runs():
            if lost:
                target = self._step_button()
        elif (self._waits and self._goal == "card") or not page.reading_results():
            if self._waits:
                target = self._result(news)
                if target is not card and not news and self._goal == "results":
                    found = page.summary.headline_label.text()
            elif lost:
                target = self._back_to()
            self._waits, self._lost = False, None
        if target is not None:
            self._go(target)
        focused = page.window().focusWidget()
        if started:
            announce(line, step)
        if news and focused is not card:
            announce(card, text)
        if found:
            announce(page.summary, found)
        if self._note:
            announce(page, self._note)
            self._note = ""

    def _lost_now(self, focus: QWidget | None) -> bool:
        """Whether the focus is where nobody put it. A move of the person or of the page itself
        clears ``_lost``, so while it is set the focus is where Qt left it."""

        if self._lost is not None and not shiboken6.isValid(self._lost):
            self._lost = None
            return self._waits or focus is None or not _usable(focus)
        if self._holds(focus) and not _usable(focus):
            self._lost = self._lost or focus
            return True
        if self._lost is None:
            return False
        if self._waits or _usable(self._lost):
            return True
        # Qt goes on to the next control. After the last one that is Back, far from the step.
        return focus is None or focus is self._page.header.back_button

    def _step_button(self) -> QWidget | None:
        line = self._page.run_line
        buttons = (line.pause_button, line.continue_button, line.cancel_button)
        return next((button for button in buttons if _usable(button)), None)

    def _result(self, news: bool) -> QWidget | None:
        card, results = self._page.outcome, self._page.results_view()
        shown = card if _usable(card) and card.message_label.text() else None
        failed = shown is not None and news and card.tone == "danger"
        if self._goal == "results" and not failed:
            return results or shown or self._back_to()
        return shown or self._back_to()

    def _back_to(self) -> QWidget | None:
        """Where the person was, else the nearest place that is of use."""

        page = self._page
        places = (
            self._lost,
            self._pressed,
            page.results_view(),
            page.summary.check_button,
            page.header.back_button,
        )
        return next(
            (
                place
                for place in places
                if place is not None and shiboken6.isValid(place) and _usable(place)
            ),
            None,
        )

    def _go(self, target: QWidget) -> None:
        if isinstance(target, QAbstractItemView) and not target.currentIndex().isValid():
            model = target.model()
            if model is not None and model.rowCount():
                target.setCurrentIndex(model.index(0, 0))
        if self._page.window().focusWidget() is not target:
            self._moving = True
            target.setFocus(Qt.FocusReason.OtherFocusReason)
            self._moving = False


def follow_steps(focus: ToolFocus, *buttons: QPushButton, goal: Goal | None = None) -> None:
    """A press of these buttons starts, stops or goes on with a step."""

    for button in buttons:
        button.clicked.connect(lambda _checked=False, pressed=button: focus.began(pressed, goal))


__all__ = ["Goal", "ToolFocus", "follow_steps"]
