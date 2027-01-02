"""Settings > Backups and recovery > Database size: Make the database smaller… (0.8.x, part Z).

BeatNeat's database keeps the history of every change, research results, the provider cache
and fingerprints. Since 0.8.x (unreleased) the largest of those records are stored compressed,
and each fingerprint once (``db/compressed_text``; setting ``database_compression``). The
Database size section shows how big the database file is and offers **Make the database
smaller…**, a dialog that:

1. **previews**, off the user interface: what will be compressed (per kind of record, its size
   now and after), the database's size now and expected after, about how long it takes, and that
   nothing is lost (``maintenance.database.compress.preview``);
2. after **one confirmation** (its "Make it smaller" button), **compresses** the records stored
   before, in short verified chunks, with progress against every row and an estimate of the time
   left, and **Pause**, **Continue** and **Cancel** (0.8.61: no Stop; Cancel asks first)
   (``maintenance.database.compress.execute``; each chunk is complete or not written, and
   Continue skips the converted rows);
3. then **schedules the compaction** for the next start (0.8.36, part LM;
   ``application/database_compaction``): with no other BeatNeat process running, the start
   writes the smaller copy beside the database while nothing can write, checks it (every row
   counted, every constraint) and swaps it in; the current file is kept unchanged as
   ``inventory-before-compaction-<time>.sqlite3`` beside it. Until 0.8.36 the dialog wrote the
   copy at once and the restart swapped it in: what was written in between was lost, and the
   drive needed room for a staged copy and a rescue copy of the larger file.

Nothing is lost at any step: every record reads back exactly as it was. Like every change, it
waits while another BeatNeat process holds the database writer lease. The work runs on one
background thread; the dialog's widgets are only touched on the GUI thread.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.database_compression import (
    CompressionPreview,
    CompressionResult,
    DatabaseCompressionService,
)
from beatneat.application.job_progress import ScopeProgress, progress_text, time_left_text
from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, database_path_of
from beatneat.db.workflow_activity_repository import WorkflowEventType
from beatneat.messages import display_number
from beatneat.ui import messages_database_copies as copy_words
from beatneat.ui import messages_database_size as msg
from beatneat.ui import review_messages as common
from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.database_copies_dialog import DatabaseCopiesDialog, copies_text
from beatneat.ui.job_choices import confirm_cancel
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.storage_sizes import two_sizes
from beatneat.ui.v0795_settings import _ComboRows
from beatneat.ui.window_jobs import JobControls, WindowJob
from beatneat.ui.window_text import format_bytes, safe_status_error

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

TITLE: Final = common.RECOVERY_DB_TITLE.text
INTRO: Final = msg.DATABASE_SIZE_INTRO.text
_STEPS: Final = (
    common.RECOVERY_DB_STEP_COMPRESS,
    common.RECOVERY_DB_STEP_SCHEDULE,
    common.RECOVERY_DB_STEP_RESTART,
)
STEPS: Final = tuple(step.text for step in _STEPS)
# Compression keeps every record and the restart keeps the current file, but nothing copies the
# database elsewhere first: the dialog says so, as the user guide does.
BACKUP_HINT: Final = msg.DATABASE_SIZE_HINT.text
ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "database_compression",
        common.RECOVERY_DB_COMPRESSION.text,
        "databaseCompressionComboBox",
        common.RECOVERY_DB_STORAGE.text,
        ((common.RECOVERY_DB_ON.text, "on"), (common.HOME_OFF.text, "off")),
        terms=("database", "compression", "compress", "size", "smaller", "storage", "fingerprint"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}


def database_size_text(database_path: Path | None) -> str:
    """The Database size line: the file and its write-ahead log, read from the file system."""

    if database_path is None:
        return msg.DATABASE_SIZE_MEMORY()
    try:
        size = database_path.stat().st_size
    except OSError:
        return msg.DATABASE_SIZE_UNREADABLE()
    wal = database_path.with_name(database_path.name + "-wal")
    try:
        wal_size = wal.stat().st_size
    except OSError:
        wal_size = 0
    text = msg.DATABASE_SIZE_DISK(size=format_bytes(size))
    if wal_size:
        text += msg.DATABASE_SIZE_PENDING(size=format_bytes(wal_size))
    return text


class DatabaseCompressionSettingsGroup(_ComboRows):
    """The compression preference in Backups and recovery."""

    rows = ROWS

    def __init__(self, settings: UserSettings, fields: tuple[str, ...] | None = None) -> None:
        # The static row also feeds the English settings index. Localize the editor only.
        row = ROWS[0]
        self.rows = (
            replace(
                row,
                label=common.RECOVERY_DB_COMPRESSION(),
                accessible=common.RECOVERY_DB_STORAGE(),
                choices=((common.RECOVERY_DB_ON(), "on"), (common.HOME_OFF(), "off")),
            ),
        )
        super().__init__(settings, fields)


class DatabaseSizeSettingsGroup:
    """The current size and the Make the database smaller action, and the kept copies."""

    def __init__(
        self, on_make_smaller: Callable[[], object], on_review_copies: Callable[[], object]
    ) -> None:
        self.actions = QWidget()
        self.actions.setObjectName("databaseSizeActions")
        layout = QHBoxLayout(self.actions)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.size_status = QLabel(msg.DATABASE_SIZE_MEASURING())
        self.size_status.setObjectName("databaseSizeStatus")
        self.size_status.setAccessibleName(msg.DATABASE_SIZE_TITLE())
        self.size_status.setWordWrap(True)
        self.size_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        set_search_terms(self.size_status, "database", "size", "smaller", "compress", "compact")
        layout.addWidget(self.size_status, 1)
        self.make_smaller_button = QPushButton(common.RECOVERY_DB_OPEN())
        self.make_smaller_button.setObjectName("databaseMakeSmallerButton")
        self.make_smaller_button.setToolTip(msg.DATABASE_SIZE_PREVIEW())
        self.make_smaller_button.clicked.connect(on_make_smaller)
        layout.addWidget(self.make_smaller_button)
        self.blocked = QLabel()
        self.blocked.setWordWrap(True)
        self.blocked.hide()
        layout.addWidget(self.blocked, 1)
        # 0.9.13: the verified copies BeatNeat keeps beside its database.
        self.copies = QWidget()
        self.copies.setObjectName("databaseCopiesActions")
        beside = QHBoxLayout(self.copies)
        beside.setContentsMargins(0, 0, 0, 0)
        beside.setSpacing(8)
        self.copies_status = QLabel()
        self.copies_status.setObjectName("databaseCopiesCount")
        self.copies_status.setAccessibleName(copy_words.COPIES_TITLE())
        self.copies_status.setWordWrap(True)
        set_search_terms(self.copies_status, "database", "copies", "backup", "size", "free space")
        beside.addWidget(self.copies_status, 1)
        self.copies_button = QPushButton(copy_words.COPIES_OPEN())
        self.copies_button.setObjectName("databaseCopiesButton")
        self.copies_button.clicked.connect(on_review_copies)
        beside.addWidget(self.copies_button)
        # The open dialogs, if any (one of each at a time).
        self.dialog: MakeDatabaseSmallerDialog | None = None
        self.copies_dialog: DatabaseCopiesDialog | None = None

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(common.LIBRARY_SIZE(), self.actions)
        form.addRow(copy_words.COPIES_TITLE(), self.copies)

    def refresh(self, database_path: Path | None) -> None:
        self.size_status.setText(database_size_text(database_path))
        self.refresh_copies(database_path)

    def refresh_copies(self, database_path: Path | None) -> None:
        self.copies_status.setText(
            copy_words.COPIES_NONE() if database_path is None else copies_text(database_path.parent)
        )
        self.copies_button.setEnabled(database_path is not None)


_TARGETS = {
    label.text: label
    for label in (
        msg.DATABASE_SIZE_ONCE,
        msg.DATABASE_SIZE_OTHER,
        msg.DATABASE_SIZE_PRINTS,
        msg.DATABASE_SIZE_CACHE,
        msg.DATABASE_SIZE_RESEARCH,
        msg.DATABASE_SIZE_APPROVED,
        msg.DATABASE_SIZE_COVERS,
        msg.DATABASE_SIZE_COVER_HISTORY,
        msg.DATABASE_SIZE_FILE_HISTORY,
    )
}


def _target_label(source: str) -> str:
    label = _TARGETS.get(source)
    return label() if label else source


def preview_lines(preview: CompressionPreview) -> tuple[str, ...]:
    """The preview in plain words: the saving first, then each kind of record."""

    document = preview.document()
    before, after = two_sizes(
        preview.file_bytes or document["database"]["used_bytes"], preview.expected_file_bytes
    )
    lines = [
        msg.DATABASE_SIZE_SAVING(
            saving=format_bytes(preview.expected_saving),
            before=before,
            after=after,
        ),
        msg.DATABASE_SIZE_TIME(duration=_duration(preview.estimated_seconds)),
        msg.DATABASE_SIZE_VERIFIED(),
    ]
    for estimate in preview.estimates:
        if estimate.rows == 0:
            continue
        if estimate.expected_saving <= 0:
            continue
        before, after = two_sizes(estimate.stored_bytes, estimate.expected_bytes)
        lines.append(
            msg.DATABASE_SIZE_RECORDS(
                label=_target_label(estimate.target.label),
                rows=estimate.rows,
                n=estimate.rows,
                before=before,
                after=after,
            )
        )
    return tuple(lines)


def _duration(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes < 90:
        return msg.DATABASE_SIZE_MINUTES(count=minutes, n=minutes)
    hours = minutes / 60
    return msg.DATABASE_SIZE_HOURS(count=display_number(hours, decimals=1))


class MakeDatabaseSmallerDialog(QDialog):
    """The dialog (see the module)."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._window = window
        self._session_factory: SessionFactory = window._session_factory
        self._database_path = database_path_of(self._session_factory)
        self.preview: CompressionPreview | None = None
        self.compression_result: CompressionResult | None = None
        self.compacted: dict[str, Any] | None = None
        self._stop = threading.Event()
        self._pause_requested = False
        # 0.8.61: a Cancel ends the compression and forgets the place for Continue.
        self._cancel_requested = False
        self._scope = ScopeProgress()
        self._started = 0.0
        self._paused_seconds = 0.0
        self.setObjectName("makeDatabaseSmallerDialog")
        self.setWindowTitle(common.RECOVERY_DB_TITLE())
        self.setModal(True)
        available = window.height() if window.height() > 0 else 760
        self.resize(640, max(420, min(700, available - 40)))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setObjectName("makeDatabaseSmallerScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("makeDatabaseSmallerContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 16, 20, 12)
        layout.setSpacing(12)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        heading = QLabel(self.windowTitle())
        heading.setObjectName("makeDatabaseSmallerHeading")
        layout.addWidget(heading)
        intro = QLabel(msg.DATABASE_SIZE_INTRO())
        intro.setObjectName("makeDatabaseSmallerIntro")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        for step in _STEPS:
            line = QLabel(step())
            line.setObjectName("makeDatabaseSmallerStep")
            line.setWordWrap(True)
            layout.addWidget(line)
        backup_hint = QLabel(msg.DATABASE_SIZE_HINT())
        backup_hint.setObjectName("makeDatabaseSmallerBackupHint")
        backup_hint.setWordWrap(True)
        layout.addWidget(backup_hint)
        self.status = QLabel(msg.DATABASE_SIZE_BACKGROUND())
        self.status.setObjectName("makeDatabaseSmallerStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.preview_box = QFrame()
        self.preview_box.setObjectName("makeDatabaseSmallerPreview")
        self.preview_box.setAccessibleName(msg.DATABASE_SIZE_WHAT())
        self.preview_layout = QVBoxLayout(self.preview_box)
        self.preview_layout.setContentsMargins(16, 12, 16, 12)
        self.preview_layout.setSpacing(8)
        self.preview_box.hide()
        layout.addWidget(self.preview_box)
        self.progress = QProgressBar()
        self.progress.setObjectName("makeDatabaseSmallerProgress")
        self.progress.setAccessibleName(msg.DATABASE_SIZE_PROGRESS())
        self.progress.setRange(0, 1000)
        # The line below the bar says the percentage and what is left (as the other progress
        # bars do), so the bar's own text never sits on its filled part.
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.progress_text = QLabel("")
        self.progress_text.setObjectName("makeDatabaseSmallerProgressText")
        self.progress_text.setWordWrap(True)
        self.progress_text.hide()
        layout.addWidget(self.progress_text)
        layout.addStretch(1)

        buttons = QFrame()
        buttons.setObjectName("makeDatabaseSmallerButtons")
        row = QHBoxLayout(buttons)
        row.setContentsMargins(20, 12, 20, 16)
        row.setSpacing(8)
        self.pause_button = QPushButton(common.HOME_PAUSE())
        self.pause_button.setObjectName("makeDatabaseSmallerPauseButton")
        self.pause_button.clicked.connect(self.pause)
        self.pause_button.hide()
        row.addWidget(self.pause_button)
        self.continue_button = QPushButton(common.HOME_CONTINUE())
        self.continue_button.setObjectName("makeDatabaseSmallerContinueButton")
        self.continue_button.clicked.connect(self.start_compression)
        self.continue_button.hide()
        row.addWidget(self.continue_button)
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the place for Continue.
        self.cancel_button = QPushButton(common.HOME_CANCEL())
        self.cancel_button.setObjectName("makeDatabaseSmallerCancelButton")
        self.cancel_button.setAccessibleName(common.RECOVERY_DB_CANCEL())
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        row.addWidget(self.cancel_button)
        row.addStretch(1)
        self.close_button = QPushButton(common.CLOSE())
        self.close_button.setObjectName("makeDatabaseSmallerCloseButton")
        self.close_button.clicked.connect(self.reject)
        row.addWidget(self.close_button)
        self.confirm_button = QPushButton(common.RECOVERY_DB_CONFIRM())
        self.confirm_button.setObjectName("makeDatabaseSmallerConfirmButton")
        self.confirm_button.setProperty("kind", "primary")
        self.confirm_button.setEnabled(False)
        self.confirm_button.clicked.connect(self.start_compression)
        row.addWidget(self.confirm_button)
        outer.addWidget(buttons)

        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_done)
        self._runner.failed.connect(self._on_failed)
        self._runner.progress.connect(self._on_progress)
        self._runner.busy_changed.connect(self._on_busy)
        self._activity_job: WindowJob[Any] = WindowJob(
            "make_database_smaller",
            label=msg.DATABASE_SIZE_CHECKING(),
            unit="records",
            busy=lambda: self._runner.busy,
            controls=JobControls(
                pause_note=msg.DATABASE_SIZE_PAUSE(),
                stop_note=msg.DATABASE_SIZE_CANCEL(),
            ),
        )
        self._window.register_tool_job(self._activity_job)
        # A closing window stops a compression after its current step (each step is complete
        # or not kept; Continue later converts the rest).
        stop = self._stop
        window.destroyed.connect(lambda *_args: stop.set())

    # -- state ----------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self._runner.busy

    @property
    def preview_text(self) -> str:
        if self.preview_box.isHidden():
            return ""
        return "\n".join(
            label.text() for label in self.preview_box.findChildren(QLabel) if label.text()
        )

    def _service(self) -> DatabaseCompressionService:
        return DatabaseCompressionService(self._session_factory, database_path=self._database_path)

    def _set_preview_lines(self, lines: tuple[str, ...]) -> None:
        while self.preview_layout.count():
            item = self.preview_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        for index, line in enumerate(lines):
            label = QLabel(line)
            label.setObjectName("makeDatabaseSmallerPreviewLine")
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            label.setProperty("lead", index == 0)
            self.preview_layout.addWidget(label)
        self.preview_box.setVisible(bool(lines))

    @Slot(bool)
    def _on_busy(self, busy: bool) -> None:
        compressing = busy and self._runner.phase == "compress"
        self.pause_button.setVisible(compressing)
        self.cancel_button.setVisible(compressing)
        self.pause_button.setEnabled(compressing)
        self.cancel_button.setEnabled(compressing)
        if busy:
            self.confirm_button.setEnabled(False)
            self.continue_button.hide()

    # -- preview --------------------------------------------------------------------------

    def start_preview(self) -> None:
        if self._runner.busy:
            self.status.setText(msg.DATABASE_SIZE_WAIT())
            return
        service = self._service()
        self._activity_job.label = msg.DATABASE_SIZE_CHECKING()
        self._activity_job.begin(None)
        activity = self._window.maintenance_controller.activity(
            "Preview database size", "Application database"
        )
        self._runner.start(
            "preview",
            lambda _progress: activity.run(
                service.preview,
                lambda _result: ("COMPLETED", "Database size preview ready"),
            ),
        )

    def show_preview(self, preview: CompressionPreview) -> None:
        self.preview = preview
        self._set_preview_lines(preview_lines(preview))
        if not preview.compression_on:
            self.status.setText(msg.DATABASE_SIZE_DISABLED())
            self.confirm_button.setEnabled(False)
        elif preview.expected_saving <= 0:
            self.status.setText(msg.DATABASE_SIZE_ALREADY())
            self.confirm_button.setEnabled(False)
        else:
            self.status.setText(msg.DATABASE_SIZE_REVIEW())
            self.confirm_button.setEnabled(not self._window._safe_mode)

    # -- compress -------------------------------------------------------------------------

    @Slot()
    def start_compression(self) -> None:
        if self._runner.busy:
            self.status.setText(msg.DATABASE_SIZE_BUSY())
            return
        if self._window.maintenance_controller._blocked(self.status.setText):
            return
        if self._window._safe_mode:
            self.status.setText(msg.DATABASE_SIZE_SAFE())
            return
        refused = getattr(self._window, "writer_lease_controller", None)
        if refused is not None and refused.change_refused(
            self.status.setText, action=msg.DATABASE_SIZE_ACTION(), retry=self.start_compression
        ):
            return
        self._stop.clear()
        self._pause_requested = False
        self._cancel_requested = False
        self._scope = ScopeProgress()
        self._started = time.monotonic()
        self.progress.show()
        self.progress_text.show()
        self.progress_text.setText(msg.DATABASE_SIZE_STARTING())
        self.status.setText(msg.DATABASE_SIZE_COMPRESSING())
        service = self._service()
        stop = self._stop
        self._activity_job.label = msg.DATABASE_SIZE_COMPRESS()
        self._activity_job.begin(None)
        activity = self._window.maintenance_controller.activity(
            "Compress database records", "Application database"
        )

        def compress(progress: Progress) -> CompressionResult:
            def outcome(result: CompressionResult) -> tuple[WorkflowEventType, str]:
                if result.stopped:
                    state = "Cancelled" if self._cancel_requested else "Paused"
                    return "CANCELLED", f"{state} after saving the completed records"
                return "COMPLETED", "Verified compressed records"

            return activity.run(
                lambda: service.execute(progress=progress, is_cancelled=stop.is_set), outcome
            )

        self._runner.start(
            "compress",
            compress,
        )

    @Slot()
    def pause(self) -> None:
        if self._runner.busy and self._runner.phase == "compress":
            self._pause_requested = True
            self._stop.set()
            self.progress_text.setText(msg.DATABASE_SIZE_PAUSING())

    @Slot()
    def stop(self) -> None:
        """0.8.61: Stop is Pause."""

        self.pause()

    @Slot()
    def cancel(self) -> None:
        """0.8.61: Cancel asks first, then ends the compression after its current step and
        forgets the place for Continue (the records compressed so far stay compressed)."""

        if not (self._runner.busy and self._runner.phase == "compress"):
            return
        scope = self._scope
        if not confirm_cancel(
            self,
            msg.DATABASE_SIZE_SMALLER(),
            done=scope.done if scope.started else 0,
            total=scope.total,
            unit="records",
        ):
            return
        self._pause_requested = False
        self._cancel_requested = True
        self._stop.set()
        self.progress_text.setText(msg.DATABASE_SIZE_CANCELLING())

    @Slot(str, int, int, str)
    def _on_progress(self, phase: str, done: int, total: int, text: str) -> None:
        if phase != "compress" or total <= 0:
            return
        fraction = min(1.0, max(0.0, done / total))
        self.progress.setValue(round(fraction * 1000))
        # 0.8.61: "X of Y records done · N%" and the time left from the measured rate
        # ("Estimating…" at first), the shared progress model's.
        self._scope.advance(done, total)
        self._activity_job.advance(done, total)
        left = time_left_text(self._scope.eta_seconds()) if done < total else ""
        line = progress_text(done, total, "records")
        self.progress_text.setText(
            " · ".join(part for part in (line, _target_label(text), left) if part)
        )

    # -- compact --------------------------------------------------------------------------

    def start_compaction(self) -> None:
        database = self._database_path
        if database is None:
            return
        from beatneat.application.database_compaction import DatabaseCompactionService

        # 0.8.36 (part LM): the copy is written at the next start, while nothing writes.
        compaction = DatabaseCompactionService(database, database.parent)

        def compact(_progress: Callable[[int, int, str], None]) -> dict[str, Any]:
            # The database's size now: the file and the write-ahead log not yet merged into it.
            before = sum(
                path.stat().st_size if path.exists() else 0
                for path in (database, database.with_name(database.name + "-wal"))
            )
            pending = compaction.schedule()
            return {
                "size_bytes": pending.used_bytes,
                "source_bytes": max(before, pending.file_bytes),
                "plan": str(compaction.plan_path),
            }

        self.progress.setRange(0, 0)
        self.progress_text.setText(msg.DATABASE_SIZE_SCHEDULING())
        self.status.setText(msg.DATABASE_SIZE_COMPRESSED())
        self._activity_job.label = msg.DATABASE_SIZE_SCHEDULE()
        self._activity_job.begin(None)
        activity = self._window.maintenance_controller.activity(
            "Schedule database compaction", "Application database"
        )
        self._runner.start(
            "compact",
            lambda progress: activity.run(
                lambda: compact(progress),
                lambda _result: ("COMPLETED", "Smaller copy scheduled for the next launch"),
            ),
        )

    # -- outcomes -------------------------------------------------------------------------

    @Slot(str, object)
    def _on_done(self, phase: str, result: object) -> None:
        if phase == "preview" and isinstance(result, CompressionPreview):
            self.show_preview(result)
        elif phase == "compress" and isinstance(result, CompressionResult):
            self.show_compressed(result)
        elif phase == "compact" and isinstance(result, dict):
            self.show_compacted(result)

    def show_compressed(self, result: CompressionResult) -> None:
        self.compression_result = result
        document = result.document()
        saved = format_bytes(int(document["bytes_saved"]))
        count = int(document["rows_converted"])
        if result.stopped and self._cancel_requested:
            self._cancel_requested = False
            self.status.setText(msg.DATABASE_SIZE_CANCELLED(n=count, count=count, saved=saved))
            self.progress_text.setText(msg.DATABASE_SIZE_CANCEL_NOTE())
            self.continue_button.hide()
            return
        if result.stopped:
            self.status.setText(msg.DATABASE_SIZE_PAUSED(n=count, count=count, saved=saved))
            self.progress_text.setText(msg.DATABASE_SIZE_PAUSE_NOTE())
            self.continue_button.show()
            self.continue_button.setEnabled(True)
            return
        self.progress.setValue(1000)
        self.progress_text.setText(msg.DATABASE_SIZE_FINISHED(n=count, count=count, saved=saved))
        self.start_compaction()

    def show_compacted(self, result: dict[str, Any]) -> None:
        self.compacted = result
        self._window.shell.announce(
            msg.DATABASE_SIZE_SCHEDULED(),
            msg.DATABASE_SIZE_NEXT(),
            elapsed_seconds=time.monotonic() - self._started,
        )
        self.progress.setRange(0, 1000)
        self.progress.setValue(1000)
        before, size = two_sizes(int(result["source_bytes"]), int(result["size_bytes"]))
        self.status.setText(
            msg.DATABASE_SIZE_DONE(
                size=size,
                before=before,
                filename="inventory-before-compaction-<time>.sqlite3",
            )
        )
        self.progress_text.setText(common.RECOVERY_DB_FINISH())
        self.confirm_button.setEnabled(False)
        controls = getattr(self._window, "settings_controls", None)
        group = getattr(controls, "database_size_settings", None)
        if group is not None:
            group.refresh(self._database_path)
            group.size_status.setText(group.size_status.text() + msg.DATABASE_SIZE_NEXT_START())

    @Slot(str, str)
    def _on_failed(self, phase: str, message: str) -> None:
        detail = safe_status_error(message)
        self._window.activity_controller.mark_stale()
        if phase != "preview":
            self._window._show_operation_failure(msg.DATABASE_SIZE_FAILED(), detail)
        if phase == "preview":
            self.status.setText(msg.DATABASE_SIZE_PREVIEW_FAILED(detail=detail))
        elif phase == "compress":
            self.status.setText(msg.DATABASE_SIZE_ERROR(detail=detail))
            self.continue_button.show()
            self.continue_button.setEnabled(True)
        else:
            self.status.setText(msg.DATABASE_SIZE_NOT_SCHEDULED(detail=detail))
        self.status.setToolTip(detail)

    def done(self, result: int) -> None:
        # A preview is not wanted any more; a compression stops after its current step.
        if self._runner.busy and self._runner.phase == "preview":
            self._runner.discard()
        elif self._runner.busy and self._runner.phase == "compress":
            self._pause_requested = True
            self._stop.set()
        super().done(result)


