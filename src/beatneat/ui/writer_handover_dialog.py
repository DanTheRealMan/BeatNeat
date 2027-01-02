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

from beatneat.ui import messages_writer_dialogs as msg
from beatneat.ui.notices import show_notice
from beatneat.ui.writer_handover import (
    HANDOVER_TIMEOUT_SECONDS,
    HandoverStage,
    confirmation_text,
)

CONFIRM_TEXT: Final = msg.WRITER_DIALOGS_SEND.text
GIVE_BACK_CONFIRM_TEXT: Final = msg.WRITER_DIALOGS_GIVE.text
WAIT_TEXT: Final = msg.WRITER_DIALOGS_WAIT_SEND.text
ProgressStage = Literal["starting_server", "server_answering", "waiting"] | HandoverStage
# The steps that can still stop with nothing changed here (Cancel is offered).
_CANCELLABLE: Final = frozenset({"starting_server", "server_answering", "waiting"})
_STAGE_TITLES: Final = {
    "starting_server": msg.WRITER_DIALOGS_STARTING,
    "server_answering": msg.WRITER_DIALOGS_ANSWERING,
    "waiting": msg.WRITER_DIALOGS_WAITING,
    "releasing": msg.WRITER_DIALOGS_HANDING,
    "asking": msg.WRITER_DIALOGS_HANDING,
    "verifying": msg.WRITER_DIALOGS_VERIFYING,
    "starting": msg.WRITER_DIALOGS_SERVER,
    "taking_back": msg.WRITER_DIALOGS_TAKING_BACK,
}


def give_back_text() -> str:
    """What Give writing back's confirmation says before anything changes (0.9.7)."""

    steps = (msg.WRITER_DIALOGS_START(), msg.WRITER_DIALOGS_AFTER(), msg.WRITER_DIALOGS_CHECK())
    return "\n\n".join(
        (
            msg.WRITER_DIALOGS_EXPLAIN(),
            "\n".join("• " + step for step in steps),
            msg.WRITER_DIALOGS_TIMEOUT(seconds=round(HANDOVER_TIMEOUT_SECONDS)),
        )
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
            msg.WRITER_DIALOGS_ASK_SEND(),
            confirmation_text(),
            parent=parent,
        )
        box.setObjectName("writerHandoverConfirmation")
        accept = box.addButton(msg.WRITER_DIALOGS_SEND(), QMessageBox.ButtonRole.AcceptRole)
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
            msg.WRITER_DIALOGS_ASK_GIVE(),
            give_back_text(),
            parent=parent,
        )
        box.setObjectName("writerGiveBackConfirmation")
        accept = box.addButton(msg.WRITER_DIALOGS_GIVE(), QMessageBox.ButtonRole.AcceptRole)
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
            msg.WRITER_DIALOGS_BUSY(),
            "\n\n".join(
                (
                    msg.WRITER_DIALOGS_RUNNING() + "\n" + work_text(work),
                    msg.WRITER_DIALOGS_DELAY(wait=msg.WRITER_DIALOGS_WAIT_SEND()),
                )
            ),
            parent=parent,
        )
        box.setObjectName("writerHandoverWaitQuestion")
        wait = box.addButton(msg.WRITER_DIALOGS_WAIT_SEND(), QMessageBox.ButtonRole.AcceptRole)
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
        self.setWindowTitle(title or msg.WRITER_DIALOGS_HAND_TITLE())
        self.setModal(False)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self._finished = False
        layout = QVBoxLayout(self)
        self.stage_label = QLabel("")
        self.stage_label.setWordWrap(True)
        self.stage_label.setObjectName("writerHandoverStage")
        self.detail_label = QLabel("")
        self.detail_label.setObjectName("writerHandoverDetail")
        self.detail_label.setWordWrap(True)
        self.detail_label.setMinimumWidth(460)
        layout.addWidget(self.stage_label)
        layout.addWidget(self.detail_label)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton(msg.WRITER_DIALOGS_CANCEL())
        self.cancel_button.setObjectName("writerHandoverCancelButton")
        self.cancel_button.setToolTip(msg.WRITER_DIALOGS_CANCEL_TIP())
        self.cancel_button.clicked.connect(self._cancel)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)
        self.set_progress("waiting", "")

    def set_progress(self, stage: ProgressStage, text: str) -> None:
        self.stage_label.setText(_STAGE_TITLES[stage]() if stage in _STAGE_TITLES else stage)
        self.detail_label.setText(text[:1].upper() + text[1:] if text else "")
        waiting = stage in _CANCELLABLE
        self.cancel_button.setEnabled(waiting)
        self.cancel_button.setToolTip(
            msg.WRITER_DIALOGS_CANCEL_TIP() if waiting else msg.WRITER_DIALOGS_DURATION()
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
