"""The dialogs of "Take over writing…" (0.7.80, ``ui/writer_takeover.py``).

The confirmation names the lease holder, what the server is running now and what finished
recently (``GET /v1/status/busy``, read before the dialog opens), and what a drain does to the
server's clients (new writes refused at once, a running batch finishing first, the server stopped
until it is started again). Its default way is "Wait until idle, then take over"; "Drain now" asks
at once; Cancel is the default button and the Escape button, and asks nothing.

The progress dialog (non-modal) follows the take-over: the idle wait (with "Drain now"), the
drain, the server's exit and the lease. Only "Stop" or the end of the take-over closes it.
"""

from __future__ import annotations

from typing import Final, Literal

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui.notices import show_notice
from beatneat.ui.writer_takeover import (
    DrainAccess,
    ServerCheck,
    TakeoverRoute,
    TakeoverStage,
    idle_choice_text,
)

WAIT_TEXT: Final = "Wait until idle, then take over"
DRAIN_NOW_TEXT: Final = "Drain now"
TakeoverChoice = Literal["wait", "now"]
_STAGE_TITLES: Final[dict[str, str]] = {
    "checking": "Reading what the background server is doing…",
    "waiting_for_idle": "Waiting until the background server is idle…",
    "draining": "The background server is draining…",
    "taking_lease": "Taking the database writer lease…",
}


def confirmation_message(route: TakeoverRoute, check: ServerCheck, access: DrainAccess) -> str:
    """The route's text, what the server is doing now, and the two ways to take over."""

    activity = check.activity
    now = check.observed_at
    heading = (
        "The server is in use:" if activity.recent(now) else "The server looks idle right now:"
    )
    lines = "\n".join(f"• {line}" for line in activity.lines(now))
    return f"{route.message}\n\n{heading}\n{lines}\n\n{idle_choice_text(access)}"


def switch_details(
    route: TakeoverRoute,
    check: ServerCheck,
    access: DrainAccess,
    *,
    waits: bool,
    wait: str,
    now: str,
) -> str:
    """0.9.7: the question at a click says what this confirmation says (the route's text and
    what the server is doing); with work in flight, the two ways to switch by its buttons'
    names (``wait``, ``now``)."""

    activity = check.activity
    heading = "The server has work in flight:" if waits else "The server has no work in flight:"
    lines = "\n".join(f"• {line}" for line in activity.lines(check.observed_at))
    text = f"{route.message}\n\n{heading}\n{lines}"
    if not waits:
        return text
    return f"{text}\n\n{idle_choice_text(access, wait=wait, now=now)}"


class WriterTakeoverDialog:
    """Builds and runs the take-over confirmation (tests replace ``confirm``)."""

    @staticmethod
    def build(
        parent: QWidget | None, route: TakeoverRoute, check: ServerCheck, access: DrainAccess
    ) -> tuple[QMessageBox, QPushButton, QPushButton]:
        in_use = check.activity.recent(check.observed_at)
        box = show_notice(
            "box",
            QMessageBox.Icon.Warning if in_use else QMessageBox.Icon.Question,
            route.title,
            confirmation_message(route, check, access),
            parent=parent,
        )
        box.setObjectName("writerTakeoverConfirmation")
        wait = box.addButton(WAIT_TEXT, QMessageBox.ButtonRole.AcceptRole)
        wait.setObjectName("writerTakeoverWaitButton")
        now = box.addButton(DRAIN_NOW_TEXT, QMessageBox.ButtonRole.DestructiveRole)
        now.setObjectName("writerTakeoverDrainNowButton")
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        return box, wait, now

    @classmethod
    def confirm(
        cls,
        parent: QWidget | None,
        route: TakeoverRoute,
        check: ServerCheck,
        access: DrainAccess,
    ) -> TakeoverChoice | None:
        """``wait`` or ``now`` as the user chose, ``None`` for Cancel (modal)."""

        box, wait, now = cls.build(parent, route, check, access)
        box.exec()
        clicked = box.clickedButton()
        if clicked is wait:
            return "wait"
        if clicked is now:
            return "now"
        return None


class WriterTakeoverProgressDialog(QDialog):
    """Where the take-over is; "Drain now" during the idle wait; "Stop" (non-modal)."""

    stop_requested = Signal()
    drain_now_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("writerTakeoverProgress")
        self.setWindowTitle("Taking over writing")
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self._finished = False
        layout = QVBoxLayout(self)
        self.stage_label = QLabel("")
        self.stage_label.setObjectName("writerTakeoverStage")
        self.detail_label = QLabel("")
        self.detail_label.setObjectName("writerTakeoverDetail")
        self.detail_label.setWordWrap(True)
        self.detail_label.setMinimumWidth(460)
        # 0.9.7: the action a click asked for, which starts once this window writes.
        self.then_label = QLabel("")
        self.then_label.setObjectName("writerTakeoverThen")
        self.then_label.setWordWrap(True)
        self.then_label.setVisible(False)
        layout.addWidget(self.stage_label)
        layout.addWidget(self.detail_label)
        layout.addWidget(self.then_label)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.drain_now_button = QPushButton(DRAIN_NOW_TEXT)
        self.drain_now_button.setObjectName("writerTakeoverProgressDrainNow")
        self.drain_now_button.setToolTip(
            "Ask the server to drain at once, without waiting for it to be idle."
        )
        self.drain_now_button.clicked.connect(self._drain_now)
        self.stop_button = QPushButton("Stop")
        self.stop_button.setObjectName("writerTakeoverProgressStop")
        self.stop_button.setToolTip(
            "Stop the take-over: before the drain request nothing is asked of the server; after "
            "it, the server keeps draining."
        )
        self.stop_button.clicked.connect(self._stop)
        buttons.addWidget(self.drain_now_button)
        buttons.addWidget(self.stop_button)
        layout.addLayout(buttons)
        self._drain_now_offered = True
        self.set_progress("checking", "")

    def set_progress(self, stage: TakeoverStage, text: str) -> None:
        self.stage_label.setText(_STAGE_TITLES.get(stage, stage))
        self.detail_label.setText(text[:1].upper() + text[1:] if text else "")
        self.drain_now_button.setVisible(stage == "waiting_for_idle" and self._drain_now_offered)

    def set_then(self, text: str) -> None:
        """What starts once this window writes (0.9.7; empty: nothing)."""

        self.then_label.setText(text)
        self.then_label.setVisible(bool(text))

    def finish(self) -> None:
        """The take-over ended: close (only this or "Stop" ends it)."""

        self._finished = True
        self.reject()

    def _drain_now(self) -> None:
        self._drain_now_offered = False
        self.drain_now_button.hide()
        self.drain_now_requested.emit()

    def _stop(self) -> None:
        self._drain_now_offered = False
        self.stop_button.setEnabled(False)
        self.stop_button.setText("Stopping…")
        self.drain_now_button.hide()
        self.stop_requested.emit()

    def reject(self) -> None:
        # Escape (and closing, which rejects) does not stop a take-over: Stop does.
        if self._finished:
            super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._finished:
            super().closeEvent(event)
        else:
            event.ignore()
