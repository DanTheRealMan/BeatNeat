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

from beatneat.audio.mood_signal import ADDON_REQUIRED, mood_addon_available
from beatneat.automation.format_conversion_operations import MAX_EXPLICIT_SCOPE_TRACKS
from beatneat.db.engine import SessionFactory
from beatneat.domain.measurement_notes import RETAINED_NOTE
from beatneat.messages import current_catalog, display_number, using_catalog, viewing_draft
from beatneat.optional_addons import addon_available
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import set_action_blocker
from beatneat.ui.addon_setup import open_addon_setup
from beatneat.ui.audio_progress import run_line, time_left_text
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
from beatneat.ui.write_access_question import SameClick, WriteBlocked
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
    "queued": words.AUDIO_TEMPO_WAITING,
    "running": words.AUDIO_TEMPO_RUNNING,
    "pausing": words.AUDIO_TEMPO_PAUSING,
    "cancelling": words.AUDIO_TEMPO_CANCELLING,
    "paused": words.AUDIO_TEMPO_PAUSED,
    "cancelled": words.AUDIO_TEMPO_CANCELLED,
    "interrupted": words.AUDIO_TEMPO_INTERRUPTED,
    "completed": words.AUDIO_TEMPO_MEASURED,
    "failed": words.AUDIO_TEMPO_FAILED,
    "refused": words.AUDIO_TEMPO_REFUSED,
}
_RESULT_TEXT: Final = {
    "unavailable": words.AUDIO_TEMPO_UNAVAILABLE,
    "held_by_policy": words.AUDIO_TEMPO_POLICY,
    "source_changed": words.AUDIO_TEMPO_CHANGED,
    "unsupported_format": words.AUDIO_TEMPO_UNSUPPORTED,
    "read_failed": words.AUDIO_TEMPO_UNREADABLE,
    "decode_failed": words.AUDIO_TEMPO_DECODE,
    "insufficient_signal": words.AUDIO_TEMPO_SIGNAL,
    "existing_mood": words.AUDIO_TEMPO_EXISTING,
    "abstained": words.AUDIO_TEMPO_ABSTAINED,
    "too_short_or_unknown": words.AUDIO_TEMPO_TOO_SHORT,
}
_FIELD_LABELS: Final = {
    "bpm": words.AUDIO_TEMPO_BPM,
    "initial_key": words.AUDIO_TEMPO_INITIAL,
    "mood": words.HOME_MOOD,
}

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
        raise ValueError(words.AUDIO_TEMPO_WRITER.text)
    return service


def _has_measured_tags(comparison: _Document, *, mood: bool) -> bool:
    identity = comparison.get("source_identity") or {}
    return bool(
        comparison.get("proposed")
        and (identity.get("sha256_hex") or (not mood and comparison.get("measurement_revision")))
    )


_NOTICES = {
    item.text: item
    for item in (
        words.AUDIO_TEMPO_WRITER,
        words.AUDIO_TEMPO_EARLIER,
        words.AUDIO_TEMPO_ADDON,
        words.AUDIO_TEMPO_EVIDENCE_SUMMARY,
    )
}


def _display(value: str) -> str:
    """Only localize exact built-in notices. Keep any service details intact."""
    label = _NOTICES.get(value)
    return label() if label else value


def _tempo(value: int | float) -> str:
    raw = f"{value:g}"
    return display_number(float(raw)) if viewing_draft() else raw


def _count(value: int) -> str:
    return display_number(value) if viewing_draft() else str(value)


def _percent(value: float, decimals: int) -> str:
    if not viewing_draft():
        return f"{value:.{decimals}%}"
    return display_number(value * 100, decimals=decimals) + "\u00a0%"


def _with_window_agreement(value: str, agreeing: object, measured: object) -> str:
    if value and type(agreeing) is int and type(measured) is int and 0 < agreeing <= measured <= 3:
        return words.AUDIO_TEMPO_AGREEMENT(value=value, agreeing=agreeing, measured=measured)
    return value