def open_copies_dialog(window: MainWindow) -> DatabaseCopiesDialog | None:
    """Show the kept copies of the database (0.9.13)."""

    group = window.settings_controls.database_size_settings
    database = database_path_of(window._session_factory)
    if database is None:
        return None
    if group.copies_dialog is not None and group.copies_dialog.busy:
        group.copies_dialog.open()
        return group.copies_dialog

    def blocker() -> str:
        return copy_words.COPIES_SAFE_MODE() if window._safe_mode else ""

    dialog = DatabaseCopiesDialog(
        window._session_factory, database.parent, blocker=blocker, parent=window
    )
    dialog.copies_changed.connect(lambda: group.refresh_copies(database))
    group.copies_dialog = dialog
    group.refresh_copies(database)
    dialog.open_now()
    return dialog


def open_make_smaller_dialog(window: MainWindow) -> MakeDatabaseSmallerDialog | None:
    """Open the dialog (one at a time) and start its preview."""

    group = getattr(getattr(window, "settings_controls", None), "database_size_settings", None)
    if window._safe_mode:
        if group is not None:
            group.size_status.setText(msg.DATABASE_SIZE_SAFE_NOTE())
        return None
    if group is not None and window.maintenance_controller._blocked(group.size_status.setText):
        return None
    current: MakeDatabaseSmallerDialog | None = None if group is None else group.dialog
    if current is not None and current.busy:
        current.show()
        current.raise_()
        return current
    dialog = MakeDatabaseSmallerDialog(window)
    if group is not None:
        group.dialog = dialog
    dialog.open()
    dialog.start_preview()
    return dialog


__all__ = [
    "ROWS",
    "ROW_LABELS",
    "DatabaseCompressionSettingsGroup",
    "DatabaseSizeSettingsGroup",
    "MakeDatabaseSmallerDialog",
    "database_size_text",
    "open_copies_dialog",
    "open_make_smaller_dialog",
    "preview_lines",
]
