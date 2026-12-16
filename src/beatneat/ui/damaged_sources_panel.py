"""Review's "Damaged sources" queue section (0.7.40).

Lists every damaged source retained for manual review (``domain.source_damage``), with or
without a research proposal, says in plain language what the audit found and what the reviewer
can do, and links each row to the Library or to its proposal. It never approves or writes
anything: BeatNeat does not write a damaged source automatically.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, Qt, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import SessionFactory
from beatneat.domain.source_damage import (
    DAMAGED_SOURCE_BADGE,
    DAMAGED_SOURCE_GUIDANCE,
    SOURCE_INTEGRITY_LABELS,
)
from beatneat.ui.table_widgets import attach_empty_state, remember_table_layout

_COLUMNS = ("File", "Artist", "Title", "Album", "Damage", "Proposal")
_PATH_ROLE = int(Qt.ItemDataRole.UserRole)
# 0.8.59 (design decision 5A): the good news of an empty list, in its EmptyState (neutral).
EMPTY_TITLE = "No damaged files"
EMPTY_TEXT = "Every audited file is readable or only needs its truncated final frame repaired."


@dataclass(frozen=True, slots=True)
class DamagedSourceRow:
    """One damaged source as the Review section shows it."""

    path: Path
    artist: str | None
    title: str | None
    album: str | None
    findings: tuple[str, ...]
    proposal: str | None = None


def damaged_source_tooltip(findings: Sequence[str], *, path: Path | None = None) -> str:
    """The badge's tooltip: what the audit found and what the reviewer can do."""

    lines = [] if path is None else [str(path)]
    lines.append(f"{DAMAGED_SOURCE_BADGE} · {SOURCE_INTEGRITY_LABELS['damaged']}")
    lines.extend(f"• {finding}" for finding in findings)
    lines.append(DAMAGED_SOURCE_GUIDANCE)
    return "\n".join(lines)


