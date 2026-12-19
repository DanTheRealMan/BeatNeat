"""The desktop workflow for measuring and applying audio leveling."""

from __future__ import annotations

from collections.abc import Callable, Sequence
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

from beatneat.application.job_progress import run_line, time_left_text
from beatneat.automation.audio_leveling_operations import MAX_LEVELING_TRACKS
from beatneat.automation.desktop_server import SERVER_MODE_LABEL
from beatneat.automation.format_conversion_operations import MAX_EXPLICIT_SCOPE_TRACKS
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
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
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

_PREFIX: Final = "library.leveling."
_ACTIVE: Final = frozenset({"queued", "running", "pausing", "cancelling"})
# 0.8.61: a cancelled run discarded its progress; only a paused or interrupted one goes on.
_RESUMABLE: Final = frozenset({"paused", "interrupted"})
_METHODS: Final = (
    ("Tags only", "tags"),
    ("Lossless gain for MP3 and AAC", "mp3"),
    ("Re-encode audio", "reencode"),
)
_METHOD_HELP: Final = {
    "tags": "Write playback loudness tags and keep the audio unchanged.",
    "mp3": (
        "Adjust MP3 and AAC-LC frame gain in 1.5 dB steps without re-encoding. HE-AAC and "
        "files that can't be checked get playback tags only."
    ),
    "reencode": "Apply gain to decoded audio. Re-encoding a lossy file can reduce quality.",
}
# How a lossless gain run levels each file, shown in its preview and result rows.
_GAIN_METHOD_TEXT: Final = {
    "mp3_frame_gain": "Lossless MP3 gain",
    "aac_frame_gain": "Lossless AAC gain",
}
_RUN_TEXT: Final = {
    "queued": "Waiting to start",
    "pausing": "Pausing",
    "cancelling": "Cancelling at the next safe point",
    "paused": "Paused",
    "cancelled": "Cancelled",
    "interrupted": "Interrupted",
    "failed": "Run failed",
    "refused": "Not started · nothing changed",
}
_PREVIEW_TEXT: Final = {"ready": "Ready", "blocked": "Blocked", "skipped": "Skipped"}
_RECEIPT_TEXT: Final = {
    "COMMITTED": "Applied",
    "FAILED": "Failed",
    "RECOVERY_REQUIRED": "Recovery needed",
    "UNDONE": "Undone",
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


def _number(value: object, unit: str, *, signed: bool = False) -> str:
    if isinstance(value, (int, float)):
        value_text = f"{value:+.2f}" if signed else f"{value:.2f}"
        return f"{value_text} {unit}"
    return ""


def _preview_row(item: _Document) -> _Row:
    state = _PREVIEW_TEXT.get(item["status"], "Check track")
    target = item.get("target")
    notes = [state]
    if method := _GAIN_METHOD_TEXT.get(str(item.get("gain_method"))):
        notes.append(method)
    if target and target != item["source"]:
        notes.append(f"Output {Path(target).name}")
    notes.extend(str(text) for text in (item.get("reason"), item.get("warning")) if text)
    return (
        item["source"],
        _number(item.get("track_gain_db"), "dB", signed=True),
        _number(item.get("album_gain_db"), "dB", signed=True),
        _number(item.get("applied_gain_db"), "dB", signed=True),
        _number(item.get("true_peak_dbtp"), "dBTP"),
        " · ".join(notes),
    )


def _receipt_row(item: _Document) -> _Row:
    message = item["message"]
    if method := _GAIN_METHOD_TEXT.get(str(item.get("gain_method"))):
        message = f"{method} · {message}"
    return item["scope"], _RECEIPT_TEXT.get(item["state"], "Check leveling"), message


def _writable(service: ToolService) -> ToolService:
    if not isinstance(service, ToolServerService) and not service.derived_writes_allowed():
        raise ValueError("The Library writer must be ready to preview or apply audio leveling.")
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
    ) -> None:
        super().__init__()
        self.setObjectName("audioLevelingPage")
        self.setAccessibleName("Audio leveling")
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
        title = QLabel("Audio leveling")
        title.setProperty("typeStyle", "heading")
        layout.addWidget(title)
        self.steps = StepIndicator(write_step="Apply")
        layout.addWidget(self.steps)
        self.status = _label("", "Audio leveling status")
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
        self.back_button = _button("Back", self._back)
        self.back_button.setProperty("kind", "quiet")
        self.next_button = _button("Choose method", self._next)
        self.next_button.setProperty("kind", "primary")
        self.write_button = _button("Apply leveling…", self._write, writes=True)
        footer.addWidget(self.back_button)
        footer.addStretch(1)
        footer.addWidget(self.next_button)
        footer.addWidget(self.write_button)
        footer.addWidget(self.undo_button)
        layout.addLayout(footer)
        self._show_step(_SCOPE, "Choose tracks, an album, a folder tree or the Library.")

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
            "Leveling scope",
            (
                ("Selected tracks", "paths"),
                ("Album", "album"),
                ("Folder tree", "folder"),
                ("Entire Library", "library"),
            ),
        )
        self.album = _edit("Album title")
        self.album_artist = _edit("Album artist, optional")
        self.scope_folder = _edit("Source folder")
        self._folder_row = QWidget()
        layout = QHBoxLayout(self._folder_row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.scope_folder, 1)
        browse = _button("Browse…", self._browse)
        browse.setAccessibleName("Browse for the source folder")
        layout.addWidget(browse)
        self.missing_only = QCheckBox("Only tracks without loudness tags")
        self.selected_count = _label("", "Selected track count")
        form.addRow("Scope", self.scope_kind)
        form.addRow(self.selected_count)
        form.addRow("Album title", self.album)
        form.addRow("Album artist", self.album_artist)
        form.addRow("Folder", self._folder_row)
        form.addRow(self.missing_only)
        self._scope_form = form
        self.scope_kind.currentIndexChanged.connect(self._update_scope)
        self._update_scope()

    def _build_method(self) -> None:
        form = self._form()
        self.method = _combo("Leveling method", _METHODS)
        self.mode = _combo(
            "Leveling mode", (("Track", "track"), ("Album", "album"), ("Both", "both"))
        )
        self.target = _combo(
            "Target loudness",
            (
                ("-18 LUFS (ReplayGain 2.0)", -18),
                ("-14 LUFS", -14),
                ("-16 LUFS", -16),
                ("-23 LUFS", -23),
            ),
        )
        self.method_help = _label("", "Leveling method information")
        self.allow_lossy_reencode = QCheckBox(
            "Allow re-encoding lossy files, which can reduce quality"
        )
        form.addRow("Method", self.method)
        form.addRow(self.method_help)
        form.addRow("Mode", self.mode)
        form.addRow("Loudness", self.target)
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
                "Measurement reads each track without changing it. Album mode preserves the "
                "album's dynamics. Peak protection limits true peaks to -1 dBTP. "
                "Plex sonic analysis is unaffected.",
                "How audio leveling works",
            )
        )
        layout.addStretch(1)
        self.pages.addWidget(page)

    def _build_preview(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.preview_table, self._preview_rows = _table(
            "Audio leveling preview",
            ("Track", "Track gain", "Album gain", "Applied gain", "Projected true peak", "Status"),
        )
        self.preview_table.setColumnWidth(4, 140)
        remember_table_layout(self.preview_table, self._session_factory, "audio-leveling-preview")
        layout.addWidget(tool_results_with_detail(self.preview_table))
        self.pages.addWidget(page)

    def _build_apply(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.receipts, self._receipt_rows = _table(
            "Audio leveling results", ("Track", "Result", "Details")
        )
        remember_table_layout(self.receipts, self._session_factory, "audio-leveling-receipts")
        self.receipts.selectionModel().selectionChanged.connect(self._update)
        layout.addWidget(tool_results_with_detail(self.receipts), 1)
        self.undo_button = _button("Undo selected change…", self._undo, writes=True)
        self.pages.addWidget(page)

    def _build_run_controls(self, parent: QVBoxLayout) -> None:
        self.run_controls = QWidget()
        layout = QHBoxLayout(self.run_controls)
        layout.setContentsMargins(0, 0, 0, 0)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("Audio leveling progress")
        layout.addWidget(self.progress, 1)
        self.pause_button = _button("Pause", self._pause)
        self.continue_button = _button("Continue", self._continue)
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the work.
        self.cancel_button = _button("Cancel…", self._cancel)
        self.cancel_button.setObjectName("audioLevelingCancelButton")
        self.cancel_button.setAccessibleName("Cancel: Audio leveling")
        for button in (self.pause_button, self.continue_button, self.cancel_button):
            layout.addWidget(button)
        parent.addWidget(self.run_controls)
        self.job = OperationRunJob(
            "audio_leveling",
            "Audio leveling",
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
        noun = "track" if self._selection_count == 1 else "tracks"
        self.selected_count.setText(f"{self._selection_count:,} {noun} selected in Library.")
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
        self._show_step(_SCOPE, "Choose tracks, an album, a folder tree or the Library.")
        if paths and audit_on_open and self._selection_count <= MAX_EXPLICIT_SCOPE_TRACKS:
            self._request = {"scope": self._scope()}
            self._count_tracks()

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Choose a source folder", self.scope_folder.text()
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
            both.setToolTip("" if can_use_both else "Available for tags only in your settings.")
        if not can_use_both and self.mode.currentData() == "both":
            _choose(self.mode, "track", "track")
        text = _METHOD_HELP[method]
        if method != "tags" and self.mode.currentData() == "both":
            text += " Apply album gain, then measure and write track and album tags."
        self.method_help.setText(text)

    def _scope(self) -> _Document:
        scope = self.scope_kind.currentData()
        if scope == "paths" and self._selection_count > MAX_EXPLICIT_SCOPE_TRACKS:
            raise ValueError(
                f"Select up to {MAX_EXPLICIT_SCOPE_TRACKS:,} tracks "
                "or choose an album or folder tree."
            )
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
            raise ValueError("Choose the tracks, album or folder to level.")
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
                self._show_step(_METHOD, "Choose how the tracks will be leveled.")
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
        self._reset_run()
        request = dict(self._request)
        self.status.setText("Counting tracks in the selected scope…")
        self._task(
            "plan",
            lambda service: service.invoke(_PREFIX + "plan", _request_arguments(request)),
        )

    def _measure_or_preview(self) -> None:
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
            choice = run_start_choice(self, "Measuring loudness", self._run, unit="tracks")
            if choice == "continue":
                self._continue()
            elif choice == "start_over" and isinstance(run_id := self._run.get("run_id"), str):
                request = dict(self._request)
                self.status.setText("Starting read-only measurement…")
                self._task(
                    "run",
                    lambda service: self._cancel_then_submit(service, run_id, request),
                )
        elif 0 < self._potential <= MAX_LEVELING_TRACKS and state not in _ACTIVE | _RESUMABLE:
            self.status.setText("Starting read-only measurement…")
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
            self._show_step(_SCOPE, "Choose tracks, an album, a folder tree or the Library.")
        elif step == _MEASURE:
            self._reset_run()
            self._show_step(_METHOD, "Choose how the tracks will be leveled.")
        elif step == _PREVIEW:
            self._preview = {}
            self._preview_rows.replace([])
            self._show_step(_MEASURE, "Measurement finished. Preview the planned changes.")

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
        rows = preview.get("confirmation_rows", ())
        if not self._confirm(
            self,
            WriteConfirmationSpec(
                "Apply previewed audio leveling?",
                f"Apply the reviewed changes to {ready_count:,} tracks.",
                rows,
                ("Keep a verified copy of each original.", "Decode and verify each changed file."),
                confirm_label="Apply leveling",
                reversibility="Undo restores the exact original file.",
            ),
        ):
            return
        if self._closed or self._runner.busy or self._preview is not preview:
            return
        self._reset_run()
        total = preview.get("total")
        self._left_out = max(0, total - ready_count) if isinstance(total, int) else 0
        self._show_step(_APPLY, "Starting the confirmed leveling run…")
        self._submit("execute", {"confirmation_id": confirmation})

    def _submit(self, operation: str, arguments: dict[str, object]) -> None:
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

        def work(_progress: Progress) -> tuple[ToolService, _Document, list[_Row]]:
            active = service or factory()
            result = action(active)
            rows: list[_Row] = []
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
            count = (
                f"{self._potential:,} of {result['total']:,} tracks are eligible for measurement."
            )
            notice = result.get("notice")
            if self._potential > MAX_LEVELING_TRACKS:
                limit = f"Choose a scope with at most {MAX_LEVELING_TRACKS:,} eligible tracks."
                notice = f"{notice} {limit}" if notice else limit
            self._show_step(_MEASURE, f"{count} {notice}" if notice else count)
        elif phase == "preview":
            self._preview = result
            self._preview_rows.replace(rows)
            if rows:
                self.preview_table.selectRow(0)
            self._show_step(
                _PREVIEW, f"{result['ready_count']:,} ready out of {result['total']:,} tracks."
            )
        elif phase == "undo":
            self.status.setText(result["message"])
            row = self._pending_undo
            if row is not None and result.get("state") == "UNDONE":
                self._undo_ids = tuple(
                    None if index == row else value for index, value in enumerate(self._undo_ids)
                )
                self._receipt_rows.replace_row(
                    row,
                    (self._receipt_rows.text_for_paint(row, 0), "Undone", result["message"]),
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
            "running": "Applying leveling" if applying else "Measuring",
            "completed": "Leveling finished" if applying else "Measurement finished",
        }.get(state, _RUN_TEXT.get(state, "Audio leveling"))
        if state == "cancelled" and applying:
            text = (
                "Cancelled · nothing more was written; the files already written stay written, "
                "with their Undo"
            )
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
            text = f"{SERVER_MODE_LABEL} · {text}"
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
                    written = sum(operation is not None for operation in self._undo_ids)
                    left_out = len(rows) - written + self._left_out
                    remaining = max(0, int(output.get("total", len(rows))) - len(rows))
                    self.status.setText(
                        f"{text} · {written:,} written · {left_out:,} left out"
                        + (f" · {remaining:,} still to level" if remaining else "")
                    )
            elif state == "completed" and (output := result.get("result")):
                self.status.setText(
                    f"{output.get('measured', 0):,} of {output.get('total', 0):,} tracks measured. "
                    "Preview changes to review their gains."
                )

    def _show_receipts(self, result: _Document, rows: list[_Row]) -> None:
        items = (result.get("result") or {}).get("items", ())
        self._undo_ids = tuple(
            item.get("operation_id") if item.get("state") == "COMMITTED" else None for item in items
        )
        self._receipt_rows.replace(rows)
        if rows:
            self.receipts.selectRow(0)
        if any(self._undo_ids):
            self.wrote.emit()

    @Slot(str, str)
    def _failed(self, phase: str, error: str) -> None:
        if phase == "undo":
            self._pending_undo = None
        self.status.setText(error)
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
        name = "Leveling audio" if applying else "Measuring loudness"
        if confirm_run_cancel(self, name, self._run, unit="tracks", writes_files=applying):
            self._send_cancel()

    def _send_cancel(self) -> None:
        self._change_run(lambda service, run_id: service.cancel_operation_run(run_id))

    def _continue(self) -> None:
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
        confirmed = self._confirm(
            self,
            WriteConfirmationSpec(
                "Undo this leveling change?",
                "Restore the selected track from its verified backup.",
                (),
                ("Check the current file and its backup before restoring.",),
                confirm_label="Undo leveling",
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
        next_text = ("Choose method", "Count tracks", "Measure tracks", "", "")[screen]
        if screen == _MEASURE and state == "completed":
            next_text = "Preview changes"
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
        self.pause_button.setEnabled(not busy and not control and controls.get("pause", active))
        self.cancel_button.setEnabled(
            not busy and control != "cancel" and controls.get("cancel", active or state == "paused")
        )
        writes = screen == _APPLY
        if self.job.controls.writes_files != writes:
            # 0.8.61: the strip's Cancel says that written files stay, with their Undo.
            self.job.controls = JobControls(
                pause=True, stop=True, continue_after_stop=True, writes_files=writes
            )
        can_continue = controls.get("resume", state in _RESUMABLE)
        self.continue_button.setEnabled(not busy and can_continue)
        row = self.receipts.currentIndex().row()
        self.undo_button.setVisible(step == STEP_UNDO or self._runner.phase == "undo")
        self.undo_button.setEnabled(
            not busy
            and step == STEP_UNDO
            and 0 <= row < len(self._undo_ids)
            and self._undo_ids[row] is not None
        )
        self.job.update(self._run)

    def shutdown(self) -> None:
        self._closed = True
        self.job.update({})
        self._timer.stop()
        self._runner.close()  # 0.8.63: a plan ends with its page


def _confirmation_rows(items: Sequence[_Document]) -> tuple[ChangeRow, ...]:
    rows: list[ChangeRow] = []
    for item in items:
        if item.get("status") != "ready":
            continue
        source = item["source"]
        target = item.get("target")
        if target and target != source:
            rows.append(ChangeRow(Path(source).name, "Destination", source, target, tooltip=source))
        if warning := item.get("warning"):
            rows.append(
                ChangeRow(Path(source).name, "Quality warning", None, warning, tooltip=source)
            )
        for key, label in (
            ("track_gain_db", "Track gain"),
            ("album_gain_db", "Album gain"),
            ("applied_gain_db", "Applied gain"),
        ):
            if value := _number(item.get(key), "dB", signed=True):
                rows.append(
                    ChangeRow(Path(item["source"]).name, label, None, value, tooltip=item["source"])
                )
        if len(rows) >= 20:
            break
    return tuple(rows)
