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
from beatneat.ui import review_messages as msg
from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.job_choices import confirm_cancel
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.settings_workspace import set_search_terms
from beatneat.ui.v0795_settings import _ComboRows
from beatneat.ui.window_jobs import JobControls, WindowJob
from beatneat.ui.window_text import format_bytes, safe_status_error

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

TITLE: Final = msg.RECOVERY_DB_TITLE.text
INTRO: Final = (
    "BeatNeat stores the history of every change, research results, the provider cache and "
    "fingerprints in its database. This stores the largest of those records compressed and each "
    "fingerprint once, then makes the database file smaller at the next start. Nothing is lost: "
    "every record reads back exactly as it was."
)
_STEPS: Final = (
    msg.RECOVERY_DB_STEP_COMPRESS,
    msg.RECOVERY_DB_STEP_SCHEDULE,
    msg.RECOVERY_DB_STEP_RESTART,
)
STEPS: Final = tuple(step.text for step in _STEPS)
# Compression keeps every record and the restart keeps the current file, but nothing copies the
# database elsewhere first: the dialog says so, as the user guide does.
BACKUP_HINT: Final = (
    "Before you start, back up the database (Settings > Updates and diagnostics > Diagnostics "
    "and maintenance > Create Database Backup…). The smaller copy needs free space on the "
    "database's drive at that start, about the size the preview shows."
)
ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "database_compression",
        msg.RECOVERY_DB_COMPRESSION.text,
        "databaseCompressionComboBox",
        msg.RECOVERY_DB_STORAGE.text,
        ((msg.RECOVERY_DB_ON.text, "on"), (msg.HOME_OFF.text, "off")),
        terms=("database", "compression", "compress", "size", "smaller", "storage", "fingerprint"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}


def database_size_text(database_path: Path | None) -> str:
    """The Database size line: the file and its write-ahead log, read from the file system."""

    if database_path is None:
        return "The database is in memory"
    try:
        size = database_path.stat().st_size
    except OSError:
        return "The database file could not be read"
    wal = database_path.with_name(database_path.name + "-wal")
    try:
        wal_size = wal.stat().st_size
    except OSError:
        wal_size = 0
    text = f"{format_bytes(size)} on disk"
    if wal_size:
        text += f" (and {format_bytes(wal_size)} not yet merged into it)"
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
                label=msg.RECOVERY_DB_COMPRESSION(),
                accessible=msg.RECOVERY_DB_STORAGE(),
                choices=((msg.RECOVERY_DB_ON(), "on"), (msg.HOME_OFF(), "off")),
            ),
        )
        super().__init__(settings, fields)


class DatabaseSizeSettingsGroup:
    """The current size and the Make the database smaller action."""

    def __init__(self, on_make_smaller: Callable[[], object]) -> None:
        self.actions = QWidget()
        self.actions.setObjectName("databaseSizeActions")
        layout = QHBoxLayout(self.actions)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.size_status = QLabel("Measuring…")
        self.size_status.setObjectName("databaseSizeStatus")
        self.size_status.setAccessibleName("Database size")
        self.size_status.setWordWrap(True)
        self.size_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        set_search_terms(self.size_status, "database", "size", "smaller", "compress", "compact")
        layout.addWidget(self.size_status, 1)
        self.make_smaller_button = QPushButton(msg.RECOVERY_DB_OPEN())
        self.make_smaller_button.setObjectName("databaseMakeSmallerButton")
        self.make_smaller_button.setToolTip(
            "Preview how much smaller the database gets, then compress its largest records and "
            "write a smaller copy. Nothing is lost."
        )
        self.make_smaller_button.clicked.connect(on_make_smaller)
        layout.addWidget(self.make_smaller_button)
        self.blocked = QLabel()
        self.blocked.setWordWrap(True)
        self.blocked.hide()
        layout.addWidget(self.blocked, 1)
        # The open dialog, if any (one at a time).
        self.dialog: MakeDatabaseSmallerDialog | None = None

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(msg.LIBRARY_SIZE(), self.actions)

    def refresh(self, database_path: Path | None) -> None:
        self.size_status.setText(database_size_text(database_path))


def preview_lines(preview: CompressionPreview) -> tuple[str, ...]:
    """The preview in plain words: the saving first, then each kind of record."""

    document = preview.document()
    lines = [
        f"About {format_bytes(preview.expected_saving)} smaller: the database goes from "
        f"{format_bytes(preview.file_bytes or document['database']['used_bytes'])} to about "
        f"{format_bytes(preview.expected_file_bytes)}.",
        f"About {_duration(preview.estimated_seconds)} to compress, then a few minutes to "
        "write the smaller copy.",
        "Nothing is lost: every record reads back exactly as it was, and each step is checked "
        "before it is kept.",
    ]
    for estimate in preview.estimates:
        if estimate.rows == 0:
            continue
        if estimate.expected_saving <= 0:
            continue
        lines.append(
            f"{estimate.target.label}: {estimate.rows:,} records, "
            f"{format_bytes(estimate.stored_bytes)} → about "
            f"{format_bytes(estimate.expected_bytes)}"
        )
    return tuple(lines)


