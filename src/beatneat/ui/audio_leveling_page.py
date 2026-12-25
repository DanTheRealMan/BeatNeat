"""The desktop workflow for measuring and applying audio leveling."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Final, cast

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.format_conversion_transactions import NEW_STAYS, UNDOABLE
from beatneat.automation.audio_leveling_operations import MAX_LEVELING_TRACKS
from beatneat.automation.format_conversion_operations import MAX_EXPLICIT_SCOPE_TRACKS
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.messages import current_catalog, display_number, using_catalog, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import set_action_blocker
from beatneat.ui.audio_progress import run_line, time_left_text
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.job_controls import OperationRunJob
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.table_paint import TextTableModel
from beatneat.ui.table_widgets import remember_table_layout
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
from beatneat.ui.write_results import IN_DOUBT, LEFT_OUT, WRITTEN, conversion_ends

_PREFIX: Final = "library.leveling."
_ACTIVE: Final = frozenset({"queued", "running", "pausing", "cancelling"})
# 0.8.61: a cancelled run discarded its progress; only a paused or interrupted one goes on.
_RESUMABLE: Final = frozenset({"paused", "interrupted"})
_METHODS: Final = (
    (words.AUDIO_LEVEL_TAGS, "tags"),
    (words.AUDIO_LEVEL_LOSSLESS, "mp3"),
    (words.AUDIO_LEVEL_REENCODE, "reencode"),
)
_METHOD_HELP: Final = {
    "tags": words.AUDIO_LEVEL_TAGS_HELP,
    "mp3": (words.AUDIO_LEVEL_LOSSLESS_HELP),
    "reencode": words.AUDIO_LEVEL_REENCODE_HELP,
}
# How a lossless gain run levels each file, shown in its preview and result rows.
_GAIN_METHOD_TEXT: Final = {
    "mp3_frame_gain": words.AUDIO_LEVEL_MP3,
    "aac_frame_gain": words.AUDIO_LEVEL_AAC,
}
_RUN_TEXT: Final = {
    "queued": words.AUDIO_LEVEL_QUEUED,
    "pausing": words.AUDIO_LEVEL_PAUSING,
    "cancelling": words.AUDIO_LEVEL_CANCELLING,
    "paused": words.AUDIO_LEVEL_PAUSED,
    "cancelled": words.AUDIO_LEVEL_CANCELLED,
    "interrupted": words.AUDIO_LEVEL_INTERRUPTED,
    "failed": words.AUDIO_LEVEL_FAILED,
    "refused": words.AUDIO_LEVEL_REFUSED,
}
_PREVIEW_TEXT: Final = {
    "ready": words.AUDIO_LEVEL_READY,
    "blocked": words.AUDIO_LEVEL_BLOCKED,
    "skipped": words.AUDIO_LEVEL_SKIPPED,
}
_RECEIPT_TEXT: Final = {
    "COMMITTED": words.AUDIO_LEVEL_APPLIED,
    "FAILED": words.AUDIO_LEVEL_FAILURE,
    # 0.9.9: a file that stopped in the middle, or whose Undo did. Its sentence says where it is.
    **dict.fromkeys(
        ("STAGED", "RECOVERY_REQUIRED", "UNDO_STARTED", "UNDO_FAILED"), words.AUDIO_LEVEL_RECOVERY
    ),
    "UNDONE": words.AUDIO_LEVEL_UNDONE,
}
_SCOPE, _METHOD, _MEASURE, _PREVIEW, _APPLY = range(5)

type _Row = tuple[str, ...]
type _Document = dict[str, Any]


class _Rows(TextTableModel):
    def __init__(self, headings: tuple[str, ...], parent: QWidget) -> None:
        super().__init__(parent)
        self._headings = headings
        self._rows: list[_Row] = []

    def replace(self, rows: list[_Row]) -> None:
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def replace_row(self, row: int, values: _Row) -> None:
        self._rows[row] = values
        self.dataChanged.emit(self.index(row, 0), self.index(row, len(values) - 1))

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self._headings)

    def text_for_paint(self, row: int, column: int) -> str:
        return self._rows[row][column]

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> str | None:
        if index.isValid() and role in {Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole}:
            return self.text_for_paint(index.row(), index.column())
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> str | None:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self._headings[section]
        return None


def _label(text: str, name: str) -> QLabel:
    label = QLabel(text)
    label.setAccessibleName(name)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _combo(name: str, choices: Sequence[tuple[str, object]]) -> QComboBox:
    box = QComboBox()
    box.setAccessibleName(name)
    for label, value in choices:
        box.addItem(label, value)
    return box


def _choose(box: QComboBox, value: object, fallback: object) -> None:
    index = box.findData(value)
    box.setCurrentIndex(index if index >= 0 else box.findData(fallback))


def _edit(name: str) -> QLineEdit:
    edit = QLineEdit()
    edit.setAccessibleName(name)
    edit.setClearButtonEnabled(True)
    return edit


def _button(name: str, callback: Callable[[], None], *, writes: bool = False) -> QPushButton:
    button = QPushButton(name)
    button.setAccessibleName(name)
    button.setMinimumHeight(24)
    if writes:
        button.setProperty("writeAction", True)
    button.clicked.connect(callback)
    return button


def _table(name: str, headings: tuple[str, ...]) -> tuple[QTableView, _Rows]:
    view = QTableView()
    view.setAccessibleName(name)
    view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
    view.setSelectionMode(QTableView.SelectionMode.SingleSelection)
    rows = _Rows(headings, view)
    view.setModel(rows)
    view.verticalHeader().hide()
    view.horizontalHeader().setStretchLastSection(True)
    view.setColumnWidth(0, 245)
    return view, rows


_NOTICES = {
    item.text: item
    for item in (
        words.AUDIO_LEVEL_LOWER,
        words.AUDIO_LEVEL_KEPT,
        words.AUDIO_LEVEL_UNREADABLE,
        words.AUDIO_LEVEL_NOTICE,
        words.AUDIO_LEVEL_AAC_NOTICE,
        words.AUDIO_LEVEL_SHARED,
        words.AUDIO_LEVEL_HELD,
        words.AUDIO_LEVEL_REMOVE,
        words.AUDIO_LEVEL_WRITER,
    )
}


def _display(value: str) -> str:
    """Only localize exact built-in notices. Keep any service details intact."""
    label = _NOTICES.get(value)
    return label() if label else value


def _number(value: object, unit: str, *, signed: bool = False) -> str:
    if isinstance(value, (int, float)):
        value_text = f"{value:+.2f}" if signed else f"{value:.2f}"
        if viewing_draft():
            sign = "+" if signed and value_text.startswith("+") else ""
            value_text = sign + display_number(value, decimals=2)
        return f"{value_text} {unit}"
    return ""


def _preview_row(item: _Document) -> _Row:
    state = _PREVIEW_TEXT.get(item["status"], words.AUDIO_LEVEL_CHECK)()
    target = item.get("target")
    notes = [state]
    if method := _GAIN_METHOD_TEXT.get(str(item.get("gain_method"))):
        notes.append(method())
    if target and target != item["source"]:
        notes.append(words.AUDIO_LEVEL_OUTPUT(name=Path(target).name))
    notes.extend(_display(str(text)) for text in (item.get("reason"), item.get("warning")) if text)
    return (
        item["source"],
        _number(item.get("track_gain_db"), "dB", signed=True),
        _number(item.get("album_gain_db"), "dB", signed=True),
        _number(item.get("applied_gain_db"), "dB", signed=True),
        _number(item.get("true_peak_dbtp"), "dBTP"),
        " · ".join(notes),
    )


def _receipt_text(item: _Document) -> str:
    # 0.9.9: a refused Undo whose new version is there needs no recovery.
    state = "COMMITTED" if (item.get("outcome") or {}).get(NEW_STAYS) else str(item.get("state"))
    return _RECEIPT_TEXT.get(state, words.AUDIO_LEVEL_CHECK_LEVEL)()


def _receipt_row(item: _Document) -> _Row:
    message = _display(item["message"])
    if method := _GAIN_METHOD_TEXT.get(str(item.get("gain_method"))):
        message = f"{method()} · {message}"
    return item["scope"], _receipt_text(item), message


def report_text(
    state: str, items: Sequence[Mapping[str, Any]], left_out: int, remaining: int
) -> str:
    """What a run leveled. A file whose leveling broke off is not one that was left out."""

    ends = conversion_ends(items)
    doubt = ends.count(IN_DOUBT)
    said = words.AUDIO_LEVEL_REPORT(
        state=state, written=ends.count(WRITTEN), omitted=ends.count(LEFT_OUT) + left_out
    )
    if remaining:
        said += words.AUDIO_LEVEL_REMAINING(n=remaining)
    return f"{said} · {words.TOOL_FILES_IN_DOUBT(n=doubt)}" if doubt else said


def _writable(service: ToolService) -> ToolService:
    if not isinstance(service, ToolServerService) and not service.derived_writes_allowed():
        raise ValueError(words.AUDIO_LEVEL_WRITER.text)
    return service


def _request_arguments(request: _Document) -> dict[str, object]:
    scope = request["scope"]
    if "paths" in scope:
        scope = {"paths": [str(path) for path in scope["paths"]]}
    return {"request": {**request, "scope": scope}}


class AudioLevelingPage(QWidget):
    """Count and measure a scope, review changes, then submit the exact confirmed writes."""

    back_requested = Signal()
    wrote = Signal()

    def __init__(
        self,
        service_factory: Callable[[], ToolService],
        *,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        session_factory: SessionFactory | None = None,
        write_blocked: WriteBlocked | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("audioLevelingPage")
        # 0.9.8 (owner ruling): the page opens in a read-only window; Measure, Preview, Write,
        # Continue and Undo ask whether to switch this window to writing first.
        self._write_blocked = write_blocked
        self.setAccessibleName(words.AUDIO_LEVEL_TITLE())
        self._factory = service_factory
        self._session_factory = session_factory
        self._confirm = confirm
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._update)
        self._timer = QTimer(self, interval=500)
        self._timer.timeout.connect(self._poll)
        self._service: ToolService | None = None
        self._selected: tuple[Path, ...] = ()
        self._selection_count = 0
        self._request: _Document = {}
        # 0.9.8: what the measurement in ``_run`` measured; Back to the method keeps it, and
        # counting the same request again goes on to its preview.
        self._measured: _Document = {}
        self._preview: _Document = {}
        self._run: _Document = {}
        self._potential = 0
        self._left_out = 0
        self._undo_ids: tuple[str | None, ...] = ()
        self._pending_undo: int | None = None
        self._allow_physical_both = True
        self._closed = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(12)
        title = QLabel(words.AUDIO_LEVEL_TITLE())
        title.setProperty("typeStyle", "heading")
        layout.addWidget(title)
        self.steps = StepIndicator(write_step="Apply")
        layout.addWidget(self.steps)
        self.status = _label("", words.AUDIO_LEVEL_STATUS())
        layout.addWidget(self.status)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self._build_scope()
        self._build_method()
        self._build_measurement()
        self._build_preview()
        self._build_apply()
        self._build_run_controls(layout)

        footer = QHBoxLayout()
        self.back_button = _button(words.AUDIO_LEVEL_BACK(), self._back)
        self.back_button.setProperty("kind", "quiet")
        self.next_button = _button(words.AUDIO_LEVEL_CHOOSE(), self._next)
        self.next_button.setProperty("kind", "primary")
        self.write_button = _button(words.AUDIO_LEVEL_WRITE(), self._write, writes=True)
        footer.addWidget(self.back_button)
        footer.addStretch(1)
        footer.addWidget(self.next_button)
        footer.addWidget(self.write_button)
        footer.addWidget(self.undo_button)
        layout.addLayout(footer)
        self._show_step(_SCOPE, words.AUDIO_LEVEL_CHOOSE_SCOPE())

    def _form(self) -> QFormLayout:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(12, 8, 12, 8)
        form.setSpacing(12)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.pages.addWidget(page)
        return form

    def _build_scope(self) -> None:
        form = self._form()
        self.scope_kind = _combo(
            words.AUDIO_LEVEL_SCOPE_LABEL(),
            (
                (words.AUDIO_LEVEL_SELECTED_TRACKS(), "paths"),
                (words.AUDIO_LEVEL_ALBUM(), "album"),
                (words.AUDIO_LEVEL_TREE(), "folder"),
                (words.AUDIO_LEVEL_LIBRARY(), "library"),
            ),
        )
        self.album = _edit(words.AUDIO_LEVEL_ALBUM_TITLE())
        self.album_artist = _edit(words.AUDIO_LEVEL_ARTIST_OPTIONAL())
        self.scope_folder = _edit(words.AUDIO_LEVEL_SOURCE())
        self._folder_row = QWidget()
        layout = QHBoxLayout(self._folder_row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.scope_folder, 1)
        browse = _button(words.AUDIO_LEVEL_BROWSE(), self._browse)
        browse.setAccessibleName(words.AUDIO_LEVEL_BROWSE_SOURCE())
        layout.addWidget(browse)
        self.missing_only = QCheckBox(words.AUDIO_LEVEL_MISSING())
        self.selected_count = _label("", words.AUDIO_LEVEL_SELECTED_COUNT())
        form.addRow(words.AUDIO_LEVEL_SCOPE(), self.scope_kind)
        form.addRow(self.selected_count)
        form.addRow(words.AUDIO_LEVEL_ALBUM_TITLE(), self.album)
        form.addRow(words.AUDIO_LEVEL_ARTIST(), self.album_artist)
        form.addRow(words.AUDIO_LEVEL_FOLDER(), self._folder_row)
        form.addRow(self.missing_only)
        self._scope_form = form
        self.scope_kind.currentIndexChanged.connect(self._update_scope)
        self._update_scope()

    def _build_method(self) -> None:
        form = self._form()
        self.method = _combo(
            words.AUDIO_LEVEL_METHOD_LABEL(), tuple((label(), value) for label, value in _METHODS)
        )
        self.mode = _combo(
            words.AUDIO_LEVEL_MODE_LABEL(),
            (
                (words.AUDIO_LEVEL_TRACK(), "track"),
                (words.AUDIO_LEVEL_ALBUM(), "album"),
                (words.AUDIO_LEVEL_BOTH(), "both"),
            ),
        )
        self.target = _combo(
            words.AUDIO_LEVEL_TARGET(),
            (
                ("-18 LUFS (ReplayGain 2.0)", -18),
                ("-14 LUFS", -14),
                ("-16 LUFS", -16),
                ("-23 LUFS", -23),
            ),
        )
        self.method_help = _label("", words.AUDIO_LEVEL_METHOD_INFO())
        self.allow_lossy_reencode = QCheckBox(words.AUDIO_LEVEL_LOSSY())
        form.addRow(words.AUDIO_LEVEL_METHOD(), self.method)
        form.addRow(self.method_help)
        form.addRow(words.AUDIO_LEVEL_MODE(), self.mode)
        form.addRow(words.AUDIO_LEVEL_LOUDNESS(), self.target)
        form.addRow(self.allow_lossy_reencode)
        self._method_form = form
        self.method.currentIndexChanged.connect(self._update_method)
        self.mode.currentIndexChanged.connect(self._update_method)
        self._update_method()

    def _build_measurement(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(
            _label(
                words.AUDIO_LEVEL_EXPLAIN(),
                words.AUDIO_LEVEL_EXPLAIN_LABEL(),
            )
        )
        layout.addStretch(1)
        self.pages.addWidget(page)

    def _build_preview(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.preview_table, self._preview_rows = _table(
            words.AUDIO_LEVEL_PREVIEW(),
            (
                words.AUDIO_LEVEL_TRACK(),
                words.AUDIO_GAIN_TRACK_GAIN(),
                words.AUDIO_GAIN_ALBUM_GAIN(),
                words.AUDIO_LEVEL_GAIN(),
                words.AUDIO_LEVEL_PEAK(),
                words.AUDIO_LEVEL_STATE(),
            ),
        )
        self.preview_table.setColumnWidth(4, 140)
        remember_table_layout(
            self.preview_table,
            self._session_factory,
            "audio-leveling-preview",
            column_ids=(
                "Track",
                "Track gain",
                "Album gain",
                "Applied gain",
                "Projected true peak",
                "Status",
            ),
        )
        layout.addWidget(tool_results_with_detail(self.preview_table))
        self.pages.addWidget(page)

    def _build_apply(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.receipts, self._receipt_rows = _table(
            words.AUDIO_LEVEL_RESULTS(),
            (words.AUDIO_LEVEL_TRACK(), words.AUDIO_LEVEL_RESULT(), words.AUDIO_LEVEL_DETAILS()),
        )
        remember_table_layout(
            self.receipts,
            self._session_factory,
            "audio-leveling-receipts",
            column_ids=("Track", "Result", "Details"),
        )
        self.receipts.selectionModel().selectionChanged.connect(self._update)
        layout.addWidget(tool_results_with_detail(self.receipts), 1)
        self.undo_button = _button(words.AUDIO_LEVEL_UNDO(), self._undo, writes=True)
        self.pages.addWidget(page)

    def _build_run_controls(self, parent: QVBoxLayout) -> None:
        self.run_controls = QWidget()
        layout = QHBoxLayout(self.run_controls)
        layout.setContentsMargins(0, 0, 0, 0)
        self.progress = QProgressBar()
        self.progress.setAccessibleName(words.AUDIO_LEVEL_PROGRESS())
        layout.addWidget(self.progress, 1)
        self.pause_button = _button(words.AUDIO_GAIN_PAUSE(), self._pause)
        self.continue_button = _button(words.AUDIO_GAIN_RESUME(), self._continue)
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the work.
        self.cancel_button = _button(words.AUDIO_GAIN_CANCEL(), self._cancel)
        self.cancel_button.setObjectName("audioLevelingCancelButton")
        self.cancel_button.setAccessibleName(words.AUDIO_LEVEL_CANCEL_NAME())
        for button in (self.pause_button, self.continue_button, self.cancel_button):
            layout.addWidget(button)
        parent.addWidget(self.run_controls)
        self.job = OperationRunJob(
            "audio_leveling",
            words.AUDIO_LEVEL_TITLE(),
            pause=self.pause_button,
            continue_=self.continue_button,
            cancel=self.cancel_button,
            send_cancel=self._send_cancel,
        )

    def open_selection(
        self,
        selected: Sequence[Path],
        settings: UserSettings,
        *,
        audit_on_open: bool = False,
        method: str | None = None,
        selection_count: int | None = None,
    ) -> None:
        if self._closed or self._run.get("status") in _ACTIVE | _RESUMABLE:
            return
        paths = tuple(selected)
        if self._runner.busy:
            if self._runner.phase == "plan":
                self._runner.replace_when_idle(
                    lambda: self.open_selection(
                        paths,
                        settings,
                        audit_on_open=audit_on_open,
                        method=method,
                        selection_count=selection_count,
                    )
                )
            return
        self._selected = paths
        self._service = None
        self._selection_count = len(paths) if selection_count is None else selection_count
        self._allow_physical_both = (
            getattr(settings, "audio_leveling_physical_both", "album_and_tags") == "album_and_tags"
        )
        _choose(self.scope_kind, "paths" if self._selection_count else "folder", "library")
        self.selected_count.setText(words.AUDIO_LEVEL_SELECTED(n=self._selection_count))
        if not self.scope_folder.text() and settings.default_library_location:
            self.scope_folder.setText(settings.default_library_location)
        _choose(self.method, method or getattr(settings, "audio_leveling_method", "tags"), "tags")
        _choose(self.mode, getattr(settings, "audio_leveling_mode", "track"), "track")
        _choose(self.target, getattr(settings, "audio_leveling_target_lufs", -18), -18)
        self.missing_only.setChecked(getattr(settings, "audio_leveling_missing_only", True))
        self.allow_lossy_reencode.setChecked(
            getattr(settings, "audio_leveling_allow_lossy_reencode", False)
        )
        self._update_method()
        self._request = {}
        self._reset_run()
        self._show_step(_SCOPE, words.AUDIO_LEVEL_CHOOSE_SCOPE())
        if paths and audit_on_open and self._selection_count <= MAX_EXPLICIT_SCOPE_TRACKS:
            self._request = {"scope": self._scope()}
            self._count_tracks()

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, words.AUDIO_LEVEL_CHOOSE_FOLDER(), self.scope_folder.text()
        )
        if folder:
            self.scope_folder.setText(folder)

    def _update_scope(self) -> None:
        scope = self.scope_kind.currentData()
        self._scope_form.setRowVisible(self.selected_count, scope == "paths")
        self._scope_form.setRowVisible(self.album, scope == "album")
        self._scope_form.setRowVisible(self.album_artist, scope == "album")
        self._scope_form.setRowVisible(self._folder_row, scope == "folder")

    def _update_method(self) -> None:
        method = self.method.currentData()
        can_use_both = method == "tags" or self._allow_physical_both
        self._method_form.setRowVisible(self.allow_lossy_reencode, method == "reencode")
        model = self.mode.model()
        if isinstance(model, QStandardItemModel):
            both = model.item(self.mode.findData("both"))
            both.setEnabled(can_use_both)
            both.setToolTip("" if can_use_both else words.AUDIO_LEVEL_ONLY_TAGS())
        if not can_use_both and self.mode.currentData() == "both":
            _choose(self.mode, "track", "track")
        text = _METHOD_HELP[method]()
        if method != "tags" and self.mode.currentData() == "both":
            text += words.AUDIO_LEVEL_BOTH_HELP()
        self.method_help.setText(text)

    def _scope(self) -> _Document:
        scope = self.scope_kind.currentData()
        if scope == "paths" and self._selection_count > MAX_EXPLICIT_SCOPE_TRACKS:
            raise ValueError(words.AUDIO_LEVEL_TOO_MANY(n=MAX_EXPLICIT_SCOPE_TRACKS))
        scopes: dict[str, _Document] = {
            "paths": {"paths": self._selected},
            "folder": {"folder": self.scope_folder.text().strip()},
            "album": {
                "album": self.album.text().strip(),
                "album_artist": self.album_artist.text().strip() or None,
            },
            "library": {"library": True},
        }
        values = scopes[scope]
        if not values[scope]:
            raise ValueError(words.AUDIO_LEVEL_MISSING_SCOPE())
        return values

    def _next(self) -> None:
        if self._runner.busy:
            return
        step = self.pages.currentIndex()
        if step == _SCOPE:
            try:
                self._request = {"scope": self._scope()}
            except ValueError as error:
                self.status.setText(str(error))
            else:
                self._show_step(_METHOD, words.AUDIO_LEVEL_HOW())
        elif step == _METHOD:
            self._count_tracks()
        elif step == _MEASURE:
            self._measure_or_preview()

    def _count_tracks(self) -> None:
        method = self.method.currentData()
        self._request.update(
            method=method,
            mode=self.mode.currentData(),
            target_lufs=self.target.currentData(),
            missing_only=self.missing_only.isChecked(),
            allow_lossy_reencode=method == "reencode" and self.allow_lossy_reencode.isChecked(),
        )
        if not (self._run and self._measured == self._request):
            self._reset_run()
        request = dict(self._request)
        self.status.setText(words.AUDIO_LEVEL_COUNTING())
        self._task(
            "plan",
            lambda service: service.invoke(_PREFIX + "plan", _request_arguments(request)),
        )

    def _refused(
        self, retry: Callable[[], None], targets: Callable[[], object], button: QPushButton
    ) -> bool:
        """0.9.8 (owner ruling): a click that writes, refused while this window may not write
        (it says why and, read-only, asks whether to switch; the click then starts again on
        what it was made on)."""

        blocked = self._write_blocked
        return blocked is not None and blocked(
            "level audio", SameClick(retry, targets, button.text().replace("&", ""))
        )

    def _measure_or_preview(self) -> None:
        if self._refused(
            self._measure_or_preview, lambda: (dict(self._request), self._run), self.next_button
        ):
            return
        state = self._run.get("status")
        if state == "completed" and self._run.get("run_id"):
            run_id = self._run["run_id"]
            self._task(
                "preview",
                lambda service: _writable(service).invoke(
                    _PREFIX + "preview", {"measurement_run_id": run_id}
                ),
            )
        elif state in _RESUMABLE and (self._run.get("controls") or {}).get("resume", True):
            # 0.8.61: Start on a paused measurement asks Continue or Start over.
            choice = run_start_choice(self, words.AUDIO_LEVEL_MEASURING(), self._run, unit="tracks")
            if choice == "continue":
                self._continue()
            elif choice == "start_over" and isinstance(run_id := self._run.get("run_id"), str):
                request = dict(self._request)
                self._measured = dict(request)
                self.status.setText(words.AUDIO_LEVEL_READING())
                self._task(
                    "run",
                    lambda service: self._cancel_then_submit(service, run_id, request),
                )
        elif 0 < self._potential <= MAX_LEVELING_TRACKS and state not in _ACTIVE | _RESUMABLE:
            self.status.setText(words.AUDIO_LEVEL_READING())
            self._submit("measure", dict(self._request))

    def _cancel_then_submit(
        self, service: ToolService, run_id: str, request: _Document
    ) -> _Document:
        """Start over: discard the paused measurement, then measure the scope again."""

        if not isinstance(service, ToolServerService):
            service.operation_runs.background = True
        service.cancel_operation_run(run_id)
        return service.submit_operation_run(
            _PREFIX + "measure", _request_arguments(request), transport="desktop"
        )

    def _back(self) -> None:
        step = self.pages.currentIndex()
        if self._runner.phase == "plan":
            self._runner.discard()
        if step in {_SCOPE, _APPLY}:
            self.back_requested.emit()
        elif step == _METHOD:
            self._show_step(_SCOPE, words.AUDIO_LEVEL_CHOOSE_SCOPE())
        elif step == _MEASURE:
            # 0.9.8: the measurement stays; counting the same choices again goes on to it.
            self._show_step(_METHOD, words.AUDIO_LEVEL_HOW())
        elif step == _PREVIEW:
            self._preview = {}
            self._preview_rows.replace([])
            self._show_step(_MEASURE, words.AUDIO_LEVEL_MEASURED())

    def _reset_run(self) -> None:
        self._timer.stop()
        self._run = {}
        self._preview = {}
        self._undo_ids = ()
        self._pending_undo = None
        self._potential = 0
        self._left_out = 0
        self.progress.setValue(0)
        self._preview_rows.replace([])
        self._receipt_rows.replace([])

    def _write(self) -> None:
        preview = self._preview
        confirmation = preview.get("confirmation_id")
        ready_count = preview.get("ready_count", 0)
        if self._runner.busy or not confirmation or not ready_count:
            return
        if self._refused(self._write, lambda: self._preview, self.write_button):
            return
        rows = preview.get("confirmation_rows", ())
        if not self._confirm(
            self,
            WriteConfirmationSpec(
                words.AUDIO_LEVEL_CONFIRM_TITLE(),
                words.AUDIO_LEVEL_CONFIRM_COUNT(n=ready_count),
                rows,
                (words.AUDIO_LEVEL_BACKUP(), words.AUDIO_LEVEL_VERIFY()),
                confirm_label=words.AUDIO_LEVEL_APPLY(),
                unchanged=_unchanged(preview.get("items", ())),
                reversibility=words.AUDIO_LEVEL_UNDO_HELP(),
                can_undo=True,
            ),
        ):
            return
        if self._closed or self._runner.busy or self._preview is not preview:
            return
        self._reset_run()
        total = preview.get("total")
        self._left_out = max(0, total - ready_count) if isinstance(total, int) else 0
        self._show_step(_APPLY, words.AUDIO_LEVEL_STARTING())
        self._submit("execute", {"confirmation_id": confirmation})

    def _submit(self, operation: str, arguments: dict[str, object]) -> None:
        if operation == "measure":
            self._measured = dict(arguments)

        def submit(service: ToolService) -> _Document:
            active = _writable(service) if operation == "execute" else service
            if not isinstance(active, ToolServerService):
                active.operation_runs.background = True
            payload = _request_arguments(arguments) if operation == "measure" else arguments
            return active.submit_operation_run(_PREFIX + operation, payload, transport="desktop")

        self._task("run", submit)

    def _task(self, phase: str, action: Callable[[ToolService], _Document]) -> None:
        service, factory = self._service, self._factory
        applying = self.pages.currentIndex() == _APPLY

        catalog = current_catalog()

        def work(_progress: Progress) -> tuple[ToolService, _Document, list[_Row]]:
            active = service or factory()
            result = action(active)
            rows: list[_Row] = []
            with using_catalog(catalog):
                if phase == "preview":
                    items = result.get("items", ())
                    rows = [_preview_row(item) for item in items]
                    result = {**result, "confirmation_rows": _confirmation_rows(items)}
                elif phase == "run" and applying and result.get("status") not in _ACTIVE:
                    rows = [
                        _receipt_row(item) for item in (result.get("result") or {}).get("items", ())
                    ]
            return active, result, rows

        self._runner.start(phase, work)

    @Slot(str, object)
    def _finished(self, phase: str, outcome: object) -> None:
        if self._closed or not isinstance(outcome, tuple):
            return
        self._service, result, rows = outcome
        if phase == "plan":
            self._potential = result["potential_count"]
            details = [words.AUDIO_LEVEL_ELIGIBLE(count=self._potential, n=result["total"])]
            if notice := result.get("notice"):
                details.append(_display(notice))
            if self._potential > MAX_LEVELING_TRACKS:
                details.append(words.AUDIO_LEVEL_LIMIT(n=MAX_LEVELING_TRACKS))
            self._show_step(_MEASURE, " ".join(details))
        elif phase == "preview":
            self._preview = result
            self._preview_rows.replace(rows)
            if rows:
                self.preview_table.selectRow(0)
            self._show_step(
                _PREVIEW,
                words.AUDIO_LEVEL_READY_COUNT(count=result["ready_count"], n=result["total"]),
            )
        elif phase == "undo":
            self.status.setText(result["message"])
            row = self._pending_undo
            state = result.get("state")
            if row is not None:
                self._receipt_rows.replace_row(
                    row,
                    (
                        self._receipt_rows.text_for_paint(row, 0),
                        _receipt_text(result),
                        result["message"],
                    ),
                )
            if row is not None and state in {"UNDONE", "FAILED"}:  # the original is at its place
                self._undo_ids = tuple(
                    None if index == row else value for index, value in enumerate(self._undo_ids)
                )
                self.wrote.emit()
            self._pending_undo = None
        elif phase == "run":
            self._update_run(result, rows)
        self._update()

    def _update_run(self, result: _Document, rows: list[_Row]) -> None:
        applying = self.pages.currentIndex() == _APPLY
        self._run = result
        state = str(result.get("status") or "")
        progress = result.get("progress") or {}
        self.progress.setValue(round(float(progress.get("percent") or 0)))
        text = {
            "running": words.AUDIO_LEVEL_APPLYING() if applying else words.AUDIO_LEVEL_RUNNING(),
            "completed": words.AUDIO_LEVEL_FINISHED() if applying else words.AUDIO_LEVEL_COMPLETE(),
        }.get(state, _RUN_TEXT.get(state, words.AUDIO_LEVEL_TITLE)())
        if state == "cancelled" and applying:
            text = words.AUDIO_LEVEL_STOPPED()
        # 0.8.61: "X of Y tracks done · N%" and the time left ("Estimating…" at first).
        eta = ""
        if state == "running":
            seconds = progress.get("eta_seconds")
            eta = run_line(
                progress.get("done"), progress.get("total"), unit="tracks", eta_seconds=seconds
            )
            if not eta and isinstance(seconds, int | float):
                eta = time_left_text(float(seconds))
        if state in _ACTIVE and isinstance(self._service, ToolServerService):
            text = f"{words.HOME_RUNNING_SERVER()} · {text}"
        error = (result.get("error") or {}).get("message")
        self.status.setText(error or (f"{text} · {eta}" if eta else text))
        if state in _ACTIVE:
            self._timer.start()
        else:
            self._timer.stop()
            if applying:
                self._show_receipts(result, rows)
                if not error and rows:
                    output = result.get("result") or {}
                    remaining = max(0, int(output.get("total", len(rows))) - len(rows))
                    self.status.setText(
                        report_text(text, output.get("items", ()), self._left_out, remaining)
                    )
            elif state == "completed" and (output := result.get("result")):
                self.status.setText(
                    words.AUDIO_LEVEL_SUMMARY(
                        measured=output.get("measured", 0), n=output.get("total", 0)
                    )
                )

    def _show_receipts(self, result: _Document, rows: list[_Row]) -> None:
        items = (result.get("result") or {}).get("items", ())
        self._undo_ids = tuple(
            item.get("operation_id") if item.get("state") in UNDOABLE else None for item in items
        )
        self._receipt_rows.replace(rows)
        if rows:
            # The details beside the list say where the original of a file in doubt is.
            ends = conversion_ends(items)
            self.receipts.selectRow(ends.index(IN_DOUBT) if IN_DOUBT in ends else 0)
        if any(self._undo_ids):
            self.wrote.emit()

    @Slot(str, str)
    def _failed(self, phase: str, error: str) -> None:
        if phase == "undo":
            self._pending_undo = None
        self.status.setText(_display(error))
        self._update()

    def _change_run(self, action: Callable[[ToolService, str], _Document]) -> None:
        run_id = self._run.get("run_id")
        if isinstance(run_id, str) and not self._runner.busy:
            self._task("run", lambda service: action(service, run_id))

    def _poll(self) -> None:
        self._change_run(lambda service, run_id: service.get_operation_run(run_id))

    def _pause(self) -> None:
        self._change_run(lambda service, run_id: service.pause_operation_run(run_id))

    def _cancel(self) -> None:
        """0.8.61: Cancel asks first, then discards the run's progress (written files stay)."""

        applying = self.pages.currentIndex() == _APPLY
        name = words.AUDIO_LEVEL_LEVELING() if applying else words.AUDIO_LEVEL_MEASURING()
        if confirm_run_cancel(self, name, self._run, unit="tracks", writes_files=applying):
            self._send_cancel()

    def _send_cancel(self) -> None:
        self._change_run(lambda service, run_id: service.cancel_operation_run(run_id))

    def _continue(self) -> None:
        if self._refused(self._continue, lambda: self._run.get("run_id"), self.continue_button):
            return
        applying = self.pages.currentIndex() == _APPLY
        self._change_run(
            lambda service, run_id: (
                _writable(service) if applying else service
            ).resume_operation_run(run_id)
        )

    def _undo(self) -> None:
        row = self.receipts.currentIndex().row()
        receipts = self._undo_ids
        if (
            self._runner.busy
            or not 0 <= row < len(receipts)
            or (operation := receipts[row]) is None
        ):
            return
        if self._refused(
            self._undo,
            lambda: (self._undo_ids, self.receipts.currentIndex().row()),
            self.undo_button,
        ):
            return
        confirmed = self._confirm(
            self,
            WriteConfirmationSpec(
                words.AUDIO_LEVEL_UNDO_TITLE(),
                words.AUDIO_LEVEL_UNDO_TRACK(),
                (),
                (words.AUDIO_LEVEL_UNDO_GUARD(),),
                scope=self._receipt_rows.text_for_paint(row, 0),
                confirm_label=words.AUDIO_LEVEL_UNDO_LEVEL(),
            ),
        )
        if confirmed and not self._closed and not self._runner.busy and self._undo_ids is receipts:
            self._pending_undo = row
            self._task(
                "undo",
                lambda service: _writable(service).invoke(
                    _PREFIX + "undo", {"operation_id": operation}
                ),
            )

    def _show_step(self, step: int, text: str) -> None:
        self.pages.setCurrentIndex(step)
        self.status.setText(text)
        self._update()

    def _update(self, *_args: object) -> None:
        screen, busy, state = self.pages.currentIndex(), self._runner.busy, self._run.get("status")
        if screen == _APPLY:
            step = (
                STEP_UNDO
                if state not in _ACTIVE | _RESUMABLE and any(self._undo_ids)
                else STEP_APPLY
            )
        elif screen == _PREVIEW or self._runner.phase == "preview":
            step = STEP_PREVIEW
        else:
            step = STEP_REVIEW if screen == _MEASURE and state == "completed" else STEP_AUDIT
        if self.steps.current != step:
            self.steps.set_current(step)
        cast(QWidget, self.pages.currentWidget()).setEnabled(not busy)
        self.back_button.setEnabled(
            self._runner.phase == "plan"
            or (not busy and (screen != _MEASURE or state not in _ACTIVE))
        )
        self.next_button.setVisible(screen in {_SCOPE, _METHOD, _MEASURE})
        next_text = (
            words.AUDIO_LEVEL_CHOOSE(),
            words.AUDIO_LEVEL_COUNT(),
            words.AUDIO_LEVEL_MEASURE(),
            "",
            "",
        )[screen]
        if screen == _MEASURE and state == "completed":
            next_text = words.AUDIO_GAIN_PREVIEW()
        self.next_button.setText(next_text)
        self.next_button.setAccessibleName(next_text)
        can_measure = (
            0 < self._potential <= MAX_LEVELING_TRACKS and state not in _ACTIVE | _RESUMABLE
        ) or (state in _RESUMABLE and bool((self._run.get("controls") or {}).get("resume", True)))
        self.next_button.setEnabled(not busy and (screen != _MEASURE or can_measure))
        self.write_button.setVisible(screen == _PREVIEW)
        self.write_button.setEnabled(
            not busy
            and bool(self._preview.get("confirmation_id") and self._preview.get("ready_count"))
        )
        self.run_controls.setVisible(screen in {_MEASURE, _APPLY})
        controls = self._run.get("controls") or {}
        control = self._run.get("control")
        active = state in {"running", "queued"}
        writes = screen == _APPLY
        if self.job.controls.writes_files != writes:
            # 0.8.61: the strip's Cancel says that written files stay, with their Undo.
            self.job.controls = JobControls(
                pause=True, stop=True, continue_after_stop=True, writes_files=writes
            )
        can_continue = controls.get("resume", state in _RESUMABLE)
        row = self.receipts.currentIndex().row()
        self.undo_button.setVisible(step == STEP_UNDO or self._runner.phase == "undo")
        there = 0 <= row < len(self._undo_ids) and self._undo_ids[row] is not None
        set_action_blocker(
            self.undo_button,
            "" if there else words.TOOL_RUN_NO_UNDO(),
            enabled=not busy and step == STEP_UNDO,
        )
        self.job.update(self._run)
        self.job.show_buttons(
            pause=bool(not busy and not control and controls.get("pause", active)),
            continue_=bool(not busy and can_continue),
            cancel=bool(
                not busy
                and control != "cancel"
                and controls.get("cancel", active or state == "paused")
            ),
        )

    def shutdown(self) -> None:
        self._closed = True
        self.job.update({})
        self._timer.stop()
        self._runner.close()  # 0.8.63: a plan ends with its page


