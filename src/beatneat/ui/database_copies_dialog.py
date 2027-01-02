"""Database copies: what BeatNeat keeps beside its database, and how big it is (0.9.13).

The window lists every verified copy that was made before a large change. Nothing is ticked. Its
one button names how many copies and how much go to the Recycle Bin. A file that is not the one
that was shown stays, and so does a copy that something works with now.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.backup_retention import send2trash
from beatneat.application.database_copies import (
    CopyUse,
    DatabaseCopy,
    copy_uses,
    database_copies,
    recycle_copies,
)
from beatneat.db.engine import SessionFactory
from beatneat.ui import messages_database_copies as words
from beatneat.ui.playlist_builder_parts import note
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.storage_sizes import removal_size
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.window_text import format_bytes, local_stamp, safe_status_error

type Found = tuple[tuple[DatabaseCopy, ...], dict[Path, CopyUse]]

_PURPOSES: Final = {
    "upgrade": words.COPIES_UPGRADE,
    "restore": words.COPIES_RESTORE,
    "compaction": words.COPIES_COMPACTION,
    "move": words.COPIES_MOVE,
}


def copies_text(data_dir: Path) -> str:
    """How many copies there are and how big they are, for the row in Settings."""

    copies = database_copies(data_dir)
    if not copies:
        return words.COPIES_NONE()
    return words.COPIES_COUNT(
        n=len(copies), size=format_bytes(sum(copy.size_bytes for copy in copies))
    )


class DatabaseCopiesDialog(QDialog):
    # The list in Settings is another one now.
    copies_changed = Signal()

    def __init__(
        self,
        sessions: SessionFactory,
        data_dir: Path,
        *,
        blocker: Callable[[], str] = str,
        recycle: Callable[[Path], None] = send2trash,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._sessions = sessions
        self._data_dir = data_dir
        self._blocker = blocker
        self._recycle = recycle
        self._found: Found = ((), {})
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._answered)
        self._runner.failed.connect(self._failed)
        self.setObjectName("databaseCopiesDialog")
        self.setWindowTitle(words.COPIES_TITLE())
        self.setMinimumWidth(640)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 18)
        column.setSpacing(12)
        title = QLabel(words.COPIES_TITLE())
        title.setProperty("typeStyle", "title")
        column.addWidget(title)
        column.addWidget(note(words.COPIES_NOTE()))
        self.copies = QTreeWidget()
        self.copies.setObjectName("databaseCopiesList")
        self.copies.setAccessibleName(words.COPIES_TITLE())
        self.copies.setHeaderLabels(
            [words.COPIES_BEFORE(), words.COPIES_DATE(), words.COPIES_SIZE()]
        )
        self.copies.setRootIsDecorated(False)
        self.copies.setSelectionMode(QTreeWidget.SelectionMode.NoSelection)
        explain_cut_titles(self.copies.header())
        self.copies.header().setStretchLastSection(False)
        self.copies.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for number in (1, 2):
            self.copies.header().setSectionResizeMode(
                number, QHeaderView.ResizeMode.ResizeToContents
            )
        self.copies.itemChanged.connect(lambda _item, _column: self._show_button())
        column.addWidget(self.copies, 1)
        self.uses = note()
        column.addWidget(self.uses)
        self.status = QLabel()
        self.status.setObjectName("databaseCopiesStatus")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        column.addWidget(self.status)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.close_button = QPushButton(words.COPIES_CLOSE())
        self.close_button.clicked.connect(self.close)
        self.recycle_button = QPushButton()
        self.recycle_button.setObjectName("databaseCopiesRecycle")
        self.recycle_button.clicked.connect(self._recycle_chosen)
        for button in (self.close_button, self.recycle_button):
            button.setProperty("actionIcon", "none")
            button.setAutoDefault(False)
        row.addWidget(self.close_button)
        row.addWidget(note(words.COPIES_SPACE()), 1)
        row.addWidget(self.recycle_button)
        column.addLayout(row)
        self._show_button()

    def open_now(self) -> None:
        self.open()
        self._look()

    @property
    def busy(self) -> bool:
        return self._runner.busy

    def done(self, result: int) -> None:
        if self._runner.phase == "look":
            self._runner.discard()
        super().done(result)

    def chosen(self) -> tuple[DatabaseCopy, ...]:
        return tuple(
            copy
            for number, copy in enumerate(self._found[0])
            if (item := self.copies.topLevelItem(number)) is not None
            and item.checkState(0) == Qt.CheckState.Checked
        )

    def _look(self) -> None:
        def look(_progress: object) -> Found:
            copies = database_copies(self._data_dir)
            return copies, copy_uses(self._sessions, copies)

        self._runner.start("look", look)
        self._show_button()

    def _recycle_chosen(self) -> None:
        chosen = self.chosen()
        if reason := self._blocker():
            self.status.setText(reason)
            return
        if not chosen:
            return
        self._runner.start(
            "recycle",
            lambda _progress: (
                recycle_copies(self._sessions, chosen, self._recycle),
                len(chosen),
            ),
        )
        self._show_button()

    @Slot(str, object)
    def _answered(self, phase: str, result: tuple[object, object]) -> None:
        if phase == "look":
            self._found = result  # type: ignore[assignment]
            self._show_copies()
        else:
            recycled, wanted = (int(str(count)) for count in result)
            said = [words.COPIES_DONE(n=recycled)] if recycled else []
            if wanted > recycled:
                said.append(words.COPIES_STAYED(n=wanted - recycled))
            self.status.setText(" ".join(said))
            self.copies_changed.emit()
            self._look()
        self._show_button()

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        self.status.setText(safe_status_error(message))
        if phase == "recycle":  # some may have gone before the one that didn't
            self.copies_changed.emit()
            self._look()
        self._show_button()

    def _show_copies(self) -> None:
        copies, uses = self._found
        self.copies.blockSignals(True)
        self.copies.clear()
        notes = []
        for copy in copies:
            use = uses[copy.path]
            item = QTreeWidgetItem(
                [
                    _PURPOSES[copy.purpose](),
                    local_stamp(copy.made_at),
                    format_bytes(copy.size_bytes),
                ]
            )
            item.setTextAlignment(2, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            item.setToolTip(0, str(copy.path))
            item.setCheckState(0, Qt.CheckState.Unchecked)
            if use.needed:
                item.setDisabled(True)
                item.setText(0, f"{item.text(0)} · {words.COPIES_IN_USE()}")
            if use.undo_folder is not None:
                notes.append(words.COPIES_UNDO(folder=use.undo_folder))
            self.copies.addTopLevelItem(item)
        self.copies.blockSignals(False)
        self.uses.setText("\n".join(notes))
        self.uses.setVisible(bool(notes))

    def _show_button(self) -> None:
        chosen = self.chosen()
        self.recycle_button.setEnabled(bool(chosen) and not self._runner.busy)
        self.recycle_button.setText(
            words.COPIES_RECYCLE_CHOSEN(
                n=len(chosen), size=removal_size(sum(copy.size_bytes for copy in chosen))
            )
            if chosen
            else words.COPIES_RECYCLE()
        )


__all__ = ["DatabaseCopiesDialog", "copies_text"]
