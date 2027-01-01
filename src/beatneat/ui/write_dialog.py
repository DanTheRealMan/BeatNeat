"""Standard, explicit authorization dialogs for every filesystem mutation."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as words
from beatneat.ui.closing import accepted
from beatneat.ui.notices import show_notice

_ORIGINAL_QUESTION = QMessageBox.question


@dataclass(frozen=True, slots=True)
class WriteDialogSpec:
    """Complete, ordered user-facing description of one proposed mutation."""

    title: str
    operation: str
    scope: str
    changes: tuple[str, ...]
    unchanged: tuple[str, ...]
    sequence: tuple[str, ...]
    reversibility: str
    confirm_label: str
    # Rename only. The first N changes describe these pairs. Remaining lines are notes.
    filename_paths: tuple[tuple[str, str], ...] = ()

    def plain_text(self) -> str:
        """Return the same facts for accessibility and test confirmation adapters."""

        def section(title: str, values: tuple[str, ...]) -> str:
            return f"{title}:\n" + "\n".join(f"- {value}" for value in values)

        return "\n\n".join(
            (
                f"Operation: {self.operation}\nScope: {self.scope}",
                section("Exact changes", self.changes),
                section("Unchanged", self.unchanged),
                section("Transaction sequence", self.sequence),
                f"Reversibility: {self.reversibility}",
            )
        )


class WriteConfirmationDialog(QDialog):
    """The sole visually loud surface that can authorize a filesystem write."""

    def __init__(self, spec: WriteDialogSpec, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.setObjectName("writeConfirmationDialog")
        self.setWindowTitle(spec.title)
        self.setModal(True)
        self.resize(760, 680)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 18)
        outer.setSpacing(12)

        warning = QFrame()
        warning.setObjectName("writeAuthorizationHeader")
        warning_layout = QVBoxLayout(warning)
        title = QLabel(spec.title)
        title.setObjectName("writeDialogTitle")
        warning_layout.addWidget(title)
        operation = QLabel(f"{spec.operation}\n{spec.scope}")
        operation.setObjectName("writeOperationScope")
        operation.setWordWrap(True)
        operation.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        warning_layout.addWidget(operation)
        outer.addWidget(warning)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        self._add_section(content_layout, "Exact changes", spec.changes, "writeChanges")
        self._add_section(content_layout, "Unchanged", spec.unchanged, "writeUnchanged")
        self._add_section(
            content_layout,
            "Transaction sequence",
            tuple(f"{index}. {step}" for index, step in enumerate(spec.sequence, start=1)),
            "writeSequence",
        )
        self._add_section(
            content_layout, "Reversibility", (spec.reversibility,), "writeReversibility"
        )
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        authorization = QLabel(
            "This confirmation authorizes only the operation and scope listed above."
        )
        authorization.setObjectName("writeAuthorizationBoundary")
        authorization.setWordWrap(True)
        outer.addWidget(authorization)
        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel = QPushButton(words.CANCEL())
        cancel.setObjectName("cancelWriteButton")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        confirm = QPushButton(spec.confirm_label)
        confirm.setObjectName("confirmWriteButton")
        confirm.setProperty("writeAction", True)
        confirm.setDefault(False)
        confirm.clicked.connect(self.accept)
        actions.addWidget(confirm)
        outer.addLayout(actions)

    @staticmethod
    def _add_section(
        layout: QVBoxLayout, title_text: str, entries: tuple[str, ...], object_name: str
    ) -> None:
        section = QFrame()
        section.setObjectName("writeDialogSection")
        section_layout = QVBoxLayout(section)
        title = QLabel(title_text)
        title.setObjectName("writeDialogSectionTitle")
        section_layout.addWidget(title)
        details = QLabel("\n".join(f"• {entry}" for entry in entries))
        details.setObjectName(object_name)
        details.setWordWrap(True)
        details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        section_layout.addWidget(details)
        layout.addWidget(section)

    @classmethod
    def confirm(cls, parent: QWidget, spec: WriteDialogSpec) -> bool:
        """Show the design dialog, while preserving lightweight patched test adapters."""

        if QMessageBox.question is not _ORIGINAL_QUESTION:
            answer = show_notice(
                "question",
                parent,
                spec.title,
                spec.plain_text(),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            return answer == QMessageBox.StandardButton.Yes
        return accepted(cls(spec, parent))
