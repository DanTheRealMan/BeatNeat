"""The five-step desktop workflow for confirmed format conversion."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.home_overview import plural
from beatneat.application.job_progress import run_line, time_left_text
from beatneat.application.move_warnings import warning_lines
from beatneat.automation.format_conversion_operations import (
    CONVERSION_PILOT_LOCATIONS,
    CONVERSION_PILOT_SIZE,
    CONVERSION_PILOT_THRESHOLD,
    MAX_EXPLICIT_SCOPE_TRACKS,
)
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory
from beatneat.ui.job_choices import confirm_run_cancel, run_start_choice
from beatneat.ui.job_controls import OperationRunJob
from beatneat.ui.playlist_file_confirmation import (
    playlist_exception_dialog_fields,
    playlist_removal_rows,
)
from beatneat.ui.service_task import TaskRunner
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
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

_PREFIX: Final = "library.convert_formats."
_SCOPE, _FORMAT, _LOCATION, _PREVIEW, _RUN = range(5)
_ACTIVE: Final = frozenset({"queued", "running", "pausing", "cancelling"})
# 0.8.61: a cancelled run discarded its progress; only a paused or interrupted one goes on.
_RESUMABLE: Final = frozenset({"paused", "interrupted"})
_TARGETS: Final = (
    ("FLAC", "flac"),
    ("ALAC (M4A)", "alac"),
    ("WAV", "wav"),
    ("AIFF", "aiff"),
    ("MP3", "mp3"),
    ("AAC (M4A)", "aac"),
    ("Opus", "opus"),
    ("Ogg Vorbis", "ogg_vorbis"),
    ("WAV and SHN to FLAC preset", "legacy"),
)
_LOCATIONS: Final = (
    ("Beside the original", "beside"),
    ("Mirror tree", "mirror_tree"),
    ("Replace the original", "replace"),
    ("Export only", "export_only"),
)
_STATE_TEXT: Final = {
    "COMMITTED": "Converted",
    "FAILED": "Conversion failed",
    "RECOVERY_REQUIRED": "Recovery needed",
    "UNDONE": "Undone",
}
_RUN_TEXT: Final = {
    "queued": "Waiting to start",
    "running": "Converting",
    "pausing": "Pausing",
    "cancelling": "Cancelling at the next safe point",
    "paused": "Paused",
    "cancelled": (
        "Cancelled · nothing more was converted; the files already converted stay converted, "
        "with their Undo"
    ),
    "interrupted": "Interrupted",
    "completed": "Finished",
    "failed": "Run failed",
    "refused": "Not started · nothing changed",
}


class _Rows(QAbstractTableModel):
    def __init__(self, headings: tuple[str, ...], parent: QWidget) -> None:
        super().__init__(parent)
        self.headings = headings
        self.rows: tuple[tuple[str, ...], ...] = ()

    def replace(self, rows: tuple[tuple[str, ...], ...]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex | None = None) -> int:
        return 0 if parent is not None and parent.isValid() else len(self.headings)

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if index.isValid() and role in {Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole}:
            return self.rows[index.row()][index.column()]
        return None

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headings[section]
        return None


class FormatConversionPage(QWidget):
    """Count, preview and run without reading media or SQLite on the GUI thread."""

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
        self.setObjectName("formatConversionPage")
        self.setAccessibleName("Format conversion")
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
        self._scope: dict[str, Any] = {}
        self._scope_total = 0
        self._preview: dict[str, Any] = {}
        self._preview_request: dict[str, Any] = {}
        self._pilot_remaining: dict[str, Any] | None = None
        self._pilot_status = ""
        self._run: dict[str, Any] = {}
        self._undo_ids: tuple[str | None, ...] = ()
        self._left_out = 0
        self._closed = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 16)
        layout.setSpacing(12)
        title = QLabel("Format conversion")
        title.setProperty("typeStyle", "heading")
        layout.addWidget(title)
        self.steps = StepIndicator(write_step="Apply")
        layout.addWidget(self.steps)
        self.status = QLabel()
        self.status.setAccessibleName("Format conversion status")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        self._build_scope()
        self._build_format()
        self._build_location()
        self._build_preview()
        self._build_run()

        footer = QHBoxLayout()
        self.back_button = self._button("Back", self._back)
        self.back_button.setProperty("kind", "quiet")
        self.next_button = self._button("Next", self._next)
        self.next_button.setProperty("kind", "primary")
        self.write_button = self._button("Convert files…", self._write, writes=True)
        footer.addWidget(self.back_button)
        footer.addStretch(1)
        footer.addWidget(self.next_button)
        footer.addWidget(self.write_button)
        footer.addWidget(self.undo_button)
        layout.addLayout(footer)
        self._show_step(0)

    def _form(self) -> QFormLayout:
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(12, 8, 12, 8)
        form.setSpacing(12)
        self.pages.addWidget(page)
        return form

    def _build_scope(self) -> None:
        form = self._form()
        self.scope_kind = self._combo(
            "Conversion scope",
            (
                ("Selected tracks", "paths"),
                ("Album", "album"),
                ("Folder tree", "folder"),
                ("Library filter", "library"),
            ),
        )
        self.scope_kind.currentIndexChanged.connect(self._update_scope)
        self.selected_count = QLabel("No tracks selected in Library.")
        self.selected_count.setWordWrap(True)
        self.album = self._edit("Album title")
        self.album_artist = self._edit("Album artist, optional")
        self.scope_folder = self._edit("Source folder")
        self.scope_folder_row = self._folder_row(self.scope_folder)
        self.extensions = self._edit("File extensions, optional")
        self.extensions.setPlaceholderText("For example wav, shn, ape")
        form.addRow("Scope", self.scope_kind)
        form.addRow(self.selected_count)
        form.addRow("Album title", self.album)
        form.addRow("Album artist", self.album_artist)
        form.addRow("Folder", self.scope_folder_row)
        form.addRow("File extensions", self.extensions)
        self._scope_form = form
        self._update_scope()

    def _build_format(self) -> None:
        form = self._form()
        self.target = self._combo("Target format", _TARGETS)
        self.target.currentIndexChanged.connect(self._update_format)
        self.preset = self._combo(
            "MP3 quality preset", (("VBR V2", "v2"), ("VBR V0", "v0"), ("CBR 320", "cbr_320"))
        )
        self.quality = QDoubleSpinBox()
        self.quality.setAccessibleName("Custom quality")
        self.quality.setRange(-2, 10)
        self.quality.setDecimals(1)
        self.quality.setValue(-2)
        self.quality.setSpecialValueText("Default quality")
        self.bitrate = self._spin("Bitrate", 512, "Default bitrate", " kbps")
        self.rate = self._spin("Sample rate cap", 384_000, "Keep source rate", " Hz")
        self.bits = self._combo(
            "Sample depth cap",
            (
                ("Keep source depth", None),
                ("8 bit", 8),
                ("16 bit", 16),
                ("24 bit", 24),
                ("32 bit", 32),
            ),
        )
        form.addRow("Target", self.target)
        form.addRow("MP3 preset", self.preset)
        form.addRow("Custom quality", self.quality)
        form.addRow("Bitrate", self.bitrate)
        form.addRow("Sample rate cap", self.rate)
        form.addRow("Sample depth cap", self.bits)
        self._format_form = form
        self._update_format()

    def _build_location(self) -> None:
        form = self._form()
        self.location = self._combo("Conversion location", _LOCATIONS)
        self.location.currentIndexChanged.connect(self._update_location)
        self.output = self._edit("Output folder")
        self.output_row = self._folder_row(self.output)
        self.by_album = QCheckBox("Group by artist and album")
        self.by_album.setAccessibleName("Group exports by artist and album")
        self.pilot_first = QCheckBox(
            f"Convert the first {CONVERSION_PILOT_SIZE} candidates as a pilot"
        )
        self.pilot_first.setMinimumHeight(24)
        self.pilot_first.setToolTip(
            "Preview and confirm the pilot first. The remaining tracks use a separate preview."
        )
        self.cover_cap = self._spin("Maximum cover size", 10_000, "Keep original size", " px")
        form.addRow("Destination", self.location)
        form.addRow("Output folder", self.output_row)
        form.addRow("Export layout", self.by_album)
        form.addRow("Embedded cover cap", self.cover_cap)
        form.addRow(self.pilot_first)
        self._location_form = form
        self._update_location()

    def _build_preview(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.preview_table, self.preview_rows = self._table(
            "Conversion preview", ("Source", "Destination", "Verification and notes")
        )
        remember_table_layout(
            self.preview_table, self._session_factory, "format-conversion-preview"
        )
        layout.addWidget(tool_results_with_detail(self.preview_table))
        self.pages.addWidget(page)

    def _build_run(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("Format conversion progress")
        layout.addWidget(self.progress)
        self.receipts, self.receipt_rows = self._table(
            "Conversion results", ("Track", "Result", "Details")
        )
        remember_table_layout(self.receipts, self._session_factory, "format-conversion-receipts")
        self.receipts.selectionModel().selectionChanged.connect(self._update)
        layout.addWidget(tool_results_with_detail(self.receipts), 1)
        controls = QHBoxLayout()
        self.pause_button = self._button("Pause", self._pause)
        self.continue_button = self._button("Continue", self._continue)
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the work.
        self.cancel_button = self._button("Cancel…", self._cancel)
        self.cancel_button.setObjectName("formatConversionCancelButton")
        self.cancel_button.setAccessibleName("Cancel: Format conversion")
        self.undo_button = self._button("Undo selected conversion…", self._undo, writes=True)
        for button in (self.pause_button, self.continue_button, self.cancel_button):
            controls.addWidget(button)
        layout.addLayout(controls)
        self.pages.addWidget(page)
        self.job = OperationRunJob(
            "format_conversion",
            "Format conversion",
            pause=self.pause_button,
            continue_=self.continue_button,
            cancel=self.cancel_button,
            send_cancel=self._send_cancel,
            writes_files=True,
        )

    @staticmethod
    def _combo(name: str, choices: Sequence[tuple[str, Any]]) -> QComboBox:
        box = QComboBox()
        box.setAccessibleName(name)
        for text, value in choices:
            box.addItem(text, value)
        return box

    @staticmethod
    def _edit(name: str) -> QLineEdit:
        edit = QLineEdit()
        edit.setAccessibleName(name)
        edit.setClearButtonEnabled(True)
        return edit

    @staticmethod
    def _spin(name: str, maximum: int, default: str, suffix: str) -> QSpinBox:
        box = QSpinBox()
        box.setAccessibleName(name)
        box.setRange(0, maximum)
        box.setSpecialValueText(default)
        box.setSuffix(suffix)
        return box

    @staticmethod
    def _button(name: str, callback: Callable[[], None], *, writes: bool = False) -> QPushButton:
        button = QPushButton(name)
        button.setAccessibleName(name)
        button.setMinimumHeight(24)
        if writes:
            button.setProperty("writeAction", True)
        button.clicked.connect(callback)
        return button

    def _folder_row(self, edit: QLineEdit) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(edit, 1)

        def browse() -> None:
            folder = QFileDialog.getExistingDirectory(self, edit.accessibleName(), edit.text())
            if folder:
                edit.setText(folder)

        button = self._button("Browse…", browse)
        button.setAccessibleName(f"Browse for {edit.accessibleName().lower()}")
        layout.addWidget(button)
        return row

    def _table(self, name: str, headings: tuple[str, ...]) -> tuple[QTableView, _Rows]:
        view = QTableView()
        view.setAccessibleName(name)
        view.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        view.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        model = _Rows(headings, view)
        view.setModel(model)
        view.verticalHeader().hide()
        view.horizontalHeader().setStretchLastSection(True)
        view.setColumnWidth(0, 250)
        view.setColumnWidth(1, 230)
        return view, model

    def open_selection(
        self,
        selected: Sequence[Path],
        settings: UserSettings,
        *,
        audit_on_open: bool = False,
        selection_count: int | None = None,
    ) -> None:
        if self._closed or self._run.get("status") in _ACTIVE | _RESUMABLE:
            return
        paths = tuple(selected)
        count = len(paths) if selection_count is None else selection_count
        if (
            self._pilot_remaining is not None
            and self._run.get("status") == "completed"
            and paths == self._selected
            and count == self._selection_count
        ):
            return
        if self._runner.busy:
            if self._runner.phase == "plan":
                self._runner.replace_when_idle(
                    lambda: self.open_selection(
                        paths,
                        settings,
                        audit_on_open=audit_on_open,
                        selection_count=selection_count,
                    )
                )
            return
        self._service = None
        self._selected = paths
        self._selection_count = count
        self.scope_kind.setCurrentIndex(0 if self._selection_count else 2)
        noun = "track" if self._selection_count == 1 else "tracks"
        self.selected_count.setText(f"{self._selection_count:,} {noun} selected in Library.")
        self.location.setCurrentIndex(self.location.findData(settings.conversion_location))
        if not self.scope_folder.text() and settings.default_library_location:
            self.scope_folder.setText(settings.default_library_location)
        self.by_album.setChecked(settings.conversion_export_by_album)
        self.cover_cap.setValue(settings.conversion_cover_max_dimension)
        self.pilot_first.setChecked(settings.tools_write_pilot_first)
        self._scope_total = 0
        self._preview = {}
        self._pilot_remaining = None
        self._show_step(0)
        if self._selection_count > MAX_EXPLICIT_SCOPE_TRACKS:
            self.status.setText(self._selection_limit_message())
        elif paths and audit_on_open:
            self._next()

    def _update_scope(self) -> None:
        scope = self.scope_kind.currentData()
        self._scope_form.setRowVisible(self.selected_count, scope == "paths")
        self._scope_form.setRowVisible(self.album, scope == "album")
        self._scope_form.setRowVisible(self.album_artist, scope == "album")
        self._scope_form.setRowVisible(self.scope_folder_row, scope == "folder")

    def _update_format(self) -> None:
        target = self.target.currentData()
        self._format_form.setRowVisible(self.preset, target == "mp3")
        self.quality.setMaximum({"flac": 8, "aac": 5}.get(target, 10))
        self.quality.setDecimals(0 if target == "flac" else 1)
        self.quality.setValue(-2)
        self._format_form.setRowVisible(self.quality, target in {"flac", "aac", "ogg_vorbis"})
        self._format_form.setRowVisible(self.bitrate, target in {"aac", "opus"})
        self._format_form.setRowVisible(self.rate, target != "legacy")
        self._format_form.setRowVisible(self.bits, target != "legacy")
        self._update_location()

    def _update_location(self) -> None:
        if not hasattr(self, "_location_form"):
            return
        location = self.location.currentData()
        legacy = self.target.currentData() == "legacy"
        self.location.setEnabled(not legacy)
        self._location_form.setRowVisible(
            self.output_row, not legacy and location in {"mirror_tree", "export_only"}
        )
        self._location_form.setRowVisible(self.by_album, not legacy and location == "export_only")
        self._location_form.setRowVisible(self.pilot_first, self._offers_pilot())

    def _offers_pilot(self) -> bool:
        return (
            self._scope_total > CONVERSION_PILOT_THRESHOLD
            and not self._scope.get("album")
            and self.target.currentData() != "legacy"
            and self.location.currentData() in CONVERSION_PILOT_LOCATIONS
        )

    def _scope_values(self) -> dict[str, Any]:
        scope = self.scope_kind.currentData()
        if scope == "paths" and self._selection_count > MAX_EXPLICIT_SCOPE_TRACKS:
            raise ValueError(self._selection_limit_message())
        suffixes = [part.strip() for part in self.extensions.text().split(",") if part.strip()]
        choices: dict[str, dict[str, Any]] = {
            "paths": {"paths": [str(path) for path in self._selected]},
            "album": {
                "album": self.album.text().strip(),
                "album_artist": self.album_artist.text().strip() or None,
            },
            "folder": {"folder": self.scope_folder.text().strip()},
            "library": {"library": True},
        }
        selected = choices[scope]
        if scope != "library" and not selected[scope]:
            raise ValueError("Choose the tracks, album or folder to convert.")
        return {**selected, "suffixes": suffixes}

    @staticmethod
    def _selection_limit_message() -> str:
        return f"Select at most {MAX_EXPLICIT_SCOPE_TRACKS:,} tracks or choose a different scope."

    def _request(self) -> dict[str, Any]:
        target = self.target.currentData()
        location = self.location.currentData()
        values: dict[str, Any] = {
            "scope": self._scope,
            "cover_max_dimension": self.cover_cap.value(),
        }
        if target == "legacy":
            return {**values, "legacy_wav_shn": True}
        values.update(
            target=target,
            location=location,
            sample_rate_cap_hz=self.rate.value() or None,
            sample_bits_cap=self.bits.currentData(),
        )
        if target == "mp3":
            values["mp3_preset"] = self.preset.currentData()
        if target in {"flac", "aac", "ogg_vorbis"} and self.quality.value() > -2:
            quality = self.quality.value()
            values["quality"] = int(quality) if quality.is_integer() else quality
        if target in {"aac", "opus"} and self.bitrate.value():
            values["bitrate_kbps"] = self.bitrate.value()
        if location in {"mirror_tree", "export_only"}:
            output = self.output.text().strip()
            if not output:
                raise ValueError("Choose an output folder.")
            values["output_root"] = output
            if location == "export_only":
                values["export_by_album"] = self.by_album.isChecked()
        return values

    def _next(self) -> None:
        if self._closed or self._runner.busy:
            return
        screen = self.pages.currentIndex()
        try:
            if screen == _SCOPE:
                self._scope = self._scope_values()
                scope = dict(self._scope)
                self._task(
                    "plan",
                    lambda service: service.invoke(
                        _PREFIX + "plan", {"request": {"scope": scope, "location": "beside"}}
                    ),
                )
            elif screen == _FORMAT:
                self._show_step(_LOCATION)
                self._update_location()
            elif screen == _LOCATION:
                request = self._request()
                if self._offers_pilot() and self.pilot_first.isChecked():
                    request["pilot_first"] = True
                self._preview = {}
                self._preview_request = request
                self._start_preview("preview", request)
            elif screen == _RUN and (remaining := self._remaining_request()) is not None:
                self._pilot_status = self.status.text()
                self._start_preview("remaining_preview", remaining)
        except ValueError as error:
            self.status.setText(str(error))

    def _start_preview(self, phase: str, request: dict[str, Any]) -> None:
        self._task(
            phase,
            lambda service: self._writable(service).invoke(
                _PREFIX + "preview", {"request": request}
            ),
        )

    def _remaining_request(self) -> dict[str, Any] | None:
        return self._pilot_remaining if self._run.get("status") == "completed" else None

    def _back(self) -> None:
        screen = self.pages.currentIndex()
        if self._runner.phase == "plan":
            self._runner.discard()
        if screen in {_SCOPE, _RUN}:
            self.back_requested.emit()
        elif screen == _PREVIEW and self._preview.get("is_remainder"):
            self._preview = {}
            self._show_step(_RUN)
            self.status.setText(self._pilot_status)
        else:
            self._preview = {}
            self._show_step(screen - 1)

    @staticmethod
    def _writable(service: ToolService) -> ToolService:
        if not isinstance(service, ToolServerService) and not service.derived_writes_allowed():
            raise ValueError("The Library writer must be ready to retain a conversion preview.")
        return service

    def _write(self) -> None:
        preview = self._preview
        confirmation = preview.get("confirmation_id")
        if not confirmation or self._runner.busy:
            return
        paused_run_id = ""
        if self._run.get("status") in _RESUMABLE and (self._run.get("controls") or {}).get(
            "resume", True
        ):
            # 0.8.61: Start asks first when the last conversion is paused.
            choice = run_start_choice(
                self, "Converting formats", self._run, unit="tracks", writes_files=True
            )
            if choice == "continue":
                self._show_step(_RUN)
                self._continue()
                return
            if choice != "start_over":
                return
            paused_run_id = str(self._run.get("run_id") or "")
        ready = [item for item in preview.get("items", ()) if item.get("status") == "ready"]
        is_remainder = bool(preview.get("is_remainder"))
        title = "Convert the pilot files?" if preview.get("pilot") else "Convert previewed files?"
        # The reviewed placement includes preset overrides to the location picker.
        location = preview.get("location")
        replace = location == "replace" or any(item.get("retire_source") for item in ready)
        one = len(ready) == 1
        if replace:
            effect = (
                "The original goes to the recovery folder."
                if one
                else "The originals go to the recovery folder."
            )
            undo = (
                "Undo brings it back and moves the new file to recovery."
                if one
                else "Undo brings them back and moves the new files to recovery."
            )
        else:
            effect = "The original stays" if one else "The originals stay"
            if location == "beside":
                effect += " beside the new file." if one else " beside the new files."
            else:
                effect += " where it is." if one else " where they are."
            undo = (
                "Undo moves the new file to recovery. The original stays in place."
                if one
                else "Undo moves the new files to recovery. The originals stay in place."
            )
        spec = WriteConfirmationSpec(
            title,
            f"Convert {plural(len(ready), 'track')} using the reviewed format. {effect}",
            tuple(
                ChangeRow(
                    Path(item["source"]).name,
                    "File" if replace else "New file",
                    item["source"] if replace else None,
                    item["target"],
                    tooltip=""
                    if replace
                    else f"Original: {item['source']}\nNew file: {item['target']}",
                )
                for item in ready[:20]
            )
            + playlist_removal_rows(preview),
            ("Keep a verified copy of the original.", "Decode and verify each converted file."),
            confirm_label="Convert files",
            reversibility=undo,
            **playlist_exception_dialog_fields(
                preview.get("playlist_problems", ()),
                warning_lines(preview),
                preview.get("playlist_notes", ()),
            ),
        )
        if (
            not self._confirm(self, spec)
            or self._closed
            or self._runner.busy
            or self._preview is not preview
        ):
            return
        self._preview = {}
        if not is_remainder:
            self._clear_run()
        self._left_out = int(preview.get("total", len(ready))) - len(ready)
        self._show_step(_RUN)

        def run(service: ToolService) -> dict[str, Any]:
            self._writable(service)
            if not isinstance(service, ToolServerService):
                service.operation_runs.background = True
            if paused_run_id:
                # Start over: the paused conversion's progress is discarded first.
                service.cancel_operation_run(paused_run_id)
            arguments = {"confirmation_id": confirmation}
            if exception_id := preview.get("playlist_exception_confirmation_id"):
                arguments["playlist_exception_confirmation_id"] = exception_id
            return service.submit_operation_run(_PREFIX + "execute", arguments, transport="desktop")

        self._task("remaining_run" if is_remainder else "run", run)

    def _clear_run(self) -> None:
        self._run = {}
        self._undo_ids = ()
        self.receipt_rows.replace(())

    def _task(self, phase: str, action: Callable[[ToolService], dict[str, Any]]) -> None:
        service, factory = self._service, self._factory

        def work(
            _progress: Any,
        ) -> tuple[ToolService, dict[str, Any], tuple[tuple[str, ...], ...]]:
            active = service or factory()
            result = action(active)
            rows: tuple[tuple[str, ...], ...] = ()
            if phase in {"preview", "remaining_preview"}:
                images = {
                    source: tuple(Path(move["target_path"]).name for move in group["moves"])
                    for group in result.get("album_copies", ())
                    for source in group["sources"]
                }
                rows = tuple(
                    _preview_row(item, images.get(item["source"], ()))
                    for item in result.get("items", ())
                )
            elif phase in {"run", "remaining_run"}:
                rows = tuple(
                    _receipt_row(item) for item in (result.get("result") or {}).get("items", ())
                )
            return active, result, rows

        self._runner.start(phase, work)

    @Slot(str, object)
    def _finished(self, phase: str, outcome: object) -> None:
        if self._closed or not isinstance(outcome, tuple):
            return
        self._service, result, rows = outcome
        if phase == "plan":
            self._scope_total = result["total"]
            self._show_step(_FORMAT)
            self.status.setText(f"{plural(result['total'], 'track')} in this scope.")
        elif phase in {"preview", "remaining_preview"}:
            pilot = result.get("pilot") or {}
            pending = pilot.get("remaining_paths", [])
            if phase == "preview":
                self._pilot_remaining = (
                    {**self._preview_request, "scope": {"paths": pending}, "pilot_first": False}
                    if pending
                    else None
                )
            self._preview = {**result, "is_remainder": phase == "remaining_preview"}
            self.preview_rows.replace(rows)
            if rows:
                self.preview_table.selectRow(0)
            self._show_step(_PREVIEW)
            pilot_note = ""
            if pending:
                pilot_note = f" Preview the remaining {plural(len(pending), 'track')} separately."
                if unchanged := pilot.get("unchanged_count"):
                    pilot_note += _same_extension_note(unchanged)
            elif phase == "preview" and self._preview_request.get("pilot_first"):
                pilot_note = f" A pilot needs more than {CONVERSION_PILOT_THRESHOLD:,} candidates."
            self.status.setText(
                f"{result['ready_count']:,} ready out of {plural(result['total'], 'track')}."
                + _same_extension_note(result.get("same_extension_count", 0))
                + pilot_note
            )
        elif phase == "undo":
            self.status.setText(result["message"])
            if result.get("state") == "UNDONE":
                row = result["undo_row"]
                self._undo_ids = tuple(
                    None if i == row else value for i, value in enumerate(self._undo_ids)
                )
                self.wrote.emit()
        else:
            if phase == "remaining_run":
                self._pilot_remaining = None
                self._clear_run()
            was_active = not self._run or self._run.get("status") in _ACTIVE
            self._run = result
            state = result.get("status")
            progress = result.get("progress", {})
            self.progress.setValue(round(float(progress.get("percent") or 0)))
            # 0.8.61: "X of Y tracks done · N%" and the time left ("Estimating…" at first).
            time_left = ""
            if state == "running":
                seconds = progress.get("eta_seconds")
                time_left = run_line(
                    progress.get("done"), progress.get("total"), unit="tracks", eta_seconds=seconds
                )
                if not time_left and isinstance(seconds, int | float):
                    time_left = time_left_text(float(seconds))
            note = _RUN_TEXT.get(state, "Conversion")
            self.status.setText(f"{note} · {time_left}" if time_left else note)
            if state in _ACTIVE:
                self._timer.start()
            else:
                self._timer.stop()
                self.receipt_rows.replace(rows)
                output = result.get("result") or {}
                self._undo_ids = tuple(
                    item["id"] if item["state"] == "COMMITTED" else None
                    for item in output.get("items", ())
                )
                if rows:
                    written = sum(operation is not None for operation in self._undo_ids)
                    remaining = max(0, int(output.get("total", len(rows))) - len(rows))
                    left_out = len(rows) - written + self._left_out
                    self.status.setText(
                        f"{note} · {written:,} converted · {left_out:,} left out"
                        + (f" · {remaining:,} still to convert" if remaining else "")
                    )
                    self.receipts.selectRow(0)
                if was_active and rows:
                    self.wrote.emit()
            if result.get("error"):
                self.status.setText(
                    str(result["error"].get("message", "The conversion run failed."))
                )
        self._update()

    @Slot(str, object)
    def _failed(self, phase: str, error: object) -> None:
        del phase
        self.status.setText(str(error))
        self._update()

    def _change_run(self, action: Callable[[ToolService, str], dict[str, Any]]) -> None:
        run_id = self._run.get("run_id")
        if isinstance(run_id, str) and not self._runner.busy:
            self._task("run", lambda service: action(service, run_id))

    def _poll(self) -> None:
        self._change_run(lambda service, run_id: service.get_operation_run(run_id))

    def _pause(self) -> None:
        self._change_run(lambda service, run_id: service.pause_operation_run(run_id))

    def _cancel(self) -> None:
        """0.8.61: Cancel asks first, then discards the run's progress (converted files stay,
        with their Undo)."""

        if confirm_run_cancel(
            self, "Converting formats", self._run, unit="tracks", writes_files=True
        ):
            self._send_cancel()

    def _send_cancel(self) -> None:
        self._change_run(lambda service, run_id: service.cancel_operation_run(run_id))

    def _continue(self) -> None:
        self._change_run(
            lambda service, run_id: self._writable(service).resume_operation_run(run_id)
        )

    def _undo(self) -> None:
        row = self.receipts.currentIndex().row()
        if (
            self._runner.busy
            or not 0 <= row < len(self._undo_ids)
            or (operation := self._undo_ids[row]) is None
        ):
            return
        receipts = self._undo_ids
        confirmed = self._confirm(
            self,
            WriteConfirmationSpec(
                "Undo conversion?",
                "Move the converted file and its copied companions to managed recovery.",
                (),
                ("Restore the exact original if the run replaced it.",),
                reversibility="Unchanged files are required before Undo can finish.",
            ),
        )
        if confirmed and not self._closed and not self._runner.busy and self._undo_ids is receipts:
            self._task(
                "undo",
                lambda service: (
                    self._writable(service).invoke(_PREFIX + "undo", {"operation_id": operation})
                    | {"undo_row": row}
                ),
            )

    def _show_step(self, screen: int) -> None:
        self.pages.setCurrentIndex(screen)
        self.status.setText(
            (
                "Choose tracks, an album, a folder tree or a Library filter.",
                "Choose a target format and quality.",
                "Choose where the converted files will go.",
                "",
                "Starting the confirmed conversion…",
            )[screen]
        )
        self._update()

    def _update(self, *_args: object) -> None:
        screen, busy = self.pages.currentIndex(), self._runner.busy
        state = self._run.get("status")
        if self._runner.phase in {"preview", "remaining_preview"}:
            step = STEP_PREVIEW
        elif screen == _RUN:
            step = (
                STEP_UNDO
                if state not in _ACTIVE | _RESUMABLE and any(self._undo_ids)
                else STEP_APPLY
            )
        elif screen == _PREVIEW:
            step = STEP_PREVIEW
        else:
            step = STEP_AUDIT if screen == _SCOPE else STEP_REVIEW
        if self.steps.current != step:
            self.steps.set_current(step)
        self.back_button.setEnabled(not busy or self._runner.phase == "plan")
        remaining_request = self._remaining_request() if screen == _RUN else None
        self.next_button.setVisible(screen < _PREVIEW or remaining_request is not None)
        self.next_button.setEnabled(not busy)
        if screen < _PREVIEW:
            self.next_button.setText(("Audit", "Choose location", "Preview")[screen])
        elif remaining_request is not None:
            remaining = len(remaining_request["scope"]["paths"])
            self.next_button.setText(f"Preview remaining {plural(remaining, 'track')}")
        self.next_button.setAccessibleName(self.next_button.text())
        self.pilot_first.setEnabled(not busy)
        self.write_button.setVisible(screen == _PREVIEW)
        self.write_button.setEnabled(not busy and bool(self._preview.get("confirmation_id")))
        controls = self._run.get("controls") or {}
        control = self._run.get("control")
        active = state in {"running", "queued"}
        self.pause_button.setEnabled(not busy and not control and controls.get("pause", active))
        self.cancel_button.setEnabled(
            not busy and control != "cancel" and controls.get("cancel", active or state == "paused")
        )
        self.continue_button.setEnabled(not busy and controls.get("resume", state in _RESUMABLE))
        row = self.receipts.currentIndex().row()
        self.undo_button.setVisible(step == STEP_UNDO)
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
        self._runner.discard()


def _same_extension_note(count: int) -> str:
    if not count:
        return ""
    verb = "has" if count == 1 else "have"
    return f" {count:,} already {verb} this extension."


def _preview_row(item: dict[str, Any], images: tuple[str, ...]) -> tuple[str, ...]:
    audio = item.get("audio") or {}
    notes = [
        item.get("reason"),
        item.get("verification"),
        item.get("notice"),
        audio.get("warning"),
        audio.get("playback_note"),
        item.get("loudness"),
        item.get("tag_note"),
    ]
    if sidecars := item.get("sidecars"):
        notes.append("Leaves these files in place: " + ", ".join(sidecars))
    missing = item.get("unmapped_fields", ())
    if missing:
        notes.append("Fields left out: " + ", ".join(missing))
    notes.extend(f"Copies {name}" for name in images)
    if copies := item.get("lyrics_copies"):
        notes.extend(f"Copies {Path(copy['target_path']).name}" for copy in copies)
    return item["source"], item.get("target") or "", " ".join(note for note in notes if note)


def _receipt_row(item: dict[str, Any]) -> tuple[str, ...]:
    return item["scope"], _STATE_TEXT.get(item["state"], "Check conversion"), item["message"]
