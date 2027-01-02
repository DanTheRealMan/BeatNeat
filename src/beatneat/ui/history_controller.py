"""Activity's journal (the former History workspace): its tables, their reads and actions.

``HistoryController`` builds the journal (``HistoryWorkspace``: recovery attention, operations,
cover, tag and filename transactions, batches, Review decisions, and the recent jobs tab) and
keeps its tables current. In the desktop application the tables are read off the GUI thread
(``_HistoryRead`` captures what a read needs on the GUI thread; ``_HistoryLoad`` carries the
rows back, and a table rendered meanwhile keeps its newer render); in tests and embedders they
are read on it. 0.8.33: in the desktop application a sort and a page of decisions are read
off the GUI thread too (building Activity applied each table's remembered order with a read on
it: 9 s of every start on production), and a table asked for again while a read runs waits for
the newer read instead of showing the older rows. 0.8.68: a visit's read begins once the window
has drawn the page (``gui_yield.wait_for_drawing``), and a table that already shows the rows read
keeps them (``_fill_table``). It
pages and sorts the decisions, and routes the recovery actions: Reconcile inventory (an
inventory reconciliation, no media write) and Open in Review. Undo buttons call the window's
existing Undo flows.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final

from PySide6.QtCore import QModelIndex, Qt, Slot
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QPushButton, QWidget

from beatneat.application.artwork_projection import ArtworkProjectionService
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.gui_yield import pause_for_gui, wait_for_drawing
from beatneat.application.recovery_attention import (
    MARKED_RESOLVED_STAGE,
    RecoveryAttention,
    RecoveryAttentionReport,
    RecoveryAttentionService,
)
from beatneat.db.artwork_transaction_repository import (
    ArtworkTransactionEvent,
    ArtworkTransactionEventStore,
)
from beatneat.db.bulk_file_transaction_repository import (
    BulkFileTransactionEvent,
    BulkFileTransactionEventStore,
)
from beatneat.db.duplicate_recovery_repository import (
    DuplicateRecoveryEvent,
    DuplicateRecoveryEventStore,
)
from beatneat.db.engine import SessionFactory
from beatneat.db.file_transaction_repository import (
    FileTransactionEvent,
    FileTransactionEventStore,
)
from beatneat.db.filename_rename_repository import FilenameRenameEvent, FilenameRenameEventStore
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionRecord
from beatneat.db.workflow_activity_repository import (
    WorkflowActivityEvent,
    WorkflowActivityEventStore,
)
from beatneat.domain.identification import MANUAL_VALUES_PROVIDER
from beatneat.messages import Message, display_date, display_number, viewing_draft
from beatneat.ui import messages_pages as pages
from beatneat.ui import review_messages as msg
from beatneat.ui.action_availability import set_action_blocker
from beatneat.ui.history_workspace import HistoryCallbacks, HistoryWorkspace
from beatneat.ui.join_status import display_status
from beatneat.ui.journal_labels import event_label, kind_label, stage_label
from beatneat.ui.journal_time import JournalTimeItem, journal_time_text
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import PIPELINE_ROW_TONE_ROLE
from beatneat.ui.window_controller import WindowController
from beatneat.ui.window_text import safe_status_error

if TYPE_CHECKING:
    from beatneat.ui.keep_album_move_dialog import KeepAlbumMoveDialog
    from beatneat.ui.main_window import MainWindow


# 0.7.51: History > Reconcile inventory names what it recorded (0.8.37, V-13: one and many).
_RECONCILE_RESOLUTION_LABELS: Final[dict[str, Message]] = {
    "rolled_forward": msg.ACTIVITY_RECONCILED_ROLLED_FORWARD,
    "not_promoted": msg.ACTIVITY_RECONCILED_NOT_PROMOTED,
    "superseded": msg.ACTIVITY_RECONCILED_SUPERSEDED,
    "managed_duplicate": msg.ACTIVITY_RECONCILED_MANAGED_DUPLICATE,
    "settled_partial": msg.ACTIVITY_RECONCILED_SETTLED_PARTIAL,
    "projected": msg.ACTIVITY_RECONCILED_PROJECTED,
}


def _resolution_text(kind: str, count: int) -> str:
    label = _RECONCILE_RESOLUTION_LABELS.get(kind)
    return label(n=count) if label else f"{display_number(count)} {kind}"


def _event_status(label: Message, total: int, recovery_required: int) -> str:
    text = label(n=total)
    if recovery_required:
        text += " · " + msg.ACTIVITY_STATUS_NEEDS_ATTENTION(n=recovery_required)
    return text


def _member_count(value: object) -> str:
    if not isinstance(value, int):
        return ""
    return display_number(value) if viewing_draft() else str(value)


def _stopped_album(selected: Sequence[RecoveryAttention]) -> RecoveryAttention | None:
    if len(selected) != 1:
        return None
    item = selected[0]
    if (
        item.album_move
        and item.event_type == "RECOVERY_REQUIRED"
        and item.stage == "Recovery required"
    ):
        return item
    return None


_HISTORY_PARTS = frozenset(
    ("recovery", "operations", "artwork", "files", "filenames", "bulk", "decisions")
)
# 0.8.68: shown in the user's time zone and format, it tells whether either changed.
_ANY_MOMENT: Final = datetime(2026, 1, 1, 12, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class _HistoryRead:
    """What History's reads take from the window, captured on the GUI thread (0.7.80)."""

    session_factory: SessionFactory
    artwork_sort: tuple[int, bool]
    file_sort: tuple[int, bool]
    bulk_sort: tuple[int, bool]
    decision_sort: tuple[int, bool]
    decision_offset: int
    decision_snapshot_total: int | None
    decision_snapshot_max_sequence: int | None
    page_size: int


@dataclass(frozen=True, slots=True)
class _DecisionHistoryPage:
    """One page of Review decision history and the paging state it was read with."""

    offset: int
    snapshot_total: int
    snapshot_max_sequence: int | None
    newer_count: int
    decisions: tuple[ReviewDecisionRecord, ...]
    changed: frozenset[str] = frozenset()


type _OperationEvents = tuple[tuple[DuplicateRecoveryEvent, ...], tuple[WorkflowActivityEvent, ...]]


