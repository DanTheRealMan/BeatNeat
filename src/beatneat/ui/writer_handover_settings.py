"""Settings > Automation > Automation access: who writes, and the two hand-overs (0.8.59).

Beside the take-over's times, a row says who writes the library database now (this window, the
automation server, another process) and offers **Hand writing to the server…** (this window
writes beside a read-only automation server, ``ui/writer_handover.py``) and **Take over
writing…** (this window is read-only beside the automation server, ``ui/writer_takeover.py``).
0.9.7: **Give writing back** (this window took writing over, and the server it stopped is not
running) starts that server again and hands writing to it. It holds no setting; the window's
writer controller (``ui/writer_lease_controller.py``) keeps it current.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QHBoxLayout, QLabel, QPushButton, QWidget

from beatneat.ui import review_messages as words
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.writer_handover import HAND_OVER_TEXT

ROW_LABEL: Final = "Who writes"
WRITING_HERE: Final = "This window writes the library database."


class WriterHandoverRow:
    """The "Who writes" row: a status line and the hand-over buttons."""

    def __init__(
        self,
        hand_over: Callable[[], object],
        take_over: Callable[[], object],
        check_server: Callable[[], object],
        *,
        give_back: Callable[[], object] = lambda: None,
    ) -> None:
        self.actions = QWidget()
        self.actions.setObjectName("writerHandoverActions")
        layout = QHBoxLayout(self.actions)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.status = QLabel(WRITING_HERE)
        self.status.setObjectName("writerHandoverStatus")
        self.status.setAccessibleName("Who writes the library database")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        set_search_terms(
            self.status,
            "writing",
            "writer",
            "hand over",
            "take over",
            "give back",
            "server",
            "read-only",
        )
        layout.addWidget(self.status, 1)
        self.hand_over_button = QPushButton(HAND_OVER_TEXT)
        self.hand_over_button.setObjectName("handWritingToServerButton")
        self.hand_over_button.setToolTip(
            "Let the background server on this computer write instead of this window (offered "
            "while it runs read-only beside this window)."
        )
        self.hand_over_button.clicked.connect(hand_over)
        layout.addWidget(self.hand_over_button)
        self.check_button = QPushButton(words.WRITER_CHECK_SERVER())
        self.check_button.setObjectName("checkWriterServerSettingsButton")
        self.check_button.setToolTip(words.WRITER_CHECK_HINT())
        self.check_button.clicked.connect(check_server)
        layout.addWidget(self.check_button)
        self.take_over_button = QPushButton(words.SETTINGS_ACTION_TAKE_OVER())
        self.take_over_button.setObjectName("takeOverWritingSettingsButton")
        self.take_over_button.setToolTip(
            "Ask the background server that writes now to stop, then write here (offered while "
            "this window is read-only beside it)."
        )
        self.take_over_button.clicked.connect(take_over)
        layout.addWidget(self.take_over_button)
        self.give_back_button = QPushButton("Give writing back")
        self.give_back_button.setObjectName("giveWritingBackSettingsButton")
        self.give_back_button.setToolTip(
            "Start the background server this window took writing from again, and let it write "
            "(offered after Take over writing, while that server is stopped)."
        )
        self.give_back_button.clicked.connect(give_back)
        layout.addWidget(self.give_back_button)
        self.show_state(WRITING_HERE, can_hand_over=False, can_take_over=False)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(ROW_LABEL, self.actions)

    def show_state(
        self,
        text: str,
        *,
        can_hand_over: bool,
        can_take_over: bool,
        can_check: bool = False,
        can_give_back: bool = False,
    ) -> None:
        self.status.setText(text)
        self.hand_over_button.setVisible(can_hand_over)
        self.take_over_button.setVisible(can_take_over)
        self.check_button.setVisible(can_check)
        self.give_back_button.setVisible(can_give_back)
