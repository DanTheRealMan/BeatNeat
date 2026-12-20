"""The shared Tools shell for workflows with their own forms."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as labels
from beatneat.ui.tool_run import STEP_NAMES, StepIndicator, bind_tool_keys
from beatneat.ui.tool_run_labels import back_to, form_title


class ToolFormPage(QWidget):
    """Use the Tools header, steps and navigation around a stateful tool form."""

    back_requested = Signal()
    help_requested = Signal(str)

    def __init__(
        self,
        title: str,
        help_topic: str,
        form: QWidget,
        *,
        steps: tuple[str, ...] = STEP_NAMES,
        indicator: StepIndicator | None = None,
        write_step: str | None = None,
        write_description: str = "Changes files.",
        writing: Callable[[], bool] | None = None,
        primary_buttons: tuple[QPushButton, ...] = (),
    ) -> None:
        super().__init__()
        self.setObjectName("toolRunPage")
        title = form_title(title)
        self.setAccessibleName(title)
        self._writing = writing
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setObjectName("toolRunScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        body.setObjectName("toolRunBody")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        self.back_button = QPushButton()
        self.back_button.setObjectName("toolRunBackButton")
        self.back_button.setProperty("kind", "quiet")
        self.back_button.setProperty("actionIcon", "none")
        self.back_button.clicked.connect(self.back_requested)
        self.set_origin(None)
        layout.addWidget(self.back_button, 0, Qt.AlignmentFlag.AlignLeft)

        heading = QHBoxLayout()
        label = QLabel(title)
        label.setObjectName("toolRunTitle")
        label.setWordWrap(True)
        heading.addWidget(label, 1)
        help_button = QPushButton(labels.TOOL_RUN_HELP())
        help_button.setObjectName("toolRunHelpButton")
        help_button.setProperty("kind", "quiet")
        help_button.setProperty("actionIcon", "none")
        help_button.clicked.connect(lambda: self.help_requested.emit(help_topic))
        heading.addWidget(help_button)
        layout.addLayout(heading)

        self.steps = indicator or StepIndicator(
            names=steps, write_step=write_step, write_description=write_description
        )
        self.steps.setObjectName("toolRunSteps")
        layout.addWidget(self.steps)
        self.form = form
        layout.addWidget(form, 1)
        bind_tool_keys(self, self.back_button, *primary_buttons)

    @property
    def writing(self) -> bool:
        return self._writing is not None and self._writing()

    def set_origin(self, origin: str | None) -> None:
        text = back_to(origin)
        self.back_button.setText(text)
        self.back_button.setAccessibleName(text)