type _FilenameEvents = tuple[tuple[FilenameRenameEvent, ...], bool]


@dataclass(frozen=True, slots=True)
class _HistoryLoad:
    """A background read of History's tables (0.7.80); ``None`` for a table not read.

    ``stamps`` are the tables' render counts when the read started: a table rendered on the
    GUI thread since (an action's own refresh, a sort, a page) keeps that newer render.
    ``requests`` (0.8.33) are the tables' request counts when the read started: a table asked
    for again since (another order, another page) is read again and this read's rows dropped.
    """

    stamps: Mapping[str, int]
    requests: Mapping[str, int] = field(default_factory=dict)
    recovery: RecoveryAttentionReport | None = None
    operations: _OperationEvents | None = None
    artwork: tuple[ArtworkTransactionEvent, ...] | None = None
    files: tuple[FileTransactionEvent, ...] | None = None
    filenames: _FilenameEvents | None = None
    bulk: tuple[BulkFileTransactionEvent, ...] | None = None
    decisions: _DecisionHistoryPage | None = None


def _read_recovery_attention(read: _HistoryRead) -> RecoveryAttentionReport:
    factory = read.session_factory
    return RecoveryAttentionService(
        file_store=FileTransactionEventStore(factory),
        artwork_store=ArtworkTransactionEventStore(factory),
        bulk_store=BulkFileTransactionEventStore(factory),
        duplicate_recovery_store=DuplicateRecoveryEventStore(factory),
    ).inspect()


def _read_operation_events(read: _HistoryRead) -> _OperationEvents:
    # 0.7.43: the newest 100 removals and, apart, the newest 100 folder-art events, so a
    # library-wide folder-art quarantine never hides the duplicate and Library Delete rows.
    recovery_store = DuplicateRecoveryEventStore(read.session_factory)
    duplicate_events = (
        *recovery_store.list_recent(limit=100, artifact="other"),
        *recovery_store.list_recent(limit=100, artifact="folder_art"),
    )
    workflow_events = WorkflowActivityEventStore(read.session_factory).list_recent(limit=100)
    return duplicate_events, workflow_events


def _read_artwork_events(read: _HistoryRead) -> tuple[ArtworkTransactionEvent, ...]:
    column, descending = read.artwork_sort
    return ArtworkTransactionEventStore(read.session_factory).list_recent(
        limit=100, sort_column=column, descending=descending
    )


def _file_kind_label(event: FileTransactionEvent) -> str:
    document = event.payload.get("manifest_document")
    if (
        event.event_type in {"COMMITTED", "RECOVERED_COMMITTED"}
        and isinstance(document, str)
        and '"letter_run_id"' in document
    ):
        try:
            manifest = json.loads(document)
        except ValueError:
            manifest = None
        values = manifest.get("managed_values") if isinstance(manifest, dict) else None
        if isinstance(values, dict) and values.get("letter_run_id"):
            return (
                msg.LETTERS_UNDONE()
                if event.transaction_kind == "file_undo"
                else msg.LETTERS_REPAIRED()
            )
    return kind_label(event.transaction_kind)


def _read_file_events(read: _HistoryRead) -> tuple[FileTransactionEvent, ...]:
    column, descending = read.file_sort
    return FileTransactionEventStore(read.session_factory).list_recent(
        limit=100, sort_column=column, descending=descending
    )


def _read_filename_events(read: _HistoryRead) -> _FilenameEvents:
    store = FilenameRenameEventStore(read.session_factory)
    return store.list_recent(limit=100), store.latest_undoable_apply() is not None


def _read_bulk_events(read: _HistoryRead) -> tuple[BulkFileTransactionEvent, ...]:
    column, descending = read.bulk_sort
    return BulkFileTransactionEventStore(read.session_factory).list_recent(
        limit=100, sort_column=1 if column == 6 else column, descending=descending
    )


