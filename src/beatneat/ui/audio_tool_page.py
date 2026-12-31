"""What the redesigned pages of the audio file tools share (0.9.10).

:class:`AudioToolPage` is the shared tool frame for a page that Tools builds itself and keeps, such
as **Trim song starts and ends** and **Format conversion**. :class:`StepStop` is the Cancel of a
step such a page waits for, shared with the step's thread.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from threading import Event

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from beatneat.ui.album_picture_undo import PictureControls
from beatneat.ui.deferred_layout import deferred_layout_timer
from beatneat.ui.service_task import Progress
from beatneat.ui.tool_header import Touch
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import Tone
from beatneat.ui.write_access_question import SameClick, WriteBlocked


class StepStop:
    """The Cancel of one step. Through the automation server it cancels the step's run, which
    keeps nothing for a Continue (``tool_server_service.server_control``)."""

    discard_requested = True

    def __init__(self) -> None:
        self._asked = Event()

    def cancel(self) -> None:
        self._asked.set()

    def asked(self) -> bool:
        return self._asked.is_set()

    def controls(self, progress: Progress) -> PictureControls:
        """The progress and Cancel of the step, as an operation takes them."""

        return PictureControls(progress, self.asked)


class AudioToolPage(ToolShell):
    """A tool page that says how its steps ended and is as high as what it shows.

    ``write_blocked`` is the hook of 0.9.8 for a click that writes. The window's own
    ``write_blocker`` (``tools_open_audio.connect_tool_page``), which the notice follows as well,
    goes before it."""

    def __init__(
        self,
        title: str,
        help_topic: str,
        *,
        description: str,
        touches: Sequence[Touch],
        writing: Callable[[], bool],
        running: Callable[[], bool],
        write_blocked: WriteBlocked | None = None,
    ) -> None:
        super().__init__(
            title,
            help_topic,
            description=description,
            touches=touches,
            writing=writing,
            running=running,
        )
        self._write_blocked = write_blocked
        self.fit_body = deferred_layout_timer(self, self._fit_body)

    def write_refused(
        self,
        action: str,
        retry: Callable[[], None],
        button: str,
        targets: Callable[[], object] | None = None,
    ) -> bool:
        if self.write_blocker is None and self._write_blocked is not None:
            return self._write_blocked(action, SameClick(retry, targets or (lambda: None), button))
        return super().write_refused(action, retry, button, targets)

    def say(
        self,
        text: str,
        tone: Tone = "neutral",
        actions: Sequence[tuple[str, Callable[[], object]]] = (),
    ) -> None:
        """How a step ended, in the card above the results; "" takes the card away."""

        self.outcome.show_outcome(text, tone, actions)

    def focus_result(self, result: QWidget | None = None) -> None:
        """After a step: the focus goes to ``result`` (how the step ended), unless the person is
        elsewhere."""

        shown = result or self.outcome
        focus = QApplication.focusWidget()
        if shown.isVisible() and (focus is None or self.isAncestorOf(focus)):
            shown.setFocus(Qt.FocusReason.OtherFocusReason)
            self.page_scroll.ensureWidgetVisible(self.outcome if result is None else result)

    def _fit_body(self) -> None:
        """The results are as high as they need: the page scrolls, and not a part of it."""

        body = self.body
        layout = None if body is None else body.layout()
        if body is None or layout is None:
            return
        width = max(1, body.width())
        height = (
            layout.totalHeightForWidth(width)
            if layout.hasHeightForWidth()
            else layout.totalMinimumSize().height()
        )
        if body.minimumHeight() != max(140, height):
            body.setMinimumHeight(max(140, height))


def inside(widget: QWidget, focus: QWidget | None) -> bool:
    """Whether ``focus`` is ``widget`` or in it."""

    return focus is not None and (focus is widget or widget.isAncestorOf(focus))


__all__ = ["AudioToolPage", "StepStop", "inside"]
