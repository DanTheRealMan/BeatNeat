"""One album's proposals, individual exceptions and confirmed Album Apply."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.job_progress import time_left_text
from beatneat.application.metadata_mutation import checked_source_status
from beatneat.application.move_warnings import warning_lines
from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.audio.media import inspect_media
from beatneat.ui import review_messages as words
from beatneat.ui.classical_credits import credit_details, credit_summary, has_credits
from beatneat.ui.conductor import conductor_details, conductor_summary
from beatneat.ui.disc_titles import disc_title_details, disc_title_summary
from beatneat.ui.job_choices import confirm_run_cancel
from beatneat.ui.join_status import display_status
from beatneat.ui.playlist_file_confirmation import playlist_exception_dialog_fields
from beatneat.ui.review_album_presentation import (
    FIELD_TITLES,
    AlbumCovers,
    AlbumStateDelegate,
    album_field_title,
    album_reason_item,
    album_state_item,
    proposal_cell,
    read_album_covers,
)
from beatneat.ui.review_items import (
    apply_change_rows,
    folder_rest_rows,
    other_files_text,
    sort_name_details,
    sort_name_summary,
    tag_backup_warnings,
    track_label,
)
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.song_artists import song_artist_details, song_artist_summary
from beatneat.ui.table_widgets import PersistentTableBehavior, remember_table_layout
from beatneat.ui.window_text import format_bytes
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

type _Document = dict[str, Any]
type _Blocker = Callable[[tuple[Path, ...]], str | None]

_APPLY = "review.album.apply.execute"
_ACTIVE = frozenset({"queued", "running"})
_TABLE_WIDTHS = {
    "artist": 112,
    "album_artist": 112,
    "track": 59,
    "disc": 50,
    "date": 123,
    "genre": 105,
    "composer": 125,
    "producer": 125,
    "publisher": 125,
}
_VISIBLE_ROWS = 8


class ReviewAlbumDialog(QDialog):
    """Use a frozen album view for approval and a separate exact preview for media writes."""

    approved = Signal(object)
    applied = Signal(object)
    open_track = Signal(object)

    def __init__(
        self,
        path: Path,
        service_factory: Callable[[], AutomationService],
        *,
        approve_blocker: _Blocker,
        write_blocker: _Blocker,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        read_covers: Callable[[AutomationService, Path, list[_Document]], AlbumCovers] = (
            read_album_covers
        ),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("reviewAlbumDialog")
        self.setWindowTitle(words.QUEUE_ALBUM_WINDOW())
        self.resize(1140, 740)
        self._path = path
        self._layout_factory = (
            getattr(parent.window(), "_session_factory", None) if parent else None
        )
        self._album_layout: PersistentTableBehavior | None = None
        self._album_columns: tuple[str, ...] = ()
        self._service_factory = service_factory
        self._service: AutomationService | None = None
        self._approve_blocker = approve_blocker
        self._write_blocker = write_blocker
        self._confirm = confirm
        self._read_covers = read_covers
        self._covers = AlbumCovers()
        self._state_delegate = AlbumStateDelegate(self)
        self._album: _Document = {}
        self._run: _Document = {}
        self._declined_or_failed = False
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._update_controls)
        self._timer = QTimer(self, interval=500)
        self._timer.timeout.connect(lambda: self._run_action("get"))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(16)
        _, self.current_cover = self._cover_tile(header, words.QUEUE_ALBUM_CURRENT_COVER())
        self._proposed_tile, self.proposed_cover = self._cover_tile(
            header, words.FOLDER_ART_PROPOSED()
        )
        self._proposed_tile.hide()
        header_copy = QVBoxLayout()
        header_copy.setSpacing(5)
        self.heading = self._label(words.QUEUE_ALBUM_PROPOSALS())
        self.heading.setProperty("typeStyle", "title")
        header_copy.addWidget(self.heading)
        folder_row = QHBoxLayout()
        self.folder = self._label("")
        self.folder.setProperty("typeStyle", "caption")
        folder_row.addWidget(self.folder)
        self.open_folder_button = self._button(
            folder_row, words.QUEUE_OPEN_FOLDER(), self._open_folder
        )
        self.copy_folder_button = self._button(
            folder_row, words.QUEUE_COPY_PATH(), self._copy_folder
        )
        self.copy_folder_button.setAccessibleName(words.QUEUE_ALBUM_COPY_PATH())
        folder_row.addStretch()
        header_copy.addLayout(folder_row)
        self.summary = self._label(words.QUEUE_ALBUM_LOADING())
        self.summary.setAccessibleName(words.QUEUE_ALBUM_SUMMARY())
        header_copy.addWidget(self.summary)
        header.addLayout(header_copy, 1)
        layout.addLayout(header)

        self.table = self._table(words.QUEUE_ALBUM_TRACKS(), 32)
        self.table.setObjectName("reviewAlbumProposals")
        self.table.itemSelectionChanged.connect(self._update_selected)
        self.table.cellDoubleClicked.connect(lambda _row, _column: self._open_track())
        self.table.setFixedHeight(72)
        layout.addWidget(self.table)

        self.details = QFrame(self)
        self.details.setProperty("albumReviewDetails", True)
        details_layout = QVBoxLayout(self.details)
        details_layout.setContentsMargins(16, 12, 16, 12)
        details_layout.setSpacing(8)
        self.selected_heading = self._label(words.TOOL_NFO_TRACK())
        self.selected_heading.setProperty("typeStyle", "heading")
        details_layout.addWidget(self.selected_heading)
        detail_body = QHBoxLayout()
        detail_body.setSpacing(20)
        self.comparison = self._table(words.QUEUE_ALBUM_FIELDS(), 24)
        self.comparison.setObjectName("reviewAlbumFields")
        self.comparison.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.comparison.setColumnCount(3)
        self.comparison.setHorizontalHeaderLabels(
            [words.FIELD(), words.AUDIO_GAIN_CURRENT(), words.PROPOSED()]
        )
        comparison_header = self.comparison.horizontalHeader()
        comparison_header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        comparison_header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        detail_body.addWidget(self.comparison, 3)
        notes = QVBoxLayout()
        evidence_title = self._label(words.WHY())
        evidence_title.setProperty("typeStyle", "label")
        notes.addWidget(evidence_title)
        self.evidence = self._label("")
        self.evidence.setAccessibleName(words.QUEUE_ALBUM_EVIDENCE())
        self.evidence.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        notes.addWidget(self.evidence)
        self.detail = self._label("")
        self.detail.setAccessibleName(words.QUEUE_ALBUM_NOTES())
        notes.addWidget(self.detail)
        notes.addStretch()
        detail_body.addLayout(notes, 2)
        details_layout.addLayout(detail_body, 1)
        self.details.setMaximumHeight(355)
        layout.addWidget(self.details, 1)
        layout.addStretch(0)
        self.status = self._label("")
        self.status.setAccessibleName(words.QUEUE_ALBUM_STATUS())
        self.status.hide()
        layout.addWidget(self.status)
        self.progress = QProgressBar(self)
        self.progress.setAccessibleName(words.QUEUE_ALBUM_PERCENT())
        self.progress.hide()
        layout.addWidget(self.progress)

        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.track_button = self._button(actions, words.QUEUE_REVIEW_TRACK(), self._open_track)
        self.refresh_button = self._button(actions, words.HOME_REFRESH(), self._load)
        self.pause_button = self._button(
            actions, words.LIBRARY_PAUSE(), lambda: self._run_action("pause")
        )
        self.continue_button = self._button(actions, words.LIBRARY_RESUME(), self._preview)
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the run for Continue.
        self.cancel_button = self._button(actions, words.LIBRARY_CANCEL(), self._cancel)
        self.cancel_button.setObjectName("albumApplyCancelButton")
        self.cancel_button.setAccessibleName(words.QUEUE_ALBUM_CANCEL())
        actions.addStretch(1)
        self.approve_button = self._button(actions, words.QUEUE_AGREEING_TRACKS(), self._approve)
        self.preview_button = self._button(actions, words.QUEUE_PREVIEW_ALBUM(), self._preview)
        for button in (self.approve_button, self.preview_button, self.continue_button):
            button.setProperty("kind", "primary")
        self.close_button = self._button(actions, words.CLOSE(), self.reject)
        self._load()

    def _table(self, name: str, row_height: int) -> QTableWidget:
        table = QTableWidget(self)
        table.setAccessibleName(name)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(row_height)
        return table

    def _cover_tile(self, header: QHBoxLayout, name: str) -> tuple[QWidget, QLabel]:
        tile = QWidget(self)
        stack = QVBoxLayout(tile)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(4)
        picture = self._label(words.LIBRARY_NO_COVER())
        picture.setAccessibleName(name)
        picture.setProperty("albumReviewCover", True)
        picture.setFixedSize(92, 92)
        picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        stack.addWidget(picture)
        caption = self._label(name)
        caption.setProperty("typeStyle", "caption")
        caption.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        stack.addWidget(caption)
        header.addWidget(tile, alignment=Qt.AlignmentFlag.AlignTop)
        return tile, picture

    def _open_folder(self) -> None:
        if (folder := self._album.get("folder")) and not QDesktopServices.openUrl(
            QUrl.fromLocalFile(folder)
        ):
            self._set_status("The album folder could not be opened.")

    def _copy_folder(self) -> None:
        if folder := self._album.get("folder"):
            QApplication.clipboard().setText(folder)
            self._set_status("Album folder path copied.")

    def _set_status(self, message: str) -> None:
        self.status.setText(display_status(message))
        self.status.setVisible(bool(message))

    def _label(self, text: str) -> QLabel:
        label = QLabel(text, self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    def _button(self, row: QHBoxLayout, title: str, action: Callable[[], None]) -> QPushButton:
        button = QPushButton(title, self, autoDefault=False)
        button.setMinimumHeight(24)
        button.clicked.connect(action)
        row.addWidget(button)
        return button

    def _invoke(self, phase: str, operation: str, arguments: _Document) -> None:
        saved_service, factory = self._service, self._service_factory
        read_covers, path = self._read_covers, self._path

        def work(_progress: Progress) -> tuple[AutomationService, object]:
            service = saved_service or factory()
            service.operation_runs.background = True
            result = service.invoke(operation, arguments)
            if phase == "inspect":
                return service, (result, read_covers(service, path, result["tracks"]))
            if phase == "preview":
                return service, (result, _confirmation(result))
            return service, result

        self._runner.start(phase, work)

    def _load(self) -> None:
        self._album = {}
        self._declined_or_failed = False
        self.table.setRowCount(0)
        self._set_status("Reading album proposals.")
        self._invoke("inspect", "review.album.inspect", {"path": str(self._path)})

    def _arguments(self) -> _Document:
        return {"path": str(self._path), "review_id": self._album["review_id"]}

    def _group_paths(self) -> tuple[Path, ...]:
        return tuple(
            Path(row["path"])
            for row in self._album.get("tracks", ())
            if row["state"] in {"ready", "approved"}
        )

    def _approve(self) -> None:
        if reason := self._approve_blocker(self._group_paths()):
            self._set_status(reason)
            return
        self._set_status("Recording the album decisions.")
        self._invoke("approve", "review.album.approve", self._arguments())

    def _preview(self) -> None:
        if reason := self._write_blocker(self._group_paths()):
            self._set_status(reason)
            return
        self._set_status("Checking the exact tag changes, paths and backup space.")
        self._invoke("preview", "review.album.apply.preview", self._arguments())

    def _run_action(self, action: str) -> None:
        if not self._runner.busy and "run_id" in self._run:
            self._invoke("run", f"operations.runs.{action}", {"run_id": self._run["run_id"]})

    def _cancel(self) -> None:
        """0.8.61: Cancel asks first, then discards the run (what was written stays, with its
        Undo)."""

        if confirm_run_cancel(self, "Album Apply", self._run, unit="tracks", writes_files=True):
            self._run_action("cancel")

    @Slot(str, object)
    def _finished(self, phase: str, outcome: object) -> None:
        self._service, value = cast("tuple[AutomationService, Any]", outcome)
        if phase in {"inspect", "approve"}:
            if phase == "inspect":
                self._album, self._covers = value
            else:
                self._album = value
            self._declined_or_failed = False
            self._show_album()
            if phase == "approve":
                self._set_status(
                    "Decisions recorded. Preview album apply to review the exact write."
                )
                self.approved.emit(self._group_paths())
            else:
                self._set_status("")
        elif phase == "preview":
            result, confirmation = value
            if not self._confirm(self, confirmation):
                self._set_status("Album Apply cancelled.")
            elif reason := self._write_blocker(self._group_paths()):
                self._set_status(reason)
            else:
                arguments = {
                    **self._arguments(),
                    "confirmation_id": result["confirmation_id"],
                    "source_removal_confirmation_id": result["source_removal_confirmation_id"],
                }
                if exception_confirmation := result.get("playlist_exception_confirmation_id"):
                    arguments["playlist_exception_confirmation_id"] = exception_confirmation
                if self._run.get("status") in {"paused", "stopped", "interrupted"}:
                    self._invoke(
                        "run",
                        "operations.runs.resume",
                        {"run_id": self._run["run_id"], "arguments": arguments},
                    )
                else:
                    self._invoke(
                        "run",
                        "operations.runs.submit",
                        {"operation": _APPLY, "arguments": arguments},
                    )
        else:
            self._show_run(value)
        self._update_controls()

    def _show_album(self) -> None:
        title = self._album["album"]
        artist = self._album.get("album_artist")
        self.heading.setText(f"{title} · {artist}" if artist else title)
        folder = Path(self._album["folder"])
        self.folder.setText(folder.name or str(folder))
        self.folder.setToolTip(str(folder))
        self._show_covers()

        tracks = self._album["tracks"]
        counts = Counter(row["state"] for row in tracks)
        self.summary.setText(
            words.QUEUE_ALBUM_COUNTS(
                n=len(tracks),
                ready=str(counts["ready"]),
                approved=str(counts["approved"]),
                separate=str(counts["separate"]),
            )
        )
        proposed = {
            field["name"]
            for row in tracks
            for field in row["fields"]
            if field["proposed"] is not None
        }
        fields = [name for name in FIELD_TITLES if name in proposed or name == "title"]
        state_column = len(fields) + 1
        reason_column = state_column + 1
        columns = ("position", *fields, "state", "reason")
        if columns != self._album_columns and self._album_layout is not None:
            self._album_layout.release()
            self._album_layout = None
        self._album_columns = columns
        self.table.blockSignals(True)
        try:
            self.table.setColumnCount(reason_column + 1)
            self.table.setHorizontalHeaderLabels(
                [
                    words.RECIPE_EDITOR_POSITION(),
                    *(album_field_title(name) for name in fields),
                    words.LIBRARY_STATE(),
                    words.AUDIO_TRIM_REASON(),
                ]
            )
            self.table.setItemDelegateForColumn(state_column, self._state_delegate)
            for column in range(reason_column + 1):
                if column != state_column:
                    self.table.setItemDelegateForColumn(column, self.table.itemDelegate())
            self.table.setRowCount(len(tracks))
            for index, row in enumerate(tracks):
                self._show_album_row(index, row, fields, state_column)
            self._size_table(fields, state_column, len(tracks))
            if tracks:
                initial = next(
                    (index for index, row in enumerate(tracks) if Path(row["path"]) == self._path),
                    0,
                )
                self.table.selectRow(initial)
        finally:
            self.table.blockSignals(False)
        self._update_selected()

    def _show_album_row(
        self, index: int, row: _Document, fields: list[str], state_column: int
    ) -> None:
        position = f"{row['disc'] or 1}.{row['track']}" if row["track"] else "—"
        position_item = QTableWidgetItem(position)
        position_item.setToolTip(row["path"])
        self.table.setItem(index, 0, position_item)
        values = {field["name"]: field for field in row["fields"]}
        for column, name in enumerate(fields, start=1):
            field = values.get(name, {})
            current = field.get("current")
            if name == "title" and not current:
                current = Path(row["path"]).name
            self.table.setItem(
                index, column, proposal_cell(self.table, current, field.get("proposed"))
            )
        self.table.setItem(index, state_column, album_state_item(row))
        self.table.setItem(index, state_column + 1, album_reason_item(row["reasons"]))

    def _size_table(self, fields: list[str], state_column: int, rows: int) -> None:
        header = self.table.horizontalHeader()
        if self._album_layout is None:
            for logical in range(header.count()):
                header.moveSection(header.visualIndex(logical), logical)
            header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
            header.setMinimumSectionSize(50)
            self.table.setColumnWidth(0, 64)
            for index, name in enumerate(fields, start=1):
                if name in {"title", "album"}:
                    header.setSectionResizeMode(index, QHeaderView.ResizeMode.Stretch)
                else:
                    self.table.setColumnWidth(index, _TABLE_WIDTHS[name])
            self.table.setColumnWidth(state_column, 165)
            self.table.setColumnWidth(state_column + 1, 175)
            self._album_layout = remember_table_layout(
                self.table,
                self._layout_factory,
                "review-album-group",
                column_ids=self._album_columns,
            )
        header_height = header.sizeHint().height()
        row_height = self.table.verticalHeader().defaultSectionSize()
        scrollbar_height = (
            self.table.horizontalScrollBar().sizeHint().height()
            if header.length() > self.table.viewport().width()
            else 0
        )
        self.table.setFixedHeight(
            header_height + min(rows, _VISIBLE_ROWS) * row_height + scrollbar_height + 2
        )

    def _show_covers(self) -> None:
        self._proposed_tile.setVisible(self._covers.has_proposal)
        previews = (
            (self.current_cover, self._covers.current, words.LIBRARY_NO_COVER()),
            (self.proposed_cover, self._covers.proposed, words.NO_PREVIEW()),
        )
        for label, image, fallback in previews:
            if image is None:
                label.setText(fallback)
            else:
                label.setPixmap(
                    QPixmap.fromImage(image).scaled(
                        label.size(),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
        self.proposed_cover.setToolTip(words.QUEUE_ALBUM_COVER_TIP())

    @Slot()
    def _update_selected(self) -> None:
        row = self._selected_track()
        if row is None:
            self.selected_heading.setText(words.TOOL_NFO_TRACK())
            self.comparison.setRowCount(0)
            self.evidence.clear()
            self.detail.clear()
        else:
            self.selected_heading.setText(row["current_title"] or Path(row["path"]).name)
            fields = [
                field
                for field in row["fields"]
                if field["current"] is not None or field["proposed"] is not None
            ]
            self.comparison.setRowCount(len(fields))
            for index, field in enumerate(fields):
                label = album_field_title(field["name"])
                current, proposed = field["current"], field["proposed"]
                self.comparison.setItem(index, 0, QTableWidgetItem(label))
                current_item = QTableWidgetItem(current or "—")
                current_item.setToolTip(current or "")
                self.comparison.setItem(index, 1, current_item)
                self.comparison.setItem(
                    index, 2, proposal_cell(self.comparison, current, proposed, show_current=False)
                )
            proposal = row["proposal"] or {}
            self.evidence.setText(proposal.get("reason") or words.QUEUE_ALBUM_NO_PROPOSAL())
            self.detail.setText("\n".join(row["reasons"]))
        self._update_controls()

    def _selected_track(self) -> _Document | None:
        index = self.table.currentRow()
        rows = self._album.get("tracks", ())
        return rows[index] if 0 <= index < len(rows) else None

    def _open_track(self) -> None:
        row = self._selected_track()
        if row is not None and row["proposal"] and self.close_button.isEnabled():
            self.open_track.emit(Path(row["path"]))
            self.accept()

    def _show_run(self, run: _Document) -> None:
        self._run = run
        state = run.get("status")
        active = state in _ACTIVE
        if active:
            self._timer.start()
        else:
            self._timer.stop()
        progress = run.get("progress") or {}
        self.progress.setVisible(active)
        self.progress.setValue(round(progress.get("percent") or 0))
        remaining = progress.get("eta_seconds")
        if active:
            self._set_status(
                "Applying the album. The current album finishes as one transaction."
                if not isinstance(remaining, int | float)
                else f"Applying the album. {time_left_text(float(remaining), clock=False)}."
            )
        elif state == "completed" and (result := run.get("result", {})).get("operation_id"):
            paths = tuple(Path(member["target_path"]) for member in result["member_receipts"])
            self.applied.emit(tuple(dict.fromkeys((*self._group_paths(), *paths))))
            self.accept()
        else:
            self._declined_or_failed = True
            error = (run.get("error") or {}).get("message")
            if state == "cancelled":
                words = (
                    "Album Apply cancelled. Nothing more was written; anything already written "
                    "stays, with its Undo."
                )
            else:
                words = "Album Apply paused. Continue with a fresh preview."
            self._set_status(error or words)

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        if phase in {"preview", "run"}:
            self._declined_or_failed = True
        self._set_status(message)
        self._update_controls()

    @Slot()
    def _update_controls(self) -> None:
        active = self._run.get("status") in _ACTIVE
        available = not self._runner.busy and not active
        counts = Counter(row["state"] for row in self._album.get("tracks", ()))
        has_group = counts["ready"] + counts["approved"] >= 2
        close = self.close_button
        close.setEnabled(available)
        self.refresh_button.setEnabled(available)
        self.open_folder_button.setEnabled(bool(self._album))
        self.copy_folder_button.setEnabled(bool(self._album))
        row = self._selected_track()
        self.track_button.setEnabled(available and row is not None and bool(row["proposal"]))
        self.approve_button.setText(
            words.QUEUE_AGREEING_TRACKS() if counts["ready"] else words.QUEUE_REFRESH_APPROVALS()
        )
        self.approve_button.setEnabled(
            available and has_group and (counts["ready"] > 0 or self._declined_or_failed)
        )
        controls = self._run.get("controls") or {}
        self.pause_button.setVisible(active)
        continuing = bool(controls.get("resume"))
        self.cancel_button.setVisible(active or continuing)
        self.pause_button.setEnabled(not self._runner.busy and bool(controls.get("pause")))
        self.cancel_button.setEnabled(not self._runner.busy and bool(controls.get("cancel")))
        can_preview = available and has_group and not counts["ready"]
        self.continue_button.setVisible(continuing)
        self.continue_button.setEnabled(can_preview)
        self.preview_button.setVisible(not continuing)
        self.preview_button.setEnabled(can_preview)

    def reject(self) -> None:
        if self.close_button.isEnabled():
            self._timer.stop()
            if self._service is not None:
                self._service.operation_runs.stop()
            super().reject()


def _confirmation(result: _Document) -> WriteConfirmationSpec:
    rows: list[ChangeRow] = []
    manifests = []
    for member in result["plan"]["members"]:
        manifest = deserialize_mutation_manifest(
            json.dumps(
                member["manifest"], ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
        )
        manifests.append(manifest)
        path = manifest.source.path
        status = checked_source_status(path)
        if (status.st_size, status.st_mtime_ns) != (
            manifest.source.size_bytes,
            manifest.source.modified_time_ns,
        ):
            raise ValueError(f"{path.name} changed during the preview. Refresh Album mode.")
        before = inspect_media(path).metadata
        if before is None:
            raise ValueError(f"{path.name} could not be read. Review it individually.")
        rows.extend(
            apply_change_rows(
                track_label(before.title, "; ".join(before.artists), path),
                before,
                manifest,
                place=Path(place) if (place := member.get("moves_after_navidrome")) else None,
            )
        )
    rows.extend(folder_rest_rows(result.get("moving_along") or ()))
    count = len(result["plan"]["members"])
    capacity = result["recovery_capacity"]
    retained = result.get("backup_retained") is True
    warnings = tag_backup_warnings(
        manifests,
        retained,
        show_backup_size=any(
            m.managed_values.song_artists or m.managed_values.conductor or has_credits(m)
            for m in manifests
        ),
    )
    problems = (
        *warnings,
        *(f"{Path(row['path']).name}: {row['reason']}" for row in result["path_change_holds"]),
        *(f"A file already uses {name}." for name in result["skipped_occupied_destinations"]),
        *(folder["message"] for folder in result.get("staying_files") or ()),
        *(result.get("folder_image_notes") or ()),
        *((capacity["message"],) if capacity["low_disk_warning"] else ()),
        *warning_lines(result),
        *((result["navidrome_note"],) if result.get("navidrome_note") else ()),
    )
    return WriteConfirmationSpec(
        title=f"Apply album changes to {count} tracks",
        summary=f"Verified backups for this album need {format_bytes(capacity['planned_bytes'])}."
        + disc_title_summary(manifests)
        + sort_name_summary(manifests)
        + song_artist_summary(manifests)
        + conductor_summary(manifests)
        + credit_summary(manifests),
        rows=tuple(rows),
        other_files=other_files_text(
            result.get("moving_along") or (), result.get("staying_files") or ()
        ),
        **playlist_exception_dialog_fields(
            result.get("playlist_problems", ()), problems, result.get("playlist_notes", ())
        ),
        steps=(
            *disc_title_details(manifests),
            *sort_name_details(manifests),
            *song_artist_details(manifests),
            *conductor_details(manifests),
            *credit_details(manifests),
            "Verify each source and destination.",
            "Back up, stage and verify each write. A failure restores completed tracks "
            "or keeps their recovery evidence.",
        ),
        reversibility=(
            warnings[0]
            if warnings
            else "History has one Undo for the album while its verified backups are kept."
        ),
        confirm_label="Apply album",
    )
