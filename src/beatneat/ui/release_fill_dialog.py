"""One Library preview for the optional release fields on finished songs."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import QElapsedTimer, QSignalBlocker, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.job_progress import run_line
from beatneat.application.recovery_limit import format_bytes
from beatneat.application.release_fill import (
    ALBUM_CHANGED,
    DISC_CHANGED,
    NEEDS_RESEARCH,
    TRACK_CHANGED,
    UNSUPPORTED,
)
from beatneat.automation.release_fill import PREVIEW
from beatneat.automation.tag_editor_batches import TAG_BATCH_APPLY, TAG_BATCH_ITEMS
from beatneat.ui import review_messages as words
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.page_controls import PageControls
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.song_artists import (
    artist_list,
    artist_reason,
    fill_artist_note,
    recorded_artist_plan,
    song_artist_note,
)
from beatneat.ui.tag_editor_dialog import _PageRows
from beatneat.ui.tool_server_service import ToolServerService
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.ui.tool_server_service import ToolService


type Document = dict[str, Any]
_TRACKS, _WHOLE = "tracks", "whole_library"
_CHANGES, _LEFT_OUT, _UNCHANGED = "changes", "left_out", "unchanged"


def _can_continue(run: Document) -> bool:
    status = run.get("status")
    return status in {"paused", "interrupted"} and (
        (run.get("controls") or {}).get("resume", status == "paused") is True
    )


def _fields(*, artists: bool = True) -> dict[str, str]:
    return {
        "disc_title": words.FIELD_WRITTEN_DISC_TITLE(),
        "artist_sort": words.FIELD_ARTIST_SORT(),
        "album_artist_sort": words.FIELD_ALBUM_ARTIST_SORT(),
        **({"song_artists": words.FIELD_SONG_ARTISTS()} if artists else {}),
    }


def _after(change: Document) -> str:
    values = change["after"]
    return artist_list(values) if change["field"] == "song_artists" else str(values[0])


def _artist_detail(item: Document) -> str:
    plan = recorded_artist_plan(item.get("song_artists"))
    if plan:
        return song_artist_note(plan)
    return next(
        (_after(row) for row in item.get("changes", ()) if row["field"] == "song_artists"), ""
    )


def _notes(item: Document) -> str:
    labels = _fields()
    translations = {
        NEEDS_RESEARCH: words.FILL_RESEARCH(),
        UNSUPPORTED: words.FILL_UNSUPPORTED(),
        ALBUM_CHANGED: words.FILL_ALBUM_CHANGED(),
        TRACK_CHANGED: words.FILL_TRACK_CHANGED(),
        DISC_CHANGED: words.FILL_DISC_CHANGED(),
    }
    notes = []
    for key, note in item.get("notes", {}).items():
        reason = translations.get(note, note)
        if key == "song_artists":
            artists = recorded_artist_plan(item.get(key))
            reason = artist_reason(artists) if artists else fill_artist_note(reason)
        notes.append(f"{labels[key]} — {reason}" if key in labels else reason)
    return " · ".join(notes) or str(item.get("reason") or "")


def _label(text: str = "") -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setText(text)
    return label


class ReleaseFillDialog(QDialog):
    """A single worker orders requests. The service owns progress and the durable run."""

    changed = Signal(object)
    limit_requested = Signal(str)

    def __init__(
        self,
        factory: Callable[[], ToolService],
        *,
        track_source: Callable[[], Iterable[tuple[int, Path]]],
        selected_count: int,
        disc: bool,
        sorts: bool,
        artists: bool = False,
        confirm: Callable[[QWidget, WriteConfirmationSpec], bool] = confirm_write,
        write_blocker: Callable[[Sequence[Path]], str | None] = lambda _: None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("releaseFillDialog")
        self.setWindowTitle(words.FILL_TITLE())
        self.resize(820, 550)
        self._factory = factory
        self._service: ToolService | None = None
        self._track_source = track_source
        self._selected = selected_count
        self._artists = artists
        self._enabled = disc or sorts or artists
        self._confirm = confirm
        self._blocker = write_blocker
        self._runner = TaskRunner(self)
        self._timer = QTimer(self)
        self._timer.setInterval(350)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._poll)
        self._elapsed = QElapsedTimer()
        self._run: Document = {}
        self._report: Document = {}
        self._confirmed: Document = {}
        self._retrying = 0
        self._page: list[Document] = []
        self._size = 100
        self._applying = False
        self._stopping = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(8)
        title = _label(words.FILL_TITLE())
        title.setObjectName("dialogTitle")
        layout.addWidget(title)
        fields = [
            label
            for key, label in _fields(artists=artists).items()
            if {"disc_title": disc, "song_artists": artists}.get(key, sorts)
        ]
        self.intro = _label(
            words.FILL_INTRO() + "\n" + " · ".join(fields) if self._enabled else words.FILL_OFF()
        )
        layout.addWidget(self.intro)
        controls = QHBoxLayout()
        self.scope = QComboBox()
        self.scope.setAccessibleName(words.FILL_SCOPE())
        if selected_count:
            self.scope.addItem(words.FILL_SELECTION(n=selected_count), _TRACKS)
        self.scope.addItem(words.FILL_WHOLE(), _WHOLE)
        self.preview = QPushButton(words.TOOL_RUN_PREVIEW())
        self.stop = QPushButton(words.LIBRARY_STOP())
        self.resume = QPushButton(words.TOOL_RUN_CONTINUE())
        controls.addWidget(self.scope, 1)
        controls.addWidget(self.preview)
        controls.addWidget(self.stop)
        controls.addWidget(self.resume)
        layout.addLayout(controls)
        self.progress = QProgressBar()
        self.progress.setAccessibleName(words.FILL_TITLE())
        layout.addWidget(self.progress)
        self.status = _label()
        layout.addWidget(self.status)
        self.summary = _label()
        self.summary.setProperty("typeStyle", "heading")
        layout.addWidget(self.summary)
        limit_row = QHBoxLayout()
        self.limit_note = _label()
        self.limits = QPushButton(words.FILL_LIMITS())
        self.limits.setAutoDefault(False)
        self.limits.clicked.connect(
            lambda: self.limit_requested.emit(self._report["limit_setting"])
        )
        limit_row.addWidget(self.limit_note, 1)
        limit_row.addWidget(self.limits)
        layout.addLayout(limit_row)
        filters = QHBoxLayout()
        self.kind = QComboBox()
        self.kind.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.kind.setAccessibleName(words.FILL_RESULTS())
        self.pager = PageControls()
        filters.addWidget(self.kind)
        filters.addWidget(self.pager, 1)
        layout.addLayout(filters)
        self.table = QTableView()
        self.table.setObjectName("releaseFillResults")
        self.table.setAccessibleName(words.FILL_RESULTS())
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self._rows = _PageRows(self.table)
        self.table.setModel(self._rows)
        self._rows.modelReset.connect(self._size_columns)
        layout.addWidget(self.table, 1)
        self.detail = _label()
        layout.addWidget(self.detail)
        self.artist_info = QPlainTextEdit()
        self.artist_info.setReadOnly(True)
        self.artist_info.setAccessibleName(words.FIELD_SONG_ARTISTS())
        self.artist_info.setTabChangesFocus(True)
        self.artist_info.setMaximumHeight(90)
        layout.addWidget(self.artist_info)
        self.backup = _label()
        layout.addWidget(self.backup)
        self.write = QPushButton(words.FILL_WRITE())
        self.write.setProperty("kind", "write")
        self.write.setProperty("writeAction", True)
        self.write.setAutoDefault(False)
        self.close_button = QPushButton(words.CLOSE())
        actions = QHBoxLayout()
        self.retry = QPushButton(words.FILL_RETRY())
        self.retry.setAutoDefault(False)
        self.retry.clicked.connect(self._retry)
        self.retry.hide()
        self.rest = QPushButton(words.FILL_REST())
        self.rest.setAutoDefault(False)
        self.rest.clicked.connect(lambda: self._new_preview("deferred_id", "deferred_count"))
        actions.addWidget(self.rest)
        actions.addWidget(self.retry)
        actions.addStretch()
        actions.addWidget(self.close_button)
        actions.addWidget(self.write)
        layout.addLayout(actions)
        self.close_button.clicked.connect(self.reject)
        self.scope.currentIndexChanged.connect(self._clear)
        self.preview.clicked.connect(self._preview)
        self.write.clicked.connect(self._write)
        self.stop.clicked.connect(self._stop)
        self.resume.clicked.connect(self._resume)
        self.kind.currentIndexChanged.connect(lambda: self._read_page(0))
        self.pager.page_requested.connect(self._read_page)
        self.pager.page_size_changed.connect(self._resize_page)
        self.table.selectionModel().currentRowChanged.connect(self._detail)
        self._runner.succeeded.connect(self._result)
        self._runner.failed.connect(self._failure)
        self._runner.busy_changed.connect(self._controls)
        self._clear()
        QTimer.singleShot(0, self, self._find_paused)

    @Slot()
    def _size_columns(self) -> None:
        header = self.table.horizontalHeader()
        if not header.count():
            return
        # Keep translated field names legible without sizing to unbounded tag values.
        # Song and notes share the remaining space. Narrow windows can scroll.
        header.setMinimumSectionSize(
            max(96, header.sectionSizeHint(0), header.sectionSizeHint(header.count() - 1))
        )
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for column in range(1, header.count() - 1):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            header.resizeSection(column, max(132, header.sectionSizeHint(column)))

    @Slot()
    def _find_paused(self) -> None:
        if (
            not self.isVisible()
            or self._runner.busy
            or self._run
            or self._report
            or not self._enabled
        ):
            return
        factory = self._factory

        def work(_progress: Progress) -> tuple[ToolService, Document]:
            active = factory()
            if not isinstance(active, ToolServerService):
                active.operation_runs.background = True
            # Tag edits share the Apply operation. A Fill may have been interrupted
            # before it returned any result. No run is resumed here.
            choices: list[Document] = []
            for op in (PREVIEW, TAG_BATCH_APPLY):
                # The desktop can see a dead owner before startup recovery has
                # changed the stored queued or running status to interrupted.
                recent = active.list_operation_runs(
                    operation=op, status="active,interrupted", limit=25
                )
                choices.extend(row for row in recent["runs"] if _can_continue(row))
            for row in sorted(choices, key=lambda r: str(r["submitted_at"]), reverse=True):
                if row["status"] == "interrupted" and active.operation_runs.successor(
                    row["run_id"]
                ):
                    continue
                current = active.get_operation_run(row["run_id"], items_limit=0)
                if not _can_continue(current):
                    continue
                if current.get("operation") == PREVIEW or (
                    current.get("operation") == TAG_BATCH_APPLY
                    and (
                        (current.get("arguments") or {}).get("_release_fill") is True
                        or "backup_retained" in (current.get("result") or {})
                    )
                ):
                    return active, current
            return active, {}

        self._runner.start("find_paused_fill", work)

    @Slot()
    def _clear(self) -> None:
        self._confirmed = {}
        self._discovered = False
        self._retrying = 0
        self.retry.hide()
        self.rest.hide()
        self.limit_note.clear()
        self.limit_note.hide()
        self.limits.hide()
        self._report = {}
        self._run = {}
        self._page = []
        self._applying = False
        self._stopping = False
        with QSignalBlocker(self.kind):
            self.kind.clear()
        self._rows.replace(
            (words.WHY_SONG(), *_fields(artists=self._artists).values(), words.FILL_NOTES()), []
        )
        self.pager.set_state(0, self._size, 0)
        self.summary.clear()
        self.status.clear()
        self.detail.clear()
        self.artist_info.clear()
        self.artist_info.hide()
        self.backup.clear()
        self.backup.hide()
        self._controls()

    @Slot()
    def _controls(self) -> None:
        active = self._run.get("status") in {"running", "queued"}
        paused = _can_continue(self._run)
        idle = not self._runner.busy and not active
        ready = idle and (not paused or self._discovered)
        self.close_button.setEnabled(idle)
        self.scope.setEnabled(ready and self._enabled)
        self.preview.setEnabled(ready and self._enabled)
        self.retry.setEnabled(ready and bool(self._report.get("report_id")))
        self.rest.setEnabled(ready and bool(self._report.get("deferred_id")))
        self.limits.setEnabled(ready and bool(self._report.get("limit_setting")))
        self.stop.setEnabled(active and not self._stopping)
        self.resume.setEnabled(idle and paused)
        self.progress.setVisible(active or paused)
        self.kind.setEnabled(ready and bool(self.kind.count()))
        self.pager.setEnabled(self.kind.isEnabled())
        self.write.setEnabled(ready and bool(self._report.get("confirmation_id")))

    def reject(self) -> None:
        if self.close_button.isEnabled():
            self._timer.stop()
            super().reject()

    def _call(self, operation: str, arguments: Callable[[], Document]) -> None:
        service, factory = self._service, self._factory

        def work(_progress: Progress) -> tuple[ToolService, Document]:
            active = service or factory()
            if not isinstance(active, ToolServerService):
                active.operation_runs.background = True
            with long_lived_build():
                return active, active.invoke(operation, arguments())

        self._runner.start(operation, work)

    @Slot()
    def _preview(self) -> None:
        self._clear()
        whole = self.scope.currentData() == _WHOLE
        source, count = self._track_source, self._selected

        def arguments() -> Document:
            if whole:
                return {_WHOLE: True}
            tracks = [{"inventory_id": key, "path": str(path)} for key, path in source()]
            if len(tracks) != count:
                raise ValueError(words.LIBRARY_TRACK_SELECTION_CHANGED())
            return {_TRACKS: tracks}

        self._elapsed.start()
        self.status.setText(words.FILL_CHECKING())
        self._call(PREVIEW, arguments)

    @Slot()
    def _retry(self) -> None:
        self._new_preview("report_id", "left_out_count")

    def _new_preview(self, key: str, size: str) -> None:
        report_id = self._report.get(key)
        service = self._service
        if service is None or not report_id:
            return
        count = int(self._report[size])
        self._clear()
        self._retrying = count

        def arguments() -> Document:
            # The summary is a sample. Read all pages from the immutable refusal report.
            tracks: list[Document] = []
            while len(tracks) < count:
                result = service.invoke(
                    TAG_BATCH_ITEMS,
                    {
                        "confirmation_id": report_id,
                        "kind": _LEFT_OUT,
                        "offset": len(tracks),
                        "limit": 100,
                    },
                )
                if result["total"] != count or not result["items"]:
                    raise ValueError(words.LIBRARY_TRACK_SELECTION_CHANGED())
                tracks.extend(
                    {"inventory_id": row["inventory_id"], "path": row["path"]}
                    for row in result["items"]
                )
            if len(tracks) != count:
                raise ValueError(words.LIBRARY_TRACK_SELECTION_CHANGED())
            return {_TRACKS: tracks}

        self._elapsed.start()
        self.status.setText(words.FILL_CHECKING())
        self._call(PREVIEW, arguments)

    @Slot()
    def _stop(self) -> None:
        self._stopping = True
        self.status.setText(words.FILL_STOPPING())
        self._controls()
        if not self._runner.busy:
            self._poll()

    @Slot()
    def _resume(self) -> None:
        self._discovered = False
        self._elapsed.start()
        self._poll("resume")

    @Slot()
    def _poll(self, action: str = "get") -> None:
        self._timer.stop()
        run_id = self._run["run_id"]
        if self._stopping and self._run.get("control") != "pause":
            action = "pause"
        self._call("operations.runs." + action, lambda: {"run_id": run_id})

    @Slot(str, str)
    def _failure(self, phase: str, message: str) -> None:
        self.status.setText(message)
        if phase.startswith("operations.runs.") and self._run.get("status") in {
            "queued",
            "running",
        }:
            self._stopping = False
            self._timer.start()
        self._controls()

    @Slot(str, object)
    def _result(self, phase: str, outcome: object) -> None:
        self._service, document = cast("tuple[ToolService, Document]", outcome)
        if phase == "find_paused_fill":
            if not document:
                self._controls()
                return
            self._discovered = True
            self._applying = document["operation"] == TAG_BATCH_APPLY
            selection = (document.get("arguments") or {}).get("_tag_selection") or {}
            self._retrying = int(
                (document.get("result") or {}).get("selection_count", selection.get("count", 0))
            )
        if phase == TAG_BATCH_ITEMS:
            self._show_page(document)
            return
        self._run = document
        status = document["status"]
        progress = document.get("progress") or {}
        done, total = progress.get("done"), progress.get("total")
        self.progress.setValue(round(progress.get("percent") or 0.0))
        if status in {"queued", "running"}:
            hint = words.FILL_WRITING() if self._applying else words.FILL_CHECKING()
            if self._stopping or document.get("control") == "pause":
                hint = words.FILL_STOPPING()
            seconds = self._elapsed.elapsed() // 1000
            elapsed = words.FILL_ELAPSED(time=f"{seconds // 60}:{seconds % 60:02}")
            line = run_line(done, total, unit="songs", eta_seconds=progress.get("eta_seconds"))
            self.status.setText(" · ".join(filter(None, [hint, line, elapsed])))
            self._timer.start()
        else:
            self._stopping = False
            if _can_continue(document):
                result = document.get("result") or {}
                if self._applying and "written" in result:
                    self.summary.setText(
                        words.FILL_FINISHED(
                            changes=result["written"], skipped=result.get("left_out_count", 0)
                        )
                    )
                message = result.get("message") or words.FILL_PAUSED()
                if self._discovered:
                    hint = (
                        words.FILL_RESUME_WRITE()
                        if self._applying
                        else words.FILL_RESUME_PREVIEW(n=self._retrying)
                    )
                    message += " " + hint
                self.status.setText(
                    message + " " + run_line(done, total, unit="songs", running=False)
                )
            elif status == "completed":
                self._show_report(document["result"])
            else:
                error = document.get("error")
                message = error.get("message") if isinstance(error, dict) else error
                if status == "refused" and self._confirmed:
                    # A preflight refusal leaves the confirmation unclaimed. The service
                    # rechecks settings, the claim and capacity on every attempt.
                    self._applying = False
                    self._show_report(self._confirmed)
                self.status.setText(
                    message if isinstance(message, str) and message else words.FILL_INCOMPLETE()
                )
            if self._applying:
                self.changed.emit(())
        self._controls()

    def _show_report(self, report: Document) -> None:
        self._report = report
        if self._applying:
            self.summary.setText(
                words.FILL_FINISHED(changes=report["written"], skipped=report["left_out_count"])
            )
            self.status.setText(" ".join(report.get("backup_notices", [])))
            self.retry.setVisible(bool(report.get("report_id")))
            self.rest.setVisible(bool(report.get("deferred_id")))
        else:
            self.summary.setText(
                words.FILL_SUMMARY(
                    checked=report["selection_count"] - report.get("deferred_count", 0),
                    changes=report["write_count"],
                    research=report["needs_research_count"],
                )
            )
            self.status.setText(str(report.get("navidrome_wait_note") or ""))
            if left := report.get("deferred_count"):
                count = report["write_count"]
                self.limit_note.setText(
                    (words.FILL_ROOM(n=count) if count != 1 else words.FILL_ROOM_ONE())
                    + " "
                    + (words.FILL_LATER(n=left) if left != 1 else words.FILL_LATER_ONE())
                )
                self.limit_note.show()
                self.limits.show()
            if report.get("confirmation_id"):
                keep = report["backup_retained"]
                self.backup.setText(
                    words.APPLY_BACKUP_ESTIMATE(
                        size=format_bytes(report["backup_bytes"]), drive=report["backup_drive"]
                    )
                    if keep
                    else words.APPLY_BACKUP_NO_UNDO()
                )
                self.backup.setObjectName("releaseFillBackup" if keep else "releaseFillWarning")
                self.backup.style().unpolish(self.backup)
                self.backup.style().polish(self.backup)
                self.backup.setMargin(0 if keep else 8)
                self.backup.updateGeometry()
                self.backup.show()
        with QSignalBlocker(self.kind):
            if not self._applying and (count := report["write_count"]):
                self.kind.addItem(words.FILL_CHANGES(n=count), _CHANGES)
            if count := report["left_out_count"]:
                self.kind.addItem(words.FILL_LEFT_OUT(n=count), _LEFT_OUT)
            if count := report.get("unchanged_count"):
                self.kind.addItem(words.FILL_UNCHANGED(n=count), _UNCHANGED)
        if self.kind.count():
            self._read_page(0)

    @Slot(int)
    def _resize_page(self, size: int) -> None:
        self._size = size
        self._read_page(0)

    @Slot(int)
    def _read_page(self, page: int) -> None:
        report = self._report
        args = {
            "confirmation_id": report.get("confirmation_id")
            or report.get("preview_id")
            or report.get("report_id"),
            "offset": page * self._size,
            "limit": self._size,
            "kind": self.kind.currentData(),
        }
        self._page = []
        self._rows.replace((), [])
        self.detail.clear()
        self.artist_info.clear()
        self.artist_info.hide()
        self._call(TAG_BATCH_ITEMS, lambda: args)

    def _show_page(self, result: Document) -> None:
        self._page = result["items"]
        rows: list[tuple[str, ...]] = []
        changes = result["kind"] == _CHANGES
        fields = _fields(
            artists=self._artists
            or any("song_artists" in row or _artist_detail(row) for row in self._page)
        )
        headers = (
            (words.WHY_SONG(), *fields.values(), words.FILL_NOTES())
            if changes
            else (words.WHY_SONG(), words.FILL_REASON())
        )
        for item in self._page:
            values = {row["field"]: _after(row) for row in item.get("changes", [])}
            details = tuple(values.get(key, "") for key in fields) if changes else ()
            rows.append((Path(item["path"]).name, *details, _notes(item)))
        self._rows.replace(headers, rows)
        self.pager.set_state(result["offset"] // self._size, self._size, result["total"])
        if rows:
            self.table.selectRow(0)
        self._controls()

    @Slot()
    def _detail(self) -> None:
        index = self.table.currentIndex().row()
        if 0 <= index < len(self._page):
            item = self._page[index]
            artists = _artist_detail(item)
            self.artist_info.setPlainText(artists)
            self.artist_info.setVisible(bool(artists))
            self.detail.setText("\n".join(filter(None, [item["path"], _notes(item)])))

    @Slot()
    def _write(self) -> None:
        report = self._report
        if not self.write.isEnabled() or not report.get("confirmation_id"):
            return
        paths = [Path(row["path"]) for row in report["items"]]
        if problem := self._blocker(paths):
            self.status.setText(problem)
            return
        fields = _fields()
        rows = tuple(
            ChangeRow(
                Path(row["path"]).name,
                fields[change["field"]],
                None,
                _after(change),
                tooltip="\n".join(
                    [row["path"], _artist_detail(row)]
                    if change["field"] == "song_artists"
                    else [row["path"]]
                ),
            )
            for row in report["items"]
            for change in row["changes"]
        )
        keep = report["backup_retained"]
        problems = [] if keep else [self.backup.text()]
        if warning := report.get("navidrome_wait_note"):
            problems.append(warning)
        summary = self.summary.text()
        if report.get("deferred_count"):
            summary += "\n" + self.limit_note.text()
        if len(paths) < report["write_count"]:
            summary += "\n" + words.FILL_SAMPLE(n=len(paths))
        spec = WriteConfirmationSpec(
            title=words.FILL_TITLE(),
            summary=summary,
            rows=rows,
            steps=(words.FILL_STEPS(),),
            confirm_label=words.FILL_WRITE(),
            problems=tuple(problems),
            reversibility=self.backup.text() if keep else "",
            scope=words.FILL_SELECTION(n=self._retrying)
            if self._retrying
            else self.scope.currentText(),
        )
        if not self._confirm(self, spec):
            return
        if problem := self._blocker(paths):
            self.status.setText(problem)
            return
        retrying = self._retrying
        self._clear()
        self._retrying = retrying
        self._confirmed = report
        self._applying = True
        self._elapsed.start()
        self.status.setText(words.FILL_WRITING())
        self._call(TAG_BATCH_APPLY, lambda: {"confirmation_id": report["confirmation_id"]})