def _duration(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    if minutes < 90:
        return f"{minutes} minute{'s' if minutes != 1 else ''}"
    hours = minutes / 60
    return f"{hours:.1f} hours"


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
        self.setWindowTitle(msg.RECOVERY_DB_TITLE())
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
        intro = QLabel(INTRO)
        intro.setObjectName("makeDatabaseSmallerIntro")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        for step in _STEPS:
            line = QLabel(step())
            line.setObjectName("makeDatabaseSmallerStep")
            line.setWordWrap(True)
            layout.addWidget(line)
        backup_hint = QLabel(BACKUP_HINT)
        backup_hint.setObjectName("makeDatabaseSmallerBackupHint")
        backup_hint.setWordWrap(True)
        layout.addWidget(backup_hint)
        self.status = QLabel("Measuring the database in the background…")
        self.status.setObjectName("makeDatabaseSmallerStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.preview_box = QFrame()
        self.preview_box.setObjectName("makeDatabaseSmallerPreview")
        self.preview_box.setAccessibleName("What making the database smaller does")
        self.preview_layout = QVBoxLayout(self.preview_box)
        self.preview_layout.setContentsMargins(16, 12, 16, 12)
        self.preview_layout.setSpacing(8)
        self.preview_box.hide()
        layout.addWidget(self.preview_box)
        self.progress = QProgressBar()
        self.progress.setObjectName("makeDatabaseSmallerProgress")
        self.progress.setAccessibleName("Compression progress")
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
        self.pause_button = QPushButton(msg.HOME_PAUSE())
        self.pause_button.setObjectName("makeDatabaseSmallerPauseButton")
        self.pause_button.clicked.connect(self.pause)
        self.pause_button.hide()
        row.addWidget(self.pause_button)
        self.continue_button = QPushButton(msg.HOME_CONTINUE())
        self.continue_button.setObjectName("makeDatabaseSmallerContinueButton")
        self.continue_button.clicked.connect(self.start_compression)
        self.continue_button.hide()
        row.addWidget(self.continue_button)
        # 0.8.61: Cancel (it asks first) instead of Stop; a Pause keeps the place for Continue.
        self.cancel_button = QPushButton(msg.HOME_CANCEL())
        self.cancel_button.setObjectName("makeDatabaseSmallerCancelButton")
        self.cancel_button.setAccessibleName(msg.RECOVERY_DB_CANCEL())
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.hide()
        row.addWidget(self.cancel_button)
        row.addStretch(1)
        self.close_button = QPushButton(msg.CLOSE())
        self.close_button.setObjectName("makeDatabaseSmallerCloseButton")
        self.close_button.clicked.connect(self.reject)
        row.addWidget(self.close_button)
        self.confirm_button = QPushButton(msg.RECOVERY_DB_CONFIRM())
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
            label="Checking the database size",
            unit="records",
            busy=lambda: self._runner.busy,
            controls=JobControls(
                pause_note="Pause compression in the Make the database smaller window.",
                stop_note="Cancel compression in the Make the database smaller window.",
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
            self.status.setText("Available when the database size check finishes.")
            return
        service = self._service()
        self._activity_job.label = "Checking the database size"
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
            self.status.setText(
                "Database compression is off in Settings, so nothing is compressed. Turn it on "
                "(Database compression) to make the database smaller."
            )
            self.confirm_button.setEnabled(False)
        elif preview.expected_saving <= 0:
            self.status.setText("The database is already stored compressed: nothing to gain.")
            self.confirm_button.setEnabled(False)
        else:
            self.status.setText("Review what changes, then make the database smaller.")
            self.confirm_button.setEnabled(not self._window._safe_mode)

    # -- compress -------------------------------------------------------------------------

    @Slot()
    def start_compression(self) -> None:
        if self._runner.busy:
            self.status.setText("Available when the running database maintenance finishes.")
            return
        if self._window.maintenance_controller._blocked(self.status.setText):
            return
        if self._window._safe_mode:
            self.status.setText("Making the database smaller is off in Safe Mode.")
            return
        refused = getattr(self._window, "writer_lease_controller", None)
        if refused is not None and refused.change_refused(
            self.status.setText, action="make the database smaller", retry=self.start_compression
        ):
            return
        self._stop.clear()
        self._pause_requested = False
        self._cancel_requested = False
        self._scope = ScopeProgress()
        self._started = time.monotonic()
        self.progress.show()
        self.progress_text.show()
        self.progress_text.setText("Starting…")
        self.status.setText("Compressing the database's records in short, checked steps…")
        service = self._service()
        stop = self._stop
        self._activity_job.label = "Compressing database records"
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
            self.progress_text.setText("Pausing after the current step…")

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
            "Making the database smaller",
            done=scope.done if scope.started else 0,
            total=scope.total,
            unit="records",
        ):
            return
        self._pause_requested = False
        self._cancel_requested = True
        self._stop.set()
        self.progress_text.setText("Cancelling after the current step…")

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
        self.progress_text.setText(" · ".join(part for part in (line, text, left) if part))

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
        self.progress_text.setText("Scheduling the smaller copy…")
        self.status.setText("Compressed. Now scheduling the smaller copy for the next start…")
        self._activity_job.label = "Scheduling database compaction"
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
        if result.stopped and self._cancel_requested:
            self._cancel_requested = False
            self.status.setText(
                f"Cancelled. {int(document['rows_converted']):,} records compressed so far "
                f"({saved} saved) stay compressed; nothing is lost."
            )
            self.progress_text.setText("Cancelled · the records compressed so far are kept")
            self.continue_button.hide()
            return
        if result.stopped:
            self.status.setText(
                f"Paused. {int(document['rows_converted']):,} records compressed so far "
                f"({saved} saved); nothing is lost. Continue picks up where it left off."
            )
            self.progress_text.setText("Paused · the records compressed so far are kept")
            self.continue_button.show()
            self.continue_button.setEnabled(True)
            return
        self.progress.setValue(1000)
        self.progress_text.setText(
            f"{int(document['rows_converted']):,} records compressed, {saved} freed inside "
            "the database"
        )
        self.start_compaction()

    def show_compacted(self, result: dict[str, Any]) -> None:
        self.compacted = result
        self._window.shell.announce(
            "Database compaction scheduled",
            "BeatNeat will write and check the smaller copy at the next launch.",
            elapsed_seconds=time.monotonic() - self._started,
        )
        self.progress.setRange(0, 1000)
        self.progress.setValue(1000)
        self.status.setText(
            f"Done. The database becomes about {format_bytes(int(result['size_bytes']))} (now "
            f"{format_bytes(int(result['source_bytes']))}) when BeatNeat next starts with no "
            "other BeatNeat process running (stop the automation server too): the start "
            "writes the smaller copy, checks it and swaps it in, a few minutes for a large "
            "database. The current file is kept beside it as "
            "inventory-before-compaction-<time>.sqlite3; you can remove it once you are happy."
        )
        self.progress_text.setText(msg.RECOVERY_DB_FINISH())
        self.confirm_button.setEnabled(False)
        controls = getattr(self._window, "settings_controls", None)
        group = getattr(controls, "database_size_settings", None)
        if group is not None:
            group.refresh(self._database_path)
            group.size_status.setText(
                group.size_status.text() + " · made smaller at the next start"
            )

    @Slot(str, str)
    def _on_failed(self, phase: str, message: str) -> None:
        detail = safe_status_error(message)
        self._window.activity_controller.mark_stale()
        if phase != "preview":
            self._window._show_operation_failure("Database maintenance could not finish", detail)
        if phase == "preview":
            self.status.setText(f"The preview could not be completed: {detail}")
        elif phase == "compress":
            self.status.setText(
                f"Compression could not go on: {detail} Nothing is lost; the step that failed was "
                "not kept. Continue tries again."
            )
            self.continue_button.show()
            self.continue_button.setEnabled(True)
        else:
            self.status.setText(
                f"The smaller copy could not be scheduled: {detail} The database is unchanged "
                "and compressed; try again later."
            )
        self.status.setToolTip(detail)

    def done(self, result: int) -> None:
        # A preview is not wanted any more; a compression stops after its current step.
        if self._runner.busy and self._runner.phase == "preview":
            self._runner.discard()
        elif self._runner.busy and self._runner.phase == "compress":
            self._pause_requested = True
            self._stop.set()
        super().done(result)


def open_make_smaller_dialog(window: MainWindow) -> MakeDatabaseSmallerDialog | None:
    """Open the dialog (one at a time) and start its preview."""

    group = getattr(getattr(window, "settings_controls", None), "database_size_settings", None)
    if window._safe_mode:
        if group is not None:
            group.size_status.setText("Making the database smaller is off in Safe Mode")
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
    "open_make_smaller_dialog",
    "preview_lines",
]