def _read_decision_page(read: _HistoryRead) -> _DecisionHistoryPage:
    offset = read.decision_offset
    snapshot_total = read.decision_snapshot_total
    snapshot_max_sequence = read.decision_snapshot_max_sequence
    with read.session_factory() as session:
        repository = IdentificationReviewRepository(session)
        current_total = repository.count_decision_history()
        if offset == 0 or snapshot_total is None:
            snapshot = repository.decision_history_snapshot()
            snapshot_total = snapshot.total
            snapshot_max_sequence = snapshot.max_sequence
        snapshot_total = min(snapshot_total, current_total)
        if snapshot_total == 0:
            offset = 0
        elif offset >= snapshot_total:
            offset = ((snapshot_total - 1) // read.page_size) * read.page_size
        decisions = repository.list_decision_history(
            limit=read.page_size,
            offset=offset,
            snapshot_max_sequence=snapshot_max_sequence,
            sort_column=read.decision_sort[0],
            descending=read.decision_sort[1],
        )
        changed = repository.changed_since_approval(decisions)
    return _DecisionHistoryPage(
        offset=offset,
        snapshot_total=snapshot_total,
        snapshot_max_sequence=snapshot_max_sequence,
        newer_count=max(0, current_total - snapshot_total),
        decisions=tuple(decisions),
        changed=changed,
    )


class HistoryController(WindowController):
    """Builds Activity's journal and keeps its tables current."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._history_offset = 0
        self._history_snapshot_total: int | None = None
        self._history_snapshot_max_sequence: int | None = None
        # 0.7.80: each History table's render count, and the tables a background read is
        # still to read (the desktop application reads History off the GUI thread).
        self._history_renders = dict.fromkeys(_HISTORY_PARTS, 0)
        self._history_requests = dict.fromkeys(_HISTORY_PARTS, 0)
        # 0.8.33: each table's render count when it was last asked for: a read asked for
        # before a render on the GUI thread keeps that render, even if it starts after it.
        self._history_request_stamps: dict[str, int] = {}
        self._history_parts_wanted: set[str] = set()
        # 0.8.68: what each table's rows were built from (``_fill_table``).
        self._history_rows: dict[str, tuple[object, ...]] = {}
        # 0.7.80: History's tables, read off the GUI thread in the desktop application.
        self._history_runner = TaskRunner(self._window)
        self._history_runner.succeeded.connect(self._on_history_loaded)
        self._history_runner.failed.connect(self._on_history_load_failed)
        self.keep_album_move_dialog: KeepAlbumMoveDialog | None = None

    def shutdown(self) -> None:
        if self.keep_album_move_dialog is not None:
            self.keep_album_move_dialog.shutdown()

    def build_history_page(self) -> QWidget:
        workspace = HistoryWorkspace(
            self._window._session_factory,
            HistoryCallbacks(
                refresh=self.reload_all_history,
                request_page=self._show_history_page,
                change_page_size=self._change_history_page_size,
                open_recovery_in_review=self._open_selected_recovery_in_review,
                reconcile_recovery_inventory=self._reconcile_selected_recovery_attention,
                sort_artwork=self._sort_artwork_history,
                sort_bulk_files=self._sort_bulk_file_history,
                sort_files=self._sort_file_history,
                sort_reviews=self._sort_review_history,
                undo_artwork=self._window.artwork_apply_controller.undo_last_artwork_change,
                undo_bulk_files=self._window.review_apply_controller.undo_last_bulk_file_changes,
                undo_files=self._window.review_apply_controller.undo_last_file_changes,
                undo_filenames=self._window.filename_rename_controller.undo_last_filename_change,
                check_recovery_entries=self._check_selected_recovery_entries,
                check_earlier_failures=self._check_earlier_failures,
                keep_album_move=self._keep_selected_album_move,
            ),
        )
        workspace.documentation_requested.connect(
            self._window.navigation_controller.show_documentation
        )
        self.history_workspace = workspace
        self.review_history_safety = workspace.review_history_safety
        self.history_tabs = workspace.history_tabs
        self.recovery_attention_banner = workspace.recovery_attention_banner
        self.recovery_attention_banner_text = workspace.recovery_attention_banner_text
        self.recovery_attention_status = workspace.recovery_attention_status
        self.recovery_attention_model = workspace.recovery_attention_model
        self.recovery_attention_table = workspace.recovery_attention_table
        self.recovery_resolution_guidance = workspace.recovery_resolution_guidance
        self.open_recovery_items_in_review_button = workspace.open_recovery_items_in_review_button
        self.reconcile_recovery_inventory_button = workspace.reconcile_recovery_inventory_button
        self.check_recovery_entries_button = workspace.check_recovery_entries_button
        self.keep_album_move_button = workspace.keep_album_move_button
        self.recovery_attention_table.selectionModel().selectionChanged.connect(
            self._update_recovery_resolution_actions
        )
        # 0.8.61: Enter or a double-click on an entry opens its Check and resolve.
        self.recovery_attention_table.activated.connect(self._check_recovery_row)
        self.operation_history_status = workspace.operation_history_status
        self.operation_history_model = workspace.operation_history_model
        self.operation_history_table = workspace.operation_history_table
        self.artwork_transaction_status = workspace.artwork_transaction_status
        self.artwork_transaction_model = workspace.artwork_transaction_model
        self.artwork_transaction_table = workspace.artwork_transaction_table
        self.undo_artwork_transaction_button = workspace.undo_artwork_transaction_button
        self.file_transaction_status = workspace.file_transaction_status
        self.file_transaction_model = workspace.file_transaction_model
        self.file_transaction_table = workspace.file_transaction_table
        self.undo_file_transaction_button: QPushButton = workspace.undo_file_transaction_button
        self.filename_transaction_status = workspace.filename_transaction_status
        self.filename_transaction_model = workspace.filename_transaction_model
        self.filename_transaction_table = workspace.filename_transaction_table
        self.undo_filename_transaction_button = workspace.undo_filename_transaction_button
        self.bulk_file_transaction_status = workspace.bulk_file_transaction_status
        self.bulk_file_transaction_model = workspace.bulk_file_transaction_model
        self.bulk_file_transaction_table = workspace.bulk_file_transaction_table
        self.undo_bulk_file_transaction_button: QPushButton = (
            workspace.undo_bulk_file_transaction_button
        )
        self.review_history_status = workspace.review_history_status
        self.review_history_model = workspace.review_history_model
        self.review_history_table = workspace.review_history_table
        self.review_history_pager = workspace.review_history_pager
        workspace.install_table_behaviors()
        self._reload_part("decisions", self._reload_review_history)
        # 0.8.9: the former transaction drawer's table is the journal's last tab.
        workspace.add_recent_jobs_tab(self._window.job_surface_controller.build_recent_jobs_tab())
        self._window.job_surface_controller.refresh_job_drawer()
        return workspace

    @Slot()
    def reload_all_history(self) -> None:
        if self._window._defer_startup_work:
            # 0.7.80: the desktop application reads History off the GUI thread (the recovery
            # inspection reads the journals and checks each recovery-required file on the
            # share; production: ~4 s per visit on the GUI thread).
            self._reload_history_in_background(_HISTORY_PARTS)
            return
        self.reload_recovery_attention_history()
        self.reload_operation_history()
        self.reload_artwork_transaction_history()
        self.reload_file_transaction_history()
        self.reload_filename_transaction_history()
        self.reload_bulk_file_transaction_history()
        self._reload_review_history()

    def reload_write_history(self) -> None:
        """The tag/path and batch journal tables after a Review write (0.8.20): off
        the GUI thread in the desktop application, here in tests and embedders."""

        if self._window._defer_startup_work:
            self._reload_history_in_background(("files", "bulk"))
            return
        self.reload_file_transaction_history()
        self.reload_bulk_file_transaction_history()

    def _history_read(self) -> _HistoryRead:
        return _HistoryRead(
            session_factory=self._window._session_factory,
            artwork_sort=getattr(self, "_artwork_history_sort", (1, True)),
            file_sort=getattr(self, "_file_history_sort", (1, True)),
            bulk_sort=getattr(self, "_bulk_file_history_sort", (1, True)),
            decision_sort=getattr(self, "_review_history_sort", (1, True)),
            decision_offset=self._history_offset,
            decision_snapshot_total=self._history_snapshot_total,
            decision_snapshot_max_sequence=self._history_snapshot_max_sequence,
            page_size=self._history_page_size(),
        )

    def _reload_history_in_background(self, parts: Iterable[str]) -> None:
        """Read History's ``parts`` off the GUI thread and render them when they arrive.

        0.7.80. Parts asked for while a read runs are read once it has ended (that read may
        predate what changed). A table rendered on the GUI thread meanwhile keeps its newer
        render (``_HistoryLoad.stamps``).
        """

        for part in parts:
            self._history_requests[part] += 1
            self._history_request_stamps[part] = self._history_renders[part]
            self._history_parts_wanted.add(part)
        self._window._when_constructed(self._start_history_read)

    def _start_history_read(self) -> None:
        if self._history_runner.busy or not self._history_parts_wanted:
            return  # a read running takes the parts asked meanwhile once it has ended
        parts = frozenset(self._history_parts_wanted)
        self._history_parts_wanted.clear()
        stamps = {
            part: self._history_request_stamps.get(part, self._history_renders[part])
            for part in parts
        }
        requests = {part: self._history_requests[part] for part in parts}
        read = self._history_read()

        def part_read[T](part: str, reader: Callable[[_HistoryRead], T]) -> T | None:
            if part not in parts:
                return None
            pause_for_gui()
            return reader(read)

        def work(_progress: object) -> _HistoryLoad:
            # 0.8.68: the page was just opened; the window draws it before this read begins.
            wait_for_drawing()
            return _HistoryLoad(
                stamps=stamps,
                requests=requests,
                recovery=part_read("recovery", _read_recovery_attention),
                operations=part_read("operations", _read_operation_events),
                artwork=part_read("artwork", _read_artwork_events),
                files=part_read("files", _read_file_events),
                filenames=part_read("filenames", _read_filename_events),
                bulk=part_read("bulk", _read_bulk_events),
                decisions=part_read("decisions", _read_decision_page),
            )

        self._history_runner.start("history", work)

    @Slot(str, object)
    def _on_history_loaded(self, _phase: str, result: object) -> None:
        if isinstance(result, _HistoryLoad):

            def current(part: str) -> bool:
                return result.stamps.get(part) == self._history_renders[part] and (
                    result.requests.get(part, self._history_requests[part])
                    == self._history_requests[part]
                )

            if result.recovery is not None and current("recovery"):
                self.render_recovery_attention(result.recovery)
            if result.operations is not None and current("operations"):
                self._render_operation_history(result.operations)
            if result.artwork is not None and current("artwork"):
                self._render_artwork_transaction_history(result.artwork)
            if result.files is not None and current("files"):
                self._render_file_transaction_history(result.files)
            if result.filenames is not None and current("filenames"):
                self._render_filename_transaction_history(result.filenames)
            if result.bulk is not None and current("bulk"):
                self._render_bulk_file_transaction_history(result.bulk)
            if result.decisions is not None and current("decisions"):
                self._render_review_history(result.decisions)
        if self._history_parts_wanted:
            self._start_history_read()

    def _fill_table(
        self,
        part: str,
        model: QStandardItemModel,
        rows: Callable[[], Iterator[tuple[QStandardItem, ...]]],
        *built_from: object,
    ) -> None:
        """Build the table's rows, unless it shows the rows built from exactly this (0.8.68).

        A visit reads the journal again and mostly finds what it shows: the same rows were then
        built again on the GUI thread, and the row selected was lost. Windows' time zone and
        time format count too, since every row names its time in them."""

        now = (journal_time_text(_ANY_MOMENT), *built_from)
        if self._history_rows.get(part) == now:
            return
        self._history_rows.pop(part, None)
        model.removeRows(0, model.rowCount())
        for row in rows():
            for item in row:
                item.setEditable(False)
            model.appendRow(list(row))
        self._history_rows[part] = now

    @Slot(str, str)
    def _on_history_load_failed(self, _phase: str, message: str) -> None:
        self.recovery_attention_status.setText(msg.ACTIVITY_JOURNAL_ERROR())
        self.recovery_attention_status.setToolTip(safe_status_error(message))
        if self._history_parts_wanted:
            self._start_history_read()

    def reload_recovery_attention_history(self) -> None:
        if self._window._defer_startup_work:
            self._reload_history_in_background(("recovery",))
            return
        self.render_recovery_attention(_read_recovery_attention(self._history_read()))

    def render_recovery_attention(self, report: RecoveryAttentionReport) -> None:
        """Render every current blocker with color-independent stage and explanation text."""

        self._history_renders["recovery"] += 1
        self._recovery_report = report
        dialog = self.keep_album_move_dialog
        if dialog is not None and dialog.item not in report.items:
            dialog.reject()
        # 0.8.61: the entries the user marked as resolved are listed after the others (their
        # Check and resolve can undo the mark); they need no attention and count in no total.
        self._recovery_attention_by_id = {
            item.operation_id: item for item in (*report.items, *report.marked_resolved)
        }
        if hasattr(self._window, "activity_controller"):
            self._window.activity_controller.set_recovery(report)
        banners = getattr(self._window, "banners", None)
        if banners is not None and hasattr(banners, "refresh_recovery_attention"):
            banners.refresh_recovery_attention(report)
        self.recovery_attention_model.removeRows(0, self.recovery_attention_model.rowCount())
        for attention in (*report.items, *report.marked_resolved):
            row = (
                QStandardItem(kind_label(attention.transaction_kind, title=True)),
                QStandardItem(stage_label(attention.stage)),
                JournalTimeItem(attention.occurred_at),
                QStandardItem(attention.path or msg.ACTIVITY_RESOLVE_UNKNOWN_PATH()),
                QStandardItem(attention.operation_id[:8]),
                QStandardItem(event_label(attention.event_type, title=True)),
                QStandardItem(attention.detail),
            )
            row[0].setData(attention.operation_id, Qt.ItemDataRole.UserRole)
            tone = (
                "neutral"
                if attention.stage == MARKED_RESOLVED_STAGE
                else "failure"
                if attention.severity == "failure"
                else "attention"
            )
            for item in row:
                item.setEditable(False)
                # 0.8.36 (part RD): neutral rows (TrackTable); the Event column says what.
                item.setData(tone, PIPELINE_ROW_TONE_ROLE)
                item.setToolTip(
                    f"{msg.ACTIVITY_RESOLVE_ID(id=attention.operation_id)}\n{attention.path}\n{attention.detail}"
                )
            self.recovery_attention_model.appendRow(list(row))
        has_attention = report.total > 0
        self.recovery_attention_banner.setVisible(has_attention)
        if has_attention:
            summary = " · ".join(
                (
                    msg.ACTIVITY_RESOLVE_CURRENT(n=report.total),
                    msg.ACTIVITY_RESOLVE_PROJECT(count=report.projection_blocked),
                    msg.ACTIVITY_RESOLVE_RECOVER(count=report.recovery_required),
                )
            )
            self.recovery_attention_banner_text.setText(summary)
            self.recovery_attention_status.setText(msg.ACTIVITY_RESOLVE_PROMPT(summary=summary))
            tone = "danger" if report.recovery_required else "accent"
        else:
            self.recovery_attention_banner_text.setText(msg.ACTIVITY_RESOLVE_EMPTY())
            self.recovery_attention_status.setText(msg.ACTIVITY_RESOLVE_NONE())
            tone = "ok"
        self.recovery_attention_status.setProperty("tone", tone)
        self.recovery_attention_banner_text.setProperty("tone", tone)
        for widget in (self.recovery_attention_status, self.recovery_attention_banner_text):
            style = widget.style()
            if style is not None:
                style.unpolish(widget)
                style.polish(widget)
        self._update_recovery_resolution_actions()

    def _selected_recovery_attention_items(self) -> tuple[RecoveryAttention, ...]:
        selected: list[RecoveryAttention] = []
        seen: set[str] = set()
        for index in self.recovery_attention_table.selectionModel().selectedRows(0):
            operation_id = index.data(Qt.ItemDataRole.UserRole)
            if not isinstance(operation_id, str) or operation_id in seen:
                continue
            attention = self._recovery_attention_by_id.get(operation_id)
            if attention is not None:
                selected.append(attention)
                seen.add(operation_id)
        return tuple(selected)

    @Slot()
    def _update_recovery_resolution_actions(self) -> None:
        selected = self._selected_recovery_attention_items()
        checks = sum(not item.journal_settles for item in selected)
        self.check_recovery_entries_button.setText(
            msg.ACTIVITY_RESOLVE_CHECK_COUNT(count=checks)
            if checks > 1
            else msg.ACTIVITY_RESOLVE_CHECK()
        )
        self.check_recovery_entries_button.setEnabled(bool(checks))
        keep = _stopped_album(selected) is not None
        self.keep_album_move_button.setVisible(keep)
        blocked = keep and self._window._safe_mode
        blocker = msg.RECOVERY_ALBUM_SAFE() if blocked else ""
        set_action_blocker(self.keep_album_move_button, blocker, enabled=keep)
        self.keep_album_move_button.setAccessibleDescription(self.keep_album_move_button.toolTip())
        self.check_recovery_entries_button.setVisible(not keep)
        self.open_recovery_items_in_review_button.setVisible(not keep)
        self.reconcile_recovery_inventory_button.setVisible(not keep)
        selected = tuple(item for item in selected if item.stage != MARKED_RESOLVED_STAGE)
        review_count = sum(bool(item.affected_paths) for item in selected)
        reconcile_count = sum("reconcile_inventory" in item.resolution_options for item in selected)
        self.open_recovery_items_in_review_button.setText(
            msg.ACTIVITY_RESOLVE_REVIEW_COUNT(count=review_count)
            if selected
            else msg.ACTIVITY_BANNER_REVIEW()
        )
        self.open_recovery_items_in_review_button.setEnabled(review_count > 0)
        self.reconcile_recovery_inventory_button.setText(
            msg.ACTIVITY_RESOLVE_RECONCILE_COUNT(count=reconcile_count)
            if selected
            else msg.ACTIVITY_RESOLVE_INVENTORY()
        )
        self.reconcile_recovery_inventory_button.setEnabled(reconcile_count > 0)
        if not selected:
            guidance = msg.ACTIVITY_RESOLVE_SELECT()
        elif blocked:
            guidance = blocker
        elif not checks:
            guidance = selected[0].detail
        elif reconcile_count:
            guidance = msg.ACTIVITY_RESOLVE_SELECTED(n=reconcile_count)
        else:
            guidance = msg.ACTIVITY_RESOLVE_REVIEW_REQUIRED()
        self.recovery_resolution_guidance.setText(guidance)

    @Slot()
    def _reconcile_selected_recovery_attention(self) -> None:
        eligible = tuple(
            item.operation_id
            for item in self._selected_recovery_attention_items()
            if "reconcile_inventory" in item.resolution_options
        )
        self._reconcile_recovery_attention(eligible)

    def _reconcile_recovery_attention(self, eligible: tuple[str, ...]) -> None:
        """Settle these items through the inventory reconciliation; never writes media.

        The journal's Reconcile inventory (its selected rows) and Activity's interrupted-changes
        banner (every eligible item) call it.
        """

        if not eligible:
            return
        service = RecoveryAttentionService(
            file_store=FileTransactionEventStore(self._window._session_factory),
            artwork_store=ArtworkTransactionEventStore(self._window._session_factory),
            bulk_store=BulkFileTransactionEventStore(self._window._session_factory),
            duplicate_recovery_store=DuplicateRecoveryEventStore(self._window._session_factory),
        )
        result = service.reconcile_inventory(
            eligible,
            project_file=FileProjectionService(
                session_factory=self._window._session_factory
            ).settle,
            project_artwork=ArtworkProjectionService(
                session_factory=self._window._session_factory
            ).project,
        )
        self._window.inventory_model.reload()
        self._window.review_queue_controller.reload_review_queue()
        self._window.library_page.refresh_summary()
        self.reload_recovery_attention_history()
        resolutions = result.resolutions
        # 0.7.51: name the kinds of resolution (an interrupted Apply recorded as not promoted or
        # closed as superseded, a committed write recorded, a projection finished ...).
        breakdown = ", ".join(
            _resolution_text(kind, count) for kind, count in sorted(resolutions.items())
        )
        message = (
            msg.ACTIVITY_RECONCILED_COUNT(n=result.reconciled)
            + (f" ({breakdown})" if resolutions else "")
            + "; "
            + msg.ACTIVITY_RECONCILED_BLOCKED(n=result.blocked)
            + "; "
            + msg.ACTIVITY_RECONCILED_REVIEW(n=result.review_required)
            + " "
            + msg.ACTIVITY_RECONCILED_NO_WRITE()
        )
        self.recovery_resolution_guidance.setText(message)
        if result.blocked:
            self._window._show_operation_warning(msg.ACTIVITY_RESOLVE_INCOMPLETE(), message)
        else:
            self._window.show_startup_notice(
                msg.ACTIVITY_RESOLVE_COMPLETE(), message, warning=False
            )

    @Slot()
    def _open_selected_recovery_in_review(self) -> None:
        self._open_recovery_items_in_review(self._selected_recovery_attention_items())

    # 0.8.61: Check and resolve -----------------------------------------------------------------

    def recovery_entry_ids(self) -> tuple[str, ...]:
        """The entries needing attention, as the recovery list shows them now."""

        report = getattr(self, "_recovery_report", None)
        return (
            ()
            if report is None
            else tuple(item.operation_id for item in report.items if not item.journal_settles)
        )

    @Slot()
    def _check_earlier_failures(self) -> None:
        from beatneat.ui.earlier_failures_dialog import EarlierFailuresDialog

        EarlierFailuresDialog(
            self._window,
            self._window._session_factory,
            open_activity=lambda key: self._window.activity_controller.focus_operation(key),
        ).open()

    @Slot()
    def _keep_selected_album_move(self) -> None:
        from beatneat.ui.keep_album_move_dialog import KeepAlbumMoveDialog

        item = _stopped_album(self._selected_recovery_attention_items())
        if item is None or self._window._safe_mode:
            return
        previous = self.keep_album_move_dialog
        if previous is not None:
            if previous.isVisible():
                return
            previous.delete_when_idle()
        dialog = KeepAlbumMoveDialog(self._window, item)
        self.keep_album_move_dialog = dialog
        dialog.accepted.connect(self._album_move_kept)
        dialog.open()
        dialog.preview()

    @Slot()
    def _album_move_kept(self) -> None:
        self.after_recovery_resolution()
        self._window.shell.announce(msg.RECOVERY_ALBUM_KEPT())

    @Slot()
    def _check_selected_recovery_entries(self) -> None:
        selected = [
            item.operation_id
            for item in self._selected_recovery_attention_items()
            if not item.journal_settles
        ]
        if selected:
            self._window.open_recovery_check(selected)

    @Slot(QModelIndex)
    def _check_recovery_row(self, index: QModelIndex) -> None:
        operation_id = self.recovery_attention_model.index(index.row(), 0).data(
            Qt.ItemDataRole.UserRole
        )
        if (
            isinstance(operation_id, str)
            and operation_id
            and (item := self._recovery_attention_by_id.get(operation_id))
        ):
            if not item.journal_settles:
                self._window.open_recovery_check([operation_id])
            elif item == _stopped_album(self._selected_recovery_attention_items()):
                self._keep_selected_album_move()

    def after_recovery_resolution(self) -> None:
        """A Check and resolve recorded something: read the recovery list again (the
        banners follow it) and, as after Reconcile inventory, Library and Review."""

        self.reload_recovery_attention_history()
        window = self._window
        window.inventory_model.reload()
        window.review_queue_controller.reload_review_queue()
        window.library_page.refresh_summary()

    def open_paths_in_review(self, paths: Sequence[str]) -> None:
        """Open these files in Review (fresh authority before any write)."""

        known = getattr(self, "_recovery_attention_by_id", {})
        wanted = set(paths)
        items = tuple(item for item in known.values() if wanted & set(item.affected_paths))
        if items:
            self._open_recovery_items_in_review(items)

    def _open_recovery_items_in_review(self, items: Sequence[RecoveryAttention]) -> None:
        """Open these items' affected files in Review (fresh authority before any write)."""

        paths = tuple(
            dict.fromkeys(Path(path).absolute() for item in items for path in item.affected_paths)
        )
        if not paths:
            return

        def select_affected() -> None:
            self._window.review_queue_controller.select_review_paths(paths)
            matched = len(self._window.review_page.review_table.selectionModel().selectedRows())
            self._window.review_page.review_action_status.setText(
                msg.ACTIVITY_RESOLVE_OPENED(matched=matched, n=len(paths))
            )

        self._window.navigation.setCurrentRow(Workspace.REVIEW)
        # 0.7.80: nothing was changed, so the read the visit to Review started serves this too.
        self._window.review_queue_controller.reload_review_queue(
            defer_selection_render=True, then=select_affected, after_write=False
        )

    def reload_operation_history(self) -> None:
        """The operations table after a recorded workflow: off the GUI thread in the desktop
        application (0.8.37, part LE), here in tests and embedders."""

        self._reload_part("operations", self._read_operation_history_now)

    def _read_operation_history_now(self) -> None:
        self._render_operation_history(_read_operation_events(self._history_read()))

    def _render_operation_history(self, events: _OperationEvents) -> None:
        self._history_renders["operations"] += 1
        duplicate_events, workflow_events = events

        def rows() -> Iterator[tuple[QStandardItem, ...]]:
            combined: list[tuple[datetime, str, str, str, str]] = []
            for event in duplicate_events:
                source = event.payload.get("source_path")
                message = event.payload.get("message")
                combined.append(
                    (
                        event.occurred_at,
                        kind_label(event.display_kind or event.transaction_kind, title=True),
                        event_label(event.event_type, title=True),
                        source if isinstance(source, str) else "",
                        message if isinstance(message, str) else "",
                    )
                )
            combined.extend(
                (
                    event.occurred_at,
                    kind_label(event.operation_kind, title=True),
                    event_label(event.event_type, title=True),
                    event.source_path,
                    display_status(event.message)
                    if event.operation_kind in {"metadata_apply", "bulk_apply"}
                    else event.message,
                )
                for event in workflow_events
            )
            combined.sort(key=lambda item: item[0], reverse=True)
            for occurred_at, operation, state, shown_source, shown_message in combined[:300]:
                yield (
                    QStandardItem(operation),
                    QStandardItem(state),
                    JournalTimeItem(occurred_at),
                    QStandardItem(shown_source),
                    QStandardItem(shown_message),
                )

        self._fill_table("operations", self.operation_history_model, rows, events)
        count = len(duplicate_events) + len(workflow_events)
        self.operation_history_status.setText(
            msg.ACTIVITY_STATUS_OPERATIONAL(n=min(300, count))
            if count
            else msg.ACTIVITY_STATUS_NONE_OPERATIONAL()
        )

    def _reload_part(self, part: str, reload: Callable[[], None]) -> None:
        """A sort or a page: off the GUI thread in the desktop application (0.8.33; building
        Activity applies each table's remembered order), here in tests and embedders."""

        if self._window._defer_startup_work:
            self._reload_history_in_background((part,))
        else:
            reload()

    def _sort_artwork_history(self, column: int, descending: bool) -> None:
        self._artwork_history_sort = (column, descending)
        self._reload_part("artwork", self._read_artwork_history_now)

    def _sort_file_history(self, column: int, descending: bool) -> None:
        self._file_history_sort = (column, descending)
        self._reload_part("files", self.reload_file_transaction_history)

    def _sort_bulk_file_history(self, column: int, descending: bool) -> None:
        self._bulk_file_history_sort = (column, descending)
        self._reload_part("bulk", self.reload_bulk_file_transaction_history)

    def _sort_review_history(self, column: int, descending: bool) -> None:
        self._review_history_sort = (column, descending)
        self._history_offset = 0
        self._history_snapshot_total = None
        self._history_snapshot_max_sequence = None
        if hasattr(self.history_workspace, "review_history_layout"):
            self._reload_part("decisions", self._reload_review_history)

    def reload_artwork_transaction_history(self) -> None:
        """The cover table after a cover write or its Undo: off the GUI thread in the desktop
        application (0.8.37, part LE), here in tests and embedders."""

        self._reload_part("artwork", self._read_artwork_history_now)

    def _read_artwork_history_now(self) -> None:
        self._render_artwork_transaction_history(_read_artwork_events(self._history_read()))

    def _render_artwork_transaction_history(
        self, events: tuple[ArtworkTransactionEvent, ...]
    ) -> None:
        self._history_renders["artwork"] += 1

        def rows() -> Iterator[tuple[QStandardItem, ...]]:
            for event in events:
                source = event.payload.get("source_path")
                yield (
                    QStandardItem(event_label(event.event_type)),
                    JournalTimeItem(event.occurred_at),
                    QStandardItem(source if isinstance(source, str) else ""),
                    QStandardItem(event.operation_id[:8]),
                    QStandardItem(
                        event.parent_operation_id[:8] if event.parent_operation_id else "—"
                    ),
                )

        self._fill_table("artwork", self.artwork_transaction_model, rows, events)
        if not events:
            self.artwork_transaction_status.setText(msg.ACTIVITY_STATUS_NONE_ARTWORK())
            return
        recovery_required = sum(event.event_type == "RECOVERY_REQUIRED" for event in events)
        self.artwork_transaction_status.setText(
            _event_status(msg.ACTIVITY_STATUS_ARTWORK, len(events), recovery_required)
        )

    def reload_file_transaction_history(self) -> None:
        self._render_file_transaction_history(_read_file_events(self._history_read()))

    def _render_file_transaction_history(self, events: tuple[FileTransactionEvent, ...]) -> None:
        self._history_renders["files"] += 1

        def rows() -> Iterator[tuple[QStandardItem, ...]]:
            for event in events:
                source = event.payload.get("source")
                target = event.payload.get("target")
                yield (
                    QStandardItem(event_label(event.event_type)),
                    JournalTimeItem(event.occurred_at),
                    QStandardItem(source if isinstance(source, str) else ""),
                    QStandardItem(target if isinstance(target, str) else ""),
                    QStandardItem(_file_kind_label(event)),
                    QStandardItem(event.operation_id[:8]),
                    QStandardItem(
                        event.parent_operation_id[:8] if event.parent_operation_id else "—"
                    ),
                )

        self._fill_table("files", self.file_transaction_model, rows, events)
        if not events:
            self.file_transaction_status.setText(msg.ACTIVITY_STATUS_NONE_FILE())
            return
        recovery_required = sum(event.event_type == "RECOVERY_REQUIRED" for event in events)
        self.file_transaction_status.setText(
            _event_status(msg.ACTIVITY_STATUS_FILE, len(events), recovery_required)
        )

    def reload_filename_transaction_history(self) -> None:
        """The rename table after a rename or its Undo: off the GUI thread in the desktop
        application (0.8.37, part LE), here in tests and embedders."""

        self._reload_part("filenames", self._read_filename_history_now)

    def _read_filename_history_now(self) -> None:
        self._render_filename_transaction_history(_read_filename_events(self._history_read()))

    def _render_filename_transaction_history(self, read: _FilenameEvents) -> None:
        self._history_renders["filenames"] += 1
        events, undoable = read

        def rows() -> Iterator[tuple[QStandardItem, ...]]:
            for event in events:
                plan_document = event.payload.get("plan_document")
                member_count = event.payload.get("member_count")
                first_source = first_target = ""
                if isinstance(message := event.payload.get("unreadable"), str):
                    first_source = display_status(message)  # its record is damaged
                elif isinstance(plan_document, str):
                    try:
                        document = json.loads(plan_document)
                        members = document.get("members") if isinstance(document, dict) else None
                        first = members[0] if isinstance(members, list) and members else None
                        source = first.get("source") if isinstance(first, dict) else None
                        if isinstance(source, dict) and isinstance(source.get("path"), str):
                            first_source = source["path"]
                        if isinstance(first, dict) and isinstance(first.get("target_path"), str):
                            first_target = first["target_path"]
                    except json.JSONDecodeError:
                        pass
                yield (
                    QStandardItem(event_label(event.event_type)),
                    JournalTimeItem(event.occurred_at),
                    QStandardItem(_member_count(member_count)),
                    QStandardItem(first_source),
                    QStandardItem(first_target),
                    QStandardItem(event.operation_id[:8]),
                    QStandardItem(
                        event.parent_operation_id[:8] if event.parent_operation_id else "—"
                    ),
                )

        self._fill_table("filenames", self.filename_transaction_model, rows, events)
        self.undo_filename_transaction_button.setEnabled(
            undoable
            and not self._window._safe_mode
            and not self._window._has_active_job(ignore_cover_discovery=True)
        )
        if not events:
            self.filename_transaction_status.setText(msg.ACTIVITY_STATUS_NONE_FILENAME())
            return
        recovery_required = sum(event.event_type == "RECOVERY_REQUIRED" for event in events)
        self.filename_transaction_status.setText(
            _event_status(msg.ACTIVITY_STATUS_FILENAME, len(events), recovery_required)
        )

    def reload_bulk_file_transaction_history(self) -> None:
        self._render_bulk_file_transaction_history(_read_bulk_events(self._history_read()))

    def _render_bulk_file_transaction_history(
        self, events: tuple[BulkFileTransactionEvent, ...]
    ) -> None:
        self._history_renders["bulk"] += 1
        days = self._window._user_settings.backup_retention_days

        def rows() -> Iterator[tuple[QStandardItem, ...]]:
            for event in events:
                count = event.payload.get("member_count")
                album_review = event.payload.get("album_review") is True
                eligible = QStandardItem("—")
                if album_review and event.event_type == "COMMITTED":
                    after = (event.occurred_at + timedelta(days=days)).astimezone()
                    eligible.setText(
                        display_date(after.date()) if viewing_draft() else after.date().isoformat()
                    )
                    eligible.setToolTip(msg.ACTIVITY_STATUS_ELIGIBLE(days=days))
                yield (
                    QStandardItem(event_label(event.event_type)),
                    JournalTimeItem(event.occurred_at),
                    QStandardItem(
                        msg.ACTIVITY_STATUS_ALBUM()
                        if album_review
                        else kind_label(event.transaction_kind)
                    ),
                    QStandardItem(_member_count(count)),
                    QStandardItem(event.operation_id[:8]),
                    QStandardItem(
                        event.parent_operation_id[:8] if event.parent_operation_id else "—"
                    ),
                    eligible,
                )

        self._fill_table("bulk", self.bulk_file_transaction_model, rows, events, days)
        if not events:
            self.bulk_file_transaction_status.setText(msg.ACTIVITY_STATUS_NONE_BULK())
            return
        recovery_required = sum(event.event_type == "RECOVERY_REQUIRED" for event in events)
        self.bulk_file_transaction_status.setText(
            _event_status(msg.ACTIVITY_STATUS_BULK, len(events), recovery_required)
        )

    @Slot()
    def _reload_review_history(self) -> None:
        self._render_review_history(_read_decision_page(self._history_read()))

    def _render_review_history(self, page: _DecisionHistoryPage) -> None:
        self._history_renders["decisions"] += 1
        self._history_offset = page.offset
        self._history_snapshot_total = page.snapshot_total
        self._history_snapshot_max_sequence = page.snapshot_max_sequence
        snapshot_total = page.snapshot_total
        newer_count = page.newer_count
        decisions = page.decisions

        def rows() -> Iterator[tuple[QStandardItem, ...]]:
            for decision in decisions:
                proposed = f"{decision.proposed_title} — {decision.proposed_artist}"
                if decision.proposed_album:
                    proposed += f" · {decision.proposed_album}"
                if decision.proposed_date:
                    proposed += f" · {decision.proposed_date}"
                manual_values = bool(
                    decision.decision == "approved" and decision.provider == MANUAL_VALUES_PROVIDER
                )
                decision_item = QStandardItem(
                    msg.ACTIVITY_STATUS_APPROVED_VALUES()
                    if manual_values
                    else msg.ACTIVITY_STATUS_APPROVED()
                    if decision.decision == "approved"
                    else msg.ACTIVITY_STATUS_KEPT()
                )
                notes = []
                if decision.id in page.changed:
                    notes.append(pages.ACTIVITY_FILE_CHANGED())
                    decision_item.setText(f"{decision_item.text()} · {notes[0]}")
                if decision.reason:
                    notes.append(
                        msg.ACTIVITY_STATUS_EVIDENCE(reason=decision.reason)
                        if manual_values
                        else decision.reason
                    )
                if notes:
                    decision_item.setToolTip("\n".join(notes))
                yield (
                    decision_item,
                    JournalTimeItem(decision.decided_at),
                    QStandardItem(str(decision.path)),
                    QStandardItem(proposed),
                    QStandardItem(
                        pages.ACTIVITY_INBOX_FOLDER()
                        if decision.origin == "inbox"
                        else decision.provider
                    ),
                    QStandardItem(
                        msg.ACTIVITY_STRIP_PERCENT(percent=round(decision.confidence_score * 100))
                        if viewing_draft()
                        else f"{decision.confidence_score:.0%}"
                    ),
                    QStandardItem(decision.batch_id[:8]),
                )

        self._fill_table("decisions", self.review_history_model, rows, decisions, page.changed)
        if snapshot_total == 0:
            self.review_history_status.setText(msg.ACTIVITY_STATUS_NONE_DECISION())
        else:
            first = self._history_offset + 1
            last = self._history_offset + len(decisions)
            if viewing_draft():
                summary = msg.ACTIVITY_STATUS_DECISIONS(first=first, last=last, n=snapshot_total)
                if newer_count:
                    summary += " · " + msg.ACTIVITY_STATUS_NEWER(n=newer_count)
            else:
                # The English pager has always used ungrouped counts.
                noun = "decision" if snapshot_total == 1 else "decisions"
                summary = f"{first}-{last} of {snapshot_total} {noun}"
                if newer_count:
                    summary += f" · {newer_count} newer; return to first page to refresh"
            self.review_history_status.setText(summary)
        size = self._history_page_size()
        self.review_history_pager.set_state(self._history_offset // size, size, snapshot_total)

    def _history_page_size(self) -> int:
        layout = getattr(self.history_workspace, "review_history_layout", None)
        return (layout.page_size if layout is not None else None) or self._window.history_page_size

    @Slot(int)
    def _show_history_page(self, page: int) -> None:
        self._history_offset = page * self._history_page_size()
        self._reload_part("decisions", self._reload_review_history)

    @Slot(int)
    def _change_history_page_size(self, size: int) -> None:
        self.history_workspace.review_history_layout.set_page_size(size)
        self._show_history_page(0)
