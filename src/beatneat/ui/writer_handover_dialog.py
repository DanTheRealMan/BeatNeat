"""The dialogs of "Hand writing to the server…" (0.8.59, ``ui/writer_handover.py``).

The confirmation says what happens before anything changes; Cancel is its default and Escape
button. When something still writes here, a second question names it and offers to wait for it
(with its progress) or to cancel. The progress dialog (non-modal) shows the wait, with Cancel
(nothing has changed yet), and then the hand-over itself, which takes at most about a
minute and cannot be stopped halfway (the window takes writing back when the server does not
take it).

0.9.7: **Give writing back** (after Take over writing) has its own confirmation
(``confirm_give_back``) and two more steps in the progress dialog before the hand-over: starting
the background server again and waiting for it to answer; Cancel stops waiting (this window keeps
writing).
"""

from __future__ import annotations

from collections.abc import Sequence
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
from beatneat.ui.writer_handover import (
    HANDOVER_TIMEOUT_SECONDS,
    HandoverStage,
    confirmation_text,
)

CONFIRM_TEXT: Final = "Hand writing to the server"
GIVE_BACK_CONFIRM_TEXT: Final = "Give writing back"
WAIT_TEXT: Final = "Wait, then hand over"
ProgressStage = Literal["starting_server", "server_answering", "waiting"] | HandoverStage
# The steps that can still stop with nothing changed here (Cancel is offered).
_CANCELLABLE: Final = frozenset({"starting_server", "server_answering", "waiting"})
_STAGE_TITLES: Final[dict[str, str]] = {
    "starting_server": "Starting the background server…",
    "server_answering": "Waiting for the background server to answer…",
    "waiting": "Waiting until nothing runs in this window…",
    "releasing": "Handing writing to the server…",
    "asking": "Handing writing to the server…",
    "verifying": "Checking that the server writes now…",
    "starting": "The server is writing now; it checks for interrupted work first…",
    "taking_back": "The server did not take writing; taking it back…",
}


def give_back_text() -> str:
    """What Give writing back's confirmation says before anything changes (0.9.7)."""

    return (
        "This window took writing over from the background server, which stopped. Give writing "
        "back to it?\n\n"
        "• BeatNeat starts the server again, as it does when this window closes.\n"
        "• Once it answers, this window waits until nothing runs here, then hands writing to it.\n"
        "• The server checks for interrupted work first, then writes. This window becomes "
        "read-only; Take over writing… brings writing back here.\n\n"
        f"If the server has not taken writing within {round(HANDOVER_TIMEOUT_SECONDS)} seconds "
        "of the hand-over, this window takes it back and says so."
    )


def work_text(work: Sequence[str]) -> str:
    """What still runs here, one line each."""

    return "\n".join(f"• {item[:1].upper()}{item[1:]}" for item in work)