def _last_measurement_text(measurement: _Document) -> str:
    bpm = measurement.get("bpm")
    windows = measurement.get("windows_read")
    values = [
        _with_window_agreement(
            f"{_tempo(bpm)} BPM" if isinstance(bpm, (int, float)) else "",
            measurement.get("bpm_agreements"),
            windows,
        ),
        _with_window_agreement(
            str(measurement.get("initial_key") or ""), measurement.get("key_agreements"), windows
        ),
    ]
    if isinstance(earlier := measurement.get("retained_bpm"), (int, float)):
        values.append(words.AUDIO_TEMPO_OLD_BPM(bpm=_tempo(earlier)))
    if key := measurement.get("retained_initial_key"):
        values.append(words.AUDIO_TEMPO_RETAINED(value=str(key)))
    details = words.AUDIO_TEMPO_AND().join(value for value in values if value)
    if details:
        return words.AUDIO_TEMPO_LAST(details=details)
    return words.AUDIO_TEMPO_NOT_FOUND()


def _result_row(item: _Document, *, mood: bool) -> tuple[str, ...]:
    comparison = item.get("tag_comparison") or {}
    bpm = item.get("bpm")
    status = str(item.get("status") or "")
    if comparison.get("proposed"):
        note = words.AUDIO_TEMPO_SUGGESTIONS()
    elif status == "measured":
        note = words.AUDIO_TEMPO_NO_CHANGES()
    else:
        note = str(item.get("reason") or _RESULT_TEXT.get(status, words.AUDIO_TEMPO_NO_ESTIMATE)())
    if item.get("decoder_note"):
        note += f" · {item['decoder_note']}"
    if mood:
        return str(item["path"]), str(item.get("mood") or words.AUDIO_TEMPO_UNKNOWN()), note
    measured = item.get("windows_read")
    bpm_text = _tempo(bpm) if isinstance(bpm, (int, float)) else ""
    if bpm_text and item.get("bpm_confidence") == "lower":
        note += words.AUDIO_TEMPO_LOWER()
    tempo = _with_window_agreement(bpm_text, item.get("bpm_agreements"), measured)
    key = _with_window_agreement(
        str(item.get("initial_key") or ""), item.get("key_agreements"), measured
    )
    if not tempo and isinstance(earlier := item.get("retained_bpm"), (int, float)):
        tempo = words.AUDIO_TEMPO_RETAINED(value=_tempo(earlier))
    if not key and item.get("retained_initial_key"):
        key = words.AUDIO_TEMPO_RETAINED(value=str(item["retained_initial_key"]))
    return str(item["path"]), tempo, key, note


def _unchanged() -> tuple[str, ...]:
    return (
        words.TOOL_ADAPTER_AUDIO(),
        words.AUDIO_TRIM_OTHER_TAGS(),
        words.AUDIO_TRIM_COVERS(),
        words.AUDIO_TRIM_NAMES(),
    )


def _change_rows(preview: _Document) -> tuple[ChangeRow, ...]:
    path = str(preview["path"])
    current, proposed = preview["current"], preview["proposed"]
    return tuple(
        ChangeRow(
            Path(path).name,
            label(),
            ", ".join(map(str, current.get(field, ()))) or None,
            str(proposed[field]),
            tooltip=path,
        )
        for field, label in _FIELD_LABELS.items()
        if field in proposed
    )


def _evaluation_text(document: _Document) -> str:
    accuracy = document.get("accuracy")
    accuracy_text = (
        _percent(accuracy, 1) if accuracy is not None else words.AUDIO_TEMPO_NO_ACCURACY()
    )
    details = words.AUDIO_TEMPO_ACCURACY(
        accuracy=accuracy_text,
        correct=_count(document["correct"]),
        accepted=_count(document["accepted"]),
        coverage=_percent(document["coverage"], 1),
        suggestions=_count(document["accepted"]),
        held_out=_count(document["held_out"]),
    )
    summary = document.get("summary")
    return f"{_display(summary)}\n{details}" if summary else details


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
                (
                    row.track,
                    row.field,
                    row.before or words.AUDIO_TEMPO_EMPTY(),
                    row.after or "",
                    words.AUDIO_LEVEL_READY(),
                )
                for row in _change_rows(item)
            )
        else:
            rows.append((Path(item["path"]).name, "", "", "", str(item["message"])))
    return rows


# 0.9.8: what each click is called in the question to switch this window to writing (BPM and
# key, then Mood); one name served every click.
_ACTIONS: Final = {
    "measure": ("measure tempo and key", "measure mood"),
    "preview": ("preview tempo and key tags", "preview mood tags"),
    "write": ("write tempo and key tags", "write mood tags"),
    "undo": ("undo the tempo and key tags", "undo the mood tag"),
}