class DamagedSourcesPanel(QWidget):
    """Table of damaged sources, the selected source's damage, and its two navigation actions."""

    show_in_library_requested = Signal(str)
    open_proposal_requested = Signal(str)

    def __init__(
        self,
        documentation_button: Callable[[], QWidget] | None = None,
        parent: QWidget | None = None,
        *,
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("reviewDamagedSourcesPanel")
        self.setAccessibleName("Damaged sources retained for manual review")
        self._rows: list[DamagedSourceRow] = []
        # 0.8.59: the list's empty state shows once its rows were set (never before the read).
        self._loaded = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(8)

        heading_row = QHBoxLayout()
        self.heading = QLabel("Damaged sources · retained for manual review")
        self.heading.setObjectName("reviewDamagedSourcesTitle")
        self.heading.setAccessibleName("Damaged sources retained for manual review")
        heading_row.addWidget(self.heading, 1)
        if documentation_button is not None:
            heading_row.addWidget(documentation_button())
        layout.addLayout(heading_row)

        self.guidance = QLabel(
            "Their audio-integrity audit found damage a tag write cannot fix. "
            + DAMAGED_SOURCE_GUIDANCE
        )
        self.guidance.setObjectName("reviewDamagedSourcesGuidance")
        self.guidance.setAccessibleName("What to do with a damaged source")
        self.guidance.setWordWrap(True)
        layout.addWidget(self.guidance)

        self.model = QStandardItemModel(0, len(_COLUMNS), self)
        self.model.setHorizontalHeaderLabels(list(_COLUMNS))
        self.table = QTableView()
        self.table.setObjectName("reviewDamagedSourcesTable")
        self.table.setAccessibleName("Damaged sources")
        self.table.setModel(self.model)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        for column, width in enumerate((220, 150, 170, 170, 320, 200)):
            self.table.setColumnWidth(column, width)
        self.table.setToolTip(
            "Select a damaged source to see what its audit found. BeatNeat will not write it "
            "automatically."
        )
        remember_table_layout(self.table, session_factory, "review-damaged-sources")
        layout.addWidget(self.table, 1)
        self.empty_state = attach_empty_state(
            self.table,
            lambda: EMPTY_TEXT if self._loaded else "",
            title=lambda: EMPTY_TITLE if self._loaded else "",
        )

        self.detail = QLabel("Select a damaged source to see what its audit found.")
        self.detail.setObjectName("reviewDamagedSourceDetail")
        self.detail.setAccessibleName("Selected damaged source")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        # 0.8.36 (V-07): red only for a damaged file's findings; the good news and the
        # prompt are neutral.
        self.detail.setProperty("tone", "neutral")
        layout.addWidget(self.detail)

        actions = QHBoxLayout()
        actions.addStretch(1)
        self.show_in_library_button = QPushButton("Show in Library")
        self.show_in_library_button.setObjectName("damagedSourceShowInLibraryButton")
        self.show_in_library_button.setAccessibleName("Show the selected damaged source in Library")
        self.show_in_library_button.setToolTip(
            "Open Library filtered to damaged sources with this file selected, to audit it again "
            "after replacing it."
        )
        self.show_in_library_button.setMinimumSize(24, 24)
        self.show_in_library_button.clicked.connect(self._emit_show_in_library)
        actions.addWidget(self.show_in_library_button)
        self.open_proposal_button = QPushButton("Open proposal")
        self.open_proposal_button.setObjectName("damagedSourceOpenProposalButton")
        self.open_proposal_button.setAccessibleName("Open the selected damaged source's proposal")
        self.open_proposal_button.setToolTip(
            "Show this file's research proposal in the Proposals list. It carries the same "
            "Damaged source badge and is approved only on its own."
        )
        self.open_proposal_button.setMinimumSize(24, 24)
        self.open_proposal_button.clicked.connect(self._emit_open_proposal)
        actions.addWidget(self.open_proposal_button)
        layout.addLayout(actions)

        self.table.selectionModel().selectionChanged.connect(self._render_selection)
        self._render_selection()

    @property
    def row_count(self) -> int:
        return len(self._rows)

    def set_rows(self, rows: Sequence[DamagedSourceRow]) -> None:
        """Replace the listed damaged sources, keeping the selected path when it remains."""

        selected = self.selected_path()
        self._rows = list(rows)
        self._loaded = True
        sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        self.model.removeRows(0, self.model.rowCount())
        for index, row in enumerate(self._rows):
            tooltip = damaged_source_tooltip(row.findings, path=row.path)
            cells = [
                QStandardItem(row.path.name),
                QStandardItem(row.artist or "Unknown artist"),
                QStandardItem(row.title or "Unknown title"),
                QStandardItem(row.album or "Unknown album"),
                QStandardItem(
                    row.findings[0] if row.findings else SOURCE_INTEGRITY_LABELS["damaged"]
                ),
                QStandardItem(row.proposal or "No research proposal"),
            ]
            cells[0].setData(index, _PATH_ROLE)
            for cell in cells:
                cell.setToolTip(tooltip)
            self.model.appendRow(cells)
        self.table.setSortingEnabled(sorting)
        self.heading.setText(f"Damaged sources · retained for manual review ({len(self._rows):,})")
        if selected is not None:
            self.select_path(selected)
        self.empty_state.refresh()
        self._render_selection()

    def selected_row(self) -> DamagedSourceRow | None:
        indexes = self.table.selectionModel().selectedRows()
        if not indexes:
            return None
        cell = self.model.item(indexes[0].row(), 0)
        source = cell.data(_PATH_ROLE) if cell is not None else None
        if not isinstance(source, int) or not 0 <= source < len(self._rows):
            return None
        return self._rows[source]

    def selected_path(self) -> Path | None:
        row = self.selected_row()
        return None if row is None else row.path

    def select_path(self, path: Path) -> bool:
        for visible in range(self.model.rowCount()):
            cell = self.model.item(visible, 0)
            source = cell.data(_PATH_ROLE) if cell is not None else None
            if isinstance(source, int) and self._rows[source].path == path:
                self.table.selectionModel().select(
                    self.model.index(visible, 0),
                    QItemSelectionModel.SelectionFlag.ClearAndSelect
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
                return True
        return False

    def _set_detail_tone(self, tone: str) -> None:
        if self.detail.property("tone") == tone:
            return
        self.detail.setProperty("tone", tone)
        style = self.detail.style()
        style.unpolish(self.detail)
        style.polish(self.detail)

    def _render_selection(self, *_args: object) -> None:
        row = self.selected_row()
        self.show_in_library_button.setEnabled(row is not None)
        self.open_proposal_button.setEnabled(row is not None and row.proposal is not None)
        if row is None:
            # 0.8.59: an empty list's good news is its EmptyState; the detail line waits for
            # rows (before the first read it says what the list is for).
            self.detail.setText(
                "Select a damaged source to see what its audit found."
                if self._rows or not self._loaded
                else ""
            )
            self.detail.setVisible(bool(self._rows) or not self._loaded)
            self.detail.setToolTip("")
            self._set_detail_tone("neutral")
            return
        self.detail.show()
        lines = [f"{row.path.name} · {SOURCE_INTEGRITY_LABELS['damaged']}"]
        lines.extend(f"• {finding}" for finding in row.findings)
        lines.append(
            f"Research proposal: {row.proposal}. It is approved only on its own, never by "
            "Approve All."
            if row.proposal is not None
            else "No research proposal: it was never researched or research found nothing."
        )
        self.detail.setText("\n".join(lines))
        self._set_detail_tone("danger")
        self.detail.setToolTip(str(row.path))

    def _emit_show_in_library(self) -> None:
        row = self.selected_row()
        if row is not None:
            self.show_in_library_requested.emit(str(row.path))

    def _emit_open_proposal(self) -> None:
        row = self.selected_row()
        if row is not None and row.proposal is not None:
            self.open_proposal_requested.emit(str(row.path))
