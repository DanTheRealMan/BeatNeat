"""The step-level journal: every decision, transaction event and recovery item (History).

0.8.9 (Activity and Tools): Activity replaced the History workspace. This view is Activity's
**All journal entries** page (and the target of a row's journal fold): the seven former History
tabs, unchanged, plus **Recent jobs**, the former transaction drawer's table. Times are local.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableView,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from beatneat.db.engine import SessionFactory
from beatneat.ui.documentation_workspace import DocumentationLinkButton
from beatneat.ui.page_controls import PageControls
from beatneat.ui.table_fit import TableFit, install_fit_menu
from beatneat.ui.table_widgets import (
    PersistentTableBehavior,
    SortableHeaderView,
    attach_empty_state,
)


@dataclass(frozen=True, slots=True)
class HistoryCallbacks:
    """Controller operations used by the immutable History surface."""

    refresh: Callable[[], None]
    request_page: Callable[[int], None]
    change_page_size: Callable[[int], None]
    open_recovery_in_review: Callable[[], None]
    reconcile_recovery_inventory: Callable[[], None]
    sort_artwork: Callable[[int, bool], None]
    sort_bulk_files: Callable[[int, bool], None]
    sort_files: Callable[[int, bool], None]
    sort_reviews: Callable[[int, bool], None]
    undo_artwork: Callable[[], None]
    undo_bulk_files: Callable[[], None]
    undo_files: Callable[[], None]
    undo_filenames: Callable[[], None]
    # 0.8.61: Check and resolve (ui/recovery_check_dialog) for the selected entries.
    check_recovery_entries: Callable[[], None] = lambda: None
    check_earlier_failures: Callable[[], None] = lambda: None


# 0.8.15: the journal's columns fit Activity's width (ui/table_fit.py). Paths, details and
# operation ids share it (their text is elided, the whole value shows on hover); times, states
# and counts keep their content width.
_OCCURRED = "0000-00-00 00:00:00"
OPERATION_HISTORY_FIT: Final = TableFit(
    elastic={0: 10, 3: 14, 4: 14}, compact={1: "Completed", 2: _OCCURRED}
)
ARTWORK_HISTORY_FIT: Final = TableFit(elastic={0: 10, 2: 14, 3: 8, 4: 8}, compact={1: _OCCURRED})
FILE_HISTORY_FIT: Final = TableFit(
    elastic={0: 8, 2: 10, 3: 10, 4: 6, 5: 6, 6: 6}, compact={1: _OCCURRED}
)
FILENAME_HISTORY_FIT: Final = TableFit(
    elastic={0: 8, 3: 10, 4: 10, 5: 6, 6: 6}, compact={1: _OCCURRED, 2: "0,000"}
)
BULK_HISTORY_FIT: Final = TableFit(
    elastic={0: 10, 2: 8, 4: 8, 5: 8, 6: 10}, compact={1: _OCCURRED, 3: "0,000"}
)
REVIEW_HISTORY_FIT: Final = TableFit(
    elastic={0: 6, 2: 10, 3: 10, 4: 6, 5: 4, 6: 5}, compact={1: _OCCURRED}
)
RECOVERY_ATTENTION_FIT: Final = TableFit(
    elastic={0: 8, 1: 8, 3: 12, 4: 6, 5: 6, 6: 12}, compact={2: _OCCURRED}
)
# The former transaction drawer's Recent jobs table (Job, State, Progress, Errors, Updated, Scope).
RECENT_JOBS_FIT: Final = TableFit(
    elastic={0: 8, 5: 14}, compact={1: "Completed", 2: "0,000 / 0,000", 3: "0,000", 4: _OCCURRED}
)


class HistoryWorkspace(QWidget):
    """Tabbed immutable decision and write-transaction history."""

    documentation_requested = Signal(str)

    def __init__(
        self,
        session_factory: SessionFactory,
        callbacks: HistoryCallbacks,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._session_factory = session_factory
        self._callbacks = callbacks
        self.setObjectName("historyPage")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.setSpacing(12)

        title_row = QHBoxLayout()
        title = QLabel("All journal entries")
        title.setObjectName("historyTitle")
        title.setAccessibleName("All journal entries: decisions, transactions and recovery")
        title_row.addWidget(title)
        title_row.addStretch(1)
        title_row.addWidget(
            DocumentationLinkButton(
                "history", lambda section: self.documentation_requested.emit(section)
            )
        )
        refresh = QPushButton("Refresh")
        refresh.setObjectName("refreshReviewHistoryButton")
        refresh.setAccessibleName("Refresh the journal")
        refresh.setToolTip("Read the decisions, transaction events and recovery items again.")
        refresh.clicked.connect(callbacks.refresh)
        title_row.addWidget(refresh)
        layout.addLayout(title_row)

        self.review_history_safety = QLabel(
            "Immutable decisions and transaction steps, times local · the journal is evidence: "
            "nothing here authorizes a write."
        )
        self.review_history_safety.setObjectName("reviewHistorySafety")
        self.review_history_safety.setWordWrap(True)
        layout.addWidget(self.review_history_safety)

        self.recovery_attention_banner = QWidget()
        self.recovery_attention_banner.setObjectName("recoveryAttentionBanner")
        recovery_banner_layout = QHBoxLayout(self.recovery_attention_banner)
        recovery_banner_layout.setContentsMargins(0, 0, 0, 0)
        self.recovery_attention_banner_text = QLabel("No transaction recovery attention required.")
        self.recovery_attention_banner_text.setObjectName("recoveryAttentionBannerText")
        self.recovery_attention_banner_text.setWordWrap(True)
        self.recovery_attention_banner_text.setProperty("tone", "danger")
        recovery_banner_layout.addWidget(self.recovery_attention_banner_text, 1)
        self.open_recovery_attention_button = QPushButton("View Recovery Items")
        self.open_recovery_attention_button.setObjectName("openRecoveryAttentionButton")
        self.open_recovery_attention_button.setAccessibleName("Open transaction recovery attention")
        self.open_recovery_attention_button.setToolTip(
            "Show the exact current operations behind the startup recovery warning."
        )
        recovery_banner_layout.addWidget(self.open_recovery_attention_button)
        self.recovery_attention_banner.hide()
        layout.addWidget(self.recovery_attention_banner)

        self.history_tabs = QTabWidget()
        self.history_tabs.setObjectName("historyTabs")
        self.history_tabs.setAccessibleName("Journal categories")
        decisions_tab, decisions_layout = self._tab("decisionHistoryTab")
        operations_tab, operations_layout = self._tab("operationHistoryTab")
        file_tab, file_layout = self._tab("fileTransactionHistoryTab")
        filename_tab, filename_layout = self._tab("filenameTransactionHistoryTab")
        bulk_file_tab, bulk_file_layout = self._tab("bulkFileTransactionHistoryTab")
        artwork_tab, artwork_layout = self._tab("artworkTransactionHistoryTab")
        recovery_tab, recovery_layout = self._tab("recoveryAttentionHistoryTab")
        self.history_tabs.addTab(decisions_tab, "Decisions")
        self.history_tabs.addTab(operations_tab, "Operations")
        self.history_tabs.addTab(file_tab, "File transactions")
        self.history_tabs.addTab(filename_tab, "Filename transactions")
        self.history_tabs.addTab(bulk_file_tab, "Batch transactions")
        self.history_tabs.addTab(artwork_tab, "Artwork transactions")
        self.history_tabs.addTab(recovery_tab, "Recovery attention")
        self.recovery_attention_tab = recovery_tab
        self.open_recovery_attention_button.clicked.connect(
            lambda: self.history_tabs.setCurrentWidget(self.recovery_attention_tab)
        )
        layout.addWidget(self.history_tabs, 1)

        self.recovery_attention_status = QLabel("Checking current transaction state…")
        self.recovery_attention_status.setObjectName("recoveryAttentionHistoryStatus")
        self.recovery_attention_status.setWordWrap(True)
        recovery_layout.addWidget(self.recovery_attention_status)
        recovery_explanation = QLabel(
            "These are current transaction heads, not every historical warning. Projection "
            "items mean a verified file write may already be durable while Library or Review "
            "still needs reconciliation. Activity never authorizes another file write."
        )
        recovery_explanation.setObjectName("recoveryAttentionExplanation")
        recovery_explanation.setWordWrap(True)
        recovery_layout.addWidget(recovery_explanation)
        recovery_actions = QHBoxLayout()
        self.recovery_resolution_guidance = QLabel(
            "Select one or more rows to see the safe resolution available for each item."
        )
        self.recovery_resolution_guidance.setObjectName("recoveryResolutionGuidance")
        self.recovery_resolution_guidance.setWordWrap(True)
        recovery_actions.addWidget(self.recovery_resolution_guidance, 1)
        self.open_recovery_items_in_review_button = QPushButton("Open in Review")
        self.open_recovery_items_in_review_button.setObjectName("openRecoveryItemsInReviewButton")
        self.open_recovery_items_in_review_button.setToolTip(
            "Open affected files in Review. Activity never authorizes a media write."
        )
        self.open_recovery_items_in_review_button.setEnabled(False)
        self.open_recovery_items_in_review_button.clicked.connect(callbacks.open_recovery_in_review)
        recovery_actions.addWidget(self.open_recovery_items_in_review_button)
        self.reconcile_recovery_inventory_button = QPushButton("Reconcile inventory")
        self.reconcile_recovery_inventory_button.setObjectName("reconcileRecoveryInventoryButton")
        self.reconcile_recovery_inventory_button.setToolTip(
            "Revalidate an already-durable file and finish only its Library/Review projection. "
            "This does not write media."
        )
        self.reconcile_recovery_inventory_button.setEnabled(False)
        self.reconcile_recovery_inventory_button.clicked.connect(
            callbacks.reconcile_recovery_inventory
        )
        recovery_actions.addWidget(self.reconcile_recovery_inventory_button)
        # 0.8.61: per entry (the selected rows; Enter or a double-click on a row too): each
        # affected file as it is now and the user's own resolution. It changes no file, so it
        # has the normal style.
        self.check_recovery_entries_button = QPushButton("Check and resolve…")
        self.check_recovery_entries_button.setObjectName("checkRecoveryEntriesButton")
        self.check_recovery_entries_button.setAccessibleName("Check and resolve")
        self.check_recovery_entries_button.setToolTip(
            "See each affected file of the selected entries as it is now, and mark what "
            "BeatNeat can't prove as resolved. No file is changed."
        )
        self.check_recovery_entries_button.setEnabled(False)
        self.check_recovery_entries_button.clicked.connect(callbacks.check_recovery_entries)
        recovery_actions.addWidget(self.check_recovery_entries_button)
        recovery_layout.addLayout(recovery_actions)
        self.recovery_attention_model = QStandardItemModel(0, 7, self)
        self.recovery_attention_model.setHorizontalHeaderLabels(
            [
                "Area / Operation",
                "Stage",
                "Occurred",
                "Path / Scope",
                "Operation ID",
                "Event",
                "What It Means",
            ]
        )
        self.recovery_attention_table = self._table(
            "recoveryAttentionHistoryTable",
            "Current transactions requiring recovery attention",
            self.recovery_attention_model,
            (145, 190, 145, 340, 105, 170, 520),
        )
        recovery_layout.addWidget(self.recovery_attention_table, 1)
        earlier = QPushButton("Check earlier failures…")
        earlier.setObjectName("checkEarlierFailuresButton")
        earlier.setAccessibleName("Check earlier failures")
        earlier.setToolTip(
            "Check the files from older conversions, companion file changes and removals "
            "that stopped. Nothing is retried or changed."
        )
        earlier.setMinimumHeight(24)
        earlier.clicked.connect(callbacks.check_earlier_failures)
        recovery_layout.addWidget(earlier, 0, Qt.AlignmentFlag.AlignLeft)

        self.operation_history_status = QLabel("No operational activity loaded.")
        self.operation_history_status.setObjectName("operationHistoryStatus")
        operations_layout.addWidget(self.operation_history_status)
        self.operation_history_model = QStandardItemModel(0, 5, self)
        self.operation_history_model.setHorizontalHeaderLabels(
            ["Operation", "State", "Occurred", "Path", "Details"]
        )
        self.operation_history_table = self._table(
            "operationHistoryTable",
            "Recoverable removal and workflow outcome history",
            self.operation_history_model,
            (170, 105, 150, 340, 500),
        )
        operations_layout.addWidget(self.operation_history_table, 1)

        self.artwork_transaction_status = QLabel("No artwork transaction events loaded.")
        self.artwork_transaction_status.setObjectName("artworkTransactionHistoryStatus")
        artwork_layout.addWidget(self.artwork_transaction_status)
        artwork_actions = QHBoxLayout()
        artwork_actions.addWidget(
            QLabel("Restore the newest eligible artwork transaction from its verified backup.")
        )
        artwork_actions.addStretch(1)
        self.undo_artwork_transaction_button = QPushButton("Undo latest artwork change…")
        self.undo_artwork_transaction_button.setObjectName("undoLatestArtworkTransactionButton")
        self.undo_artwork_transaction_button.setAccessibleName(
            "Undo the latest eligible artwork transaction"
        )
        self.undo_artwork_transaction_button.setToolTip(
            "Restores the exact verified pre-artwork backup after confirmation."
        )
        self.undo_artwork_transaction_button.setProperty(
            "kind", "write"
        )  # 0.8.36 (V-01): Undo writes files
        self.undo_artwork_transaction_button.setEnabled(False)
        self.undo_artwork_transaction_button.clicked.connect(callbacks.undo_artwork)
        artwork_actions.addWidget(self.undo_artwork_transaction_button)
        artwork_layout.addLayout(artwork_actions)
        self.artwork_transaction_model = QStandardItemModel(0, 5, self)
        self.artwork_transaction_model.setHorizontalHeaderLabels(
            ["Event", "Occurred", "Path", "Operation", "Parent"]
        )
        self.artwork_transaction_table = self._table(
            "artworkTransactionHistoryTable",
            "Artwork transaction event history",
            self.artwork_transaction_model,
            (180, 145, 360, 105, 105),
        )
        artwork_layout.addWidget(self.artwork_transaction_table, 1)

        self.file_transaction_status = QLabel("No file transaction events loaded.")
        self.file_transaction_status.setObjectName("fileTransactionHistoryStatus")
        file_layout.addWidget(self.file_transaction_status)
        file_actions = QHBoxLayout()
        file_actions.addWidget(
            QLabel("Restore the newest eligible tag or path transaction from its verified backup.")
        )
        file_actions.addStretch(1)
        self.undo_file_transaction_button = QPushButton("Undo latest tag/path change…")
        self.undo_file_transaction_button.setObjectName("undoLatestFileTransactionButton")
        self.undo_file_transaction_button.setAccessibleName(
            "Undo the latest eligible tag or path transaction"
        )
        self.undo_file_transaction_button.setToolTip(
            "Restores the exact verified pre-Apply backup and original path after confirmation."
        )
        self.undo_file_transaction_button.setProperty(
            "kind", "write"
        )  # 0.8.36 (V-01): Undo writes files
        self.undo_file_transaction_button.setEnabled(False)
        self.undo_file_transaction_button.clicked.connect(callbacks.undo_files)
        file_actions.addWidget(self.undo_file_transaction_button)
        file_layout.addLayout(file_actions)
        self.file_transaction_model = QStandardItemModel(0, 7, self)
        self.file_transaction_model.setHorizontalHeaderLabels(
            ["Event", "Occurred", "Source", "Target", "Kind", "Operation", "Parent"]
        )
        self.file_transaction_table = self._table(
            "fileTransactionHistoryTable",
            "Managed tag and path transaction history",
            self.file_transaction_model,
            (180, 145, 300, 300, 100, 105, 105),
        )
        file_layout.addWidget(self.file_transaction_table, 1)

        self.filename_transaction_status = QLabel("No filename transaction events loaded.")
        self.filename_transaction_status.setObjectName("filenameTransactionHistoryStatus")
        filename_layout.addWidget(self.filename_transaction_status)
        filename_actions = QHBoxLayout()
        filename_actions.addWidget(
            QLabel("Restore every original path in the newest eligible rename transaction.")
        )
        filename_actions.addStretch(1)
        self.undo_filename_transaction_button = QPushButton("Undo latest rename…")
        self.undo_filename_transaction_button.setObjectName("undoLatestFilenameTransactionButton")
        self.undo_filename_transaction_button.setAccessibleName(
            "Undo the latest eligible filename-only transaction"
        )
        self.undo_filename_transaction_button.setToolTip(
            "Restores every original path after exact target and backup verification."
        )
        self.undo_filename_transaction_button.setProperty(
            "kind", "write"
        )  # 0.8.36 (V-01): Undo writes files
        self.undo_filename_transaction_button.setEnabled(False)
        self.undo_filename_transaction_button.clicked.connect(callbacks.undo_filenames)
        filename_actions.addWidget(self.undo_filename_transaction_button)
        filename_layout.addLayout(filename_actions)
        self.filename_transaction_model = QStandardItemModel(0, 7, self)
        self.filename_transaction_model.setHorizontalHeaderLabels(
            ["Event", "Occurred", "Files", "First source", "First target", "Operation", "Parent"]
        )
        self.filename_transaction_table = self._table(
            "filenameTransactionHistoryTable",
            "Filename-only transaction event history",
            self.filename_transaction_model,
            (170, 145, 70, 300, 300, 105, 105),
        )
        filename_layout.addWidget(self.filename_transaction_table, 1)

        self.bulk_file_transaction_status = QLabel("No batch transaction events loaded.")
        self.bulk_file_transaction_status.setObjectName("bulkFileTransactionHistoryStatus")
        bulk_file_layout.addWidget(self.bulk_file_transaction_status)
        bulk_file_actions = QHBoxLayout()
        bulk_file_actions.addWidget(
            QLabel("Restore every file in the newest eligible batch from verified backups.")
        )
        bulk_file_actions.addStretch(1)
        self.undo_bulk_file_transaction_button = QPushButton("Undo latest batch…")
        self.undo_bulk_file_transaction_button.setObjectName("undoLatestBulkFileTransactionButton")
        self.undo_bulk_file_transaction_button.setAccessibleName(
            "Undo the latest eligible batch transaction"
        )
        self.undo_bulk_file_transaction_button.setToolTip(
            "Restores every file in the latest committed batch after confirmation."
        )
        self.undo_bulk_file_transaction_button.setProperty(
            "kind", "write"
        )  # 0.8.36 (V-01): Undo writes files
        self.undo_bulk_file_transaction_button.setEnabled(False)
        self.undo_bulk_file_transaction_button.clicked.connect(callbacks.undo_bulk_files)
        bulk_file_actions.addWidget(self.undo_bulk_file_transaction_button)
        bulk_file_layout.addLayout(bulk_file_actions)
        self.bulk_file_transaction_model = QStandardItemModel(0, 7, self)
        self.bulk_file_transaction_model.setHorizontalHeaderLabels(
            ["Event", "Occurred", "Kind", "Files", "Operation", "Parent", "Backup cleanup"]
        )
        self.bulk_file_transaction_table = self._table(
            "bulkFileTransactionHistoryTable",
            "Bulk Apply and Undo transaction history",
            self.bulk_file_transaction_model,
            (190, 145, 120, 80, 110, 110, 140),
        )
        bulk_file_layout.addWidget(self.bulk_file_transaction_table, 1)

        self.review_history_status = QLabel("Open this workspace to load Review history.")
        self.review_history_status.setObjectName("reviewHistoryStatus")
        decisions_layout.addWidget(self.review_history_status)
        self.review_history_model = QStandardItemModel(0, 7, self)
        self.review_history_model.setHorizontalHeaderLabels(
            [
                "Decision",
                "Decided",
                "Path",
                "Proposed metadata",
                "Provider",
                "Confidence",
                "Batch",
            ]
        )
        self.review_history_table = self._table(
            "reviewHistoryTable",
            "Immutable Review decision history",
            self.review_history_model,
            (110, 140, 320, 320, 100, 90, 90),
        )
        decisions_layout.addWidget(self.review_history_table, 1)
        self.review_history_pager = PageControls()
        self.review_history_pager.page_requested.connect(callbacks.request_page)
        self.review_history_pager.page_size_changed.connect(callbacks.change_page_size)
        decisions_layout.addWidget(self.review_history_pager)

    def add_recent_jobs_tab(self, tab: QWidget) -> None:
        """The former transaction drawer's table of recent jobs, as the last tab (0.8.9)."""

        self.recent_jobs_tab = tab
        self.history_tabs.addTab(tab, "Recent jobs")
        # 0.8.15: its header offers Fit columns to the window too (its fit: RECENT_JOBS_FIT).
        for table in tab.findChildren(QTableView):
            install_fit_menu(table)

    def install_table_behaviors(self) -> None:
        """Attach persisted sorting after the controller has bound public models (0.8.15: and
        the fit of each table's columns to the width, with Fit columns to the window)."""

        PersistentTableBehavior(
            self.operation_history_table,
            self._session_factory,
            table_id="operation-history",
            remember_order=True,
            default_widths=(170, 105, 150, 340, 500),
            default_sort_column=2,
            default_descending=True,
            fit=OPERATION_HISTORY_FIT,
        )
        PersistentTableBehavior(
            self.artwork_transaction_table,
            self._session_factory,
            table_id="artwork-history",
            remember_order=True,
            default_widths=(180, 145, 360, 105, 105),
            default_sort_column=1,
            default_descending=True,
            server_sort=self._callbacks.sort_artwork,
            fit=ARTWORK_HISTORY_FIT,
        )
        PersistentTableBehavior(
            self.file_transaction_table,
            self._session_factory,
            table_id="file-history",
            remember_order=True,
            default_widths=(180, 145, 300, 300, 100, 105, 105),
            default_sort_column=1,
            default_descending=True,
            server_sort=self._callbacks.sort_files,
            fit=FILE_HISTORY_FIT,
        )
        PersistentTableBehavior(
            self.filename_transaction_table,
            self._session_factory,
            table_id="filename-history",
            remember_order=True,
            default_widths=(170, 145, 70, 300, 300, 105, 105),
            default_sort_column=1,
            default_descending=True,
            fit=FILENAME_HISTORY_FIT,
        )
        PersistentTableBehavior(
            self.bulk_file_transaction_table,
            self._session_factory,
            table_id="bulk-file-history",
            remember_order=True,
            default_widths=(190, 145, 120, 80, 110, 110, 140),
            default_sort_column=1,
            default_descending=True,
            server_sort=self._callbacks.sort_bulk_files,
            fit=BULK_HISTORY_FIT,
        )
        self.review_history_layout = PersistentTableBehavior(
            self.review_history_table,
            self._session_factory,
            table_id="review-history",
            default_page_size=100,
            remember_order=True,
            default_widths=(110, 140, 320, 320, 100, 90, 90),
            default_sort_column=1,
            default_descending=True,
            server_sort=self._callbacks.sort_reviews,
            fit=REVIEW_HISTORY_FIT,
        )
        PersistentTableBehavior(
            self.recovery_attention_table,
            self._session_factory,
            table_id="recovery-attention-history",
            remember_order=True,
            default_widths=(145, 190, 145, 340, 105, 170, 520),
            default_sort_column=2,
            default_descending=True,
            fit=RECOVERY_ATTENTION_FIT,
        )
        for table in self.journal_tables():
            install_fit_menu(table)

    def journal_tables(self) -> tuple[QTableView, ...]:
        return (
            self.operation_history_table,
            self.artwork_transaction_table,
            self.file_transaction_table,
            self.filename_transaction_table,
            self.bulk_file_transaction_table,
            self.review_history_table,
            self.recovery_attention_table,
        )

    @staticmethod
    def _tab(object_name: str) -> tuple[QWidget, QVBoxLayout]:
        tab = QWidget()
        tab.setObjectName(object_name)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 12, 0, 0)
        return tab, layout

    @staticmethod
    def _table(
        object_name: str,
        accessible_name: str,
        model: QStandardItemModel,
        widths: tuple[int, ...],
    ) -> QTableView:
        table = QTableView()
        table.setObjectName(object_name)
        table.setAccessibleName(accessible_name)
        table.setModel(model)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.setAlternatingRowColors(True)
        header = SortableHeaderView(table)
        table.setHorizontalHeader(header)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        for column, width in enumerate(widths):
            table.setColumnWidth(column, width)
        # 0.8.36: an empty journal says so.
        attach_empty_state(table, "Nothing recorded here yet.")
        return table