def batch_result_row(item: _Document) -> tuple[str, str, str]:
    """A track of a write of several: its name, what became of it, and why. One that could not be
    put back is not one that was left out."""

    state = {
        "written": words.AUDIO_GAIN_WRITTEN,
        "blocked": words.AUDIO_TEMPO_LEFT_OUT,
        "undone": words.AUDIO_LEVEL_UNDONE,
    }[item["status"]]
    if item.get("recovery_required"):
        state = words.AUDIO_LEVEL_RECOVERY
    return Path(item["path"]).name, state(), item.get("message") or item["path"]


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
        write_blocked: WriteBlocked | None = None,
    ) -> None:
        super().__init__()
        self._mood = mood
        # 0.9.8 (owner ruling): the page opens in a read-only window; Measure, Preview, Apply,
        # Continue and Undo ask whether to switch this window to writing first.
        self._write_blocked = write_blocked
        self._session_factory = session_factory
        self._list_prefix = "mood" if mood else "tempo-key"
        self._title = words.HOME_MOOD() if mood else words.AUDIO_TEMPO_TITLE()
        self._operation_prefix = "library.mood." if mood else "library.tempo_key."
        self._batch = self._operation_prefix + "batch."
        self._blocked_reason = ADDON_REQUIRED if mood and not mood_addon_available() else ""
        # 0.9.8: tempo and key measure only with the audio-analysis add-on; without it Count
        # and Measure say why (they were on, and the measurement was refused). Measured
        # suggestions can still be previewed and written.
        self._analysis_reason = self._analysis_missing()
        # 0.9.8: a preview opened from Review (its "Preview mood tag…") goes back to Review;
        # Back showed an empty results step, or an older run's results.
        self._from_review = False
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
        self.help_button = _button(words.AUDIO_TEMPO_HELP(), self._help) if self._mood else None
        if self.help_button is not None:
            header.addWidget(self.help_button)
        if self._blocked_reason or (not self._mood and not addon_available("audio-analysis")):
            header.addWidget(_button(words.AUDIO_TEMPO_ADDONS(), open_addon_setup))
        layout.addLayout(header)
        self.help_text = _label("", words.AUDIO_TEMPO_HELP_NAME())
        self.help_text.hide()
        layout.addWidget(self.help_text)
        self.steps = StepIndicator(write_step="Apply")
        layout.addWidget(self.steps)
        self.status = _label("", words.AUDIO_TEMPO_STATUS(title=self._title))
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
        self.back_button = _button(words.AUDIO_LEVEL_BACK(), self._back)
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
        self._show_step(_SCOPE, self._scope_text())

    def _analysis_missing(self) -> str:
        if self._mood or addon_available("audio-analysis"):
            return ""
        return words.AUDIO_TEMPO_ADDON_NEEDED()

    def _scope_text(self) -> str:
        return self._blocked_reason or self._analysis_reason or words.AUDIO_LEVEL_CHOOSE_SCOPE()

    def _new_page(self) -> QVBoxLayout:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        page_layout.setSpacing(12)
        self.pages.addWidget(page)
        return page_layout

    def _build_scope(self) -> None:
        layout = self._new_page()
        self.scope_kind = QComboBox()
        self.scope_kind.setAccessibleName(words.AUDIO_TEMPO_SCOPE())
        for key, label in (
            ("paths", words.AUDIO_LEVEL_SELECTED_TRACKS()),
            ("album", words.AUDIO_LEVEL_ALBUM()),
            ("folder", words.AUDIO_LEVEL_TREE()),
            ("library", words.AUDIO_LEVEL_LIBRARY()),
        ):
            self.scope_kind.addItem(label, key)
        self.selected_count = _label("", words.AUDIO_LEVEL_SELECTED_COUNT())
        self.album, self.album_artist, self.folder = QLineEdit(), QLineEdit(), QLineEdit()
        for widget, name in (
            (self.album, words.AUDIO_LEVEL_ALBUM_TITLE()),
            (self.album_artist, words.AUDIO_LEVEL_ARTIST_OPTIONAL()),
            (self.folder, words.AUDIO_TEMPO_LIBRARY_FOLDER()),
        ):
            widget.setAccessibleName(name)
            widget.setClearButtonEnabled(True)
        self._folder_row = QWidget()
        folder_layout = QHBoxLayout(self._folder_row)
        folder_layout.setContentsMargins(0, 0, 0, 0)
        folder_layout.addWidget(self.folder, 1)
        browse = _button(words.AUDIO_LEVEL_BROWSE(), self._browse)
        browse.setAccessibleName(words.AUDIO_TEMPO_BROWSE())
        folder_layout.addWidget(browse)
        self._scope_form = QFormLayout()
        self._scope_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self._scope_form.addRow(words.AUDIO_LEVEL_SCOPE(), self.scope_kind)
        self._scope_form.addRow(self.selected_count)
        self._scope_form.addRow(words.AUDIO_LEVEL_ALBUM_TITLE(), self.album)
        self._scope_form.addRow(words.AUDIO_LEVEL_ARTIST(), self.album_artist)
        self._scope_form.addRow(words.AUDIO_LEVEL_FOLDER(), self._folder_row)
        layout.addLayout(self._scope_form)
        self.latest_button = _button(words.AUDIO_TEMPO_LATEST(), self._latest)
        self.count_button = _button(words.AUDIO_LEVEL_COUNT(), self._count)
        layout.addStretch(1)
        self.scope_kind.currentIndexChanged.connect(self._update_scope)
        self._update_scope()

    def _build_measure(self) -> None:
        layout = self._new_page()
        explanation = _label(
            words.AUDIO_TEMPO_MOOD_HELP() if self._mood else words.AUDIO_TEMPO_TEMPO_HELP(),
            words.AUDIO_TEMPO_EXPLANATION(),
        )
        layout.addWidget(explanation)
        self.run_controls = QWidget()
        actions = QHBoxLayout(self.run_controls)
        actions.setContentsMargins(0, 0, 0, 0)
        self.progress = QProgressBar()
        self.progress.setAccessibleName(words.AUDIO_TEMPO_PROGRESS(title=self._title))
        actions.addWidget(self.progress, 1)
        self.pause_button = _button(words.AUDIO_GAIN_PAUSE(), self._pause)
        self.continue_button = _button(words.AUDIO_GAIN_RESUME(), self._continue)
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the work.
        self.cancel_button = _button(words.AUDIO_GAIN_CANCEL(), self._cancel)
        self.cancel_button.setObjectName(
            "moodCancelButton" if self._mood else "tempoKeyCancelButton"
        )
        self.cancel_button.setAccessibleName(words.AUDIO_TEMPO_CANCEL(title=self._title))
        for button in (self.pause_button, self.continue_button, self.cancel_button):
            actions.addWidget(button)
        self.measure_button = _button(words.AUDIO_LEVEL_MEASURE(), self._measure_or_review)
        layout.addStretch(1)

    def _build_results(self) -> None:
        layout = self._new_page()
        headings = (
            (words.AUDIO_LEVEL_TRACK(), words.HOME_MOOD(), words.AUDIO_LEVEL_RESULT())
            if self._mood
            else (
                words.AUDIO_LEVEL_TRACK(),
                words.AUDIO_TEMPO_BPM(),
                words.AUDIO_TEMPO_OPENING(),
                words.AUDIO_LEVEL_RESULT(),
            )
        )
        self.results = _table(words.AUDIO_TEMPO_RESULTS(title=self._title), headings, select=True)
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
        self.suggestions_only = QCheckBox(words.AUDIO_TEMPO_WITH_CHANGES())
        self.suggestions_only.setAccessibleName(words.AUDIO_TEMPO_ONLY_SUGGESTIONS())
        self.suggestions_only.setMinimumHeight(24)
        self.suggestions_only.toggled.connect(lambda _active: self._load_results(0))
        layout.addWidget(self.suggestions_only)
        self.pilot_first = QCheckBox(words.AUDIO_TEMPO_PILOT())
        self.pilot_first.setAccessibleName(words.AUDIO_TEMPO_PILOT_CHECKED())
        self.pilot_first.setMinimumHeight(24)
        self.pilot_first.setToolTip(words.AUDIO_TEMPO_PILOT_HINT())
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
        self.preview_button = _button(words.AUDIO_TEMPO_PREVIEW(), self._preview_choices)
        self.check_page_button = _button(words.AUDIO_TEMPO_CHECK(), self._check_page)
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
            column_ids={
                "results": ("Track", "Mood", "Result")
                if self._mood
                else ("Track", "BPM", "Opening key", "Result"),
                "tag-changes": ("Field", "Current", "Proposed"),
                "batch-preview": ("Track", "Field", "Current", "Proposed", "Result"),
                "batch-receipts": ("Track", "Result", "Details"),
            }[name],
            default_page_size=default_page_size,
        )

    def _build_preview(self) -> None:
        layout = self._new_page()
        self.backup = _label("", words.AUDIO_TEMPO_RECOVERY())
        self.backup.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.backup)
        self.evaluation = _label("", words.AUDIO_TEMPO_MOOD_ACCURACY())
        self.evaluation.hide()
        layout.addWidget(self.evaluation)
        self.changes = _table(
            words.AUDIO_TEMPO_TAGS(title=self._title),
            (words.AUDIO_TEMPO_FIELD(), words.AUDIO_GAIN_CURRENT(), words.AUDIO_GAIN_PROPOSED()),
            select=False,
        )
        self._remember_table(self.changes, "tag-changes")
        layout.addWidget(self.changes)
        self.batch_preview_table, self._batch_preview_rows, self.batch_details = _batch_table(
            words.AUDIO_TEMPO_BATCH_PREVIEW(),
            (
                words.AUDIO_LEVEL_TRACK(),
                words.AUDIO_TEMPO_FIELD(),
                words.AUDIO_GAIN_CURRENT(),
                words.AUDIO_GAIN_PROPOSED(),
                words.AUDIO_LEVEL_RESULT(),
            ),
        )
        self._remember_table(self.batch_preview_table, "batch-preview")
        self.batch_details.hide()
        layout.addWidget(self.batch_details)
        self.apply_button = _button(words.AUDIO_TEMPO_APPLY(), self._apply, writes=True)

    def _build_apply(self) -> None:
        layout = self._new_page()
        self.receipt_text = _label("", words.AUDIO_TEMPO_RECEIPT())
        self.receipt_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.receipt_text)
        self.undo_button = _button(words.AUDIO_TEMPO_UNDO(), self._undo, writes=True)
        self.batch_results, self._batch_result_rows, self.batch_results_splitter = _batch_table(
            words.AUDIO_TEMPO_BATCH_RESULTS(),
            (words.AUDIO_LEVEL_TRACK(), words.AUDIO_LEVEL_RESULT(), words.AUDIO_LEVEL_DETAILS()),
        )
        self._remember_table(self.batch_results, "batch-receipts")
        self.batch_results.selectionModel().selectionChanged.connect(self._update)
        layout.addWidget(self.batch_results_splitter, 1)
        self.batch_results_splitter.hide()
        self.review_remaining_button = _button(words.AUDIO_TEMPO_REST(), self._return_to_review)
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
        self._analysis_reason = self._analysis_missing()
        self._from_review = False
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
            self.status.setText(words.AUDIO_TEMPO_FINISHING())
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
        self.selected_count.setText(words.AUDIO_LEVEL_SELECTED(n=count))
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
        self._show_step(_SCOPE, self._scope_text())
        if (
            paths
            and audit_on_open
            and not self._blocked_reason
            and not self._analysis_reason
            and not self._runner.busy
        ):
            self._count()

    def _update_scope(self) -> None:
        scope = self.scope_kind.currentData()
        self._scope_form.setRowVisible(self.selected_count, scope == "paths")
        self._scope_form.setRowVisible(self.album, scope == "album")
        self._scope_form.setRowVisible(self.album_artist, scope == "album")
        self._scope_form.setRowVisible(self._folder_row, scope == "folder")

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, words.AUDIO_TEMPO_CHOOSE_FOLDER(), self.folder.text()
        )
        if folder:
            self.folder.setText(folder)

    def _count(self) -> None:
        kind = str(self.scope_kind.currentData())
        if kind == "paths" and self._selection_count > MAX_EXPLICIT_SCOPE_TRACKS:
            self.status.setText(words.AUDIO_TEMPO_LIMIT(n=MAX_EXPLICIT_SCOPE_TRACKS))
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
            self.status.setText(words.AUDIO_TEMPO_CHOOSE())
            return
        if kind == "album" and album_artist:
            scope["album_artist"] = album_artist
        self._request = {"scope": scope}
        self.status.setText(words.AUDIO_TEMPO_COUNTING())
        self._operation("plan", self._batch + "plan", self._request)

    def open_run_results(self, run_id: str) -> None:
        """0.8.64: show one measurement run's tracks with suggested changes (Home's overnight
        suggestions to review); the preview and its confirmation stay the page's own."""

        if self._closed or not run_id or self.writing or self._run.get("status") in _ACTIVE:
            return

        def load(service: ToolService) -> _Document:
            return service.get_operation_run(run_id)

        self.status.setText(words.AUDIO_TEMPO_LOADING())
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

    def _refused(
        self,
        step: str,
        retry: Callable[[], None],
        targets: Callable[[], object],
        button: QPushButton,
    ) -> bool:
        """0.9.8 (owner ruling): a click that writes, refused while this window may not write
        (it says why and, read-only, asks whether to switch; the click then starts again on
        what it was made on). ``step``: measure, preview, write or undo, named per tool."""

        blocked = self._write_blocked
        action = _ACTIONS[step][1 if self._mood else 0]
        return blocked is not None and blocked(
            action, SameClick(retry, targets, button.text().replace("&", ""))
        )

    def _measure_or_review(self) -> None:
        if self._run.get("status") == "completed":
            self._load_results(0)
            return
        if self._refused(
            "measure",
            self._measure_or_review,
            lambda: (dict(self._request), self._run),
            self.measure_button,
        ):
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

        self.status.setText(words.AUDIO_TEMPO_STARTING())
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
        if self._refused(
            "measure", self._continue, lambda: self._run.get("run_id"), self.continue_button
        ):
            return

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
                self.status.setText(words.AUDIO_TEMPO_MAX_CHECKED(n=MAX_EXPLICIT_SCOPE_TRACKS))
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
        if self._refused(
            "preview",
            self._preview_choices,
            lambda: (tuple(self._checked), self._selected_result().get("path")),
            self.preview_button,
        ):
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
        self.status.setText(words.AUDIO_TEMPO_EXACT())

        catalog = current_catalog()

        def preview(service: ToolService) -> _Document:
            document = _write_service(service).invoke(_BATCH_PREVIEW, arguments)
            with using_catalog(catalog):
                rows = _batch_preview_entries(document["items"])
            return {
                **document,
                "rows": rows,
                "selected_paths": tuple(paths),
                "pilot_remainder": remainder,
            }

        self._task("batch_preview", preview)

    def open_recorded_mood_preview(self, path: Path, sha256: str) -> None:
        """Reuse the normal exact Preview and Apply for a measured track from Review."""
        if not self._mood or self._closed or self._blocked_reason:
            return
        if self._runner.busy or self.writing or self._run.get("status") in _ACTIVE | _RESUMABLE:
            self.status.setText(words.AUDIO_TEMPO_FINISH_MOOD())
            return
        if self._refused(
            "preview",
            lambda: self.open_recorded_mood_preview(path, sha256),
            lambda: (path, sha256),
            self.preview_button,
        ):
            return
        self._preview = {}
        self._from_review = True
        self.status.setText(words.AUDIO_TEMPO_MOOD_PREVIEW())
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
        self.status.setText(words.AUDIO_TEMPO_FRESH())
        self._operation(
            "preview",
            self._operation_prefix + "preview",
            {"path": selected["path"], "expected_sha256": digest},
            writes=True,
        )

    def _apply(self) -> None:
        preview = self._preview
        if self._runner.busy:
            self.status.setText(words.AUDIO_TEMPO_WAIT())
            return
        if not preview.get("confirmation_id"):
            self.status.setText(words.AUDIO_TEMPO_PREVIEW_FIRST())
            return
        if self._refused("write", self._apply, lambda: self._preview, self.apply_button):
            return
        if "items" in preview:
            self._apply_batch(preview)
            return
        spec = WriteConfirmationSpec(
            words.AUDIO_TEMPO_CONFIRM_MOOD() if self._mood else words.AUDIO_TEMPO_CONFIRM_TEMPO(),
            words.AUDIO_TEMPO_WRITE_ONE(),
            _change_rows(preview),
            (words.AUDIO_TEMPO_BACKUP(), words.AUDIO_TEMPO_VERIFY()),
            confirm_label=words.AUDIO_TEMPO_WRITE(),
            unchanged=_unchanged(),
            reversibility=words.AUDIO_LEVEL_UNDO_HELP(),
            can_undo=True,
            scope=str(preview["path"]),
        )
        if self._confirm(self, spec) and not self._closed and self._preview is preview:
            self._preview = {}
            self.status.setText(words.AUDIO_TEMPO_WRITING())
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
        summary = words.AUDIO_TEMPO_CONFIRM_COUNT(n=ready, omitted=left_out)
        if remainder:
            summary += words.AUDIO_TEMPO_REMAINDER(n=len(remainder))
        paths = preview["selected_paths"]
        spec = WriteConfirmationSpec(
            words.AUDIO_TEMPO_CONFIRM_PILOT() if remainder else words.AUDIO_TEMPO_CONFIRM_BATCH(),
            summary,
            samples,
            (words.AUDIO_TEMPO_BACKUP_ALL(), words.AUDIO_TEMPO_VERIFY_ALL()),
            confirm_label=words.AUDIO_TEMPO_WRITE(),
            unchanged=_unchanged(),
            reversibility=words.AUDIO_TEMPO_UNDO_EACH(),
            can_undo=True,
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
        self._show_step(_APPLY, words.AUDIO_TEMPO_START_BATCH())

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
            self.status.setText(words.AUDIO_TEMPO_WAIT())
            return
        if not receipt.get("operation_id") or receipt.get("status") == "undone":
            self.status.setText(words.AUDIO_TEMPO_SELECT())
            return
        if self._refused("undo", self._undo, self._selected_receipt, self.undo_button):
            return
        confirmed = self._confirm(
            self,
            WriteConfirmationSpec(
                words.AUDIO_TEMPO_UNDO_TITLE(),
                words.AUDIO_TEMPO_RESTORE(),
                (),
                (words.AUDIO_TEMPO_GUARD(),),
                confirm_label=words.AUDIO_TEMPO_UNDO_LABEL(),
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
                words.AUDIO_TEMPO_EVIDENCE(
                    summary=summary,
                    labels=labels,
                    threshold=_percent(document["confidence_bar"], 0),
                )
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
            message = words.AUDIO_TEMPO_ELIGIBLE(measured=self._potential, n=document["total"])
            self.status.setToolTip("")
            if not self._mood and (measurement := document.get("current_measurement")):
                message += f" {_last_measurement_text(measurement)}"
                if measurement.get("retained_note"):
                    self.status.setToolTip(_display(RETAINED_NOTE))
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
                self.status.setText(words.AUDIO_TEMPO_NONE(title=self._title))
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
            self.status.setText(self._warnings(words.AUDIO_TEMPO_RESTORED(), document))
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
        message = error or _RUN_TEXT.get(shown, words.AUDIO_TEMPO_MEASUREMENT)()
        for note_key in ("unreadable_note", "left_out_note"):
            if note := (document.get("result") or {}).get(note_key):
                message = f"{message} {note}"
        if self._batch_source is not None:
            if shown == "running":
                message = words.AUDIO_TEMPO_WRITE_BATCH()
            elif shown == "completed":
                result = document.get("result") or {}
                message = words.AUDIO_TEMPO_REPORT(
                    written=result.get("written_count", 0), omitted=result.get("left_out_count", 0)
                )
                for path in self._batch_paths:
                    self._checked.pop(path, None)
                self._pilot_remainder = self._pending_remainder
                if self._pilot_remainder:
                    message += words.AUDIO_TEMPO_PENDING(n=len(self._checked))
            elif error:
                message = error
            elif shown == "failed":
                message = words.AUDIO_TEMPO_BATCH_FAILED()
            elif shown == "cancelled":
                message = words.AUDIO_TEMPO_STOPPED()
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
            message = f"{words.HOME_RUNNING_SERVER()} · {message}"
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
                        field.setToolTip(_display(RETAINED_NOTE))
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
            words.AUDIO_TEMPO_RANGE(
                start=self._offset + 1, end=self._offset + len(items), total=total
            )
            if items
            else words.AUDIO_TEMPO_NO_RESULTS()
        )
        summary = words.AUDIO_TEMPO_SUGGESTED(position=position, n=suggested)
        if unreadable := document.get("unreadable_count"):
            summary += words.AUDIO_TEMPO_FAILURES(n=unreadable)
        saved_summary = self._run.get("result") or {}
        retained = document.get("retained_count", saved_summary.get("retained_count"))
        if retained:
            summary += words.AUDIO_TEMPO_RETAINED_COUNT(n=retained)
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
                [
                    (row.field, row.before or words.AUDIO_TEMPO_EMPTY(), row.after or "")
                    for row in changes
                ],
            )
            self.backup.setText(str(document["backup_path"]))
            message = words.AUDIO_TEMPO_PREVIEW_TAG(name=Path(document["path"]).name)
        else:
            _fill(self.changes, [])
            self.backup.clear()
            status = str(document.get("measurement_status") or "")
            message = _RESULT_TEXT.get(status, words.AUDIO_TEMPO_NO_TAGS)()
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
        self.backup.setText(backup_path or words.AUDIO_TEMPO_BACKUPS())
        message = words.AUDIO_TEMPO_READY(ready=ready, omitted=int(document["total"]) - ready)
        if remainder := document["pilot_remainder"]:
            message = words.AUDIO_TEMPO_PILOT_SUMMARY(summary=message, n=len(remainder))
        self._show_step(_PREVIEW, message)

    def _show_batch_results(self, receipts: Sequence[_Document]) -> None:
        self._batch_result_rows.replace([batch_result_row(item) for item in receipts])
        if receipts:
            self.batch_results.selectRow(0)

    def _show_receipt(self, document: _Document) -> None:
        if document.get("status") != "written" or not document.get("operation_id"):
            self.status.setText(words.AUDIO_TEMPO_NOTHING())
            return
        self._receipt = document
        self.batch_results_splitter.hide()
        written = document.get("written") or {}
        values = [
            f"{label()} {written[key]}" for key, label in _FIELD_LABELS.items() if key in written
        ]
        self.receipt_text.setText("\n".join((str(document["path"]), *values)))
        self._show_step(_APPLY, self._warnings(words.AUDIO_TEMPO_SAVED(), document))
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
            self.status.setText(_display(message))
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
                self._show_step(_SCOPE, self._scope_text())
        elif step == _REVIEW:
            self._show_step(_MEASURE, words.AUDIO_TEMPO_MEASURED())
        elif step == _APPLY and self.writing:
            self.back_requested.emit()
        elif self._from_review:
            self._from_review = False
            self._preview = {}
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
            self._show_step(_REVIEW, words.AUDIO_TEMPO_SELECT_PREVIEW())

    def _show_step(self, step: int, status: str) -> None:
        self.pages.setCurrentIndex(step)
        self.status.setText(_display(status))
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
        set_action_blocker(
            self.count_button,
            self._analysis_reason,
            enabled=not busy and not self._blocked_reason,
        )
        self.latest_button.setVisible(screen == _SCOPE)
        self.latest_button.setEnabled(not busy)
        self.measure_button.setVisible(screen == _MEASURE)
        self.preview_button.setVisible(screen == _REVIEW)
        self.apply_button.setVisible(screen == _PREVIEW)
        self.undo_button.setVisible(step == STEP_UNDO)
        self.run_controls.setVisible(
            screen == _MEASURE or (screen == _APPLY and self._batch_source is not None)
        )
        self.job.label = (
            words.AUDIO_TEMPO_WRITES(title=self._title)
            if self._batch_source is not None
            else self._title
        )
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
        text = (
            words.AUDIO_TEMPO_REVIEW()
            if completed
            else words.AUDIO_TEMPO_RESTART()
            if restart
            else words.AUDIO_LEVEL_MEASURE()
        )
        self.measure_button.setText(text)
        self.measure_button.setAccessibleName(text)
        set_action_blocker(
            self.measure_button,
            "" if completed else self._analysis_reason,
            enabled=not busy
            and (
                completed
                or bool(
                    self._request
                    and self._potential
                    and not self._blocked_reason
                    and state not in _ACTIVE | _RESUMABLE
                )
                or ((can_continue or restart) and not self._blocked_reason)
            ),
        )
        controls = self._run.get("controls") or {}
        control = self._run.get("control")
        active = state in {"queued", "running"}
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
        preview_text = words.AUDIO_TEMPO_PREVIEW()
        if count:
            preview_text = words.AUDIO_TEMPO_PREVIEW_CHECKED(n=count)
            if offer_pilot and self.pilot_first.isChecked():
                preview_text = words.AUDIO_TEMPO_PREVIEW_PILOT(n=_PILOT_SIZE)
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
        set_action_blocker(
            self.undo_button,
            words.PLEX_PLAYLISTS_HISTORY_UNDONE()
            if receipt.get("status") == "undone"
            else ""
            if receipt.get("operation_id")
            else words.AUDIO_TEMPO_SELECT(),
            enabled=not busy and step == STEP_UNDO,
        )
        self.job.update(self._run)
        self.job.show_buttons(
            pause=not busy and not control and bool(controls.get("pause", active)),
            continue_=not busy
            and not self._blocked_reason
            and not self._analysis_reason
            and bool(controls.get("resume", state in _RESUMABLE)),
            cancel=not busy and control != "cancel" and bool(controls.get("cancel", active)),
            continue_reason=_display(self._blocked_reason or self._analysis_reason),
        )

    def shutdown(self) -> None:
        self.job.update({})
        self._closed = True
        self._timer.stop()
        self._runner.close()  # 0.8.63: a plan ends with its page
