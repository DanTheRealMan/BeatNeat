"""The desktop's selected-track research tool.

0.8.58: research writes no file (its results become proposals that Review
decides and applies), so it shows the three read-only steps of the Tools page: Choose what to
check (the tracks selected in Library), Run (the research job) and Results (each track's
proposal and evidence, with Open in Review). It had five, with a Preview and an Apply that
only pointed at Review.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import SessionFactory
from beatneat.ui.job_controls import JobControlBar
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.tool_catalog import tool_steps
from beatneat.ui.tool_run import STEP_CHOOSE, STEP_RESULTS, STEP_RUN, StepIndicator
from beatneat.ui.window_jobs import WindowJob

RESEARCH_RESULTS_FIT = TableFit(
    elastic={0: 5, 1: 5, 2: 4, 3: 5, 4: 4, 5: 3, 6: 4, 7: 6, 8: 4},
)


class ResearchPage(QFrame):
    """Selected-track research and handoff of sourced proposals to Review."""

    back_requested = Signal()
    research_requested = Signal()
    deep_research_requested = Signal()
    library_requested = Signal()
    proposal_requested = Signal(str)

    def __init__(
        self,
        jobs: Callable[[], list[WindowJob[Any]]],
        parent: QWidget | None = None,
        *,
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("researchWorkspace")
        self.setAccessibleName("Original album research tool")
        self._has_results = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        header = QHBoxLayout()
        self.back_button = QPushButton("Back to Tools")
        self.back_button.setObjectName("researchBackButton")
        self.back_button.setProperty("kind", "quiet")
        self.back_button.clicked.connect(self.back_requested)
        header.addWidget(self.back_button)
        header.addStretch(1)
        layout.addLayout(header)
        title = QLabel("Research")
        title.setObjectName("researchTitle")
        layout.addWidget(title)
        summary = QLabel(
            "Research selected fingerprinted tracks against AcoustID and the complete paged "
            "MusicBrainz release chronology. Compilation, greatest-hits, remix, live, soundtrack, "
            "and similar secondary contexts are excluded from original-album proposals. Deep "
            "Research can also resolve unresolved tracks from filenames, current tags, known "
            "versions, and local-versus-reference duration."
        )
        summary.setWordWrap(True)
        layout.addWidget(summary)
        # The catalog's declaration (research writes nothing) gives its three steps.
        self.steps = StepIndicator(names=tool_steps("research"))
        layout.addWidget(self.steps)
        self.status = QLabel(
            "Select one or more fingerprinted rows in Library, then run research here. Results "
            "are saved as sourced proposals in Review; research never writes to an MP3."
        )
        self.status.setObjectName("researchBoundary")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("researchResultsSplitter")
        results_panel = QFrame()
        results_panel.setObjectName("researchResultsPanel")
        results_layout = QVBoxLayout(results_panel)
        results_layout.setContentsMargins(0, 0, 0, 0)
        results_heading = QLabel("Selected track research")
        results_heading.setObjectName("panelTitle")
        results_layout.addWidget(results_heading)
        self.results_model = QStandardItemModel(0, 9, self)
        self.results_model.setHorizontalHeaderLabels(
            [
                "File",
                "Proposed title",
                "Artist",
                "Original album",
                "Original date",
                "Confidence",
                "Cover art",
                "Evidence",
                "Duration check",
            ]
        )
        self.results_table = QTableView()
        self.results_table.setObjectName("researchResultsTable")
        self.results_table.setAccessibleName("Detailed selected-track research results")
        self.results_table.setModel(self.results_model)
        self.results_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.results_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.results_table.setSortingEnabled(True)
        self.results_table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        header_view = self.results_table.horizontalHeader()
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header_view.setMinimumSectionSize(56)
        widths = (210, 190, 170, 190, 105, 95, 140, 320, 145)
        for column, width in enumerate(widths):
            self.results_table.setColumnWidth(column, width)
        # 0.8.15: the columns fit the panel beside the detail (ui/table_fit.py).
        fit_table(self.results_table, RESEARCH_RESULTS_FIT, default_widths=widths)
        remember_table_layout(self.results_table, session_factory, "research-results")
        self.results_table.selectionModel().selectionChanged.connect(
            lambda *_args: self._show_selected_result()
        )
        results_layout.addWidget(self.results_table, 1)
        splitter.addWidget(results_panel)

        detail_panel = QFrame()
        detail_panel.setObjectName("researchDetailPanel")
        detail_layout = QVBoxLayout(detail_panel)
        detail_layout.setContentsMargins(16, 16, 16, 16)
        detail_heading = QLabel("Research detail")
        detail_heading.setObjectName("panelTitle")
        detail_layout.addWidget(detail_heading)
        self.detail_title = QLabel("Select a researched track")
        self.detail_title.setObjectName("researchDetailTitle")
        self.detail_title.setWordWrap(True)
        self.detail_title.setTextFormat(Qt.TextFormat.PlainText)
        detail_layout.addWidget(self.detail_title)
        self.detail_artwork = QLabel("Cover art will be linked from the persisted release result.")
        self.detail_artwork.setObjectName("researchArtworkPreview")
        self.detail_artwork.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail_artwork.setWordWrap(True)
        self.detail_artwork.setMinimumHeight(150)
        detail_layout.addWidget(self.detail_artwork)
        self.detail_evidence = QLabel(
            "Provider evidence, chronology, conflicts, and artwork availability appear here."
        )
        self.detail_evidence.setObjectName("researchEvidenceDetail")
        self.detail_evidence.setWordWrap(True)
        self.detail_evidence.setTextFormat(Qt.TextFormat.PlainText)
        self.detail_evidence.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        detail_layout.addWidget(self.detail_evidence, 1)
        self.open_proposal_button = QPushButton("Open in Review")
        self.open_proposal_button.setObjectName("openResearchProposalButton")
        self.open_proposal_button.setProperty("kind", "primary")
        self.open_proposal_button.setEnabled(False)
        self.open_proposal_button.setToolTip(
            "Open this persisted proposal in Review and load its ranked cover-art candidates."
        )
        self.open_proposal_button.clicked.connect(self._open_selected_proposal)
        splitter.addWidget(detail_panel)
        splitter.setSizes([700, 420])
        layout.addWidget(splitter, 1)
        actions = QHBoxLayout()
        library = QPushButton("Choose tracks in Library")
        library.setToolTip("Open Library and select fingerprinted tracks to research.")
        library.clicked.connect(self.library_requested)
        actions.addWidget(library)
        self.research_button = QPushButton("Research selected tracks")
        self.research_button.setObjectName("researchSelectedTracksButton")
        self.research_button.setToolTip(
            "Search fingerprint and structured release evidence, then create Review proposals."
        )
        self.research_button.clicked.connect(self.research_requested)
        actions.addWidget(self.research_button)
        self.deep_research_button = QPushButton("Deep research unresolved tracks")
        self.deep_research_button.setObjectName("deepResearchButton")
        self.deep_research_button.setProperty("kind", "quiet")
        self.deep_research_button.setAccessibleName("Deep research selected unresolved tracks")
        self.deep_research_button.setToolTip(
            "Progressively search filename and current-tag clues, compare expected recording "
            "length and known variants, and save sourced proposals for Review."
        )
        self.deep_research_button.clicked.connect(self.deep_research_requested)
        actions.addWidget(self.deep_research_button)
        actions.addStretch(1)
        actions.addWidget(self.open_proposal_button)
        layout.addLayout(actions)
        self.job_controls = JobControlBar("researchTool", jobs)
        layout.addWidget(self.job_controls)
        self._jobs = jobs
        self.refresh_job()

    def set_origin(self, origin: str | None) -> None:
        self.back_button.setText(f"Back to {origin or 'Tools'}")

    def refresh_job(self) -> None:
        self.job_controls.refresh()
        active = self._active()
        self.research_button.setEnabled(not active)
        self.deep_research_button.setEnabled(not active)
        self._sync_step()
        self._update_actions()

    def _active(self) -> bool:
        return any(job.active() for job in self._jobs())

    def _sync_step(self) -> None:
        """Choose what to check, Run while research runs, then Results."""

        step = STEP_RUN if self._active() else STEP_RESULTS if self._has_results else STEP_CHOOSE
        if step != self.steps.current:
            self.steps.set_current(step)

    def set_status(self, message: str) -> None:
        self.status.setText(message)

    def set_pending_tracks(self, paths: tuple[Path, ...]) -> None:
        self._has_results = False
        self._sync_step()
        self.results_model.removeRows(0, self.results_model.rowCount())
        for path in paths:
            file_item = QStandardItem(path.name)
            file_item.setData(str(path), Qt.ItemDataRole.UserRole)
            self.results_model.appendRow(
                [
                    file_item,
                    QStandardItem("Research pending"),
                    QStandardItem("—"),
                    QStandardItem("—"),
                    QStandardItem("—"),
                    QStandardItem("—"),
                    QStandardItem("Pending"),
                    QStandardItem("Fingerprint and provider evidence will be recorded here."),
                    QStandardItem("Pending"),
                ]
            )
        if self.results_model.rowCount():
            self.results_table.selectRow(0)
        self._update_actions()

    def set_results(self, rows: tuple[tuple[str, ...], ...]) -> None:
        """Render persisted proposal summaries supplied by the application boundary."""

        self._has_results = True
        self._sync_step()
        self.results_model.removeRows(0, self.results_model.rowCount())
        for values in rows:
            if len(values) not in {9, 10}:
                continue
            if len(values) == 9:
                path, title, artist, album, date, confidence, artwork, evidence, detail = values
                duration = "See evidence"
            else:
                (
                    path,
                    title,
                    artist,
                    album,
                    date,
                    confidence,
                    artwork,
                    evidence,
                    duration,
                    detail,
                ) = values
            items = [
                QStandardItem(Path(path).name),
                QStandardItem(title),
                QStandardItem(artist),
                QStandardItem(album),
                QStandardItem(date),
                QStandardItem(confidence),
                QStandardItem(artwork),
                QStandardItem(evidence),
                QStandardItem(duration),
            ]
            items[0].setData(path, Qt.ItemDataRole.UserRole)
            items[0].setData(detail, Qt.ItemDataRole.UserRole + 1)
            for item in items:
                item.setEditable(False)
                item.setToolTip(detail)
            self.results_model.appendRow(items)
        if self.results_model.rowCount():
            self.results_table.selectRow(0)
        else:
            self.detail_title.setText("No current proposal was produced")
            self.detail_artwork.setText("No cover-art release was identified.")
            self.detail_evidence.setText(
                "The provider outcome remains recorded as unresolved or blocked in Library."
            )
            self.open_proposal_button.setEnabled(False)
        self._update_actions()

    def _show_selected_result(self) -> None:
        selected = self.results_table.selectionModel().selectedRows()
        if len(selected) != 1:
            self._update_actions()
            return
        row = selected[0].row()
        file_item = self.results_model.item(row, 0)
        title = self.results_model.item(row, 1).text()
        artist = self.results_model.item(row, 2).text()
        album = self.results_model.item(row, 3).text()
        confidence = self.results_model.item(row, 5).text()
        artwork = self.results_model.item(row, 6).text()
        duration = self.results_model.item(row, 8).text()
        path = file_item.data(Qt.ItemDataRole.UserRole) or file_item.text()
        detail = file_item.data(Qt.ItemDataRole.UserRole + 1)
        self.detail_title.setText(f"{artist} — {title}\n{album}")
        self.detail_artwork.setText(artwork)
        evidence = (
            detail if isinstance(detail, str) and detail else self.results_model.item(row, 7).text()
        )
        self.detail_evidence.setText(
            f"{path}\nConfidence {confidence} · Duration {duration}\n\n{evidence}"
        )
        self._update_actions()

    def _selected_proposal_path(self) -> str | None:
        selected = self.results_table.selectionModel().selectedRows()
        if len(selected) != 1:
            return None
        row = selected[0].row()
        if self.results_model.item(row, 1).text() == "Research pending":
            return None
        path = self.results_model.item(row, 0).data(Qt.ItemDataRole.UserRole)
        return path if isinstance(path, str) and path else None

    def _update_actions(self) -> None:
        path = self._selected_proposal_path()
        kind = "quiet" if path else "primary"
        if self.research_button.property("kind") != kind:
            self.research_button.setProperty("kind", kind)
            restyle(self.research_button)
        # A result's saved proposal opens in Review, where it is decided; nothing to preview.
        self.open_proposal_button.setVisible(path is not None)
        self.open_proposal_button.setEnabled(path is not None)

    def _open_selected_proposal(self) -> None:
        path = self._selected_proposal_path()
        if path is not None:
            self.proposal_requested.emit(path)
