"""Measure, review and write BPM and opening key from the desktop."""

from __future__ import annotations

import ntpath
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from PySide6.QtCore import (
    QModelIndex,
    QPersistentModelIndex,
    QSignalBlocker,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.job_progress import run_line, time_left_text
from beatneat.audio.mood_signal import ADDON_REQUIRED, mood_addon_available
from beatneat.automation.desktop_server import SERVER_MODE_LABEL
from beatneat.automation.format_conversion_operations import MAX_EXPLICIT_SCOPE_TRACKS
from beatneat.automation.mood_operations import mood_tool_name
from beatneat.db.engine import SessionFactory
from beatneat.domain.measurement_notes import RETAINED_NOTE
from beatneat.optional_addons import addon_available
from beatneat.ui.action_availability import waits_for
from beatneat.ui.addon_setup import open_addon_setup
from beatneat.ui.audit_controls import CANCEL_TEXT, CONTINUE_TEXT, PAUSE_TEXT
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.job_controls import OperationRunJob
from beatneat.ui.page_controls import PageControls
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_paint import TextTableModel
from beatneat.ui.table_widgets import PersistentTableBehavior, remember_table_layout
from beatneat.ui.tool_run import (
    STEP_APPLY,
    STEP_AUDIT,
    STEP_PREVIEW,
    STEP_REVIEW,
    STEP_UNDO,
    StepIndicator,
    tool_results_with_detail,
)
from beatneat.ui.tool_server_service import ToolServerService, ToolService
from beatneat.ui.window_jobs import JobControls
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.config import UserSettings

_SCOPE, _MEASURE, _REVIEW, _PREVIEW, _APPLY = range(5)
_BATCH: Final = "library.tempo_key.batch."
_BATCH_PREVIEW: Final = _BATCH + "preview"
_BATCH_EXECUTE: Final = _BATCH + "execute"
_PAGE_SIZE: Final = 100
_RESULT_SOURCE_ROW: Final = int(Qt.ItemDataRole.UserRole) + 1
_PILOT_THRESHOLD: Final = 1_000
_PILOT_SIZE: Final = 50
_ACTIVE: Final = frozenset({"queued", "running", "pausing", "cancelling"})
_RESUMABLE: Final = frozenset({"paused", "interrupted"})
_RUN_TEXT: Final = {
    "queued": "Waiting to start.",
    "running": "Measuring tracks.",
    "pausing": "Pausing.",
    "cancelling": "Cancelling at the next safe point.",
    "paused": "Paused.",
    "cancelled": "Cancelled. The next measurement starts from the beginning.",
    "interrupted": "Interrupted.",
    "completed": "Measurement finished. Review the results.",
    "failed": "Measurement failed.",
    "refused": "Not started; nothing changed.",
}
_RESULT_TEXT: Final = {
    "unavailable": "Measurement unavailable",
    "held_by_policy": "Kept by field policies",
    "source_changed": "File changed",
    "unsupported_format": "Unsupported tag format",
    "read_failed": "Could not read the file",
    "decode_failed": "Could not decode the file",
    "insufficient_signal": "Too little signal",
    "existing_mood": "Kept the existing mood",
    "abstained": "Estimate below the confidence cutoff",
    "too_short_or_unknown": "Track is too short or its duration is unknown",
}
_FIELD_LABELS: Final = {"bpm": "BPM", "initial_key": "Initial key", "mood": "Mood"}

type _Document = dict[str, Any]
type _Task = Callable[[ToolService], _Document]


def _label(text: str, name: str) -> QLabel:
    label = QLabel(text)
    label.setAccessibleName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _button(text: str, callback: Callable[[], None], *, writes: bool = False) -> QPushButton:
    button = QPushButton(text)
    button.clicked.connect(callback)
    button.setAccessibleName(text)
    button.setMinimumHeight(24)
    if writes:
        button.setProperty("writeAction", True)
    return button


class _ResultTrackItem(QTableWidgetItem):
    """Sort as displayed, with the original path as the tie-breaker."""

    def __lt__(self, other: QTableWidgetItem) -> bool:
        left, right = self.text().casefold(), other.text().casefold()
        return (ntpath.basename(left), left) < (ntpath.basename(right), right)


class _ResultTrackDelegate(QStyledItemDelegate):
    """Leave the exact path in the model for details, sorting and selection."""

    def initStyleOption(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        super().initStyleOption(option, index)
        folder, name = ntpath.split(option.text)
        widget = option.widget
        if not name or widget is None or not option.rect.isValid():
            return
        option.features &= ~QStyleOptionViewItem.ViewItemFeature.WrapText
        option.textElideMode = Qt.TextElideMode.ElideMiddle
        style = widget.style()
        # Let Qt reserve the checkbox and the style's text margins at the current scale.
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, option, widget) + 1
        prefix = f"{name} · "
        remaining = rect.width() - 2 * margin - option.fontMetrics.horizontalAdvance(prefix)
        tail = option.fontMetrics.elidedText(folder, option.textElideMode, max(0, remaining))
        option.text = prefix + tail if tail else name


def _table(name: str, headings: tuple[str, ...], *, select: bool) -> QTableWidget:
    table = QTableWidget(0, len(headings))
    table.setHorizontalHeaderLabels(headings)
    table.setAccessibleName(name)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(
        QAbstractItemView.SelectionMode.SingleSelection
        if select
        else QAbstractItemView.SelectionMode.NoSelection
    )
    table.verticalHeader().hide()
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return table


def _fill(table: QTableWidget, rows: Sequence[Sequence[str]], *, tracks: bool = False) -> None:
    table.clearContents()
    table.clearSelection()
    table.setCurrentCell(-1, -1)
    table.setRowCount(len(rows))
    for row, values in enumerate(rows):
        for column, value in enumerate(values):
            cell = _ResultTrackItem(value) if tracks and column == 0 else QTableWidgetItem(value)
            cell.setToolTip(value)
            table.setItem(row, column, cell)


def _write_service(service: ToolService) -> ToolService:
    if not isinstance(service, ToolServerService) and not service.derived_writes_allowed():
        raise ValueError("The Library writer must be ready to preview or write tags.")
    return service


def _has_measured_tags(comparison: _Document, *, mood: bool) -> bool:
    identity = comparison.get("source_identity") or {}
    return bool(
        comparison.get("proposed")
        and (identity.get("sha256_hex") or (not mood and comparison.get("measurement_revision")))
    )


def _with_window_agreement(value: str, agreeing: object, measured: object) -> str:
    if value and type(agreeing) is int and type(measured) is int and 0 < agreeing <= measured <= 3:
        return f"{value} ({agreeing} of {measured})"
    return value


def _last_measurement_text(measurement: _Document) -> str:
    bpm = measurement.get("bpm")
    windows = measurement.get("windows_read")
    values = [
        _with_window_agreement(
            f"{bpm:g} BPM" if isinstance(bpm, (int, float)) else "",
            measurement.get("bpm_agreements"),
            windows,
        ),
        _with_window_agreement(
            str(measurement.get("initial_key") or ""), measurement.get("key_agreements"), windows
        ),
    ]
    if isinstance(earlier := measurement.get("retained_bpm"), (int, float)):
        values.append(f"{earlier:g} BPM (unconfirmed)")
    if key := measurement.get("retained_initial_key"):
        values.append(f"{key} (unconfirmed)")
    details = " and ".join(value for value in values if value)
    if details:
        return f"Last measurement found {details}."
    return "The last measurement found no tempo or key."


def _result_row(item: _Document, *, mood: bool) -> tuple[str, ...]:
    comparison = item.get("tag_comparison") or {}
    bpm = item.get("bpm")
    status = str(item.get("status") or "")
    if comparison.get("proposed"):
        note = "Tags available to preview"
    elif status == "measured":
        note = "No eligible tag changes"
    else:
        note = str(item.get("reason") or _RESULT_TEXT.get(status, "No estimate"))
    if item.get("decoder_note"):
        note += f" · {item['decoder_note']}"
    if mood:
        return str(item["path"]), str(item.get("mood") or "Unknown"), note
    measured = item.get("windows_read")
    bpm_text = f"{bpm:g}" if isinstance(bpm, (int, float)) else ""
    if bpm_text and item.get("bpm_confidence") == "lower":
        note += " · Lower tempo confidence"
    tempo = _with_window_agreement(bpm_text, item.get("bpm_agreements"), measured)
    key = _with_window_agreement(
        str(item.get("initial_key") or ""), item.get("key_agreements"), measured
    )
    if not tempo and isinstance(earlier := item.get("retained_bpm"), (int, float)):
        tempo = f"{earlier:g} (unconfirmed)"
    if not key and item.get("retained_initial_key"):
        key = f"{item['retained_initial_key']} (unconfirmed)"
    return str(item["path"]), tempo, key, note


def _change_rows(preview: _Document) -> tuple[ChangeRow, ...]:
    path = str(preview["path"])
    current, proposed = preview["current"], preview["proposed"]
    return tuple(
        ChangeRow(
            Path(path).name,
            label,
            ", ".join(map(str, current.get(field, ()))) or None,
            str(proposed[field]),
            tooltip=path,
        )
        for field, label in _FIELD_LABELS.items()
        if field in proposed
    )


def _evaluation_text(document: _Document) -> str:
    accuracy = document.get("accuracy")
    accuracy_text = f"{accuracy:.1%}" if accuracy is not None else "Unavailable"
    details = (
        f"Held-out DEAM accuracy {accuracy_text} ({document['correct']} of {document['accepted']} "
        f"suggestions). Coverage {document['coverage']:.1%} "
        f"({document['accepted']} of {document['held_out']} excerpts)."
    )
    summary = document.get("summary")
    return f"{summary}\n{details}" if summary else details


class _BatchRows(TextTableModel):
    def __init__(self, columns: tuple[str, ...], table: QTableView) -> None:
        super().__init__(table)
        self.columns = columns
        self.rows: list[tuple[str, ...]] = []

    def replace(self, rows: list[tuple[str, ...]]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.columns)

    def text_for_paint(self, row: int, column: int) -> str:
        return self.rows[row][column]

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if index.isValid() and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self.text_for_paint(index.row(), index.column())
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> object:
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.columns[section]
        return None


def _batch_table(name: str, headings: tuple[str, ...]) -> tuple[QTableView, _BatchRows, QWidget]:
    table = QTableView()
    table.setAccessibleName(name)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.verticalHeader().hide()
    model = _BatchRows(headings, table)
    table.setModel(model)
    table.horizontalHeader().setStretchLastSection(True)
    table.setColumnWidth(0, 190)
    return table, model, tool_results_with_detail(table)


def _batch_preview_entries(items: Sequence[_Document]) -> list[tuple[str, ...]]:
    rows: list[tuple[str, ...]] = []
    for item in items:
        if item["status"] == "ready":
            rows.extend(
                (row.track, row.field, row.before or "Empty", row.after or "", "Ready")
                for row in _change_rows(item)
            )
        else:
            rows.append((Path(item["path"]).name, "", "", "", str(item["message"])))
    return rows


class TempoKeyPage(QWidget):
    """Run local measurements and apply a separately confirmed revision to checked tracks."""

    back_requested = Signal()
    wrote = Signal()

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        mood: bool = False,
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__()
        self._mood = mood
        self._session_factory = session_factory
        self._list_prefix = "mood" if mood else "tempo-key"
        self._title = mood_tool_name() if mood else "BPM and key"
        self._operation_prefix = "library.mood." if mood else "library.tempo_key."
        self._batch = self._operation_prefix + "batch."
        self._blocked_reason = ADDON_REQUIRED if mood and not mood_addon_available() else ""
        self.setObjectName("moodPage" if mood else "tempoKeyPage")
        self.setAccessibleName(self._title)
        self._service_factory = service_factory
        self._service: ToolService | None = None
        self._confirm = confirm
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._update)
        self._timer = QTimer(self, interval=500)
        self._timer.timeout.connect(self._poll)
        self._closed = False
        self._selected: tuple[Path, ...] = ()
        self._selection_count = 0
        self._request: _Document = {}
        self._run: _Document = {}
        self._potential = 0
        self._results: _Document = {}
        self._preview: _Document = {}
        self._receipt: _Document = {}
        self._checked: dict[str, None] = {}
        self._batch_source: _Document | None = None
        self._batch_receipts: list[_Document] = []
        self._batch_paths: tuple[str, ...] = ()
        self._pending_remainder: frozenset[str] = frozenset()
        self._pilot_remainder: frozenset[str] = frozenset()
        self._undoing: _Document | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(12)
        self.heading = QLabel(self._title)
        self.heading.setProperty("typeStyle", "heading")
        header = QHBoxLayout()
        header.addWidget(self.heading, 1)
        self.help_button = _button("Help", self._help) if self._mood else None
        if self.help_button is not None:
            header.addWidget(self.help_button)
        if self._blocked_reason or (not self._mood and not addon_available("audio-analysis")):
            header.addWidget(_button("Add or remove add-ons\u2026", open_addon_setup))
        layout.addLayout(header)
        self.help_text = _label("", "Mood analysis help")
        self.help_text.hide()
        layout.addWidget(self.help_text)
        self.steps = StepIndicator(write_step="Apply")
        layout.addWidget(self.steps)
        self.status = _label("", f"{self._title} status")
        layout.addWidget(self.status)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self._build_scope()
        self._build_measure()
        self._build_results()
        self._build_preview()
        self._build_apply()
        layout.addWidget(self.run_controls)
        footer = QHBoxLayout()
        self.back_button = _button("Back", self._back)
        self.back_button.setProperty("kind", "quiet")
        footer.addWidget(self.back_button)
        footer.addWidget(self.latest_button)
        footer.addStretch(1)
        for button in (self.count_button, self.measure_button, self.preview_button):
            button.setProperty("kind", "primary")
            footer.addWidget(button)
        footer.addWidget(self.apply_button)
        footer.addWidget(self.undo_button)
        layout.addLayout(footer)
        self.job = OperationRunJob(
            "mood" if self._mood else "tempo_key",
            self._title,
            pause=self.pause_button,
            continue_=self.continue_button,
            cancel=self.cancel_button,
            send_cancel=self._send_cancel,
        )
        self._show_step(
            _SCOPE, self._blocked_reason or "Choose tracks, an album, a folder tree or the Library."
        )

    def _new_page(self) -> QVBoxLayout:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setSpacing(12)
        self.pages.addWidget(page)
        return page_layout

    def _build_scope(self) -> None:
        layout = self._new_page()
        self.scope_kind = QComboBox()
        self.scope_kind.setAccessibleName("Measurement scope")
        for key, label in (
            ("paths", "Selected tracks"),
            ("album", "Album"),
            ("folder", "Folder tree"),
            ("library", "Entire Library"),
        ):
            self.scope_kind.addItem(label, key)
        self.selected_count = _label("", "Selected track count")
        self.album, self.album_artist, self.folder = QLineEdit(), QLineEdit(), QLineEdit()
        for widget, name in (
            (self.album, "Album title"),
            (self.album_artist, "Album artist, optional"),
            (self.folder, "Library folder"),
        ):
            widget.setAccessibleName(name)
            widget.setClearButtonEnabled(True)
        self._folder_row = QWidget()
        folder_layout = QHBoxLayout(self._folder_row)
        folder_layout.setContentsMargins(0, 0, 0, 0)
        folder_layout.addWidget(self.folder, 1)
        browse = _button("Browse…", self._browse)
        browse.setAccessibleName("Browse for a Library folder")
        folder_layout.addWidget(browse)
        self._scope_form = QFormLayout()
        self._scope_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self._scope_form.addRow("Scope", self.scope_kind)
        self._scope_form.addRow(self.selected_count)
        self._scope_form.addRow("Album title", self.album)
        self._scope_form.addRow("Album artist", self.album_artist)
        self._scope_form.addRow("Folder", self._folder_row)
        layout.addLayout(self._scope_form)
        self.latest_button = _button("Open latest run", self._latest)
        self.count_button = _button("Count tracks", self._count)
        layout.addStretch(1)
        self.scope_kind.currentIndexChanged.connect(self._update_scope)
        self._update_scope()

    def _build_measure(self) -> None:
        layout = self._new_page()
        explanation = _label(
            "Measure mood locally. Suggestions below the confidence cutoff stay blank."
            if self._mood
            else "Measure tempo and opening key locally. Weak or ambiguous estimates stay blank.",
            "What measurement reads",
        )
        layout.addWidget(explanation)
        self.run_controls = QWidget()
        actions = QHBoxLayout(self.run_controls)
        actions.setContentsMargins(0, 0, 0, 0)
        self.progress = QProgressBar()
        self.progress.setAccessibleName(f"{self._title} measurement progress")
        actions.addWidget(self.progress, 1)
        self.pause_button = _button(PAUSE_TEXT, self._pause)
        self.continue_button = _button(CONTINUE_TEXT, self._continue)
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the work.
        self.cancel_button = _button(f"{CANCEL_TEXT}…", self._cancel)
        self.cancel_button.setObjectName(
            "moodCancelButton" if self._mood else "tempoKeyCancelButton"
        )
        self.cancel_button.setAccessibleName(f"Cancel: {self._title}")
        for button in (self.pause_button, self.continue_button, self.cancel_button):
            actions.addWidget(button)
        self.measure_button = _button("Measure tracks", self._measure_or_review)
        layout.addStretch(1)

    def _build_results(self) -> None:
        layout = self._new_page()
        headings = (
            ("Track", "Mood", "Result") if self._mood else ("Track", "BPM", "Opening key", "Result")
        )
        self.results = _table(f"{self._title} results", headings, select=True)
        self.results.setItemDelegateForColumn(0, _ResultTrackDelegate(self.results))
        self.results.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column in range(1, len(headings) - 1):
            self.results.horizontalHeader().setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        self._results_layout = self._remember_table(
            self.results,
            "results",
            default_page_size=_PAGE_SIZE,
            sortable=True,
        )
        self._page_size = (
            self._results_layout.page_size if self._results_layout else None
        ) or _PAGE_SIZE
        self.results.itemSelectionChanged.connect(self._update)
        self.results.itemChanged.connect(self._check_changed)
        self.suggestions_only = QCheckBox("Tracks with suggested changes")
        self.suggestions_only.setAccessibleName("Show only tracks with suggested changes")
        self.suggestions_only.setMinimumHeight(24)
        self.suggestions_only.toggled.connect(lambda _active: self._load_results(0))
        layout.addWidget(self.suggestions_only)
        self.pilot_first = QCheckBox("Write the first 50 tracks as a pilot")
        self.pilot_first.setAccessibleName("Write the first 50 checked tracks as a pilot")
        self.pilot_first.setMinimumHeight(24)
        self.pilot_first.setToolTip(
            "Preview and confirm the first 50 checked tracks together. "
            "Preview the remaining tracks separately after the pilot."
        )
        self.pilot_first.toggled.connect(self._update)
        layout.addWidget(self.pilot_first)
        layout.addWidget(tool_results_with_detail(self.results))
        self.results_pager = PageControls()
        self.results_pager.page_requested.connect(
            lambda page: self._load_results(page * self._page_size)
        )
        self.results_pager.page_size_changed.connect(self._change_page_size)
        layout.addWidget(self.results_pager)
        actions = QHBoxLayout()
        self.preview_button = _button("Preview selected track", self._preview_choices)
        self.check_page_button = _button("Check visible suggestions", self._check_page)
        actions.addStretch(1)
        actions.addWidget(self.check_page_button)
        layout.addLayout(actions)

    def _remember_table(
        self,
        table: QTableView,
        name: str,
        *,
        default_page_size: int | None = None,
        sortable: bool = False,
    ) -> PersistentTableBehavior | None:
        if self._session_factory is None:
            return None
        table.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        table.setSortingEnabled(sortable)
        return remember_table_layout(
            table,
            self._session_factory,
            f"{self._list_prefix}-{name}",
            default_page_size=default_page_size,
        )

    def _build_preview(self) -> None:
        layout = self._new_page()
        self.backup = _label("", "Recovery copy location")
        self.backup.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.backup)
        self.evaluation = _label("", "Held-out mood accuracy and coverage")
        self.evaluation.hide()
        layout.addWidget(self.evaluation)
        self.changes = _table(
            f"{self._title} tag changes", ("Field", "Current", "Proposed"), select=False
        )
        self._remember_table(self.changes, "tag-changes")
        layout.addWidget(self.changes)
        self.batch_preview_table, self._batch_preview_rows, self.batch_details = _batch_table(
            "Batch tag preview", ("Track", "Field", "Current", "Proposed", "Result")
        )
        self._remember_table(self.batch_preview_table, "batch-preview")
        self.batch_details.hide()
        layout.addWidget(self.batch_details)
        self.apply_button = _button("Apply tags…", self._apply, writes=True)

    def _build_apply(self) -> None:
        layout = self._new_page()
        self.receipt_text = _label("", "Track and applied tags")
        self.receipt_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.receipt_text)
        self.undo_button = _button("Undo tag changes…", self._undo, writes=True)
        self.batch_results, self._batch_result_rows, self.batch_results_splitter = _batch_table(
            "Batch tag results", ("Track", "Result", "Details")
        )
        self._remember_table(self.batch_results, "batch-receipts")
        self.batch_results.selectionModel().selectionChanged.connect(self._update)
        layout.addWidget(self.batch_results_splitter, 1)
        self.batch_results_splitter.hide()
        self.review_remaining_button = _button("Review remaining tracks", self._return_to_review)
        self.review_remaining_button.setProperty("kind", "quiet")
        layout.addWidget(self.review_remaining_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)

    @property
    def writing(self) -> bool:
        return self._runner.phase in {"apply", "batch_start", "undo"} or (
            self._batch_source is not None and self._run.get("status") in _ACTIVE | _RESUMABLE
        )

    @property
    def _offset(self) -> int:
        return int(self._results.get("offset", 0))

    def open_selection(
        self,
        selected: Sequence[Path],
        settings: UserSettings,
        *,
        selection_count: int | None = None,
        audit_on_open: bool = False,
    ) -> None:
        if self._closed:
            return
        if self._mood:
            self._blocked_reason = "" if mood_addon_available() else ADDON_REQUIRED
        paths = tuple(selected)
        if self._runner.phase == "plan":
            self._runner.replace_when_idle(
                lambda: self.open_selection(
                    paths, settings, selection_count=selection_count, audit_on_open=audit_on_open
                )
            )
            return
        count = len(paths) if selection_count is None else selection_count
        same_selection = paths == self._selected and count == self._selection_count
        screen = self.pages.currentIndex()
        if same_selection and (screen != _SCOPE or self._runner.busy):
            return
        if self.writing:
            self.status.setText(
                "The confirmed write is finishing. Choose another scope when it completes."
            )
            return
        state = self._run.get("status")
        if state in _ACTIVE or self._runner.phase == "run":
            return
        if screen != _SCOPE and state in _RESUMABLE:
            return
        if self._runner.busy:
            self._runner.discard()
        self._selected = paths
        self._service = None
        self._selection_count = count
        tracks = "track" if count == 1 else "tracks"
        self.selected_count.setText(f"{count:,} {tracks} selected in Library.")
        index = self.scope_kind.findData("paths" if count else "folder")
        self.scope_kind.setCurrentIndex(index)
        if not self.folder.text() and settings.default_library_location:
            self.folder.setText(settings.default_library_location)
        self._request = {}
        self._run = {}
        self._potential = 0
        self._results = {}
        self._preview = {}
        self._receipt = {}
        self._checked.clear()
        self._batch_source = None
        self._batch_receipts = []
        self._batch_paths = ()
        self._pending_remainder = frozenset()
        self._pilot_remainder = frozenset()
        self.pilot_first.setChecked(getattr(settings, "tools_write_pilot_first", True))
        self._show_step(
            _SCOPE, self._blocked_reason or "Choose tracks, an album, a folder tree or the Library."
        )
        if paths and audit_on_open and not self._blocked_reason and not self._runner.busy:
            self._count()

    def _update_scope(self) -> None:
        scope = self.scope_kind.currentData()
        self._scope_form.setRowVisible(self.selected_count, scope == "paths")
        self._scope_form.setRowVisible(self.album, scope == "album")
        self._scope_form.setRowVisible(self.album_artist, scope == "album")
        self._scope_form.setRowVisible(self._folder_row, scope == "folder")

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Choose a Library folder", self.folder.text()
        )
        if folder:
            self.folder.setText(folder)

    def _count(self) -> None:
        kind = str(self.scope_kind.currentData())
        if kind == "paths" and self._selection_count > MAX_EXPLICIT_SCOPE_TRACKS:
            self.status.setText(
                f"Select up to {MAX_EXPLICIT_SCOPE_TRACKS:,} tracks, "
                "or choose an album or folder tree."
            )
            return
        album_artist = self.album_artist.text().strip()
        scopes: dict[str, _Document] = {
            "paths": {"paths": [str(path) for path in self._selected] if kind == "paths" else ()},
            "album": {"album": self.album.text().strip()},
            "folder": {"folder": self.folder.text().strip()},
            "library": {"library": True},
        }
        scope = scopes[kind]
        if not scope[kind]:
            self.status.setText("Choose the tracks, album or folder to measure.")
            return
        if kind == "album" and album_artist:
            scope["album_artist"] = album_artist
        self._request = {"scope": scope}
        self.status.setText("Counting tracks.")
        self._operation("plan", self._batch + "plan", self._request)

    def open_run_results(self, run_id: str) -> None:
        """0.8.64: show one measurement run's tracks with suggested changes (Home's overnight
        suggestions to review); the preview and its confirmation stay the page's own."""

        if self._closed or not run_id or self.writing or self._run.get("status") in _ACTIVE:
            return

        def load(service: ToolService) -> _Document:
            return service.get_operation_run(run_id)

        self.status.setText("Opening the measurement.")
        self._task("open_run", load)

    def _latest(self) -> None:
        def load(service: ToolService) -> _Document:
            runs = service.list_operation_runs(operation=self._batch + "measure", limit=1)["runs"]
            return service.get_operation_run(runs[0]["run_id"]) if runs else {}

        self._task("latest", load)

    def _can_continue_measurement(self) -> bool:
        state = self._run.get("status")
        return state in _RESUMABLE | {"failed"} and bool(
            (self._run.get("controls") or {}).get("resume", state in _RESUMABLE)
        )

    def _measure_or_review(self) -> None:
        if self._run.get("status") == "completed":
            self._load_results(0)
            return
        paused_run_id = ""
        if self._can_continue_measurement():
            # Failed runs retain their evidence. Only a paused segment needs cancelling
            # before a fresh measurement can start.
            choice = run_start_choice(self, self._title, self._run, unit="tracks")
            if choice == "continue":
                self._continue()
                return
            if choice != "start_over":
                return
            if self._run.get("status") in _RESUMABLE:
                paused_run_id = str(self._run.get("run_id") or "")
        arguments = self._run.get("arguments")
        request = dict(self._request or (arguments if isinstance(arguments, dict) else {}))

        def submit(service: ToolService) -> _Document:
            if not isinstance(service, ToolServerService):
                service.operation_runs.background = True
            if paused_run_id:
                # Start over: the paused measurement's progress is discarded first.
                service.cancel_operation_run(paused_run_id)
            return service.submit_operation_run(
                self._batch + "measure", request, transport="desktop"
            )

        self.status.setText("Starting measurement.")
        self._task("run", submit)

    def _run_action(self, action: Callable[[ToolService, str], _Document]) -> None:
        if run_id := self._run.get("run_id"):
            self._task("run", lambda service: action(service, run_id))

    def _poll(self) -> None:
        self._run_action(lambda service, run_id: service.get_operation_run(run_id))

    def _pause(self) -> None:
        self._run_action(lambda service, run_id: service.pause_operation_run(run_id))

    def _cancel(self) -> None:
        """0.8.61: Cancel asks first, then discards the run's progress (written tags stay)."""

        writes = self._batch_source is not None
        if confirm_run_cancel(
            self, self.job.label or self._title, self._run, unit="tracks", writes_files=writes
        ):
            self._send_cancel()

    def _send_cancel(self) -> None:
        self._run_action(lambda service, run_id: service.cancel_operation_run(run_id))

    def _continue(self) -> None:
        def resume(service: ToolService, run_id: str) -> _Document:
            if not isinstance(service, ToolServerService):
                service.operation_runs.background = True
            return service.resume_operation_run(run_id)

        self._run_action(resume)

    def _load_results(self, offset: int) -> None:
        run_id = self._run.get("run_id")
        if not run_id:
            return
        choices = {
            "run_id": run_id,
            "offset": offset,
            "limit": self._page_size,
            "suggestions_only": self.suggestions_only.isChecked(),
        }

        def load(service: ToolService) -> _Document:
            return service.invoke(self._batch + "results", choices) | {
                "suggestions_only": choices["suggestions_only"]
            }

        self._task("results", load)

    def _change_page_size(self, size: int) -> None:
        self._page_size = size
        if self._results_layout is not None:
            self._results_layout.set_page_size(size)
        self._load_results(0)

    def _selected_result(self) -> _Document:
        selection = self.results.selectionModel().selectedRows()
        items = self._results.get("items", ())
        source_row = selection[0].data(_RESULT_SOURCE_ROW) if selection else None
        return (
            items[source_row]
            if isinstance(source_row, int) and 0 <= source_row < len(items)
            else {}
        )

    def _check_changed(self, item: QTableWidgetItem) -> None:
        path = item.data(Qt.ItemDataRole.UserRole)
        if item.column() != 0 or not isinstance(path, str):
            return
        if item.checkState() == Qt.CheckState.Checked:
            if len(self._checked) >= MAX_EXPLICIT_SCOPE_TRACKS and path not in self._checked:
                with QSignalBlocker(self.results):
                    item.setCheckState(Qt.CheckState.Unchecked)
                self.status.setText(f"Check up to {MAX_EXPLICIT_SCOPE_TRACKS:,} tracks.")
            else:
                self._checked[path] = None
        else:
            self._checked.pop(path, None)
        self._update()

    def _check_page(self) -> None:
        with QSignalBlocker(self.results):
            for index in range(self.results.rowCount()):
                cell = self.results.item(index, 0)
                if cell is None:
                    continue
                path = cell.data(Qt.ItemDataRole.UserRole)
                if isinstance(path, str) and len(self._checked) < MAX_EXPLICIT_SCOPE_TRACKS:
                    self._checked[path] = None
                    cell.setCheckState(Qt.CheckState.Checked)
        self._update()

    def _offer_pilot(self) -> bool:
        return len(self._checked) > _PILOT_THRESHOLD and not self._pilot_remainder.issuperset(
            self._checked
        )

    def _preview_choices(self) -> None:
        if self._runner.busy or self.pages.currentIndex() != _REVIEW:
            return
        if self._mood or not self._checked:
            self._preview_track()
            return
        paths = list(self._checked)
        remainder: frozenset[str] = frozenset()
        if self._offer_pilot() and self.pilot_first.isChecked():
            remainder = frozenset(paths[_PILOT_SIZE:])
            paths = paths[:_PILOT_SIZE]
        self._preview_tempo_paths(paths, remainder)

    def _preview_tempo_paths(
        self, paths: list[str], remainder: frozenset[str] = frozenset()
    ) -> None:
        arguments = {"run_id": self._run.get("run_id"), "paths": paths}
        self.status.setText("Preparing the exact preview for the selected tracks.")

        def preview(service: ToolService) -> _Document:
            document = _write_service(service).invoke(_BATCH_PREVIEW, arguments)
            return {
                **document,
                "rows": _batch_preview_entries(document["items"]),
                "selected_paths": tuple(paths),
                "pilot_remainder": remainder,
            }

        self._task("batch_preview", preview)

    def open_recorded_mood_preview(self, path: Path, sha256: str) -> None:
        """Reuse the normal exact Preview and Apply for a measured track from Review."""
        if not self._mood or self._closed or self._blocked_reason:
            return
        if self._runner.busy or self.writing or self._run.get("status") in _ACTIVE | _RESUMABLE:
            self.status.setText("Finish the current Mood step before opening another preview.")
            return
        self._preview = {}
        self.status.setText("Preparing the exact mood tag preview.")
        self._operation(
            "preview",
            "library.mood.preview",
            {"path": str(path), "expected_sha256": sha256},
            writes=True,
        )

    def _preview_track(self) -> None:
        selected = self._selected_result()
        comparison = selected.get("tag_comparison") or {}
        if not _has_measured_tags(comparison, mood=self._mood):
            return
        if not self._mood and comparison.get("measurement_revision"):
            self._preview_tempo_paths([selected["path"]])
            return
        digest = (comparison.get("source_identity") or {}).get("sha256_hex")
        self.status.setText("Preparing a fresh preview for the selected track.")
        self._operation(
            "preview",
            self._operation_prefix + "preview",
            {"path": selected["path"], "expected_sha256": digest},
            writes=True,
        )

    def _apply(self) -> None:
        preview = self._preview
        if self._runner.busy:
            self.status.setText(waits_for("the tag request"))
            return
        if not preview.get("confirmation_id"):
            self.status.setText("Preview the tag changes before applying them.")
            return
        if "items" in preview:
            self._apply_batch(preview)
            return
        spec = WriteConfirmationSpec(
            "Apply this mood tag?" if self._mood else "Apply these BPM and key tags?",
            "Write the previewed tags to this track.",
            _change_rows(preview),
            ("Keep a verified recovery copy.", "Verify the tags and audio before saving the file."),
            confirm_label="Apply tags",
            reversibility="Undo restores the exact original file.",
            scope=str(preview["path"]),
        )
        if self._confirm(self, spec) and not self._closed and self._preview is preview:
            self._preview = {}
            self.status.setText("Writing the confirmed tags.")
            self._operation(
                "apply",
                self._operation_prefix + "execute",
                {"path": preview["path"], "confirmation_id": preview["confirmation_id"]},
                writes=True,
            )

    def _apply_batch(self, preview: _Document) -> None:
        ready = int(preview["ready_count"])
        left_out = int(preview["total"]) - ready
        remainder = preview["pilot_remainder"]
        samples = tuple(
            row
            for item in preview["items"][:20]
            if item["status"] == "ready"
            for row in _change_rows(item)
        )
        summary = f"Write the reviewed tags to {ready:,} tracks. {left_out:,} left out."
        if remainder:
            summary += f" The remaining {len(remainder):,} tracks need a separate preview."
        paths = preview["selected_paths"]
        spec = WriteConfirmationSpec(
            "Apply the BPM and key pilot?"
            if remainder
            else "Apply the previewed BPM and key changes?",
            summary,
            samples,
            ("Back up each original.", "Verify the tags and audio before saving each file."),
            confirm_label="Apply tags",
            reversibility="Each committed file has its own Undo.",
            scope=paths[0] if len(paths) == 1 else "",
        )
        if (
            not self._confirm(self, spec)
            or self._closed
            or self._runner.busy
            or self._preview is not preview
        ):
            return
        self._batch_source = self._run
        self._run = {}
        self._preview = {}
        self._batch_receipts = []
        self._batch_paths = paths
        self._pending_remainder = remainder
        self._batch_result_rows.replace([])
        self.receipt_text.clear()
        self.batch_results_splitter.show()
        self._show_step(_APPLY, "Starting the confirmed batch.")

        def submit(service: ToolService) -> _Document:
            service = _write_service(service)
            if not isinstance(service, ToolServerService):
                service.operation_runs.background = True
            return service.submit_operation_run(
                _BATCH_EXECUTE, {"confirmation_id": preview["confirmation_id"]}, transport="desktop"
            )

        self._task("batch_start", submit)

    def _selected_receipt(self) -> _Document:
        if self._batch_source is None:
            return self._receipt
        row = self.batch_results.currentIndex().row()
        return self._batch_receipts[row] if 0 <= row < len(self._batch_receipts) else {}

    def _undo(self) -> None:
        receipt = self._selected_receipt()
        if self._runner.busy or self.writing:
            self.status.setText(waits_for("the tag request"))
            return
        if not receipt.get("operation_id") or receipt.get("status") == "undone":
            self.status.setText("Select an applied tag change to undo.")
            return
        confirmed = self._confirm(
            self,
            WriteConfirmationSpec(
                "Undo these tag changes?",
                "Restore the selected track from its verified recovery copy.",
                (),
                ("Verify the current track and its recovery copy before restoring.",),
                confirm_label="Undo tag changes",
                scope=str(receipt["path"]),
            ),
        )
        if (
            confirmed
            and not self._closed
            and not self._runner.busy
            and not self.writing
            and self._selected_receipt() is receipt
        ):
            self._undoing = receipt
            self._operation(
                "undo", "review.undo", {"operation_id": receipt["operation_id"]}, writes=True
            )

    def _help(self) -> None:
        if self.help_text.isVisible():
            self.help_text.hide()
        else:
            self._operation("help", self._operation_prefix + "help", {})

    def _operation(
        self, phase: str, name: str, arguments: Mapping[str, object], *, writes: bool = False
    ) -> None:
        self._task(
            phase,
            lambda service: (_write_service(service) if writes else service).invoke(
                name, dict(arguments)
            ),
        )

    def _task(self, phase: str, action: _Task) -> None:
        if self._closed:
            return
        service, factory = self._service, self._service_factory

        def work(_progress: Progress) -> tuple[ToolService, _Document]:
            active = service or factory()
            return active, action(active)

        self._runner.start(phase, work)

    @Slot(str, object)
    def _finished(self, phase: str, outcome: object) -> None:
        if self._closed:
            return
        self._service, document = cast("tuple[ToolService, _Document]", outcome)
        if phase == "help":
            summary = _evaluation_text(document)
            labels = ", ".join(document["labels"])
            self.help_text.setText(
                f"{summary} Labels are {labels}. Mood stays Unknown below the "
                f"{document['confidence_bar']:.0%} confidence bar. Audio stays on this computer."
            )
            self.help_text.show()
        elif phase == "plan":
            self._run = {}
            self._checked.clear()
            self._pilot_remainder = frozenset()
            self._potential = int(document["potential_count"])
            self.progress.setValue(0)
            with QSignalBlocker(self.suggestions_only):
                self.suggestions_only.setChecked(False)
            message = (
                f"{self._potential:,} of {document['total']:,} tracks are eligible to measure."
            )
            self.status.setToolTip("")
            if not self._mood and (measurement := document.get("current_measurement")):
                message += f" {_last_measurement_text(measurement)}"
                if measurement.get("retained_note"):
                    self.status.setToolTip(RETAINED_NOTE)
            self._show_step(_MEASURE, message)
        elif phase == "open_run":
            self._request = {}
            self._potential = 0
            self._checked.clear()
            self._pilot_remainder = frozenset()
            self._show_step(_MEASURE, "")
            self._show_run(document)
            if document.get("status") == "completed":
                with QSignalBlocker(self.suggestions_only):
                    self.suggestions_only.setChecked(True)
                self._load_results(0)
        elif phase == "latest":
            if document:
                self._request = {}
                self._potential = 0
                self._checked.clear()
                self._pilot_remainder = frozenset()
                self._show_step(_MEASURE, "")
                self._show_run(document)
            else:
                self.status.setText(f"There is no {self._title} measurement run yet.")
        elif phase in {"run", "batch_start"}:
            self._show_run(document)
        elif phase == "results":
            self._show_results(document)
        elif phase == "preview":
            self._show_preview(document)
        elif phase == "batch_preview":
            self._show_batch_preview(document)
        elif phase == "apply":
            self._show_receipt(document)
        elif phase == "undo":
            if self._batch_source is not None and self._undoing is not None:
                self._undoing["status"] = "undone"
                self._show_batch_results(self._batch_receipts)
            else:
                self._receipt = {}
                self.receipt_text.clear()
            self._undoing = None
            self.status.setText(self._warnings("Restored the original file.", document))
            self.wrote.emit()
        self._update()

    def _show_run(self, document: _Document) -> None:
        self._run = document
        state = str(document["status"])
        control = document.get("control")
        progress = document.get("progress") or {}
        self.progress.setValue(
            100 if state == "completed" else round(float(progress.get("percent") or 0))
        )
        shown = state
        if state in _ACTIVE and control in {"pause", "cancel"}:
            shown = "pausing" if control == "pause" else "cancelling"
        error = (document.get("error") or {}).get("message")
        message = error or _RUN_TEXT.get(shown, "Measurement")
        for note_key in ("unreadable_note", "left_out_note"):
            if note := (document.get("result") or {}).get(note_key):
                message = f"{message} {note}"
        if self._batch_source is not None:
            if shown == "running":
                message = "Writing the confirmed BPM and key tags."
            elif shown == "completed":
                result = document.get("result") or {}
                message = (
                    f"{result.get('written_count', 0):,} written · "
                    f"{result.get('left_out_count', 0):,} left out."
                )
                for path in self._batch_paths:
                    self._checked.pop(path, None)
                self._pilot_remainder = self._pending_remainder
                if self._pilot_remainder:
                    message += f" {len(self._checked):,} tracks still need a preview."
            elif error:
                message = error
            elif shown == "failed":
                message = "The batch could not finish."
            elif shown == "cancelled":
                message = (
                    "Cancelled. Nothing more was written; the files already written stay "
                    "written, with their Undo."
                )
            if state not in _ACTIVE:
                result = document.get("result") or {}
                self._batch_receipts = list(result.get("items") or ())
                self._show_batch_results(self._batch_receipts)
                if any(item.get("operation_id") for item in self._batch_receipts):
                    self.wrote.emit()
        line = ""
        if shown == "running":
            # 0.8.61: "X of Y tracks done · N%" and the time left ("Estimating…" at first).
            eta = progress.get("eta_seconds")
            line = run_line(
                progress.get("done"), progress.get("total"), unit="tracks", eta_seconds=eta
            )
            if not line and isinstance(eta, int | float):
                line = time_left_text(float(eta))
        if state in _ACTIVE and isinstance(self._service, ToolServerService):
            message = f"{SERVER_MODE_LABEL} · {message}"
        self.status.setText(f"{message} {line}" if line else message)
        if state in _ACTIVE:
            self._timer.start()
        else:
            self._timer.stop()

    def _show_results(self, document: _Document) -> None:
        self._results = document
        total = int(document["total"])
        if self._offset and self._offset >= total:
            self._load_results(max(0, (total - 1) // self._page_size) * self._page_size)
            return
        items = document["items"]
        with QSignalBlocker(self.results):
            self.results.setSortingEnabled(False)
            _fill(self.results, [_result_row(item, mood=self._mood) for item in items], tracks=True)
            for row, item in enumerate(items):
                cell = self.results.item(row, 0)
                if cell is None:
                    continue
                cell.setData(_RESULT_SOURCE_ROW, row)
                if self._mood:
                    continue
                for column, key in ((1, "retained_bpm"), (2, "retained_initial_key")):
                    if item.get(key) is not None and (field := self.results.item(row, column)):
                        field.setToolTip(RETAINED_NOTE)
                comparison = item.get("tag_comparison") or {}
                if _has_measured_tags(comparison, mood=False):
                    cell.setFlags(cell.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    cell.setData(Qt.ItemDataRole.UserRole, item["path"])
                    cell.setCheckState(
                        Qt.CheckState.Checked
                        if item["path"] in self._checked
                        else Qt.CheckState.Unchecked
                    )
            self.results.setSortingEnabled(self._results_layout is not None)
        suggested = int(document["suggestion_count"])
        position = (
            f"Tracks {self._offset + 1:,} to {self._offset + len(items):,} of {total:,}."
            if items
            else "No tracks in this view."
        )
        summary = f"{position} {suggested:,} tracks have suggested tag changes."
        if unreadable := document.get("unreadable_count"):
            noun = "file" if unreadable == 1 else "files"
            summary += f" {unreadable:,} {noun} had measurement failures."
        saved_summary = self._run.get("result") or {}
        retained = document.get("retained_count", saved_summary.get("retained_count"))
        if retained:
            noun = "track" if retained == 1 else "tracks"
            summary += f" Earlier estimates on {retained:,} {noun} remain unconfirmed."
        self._show_step(_REVIEW, summary)

    def _show_preview(self, document: _Document) -> None:
        self.batch_details.hide()
        self.changes.show()
        self._preview = document if document.get("status") == "ready" else {}
        evaluation = document.get("evaluation")
        self.evaluation.setVisible(bool(evaluation))
        if evaluation:
            self.evaluation.setText(_evaluation_text(evaluation))
        if self._preview:
            changes = _change_rows(document)
            _fill(
                self.changes,
                [(row.field, row.before or "Empty", row.after or "") for row in changes],
            )
            self.backup.setText(str(document["backup_path"]))
            message = f"Preview the tag changes for {Path(document['path']).name}."
        else:
            _fill(self.changes, [])
            self.backup.clear()
            status = str(document.get("measurement_status") or "")
            message = _RESULT_TEXT.get(status, "There are no eligible tag changes for this track.")
            message = f"{message.rstrip('.')}."
        self._show_step(_PREVIEW, message)

    def _show_batch_preview(self, document: _Document) -> None:
        self._preview = document
        self.changes.hide()
        self.batch_details.show()
        self._batch_preview_rows.replace(document["rows"])
        if document["rows"]:
            self.batch_preview_table.selectRow(0)
        ready = int(document["ready_count"])
        items = document["items"]
        backup_path = items[0].get("backup_path") if len(items) == ready == 1 else None
        self.backup.setText(backup_path or "Each ready track has its own verified recovery copy.")
        message = f"{ready:,} ready · {int(document['total']) - ready:,} left out."
        if remainder := document["pilot_remainder"]:
            message = f"Pilot · {message} {len(remainder):,} tracks are outside this preview."
        self._show_step(_PREVIEW, message)

    def _show_batch_results(self, receipts: Sequence[_Document]) -> None:
        self._batch_result_rows.replace(
            [
                (
                    Path(item["path"]).name,
                    {"written": "Written", "blocked": "Left out", "undone": "Undone"}[
                        item["status"]
                    ],
                    item.get("message") or item["path"],
                )
                for item in receipts
            ]
        )
        if receipts:
            self.batch_results.selectRow(0)

    def _show_receipt(self, document: _Document) -> None:
        if document.get("status") != "written" or not document.get("operation_id"):
            self.status.setText("No tag change was recorded.")
            return
        self._receipt = document
        self.batch_results_splitter.hide()
        written = document.get("written") or {}
        values = [
            f"{label} {written[key]}" for key, label in _FIELD_LABELS.items() if key in written
        ]
        self.receipt_text.setText("\n".join((str(document["path"]), *values)))
        self._show_step(_APPLY, self._warnings("Saved the verified tag changes.", document))
        self.wrote.emit()

    @staticmethod
    def _warnings(message: str, document: _Document) -> str:
        return " ".join((message, *map(str, document.get("warnings") or ())))

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        if not self._closed:
            if phase == "results":
                with QSignalBlocker(self.suggestions_only):
                    self.suggestions_only.setChecked(bool(self._results.get("suggestions_only")))
            if phase == "batch_start":
                self._return_to_review()
            elif phase == "undo":
                self._undoing = None
            self.status.setText(message)
            self._update()

    def _back(self) -> None:
        step = self.pages.currentIndex()
        if self._runner.phase == "plan":
            self._runner.discard()
        if step == _SCOPE:
            self.back_requested.emit()
        elif step == _MEASURE:
            if self._run.get("status") in _ACTIVE:
                self.back_requested.emit()
            else:
                self._show_step(
                    _SCOPE,
                    self._blocked_reason
                    or "Choose tracks, an album, a folder tree or the Library.",
                )
        elif step == _REVIEW:
            self._show_step(_MEASURE, "Measurement finished. Review the results.")
        elif step == _APPLY and self.writing:
            self.back_requested.emit()
        else:
            self._return_to_review()

    def _return_to_review(self) -> None:
        self._preview = {}
        if self._batch_source is not None:
            self._run = self._batch_source
            self._batch_source = None
            self._batch_receipts = []
            self._batch_paths = ()
            self._pending_remainder = frozenset()
        if self._results:
            self._show_results(self._results)
        else:
            self._show_step(_REVIEW, "Check the tracks you want to preview.")

    def _show_step(self, step: int, status: str) -> None:
        self.pages.setCurrentIndex(step)
        self.status.setText(status)
        self._update()

    def _update(self, *_args: object) -> None:
        busy, screen = self._runner.busy, self.pages.currentIndex()
        phase = self._runner.phase
        state = self._run.get("status")
        if screen == _APPLY:
            undo_available = self._batch_source is None or (
                state not in _ACTIVE | _RESUMABLE
                and any(item.get("operation_id") for item in self._batch_receipts)
            )
            step = STEP_UNDO if undo_available else STEP_APPLY
        elif screen == _PREVIEW:
            step = STEP_APPLY if phase == "apply" else STEP_PREVIEW
        elif screen == _REVIEW:
            step = STEP_PREVIEW if phase in {"preview", "batch_preview"} else STEP_REVIEW
        else:
            step = STEP_AUDIT
        if self.steps.current != step:
            self.steps.set_current(step)
        cast(QWidget, self.pages.currentWidget()).setEnabled(not busy)
        self.back_button.setEnabled(not busy or phase == "plan")
        self.count_button.setVisible(screen == _SCOPE)
        self.count_button.setEnabled(not busy and not self._blocked_reason)
        self.latest_button.setVisible(screen == _SCOPE)
        self.latest_button.setEnabled(not busy)
        self.measure_button.setVisible(screen == _MEASURE)
        self.preview_button.setVisible(screen == _REVIEW)
        self.apply_button.setVisible(screen == _PREVIEW)
        self.undo_button.setVisible(step == STEP_UNDO)
        self.run_controls.setVisible(
            screen == _MEASURE or (screen == _APPLY and self._batch_source is not None)
        )
        self.job.label = f"{self._title} writes" if self._batch_source is not None else self._title
        writes = self._batch_source is not None
        if self.job.controls.writes_files != writes:
            # 0.8.61: the strip's Cancel says that written tags stay, with their Undo.
            self.job.controls = JobControls(
                pause=True, stop=True, continue_after_stop=True, writes_files=writes
            )
        if self.help_button is not None:
            self.help_button.setEnabled(not busy)
        completed = state == "completed"
        can_continue = self._can_continue_measurement()
        restart = (
            state == "failed"
            and not can_continue
            and bool(self._request or self._run.get("arguments"))
        )
        text = "Review results" if completed else "Start over" if restart else "Measure tracks"
        self.measure_button.setText(text)
        self.measure_button.setAccessibleName(text)
        self.measure_button.setEnabled(
            not busy
            and (
                completed
                or bool(
                    self._request
                    and self._potential
                    and not self._blocked_reason
                    and state not in _ACTIVE | _RESUMABLE
                )
                or ((can_continue or restart) and not self._blocked_reason)
            )
        )
        controls = self._run.get("controls") or {}
        control = self._run.get("control")
        active = state in {"queued", "running"}
        self.pause_button.setEnabled(
            not busy and not control and bool(controls.get("pause", active))
        )
        self.cancel_button.setEnabled(
            not busy and control != "cancel" and bool(controls.get("cancel", active))
        )
        self.continue_button.setEnabled(
            not busy
            and not self._blocked_reason
            and bool(controls.get("resume", state in _RESUMABLE))
        )
        self.results_pager.set_state(
            self._offset // self._page_size, self._page_size, int(self._results.get("total", 0))
        )
        self.results_pager.setEnabled(not busy)
        selected = self._selected_result() if screen == _REVIEW else {}
        comparison = selected.get("tag_comparison") or {}
        self.check_page_button.setVisible(not self._mood)
        self.check_page_button.setEnabled(
            not busy
            and len(self._checked) < MAX_EXPLICIT_SCOPE_TRACKS
            and bool(self._results.get("suggestion_count"))
        )
        count = len(self._checked)
        offer_pilot = screen == _REVIEW and self._offer_pilot()
        self.pilot_first.setVisible(offer_pilot)
        self.pilot_first.setEnabled(not busy)
        self.review_remaining_button.setVisible(
            screen == _APPLY and bool(self._checked) and bool(self._pilot_remainder)
        )
        self.review_remaining_button.setEnabled(not busy and not self.writing)
        preview_text = "Preview selected track"
        if count:
            noun = "track" if count == 1 else "tracks"
            preview_text = f"Preview {count:,} checked {noun}"
            if offer_pilot and self.pilot_first.isChecked():
                preview_text = f"Preview {_PILOT_SIZE} pilot tracks"
        self.preview_button.setText(preview_text)
        self.preview_button.setAccessibleName(preview_text)
        self.preview_button.setEnabled(
            not busy
            and not self._blocked_reason
            and (count > 0 or _has_measured_tags(comparison, mood=self._mood))
        )
        self.apply_button.setEnabled(
            not busy and not self._blocked_reason and bool(self._preview.get("confirmation_id"))
        )
        receipt = self._selected_receipt()
        self.undo_button.setEnabled(
            not busy
            and step == STEP_UNDO
            and bool(receipt.get("operation_id"))
            and receipt.get("status") != "undone"
        )
        self.job.update(self._run)

    def shutdown(self) -> None:
        self.job.update({})
        self._closed = True
        self._timer.stop()
        self._runner.close()  # 0.8.63: a plan ends with its page