def _unchanged(items: Sequence[_Document]) -> tuple[str, ...]:
    """What the write leaves alone: known when it writes loudness tags only."""

    ready = [item for item in items if item.get("status") == "ready"]
    if not ready or any(item.get("gain_method") != "tags" for item in ready):
        return ()
    return (
        words.TOOL_ADAPTER_AUDIO(),
        words.AUDIO_TRIM_OTHER_TAGS(),
        words.AUDIO_TRIM_COVERS(),
        words.AUDIO_TRIM_NAMES(),
    )


def _confirmation_rows(items: Sequence[_Document]) -> tuple[ChangeRow, ...]:
    rows: list[ChangeRow] = []
    for item in items:
        if item.get("status") != "ready":
            continue
        source = item["source"]
        target = item.get("target")
        if target and target != source:
            rows.append(
                ChangeRow(
                    Path(source).name,
                    words.AUDIO_LEVEL_DESTINATION(),
                    source,
                    target,
                    tooltip=source,
                )
            )
        if warning := item.get("warning"):
            rows.append(
                ChangeRow(
                    Path(source).name,
                    words.AUDIO_LEVEL_QUALITY(),
                    None,
                    _display(warning),
                    tooltip=source,
                )
            )
        for key, label in (
            ("track_gain_db", words.AUDIO_GAIN_TRACK_GAIN()),
            ("album_gain_db", words.AUDIO_GAIN_ALBUM_GAIN()),
            ("applied_gain_db", words.AUDIO_LEVEL_GAIN()),
        ):
            if value := _number(item.get(key), "dB", signed=True):
                rows.append(
                    ChangeRow(Path(item["source"]).name, label, None, value, tooltip=item["source"])
                )
        if len(rows) >= 20:
            break
    return tuple(rows)