class WriterHandoverDialogs:
    """Builds and runs the hand-over's questions (tests replace ``confirm`` and ``ask_wait``)."""

    @staticmethod
    def build_confirmation(parent: QWidget | None) -> tuple[QMessageBox, QPushButton]:
        box = show_notice(
            "box",
            QMessageBox.Icon.Question,
            "Hand writing to the server?",
            confirmation_text(),
            parent=parent,
        )
        box.setObjectName("writerHandoverConfirmation")
        accept = box.addButton(CONFIRM_TEXT, QMessageBox.ButtonRole.AcceptRole)
        accept.setObjectName("writerHandoverConfirmButton")
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        return box, accept

    @classmethod
    def confirm(cls, parent: QWidget | None) -> bool:
        """True when the user chose to hand writing over (modal)."""

        box, accept = cls.build_confirmation(parent)
        box.exec()
        return box.clickedButton() is accept

    @staticmethod
    def build_give_back_confirmation(parent: QWidget | None) -> tuple[QMessageBox, QPushButton]:
        box = show_notice(
            "box",
            QMessageBox.Icon.Question,
            "Give writing back to the background server?",
            give_back_text(),
            parent=parent,
        )
        box.setObjectName("writerGiveBackConfirmation")
        accept = box.addButton(GIVE_BACK_CONFIRM_TEXT, QMessageBox.ButtonRole.AcceptRole)
        accept.setObjectName("writerGiveBackConfirmButton")
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        return box, accept

    @classmethod
    def confirm_give_back(cls, parent: QWidget | None) -> bool:
        """True when the user chose to give writing back (modal, 0.9.7)."""

        box, accept = cls.build_give_back_confirmation(parent)
        box.exec()
        return box.clickedButton() is accept

    @staticmethod
    def build_wait_question(
        parent: QWidget | None, work: Sequence[str]
    ) -> tuple[QMessageBox, QPushButton]:
        box = show_notice(
            "box",
            QMessageBox.Icon.Information,
            "Something is still running here",
            "This window hands writing over only when nothing runs in it. Running now:\n"
            f"{work_text(work)}\n\n"
            f"{WAIT_TEXT} waits until it has finished (its progress shows meanwhile; stop it in "
            "the activity strip to hand over sooner). Cancel changes nothing.",
            parent=parent,
        )
        box.setObjectName("writerHandoverWaitQuestion")
        wait = box.addButton(WAIT_TEXT, QMessageBox.ButtonRole.AcceptRole)
        wait.setObjectName("writerHandoverWaitButton")
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(wait)
        box.setEscapeButton(cancel)
        return box, wait

    @classmethod
    def ask_wait(cls, parent: QWidget | None, work: Sequence[str]) -> bool:
        """True to wait for ``work`` and then hand over; False to cancel (modal)."""

        box, wait = cls.build_wait_question(parent, work)
        box.exec()
        return box.clickedButton() is wait


class WriterHandoverProgressDialog(QDialog):
    """The wait (with Cancel) and then the hand-over's steps (non-modal)."""

    cancel_requested = Signal()

    def __init__(self, parent: QWidget | None = None, *, title: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("writerHandoverProgress")
        self.setWindowTitle(title or "Handing writing to the server")
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self._finished = False
        layout = QVBoxLayout(self)
        self.stage_label = QLabel("")
        self.stage_label.setObjectName("writerHandoverStage")
        self.detail_label = QLabel("")
        self.detail_label.setObjectName("writerHandoverDetail")
        self.detail_label.setWordWrap(True)
        self.detail_label.setMinimumWidth(460)
        layout.addWidget(self.stage_label)
        layout.addWidget(self.detail_label)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setObjectName("writerHandoverCancelButton")
        self.cancel_button.setToolTip(
            "Stop waiting and keep writing here; nothing has changed yet."
        )
        self.cancel_button.clicked.connect(self._cancel)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)
        self.set_progress("waiting", "")

    def set_progress(self, stage: ProgressStage, text: str) -> None:
        self.stage_label.setText(_STAGE_TITLES.get(stage, stage))
        self.detail_label.setText(text[:1].upper() + text[1:] if text else "")
        waiting = stage in _CANCELLABLE
        self.cancel_button.setEnabled(waiting)
        self.cancel_button.setToolTip(
            "Stop waiting and keep writing here; nothing has changed yet."
            if waiting
            else "The hand-over takes at most about a minute; it cannot stop halfway."
        )

    def finish(self) -> None:
        """The hand-over (or its wait) ended: close."""

        self._finished = True
        self.reject()

    def _cancel(self) -> None:
        self.cancel_button.setEnabled(False)
        self.cancel_requested.emit()

    def reject(self) -> None:
        # Escape cancels only the wait; once handing over, only the end closes the dialog.
        if self._finished:
            super().reject()
        elif self.cancel_button.isEnabled():
            self._cancel()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._finished:
            super().closeEvent(event)
        else:
            event.ignore()
