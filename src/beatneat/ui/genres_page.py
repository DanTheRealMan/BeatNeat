"""Tools > Tags and names > Genres: audit, review, preview, apply and undo.

* **Audit** reads the plan off the GUI thread (``library.genres.repair.plan``): the counts
  by reason (junk genre, no genre, minority spelling, merged name, several genres in one value,
  descriptor, Holiday) and by source (MusicBrainz, the earliest backup, a mirror copy, ...), the
  files no source can fill, the tracks that get several genres, and the space the backups need
  in the recovery folder; then a table of path, current genres, proposed genres, source and
  evidence (MusicBrainz rows name their release), filtered by reason and source.
* **Choose genres…** (0.8.36 part LM; or a double-click on a track) is the pre-review's pick:
  a list of the track's proposed genres (ticked) and the other genres its evidence names
  (unticked); the preview binds the ticked ones (``genre_choices``). Under Genres per track =
  One genre, one is picked.
* **Preview** checks the writable rows. **Apply…** shows the one write confirmation:
  the counts, a sample of each source and the backups' size. Confirming runs
  ``.execute`` in batches with a progress line ("31,700 of 85,738 files done · 37% · about 1 h
  20 min left · done around 15:40", the share of the whole repair counted before it starts, the
  time left from the measured rate with paused time left out), **Pause** (0.8.61: ends after
  the batch being written and keeps the rest of the confirmed repair, so the repair lets go of
  the Library), **Continue** (repairs the rest with the same confirmation) and **Cancel** (asks
  first; ends after the batch being written and forgets the rest; what was written stays, with
  its Undo). There is no Stop.

0.8.22: the repair is a ``WindowJob`` (key ``genre_repair``) with the shared controls
(``ui/job_controls.py``: Pause, Continue and Cancel, the same words and tooltips as every long
job),
its line comes from the shared model (``application/job_progress.py``), and it joins the main
window's activity strip (``MainWindow.register_tool_job``). The repair keeps running while the
user browses other tools. Every batch uses the existing metadata transaction with verified backup,
journal and Undo.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.job_progress import (
    ETA_MIN_FRACTION,
    ETA_MIN_ITEMS,
    duration_left_text,
    eta_text,
    percent_of,
)
from beatneat.application.job_progress import progress_text as shared_progress_text
from beatneat.db.engine import SessionFactory
from beatneat.domain.genre_hierarchy import HIERARCHY_REASON, HIERARCHY_SOURCE
from beatneat.domain.genre_restore import REASON_LABELS, SOURCE_LABELS
from beatneat.messages import display_date, display_number, viewing_draft
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import ask_at_click, report_blocker, set_action_blocker
from beatneat.ui.job_choices import guard_start
from beatneat.ui.job_controls import JobControlBar
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_fit import TableFit, fit_table
from beatneat.ui.table_widgets import remember_table_layout
from beatneat.ui.theme_restyle import restyle
from beatneat.ui.tool_run import (
    STEP_APPLY,
    STEP_AUDIT,
    STEP_PREVIEW,
    STEP_REVIEW,
    STEP_UNDO,
    StepIndicator,
)
from beatneat.ui.window_jobs import JobControls, WindowJob
from beatneat.ui.write_access_question import SameClick, WriteBlocked
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService

PAGE_ROWS: Final = 500
SAMPLE_ROWS: Final = 6
HIERARCHY_HOLDS: Final = {
    "content_label": words.GENRE_HOLD_CONTENT,
    "genre_rules": words.GENRE_HOLD_RULES,
    "one_genre": words.GENRE_HOLD_SINGLE,
}
_HEADERS: Final = (
    words.TOOL_ADAPTER_FILE,
    words.GENRE_CURRENT,
    words.GENRE_PROPOSED,
    words.WHY_SOURCE,
    words.TOOL_ADAPTER_EVIDENCE,
)
# Saved table layouts use the original English IDs in every language.
COLUMNS: Final = tuple(header.text for header in _HEADERS)
RESULTS_FIT: Final = TableFit(
    elastic={0: 12, 1: 10, 2: 12, 3: 10, 4: 16},
    weights={0: 2.0, 2: 2.0, 4: 3.0},
)
# 0.8.36 part LM: how a list of genres reads in the window.
GENRE_JOINER: Final = " · "
WHAT_IT_DOES: Final = words.GENRE_EXPLAIN.text

_REASON_MESSAGES: Final = {
    "junk": words.GENRE_REASON_JUNK,
    "missing": words.GENRE_REASON_MISSING,
    "spelling": words.GENRE_REASON_SPELLING,
    "merge": words.GENRE_REASON_MERGE,
    "list": words.GENRE_REASON_LIST,
    "descriptor": words.GENRE_REASON_DESCRIPTOR,
    "holiday": words.GENRE_REASON_HOLIDAY,
    "refused": words.GENRE_REASON_REFUSED,
    "lost": words.GENRE_REASON_LOST,
    "hierarchy": words.GENRE_REASON_HIERARCHY,
}
_SOURCE_MESSAGES: Final = {
    "backups": words.GENRE_SOURCE_BACKUPS,
    "mirrors": words.GENRE_SOURCE_MIRRORS,
    "spelling": words.GENRE_SOURCE_SPELLING,
    "merge": words.GENRE_SOURCE_MERGE,
    "value": words.GENRE_SOURCE_VALUE,
    "album_title": words.GENRE_SOURCE_ALBUM,
    "none": words.GENRE_SOURCE_NONE,
    "musicbrainz_hierarchy": words.GENRE_SOURCE_TREE,
}
# Only complete built-in explanations are recognized. Leave other recorded notes whole.
_NOTES: Final = {
    note.text: note
    for note in (
        words.GENRE_TREE_NOTE,
        words.GENRE_STYLE_NOTE,
        words.GENRE_NOTE_MERGE,
        words.GENRE_NOTE_SPELLING,
        words.GENRE_NOTE_ID3,
        words.GENRE_NOTE_NONE,
        words.GENRE_NOTE_FALLBACK,
        words.GENRE_NOTE_REFUSED,
        words.GENRE_NOTE_ONE,
        words.GENRE_NOTE_HOLIDAY,
    )
}


def _label(key: str, labels: Mapping[str, str]) -> str:
    messages = (
        _REASON_MESSAGES
        if labels is REASON_LABELS or labels is HIERARCHY_REASON
        else _SOURCE_MESSAGES
    )
    source = labels.get(key, key)
    message = messages.get(key)
    return message() if message and message.text == source else source


def _counts(counts: Mapping[str, int], labels: Mapping[str, str]) -> str:
    return ", ".join(
        f"{_label(key, labels)} {display_number(value)}" for key, value in counts.items()
    )


def duration_text(seconds: float) -> str:
    """'1 h 20 min', '12 min', 'under a minute' (the shared words without "about … left")."""

    if seconds < 30:
        return words.HOME_UNDER_MINUTE()
    text = duration_left_text(max(60.0, seconds))
    return text.removeprefix("about ").removesuffix(" left")


def progress_text(
    done: int,
    total: int,
    active_seconds: float,
    *,
    noun: str = "files",
    now: datetime | None = None,
) -> str:
    """'31,700 of 85,738 files done · 37% · about 1 h 20 min left · done around 15:40'.

    The share is of the whole scope counted before the work started; the time left is
    ``active_seconds`` (elapsed, paused time left out) / share done x share left, and
    "Estimating…" until about 3% or 20 items are done (0.8.61, the shared rule)."""

    if total <= 0:
        if viewing_draft():
            from beatneat.ui.home_running import _unit

            unit = "tracks" if noun in {"tracks planned", "tracks checked"} else noun
            return words.GENRE_EMPTY_PROGRESS(unit=_unit(unit))
        return f"0 of 0 {noun}"
    fraction = min(max(done / total, 0.0), 1.0)
    if viewing_draft():
        from beatneat.ui.home_running import _progress, eta_words

        template = {
            "tracks planned": words.GENRE_PLANNED_PROGRESS,
            "tracks checked": words.GENRE_CHECKED_PROGRESS,
        }.get(noun)
        text = (
            template(done=max(0, done), total=total, percent=percent_of(done, total) or 0)
            if template
            else _progress(done, total, noun)
        )
    else:
        text = shared_progress_text(done, total, noun)
    if 0 < fraction < 1 and active_seconds > 0:
        if fraction < ETA_MIN_FRACTION and done < ETA_MIN_ITEMS:
            return f"{text} · {words.HOME_ESTIMATING()}"
        left = active_seconds / fraction * (1 - fraction)
        estimate = eta_words(left, now) if viewing_draft() else eta_text(left, now=now)
        text += f" · {estimate}"
    elif fraction < 1:
        text += f" · {words.HOME_ESTIMATING()}"
    return text


def evidence_text(row: Mapping[str, Any]) -> str:
    """One line of a row's evidence: the release a MusicBrainz genre comes from, the mirror copy
    or backup a genre was read from, the rule behind a merge or spelling."""

    evidence = row.get("evidence") or {}
    if not isinstance(evidence, Mapping):
        return ""
    source = row.get("source")
    if source == "musicbrainz":
        release = evidence.get("release") or words.GENRE_RECORDING()
        date = evidence.get("release_date")
        return f"MusicBrainz: {release}" + (f" ({str(date)[:4]})" if date else "")
    if source == "mirrors":
        return words.GENRE_MIRROR(path=str(evidence.get("mirror") or evidence.get("path") or ""))
    if source == "backups":
        if evidence.get("kind") == "lost":
            # 0.8.37 part QX: genres an older write lost.
            lost = ", ".join(str(item) for item in evidence.get("lost") or ())
            recorded = str(evidence.get("occurred_at") or "")
            if not recorded:
                return words.GENRE_LOST(genres=lost)
            day = recorded[:10]
            if viewing_draft():
                try:
                    stamp = datetime.fromisoformat(recorded)
                except ValueError:
                    pass  # Keep the recorded fallback for older entries.
                else:
                    if len(recorded) > 10:
                        if stamp.tzinfo is None:
                            stamp = stamp.replace(tzinfo=UTC)
                        stamp = stamp.astimezone()
                    day = display_date(stamp.date())
            return words.GENRE_LOST_ON(day=day, genres=lost)
        if evidence.get("kind") == "journal":
            return words.GENRE_JOURNAL()
        return words.GENRE_BACKUP(path=str(evidence.get("backup") or ""))
    if evidence.get("kind") == "most_applicable":
        order = ", ".join(str(item) for item in evidence.get("order") or ())
        return words.GENRE_ORDER(genres=order)
    note = str(evidence.get("note") or "")
    sentence = note[:1].upper() + note[1:]
    message = _NOTES.get(sentence)
    return message() if message else sentence


def counts_text(counts: Mapping[str, Any]) -> str:
    """The plan's counts in plain words."""

    files = int(counts.get("files") or 0)
    if not files:
        return words.GENRE_CLEAN()
    reasons = _counts(counts.get("by_reason") or {}, REASON_LABELS)
    sources = _counts(counts.get("by_source") or {}, SOURCE_LABELS)
    lines = [
        words.GENRE_REVIEW(n=files, reasons=reasons),
        words.GENRE_SOURCES(sources=sources),
    ]
    parts = [words.GENRE_FILLABLE(n=int(counts.get("fillable") or 0))]
    for key, message in (
        ("several", words.GENRE_SEVERAL),
        ("refused", words.GENRE_REFUSED),
        ("replaced", words.GENRE_REPLACED),
        ("more_genres_possible", words.GENRE_MORE),
    ):
        if count := int(counts.get(key) or 0):
            parts.append(message(n=count))
    lines.append(" ".join(parts))
    return "\n".join(lines)


def recovery_text(recovery: Mapping[str, Any] | None) -> str:
    """The backups' space in the recovery folder."""

    if not recovery:
        return ""
    needed = int(recovery.get("backup_bytes_needed") or 0)
    text = words.GENRE_NEEDED(size=display_number(needed / 1e9, decimals=1))
    if recovery.get("folder_bytes_now") is not None:
        occupied = int(recovery["folder_bytes_now"]) / 1e9
        parts = [words.GENRE_OCCUPIED(size=display_number(occupied, decimals=1))]
        if limit := recovery.get("limit_bytes"):
            parts.append(words.GENRE_LIMIT(size=display_number(int(limit) / 1e9, decimals=0)))
        free = recovery.get("volume_free_bytes")
        if free is not None:
            parts.append(words.GENRE_FREE(size=display_number(int(free) / 1e9, decimals=0)))
        text += " (" + ", ".join(parts) + ")"
    if recovery.get("fits") is False:
        return text + ". " + words.GENRE_FULL()
    return text + "."


class PauseToken:
    """The repair's pause and end, shared with its thread (thread-safe), with the time paused."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._running = threading.Event()
        self._running.set()
        self._lock = threading.Lock()
        self._paused_at: float | None = None
        self.paused_seconds = 0.0

    def stop(self) -> None:
        self._stop.set()
        self.resume()

    def stopped(self) -> bool:
        return self._stop.is_set()

    def pause(self) -> None:
        if self._stop.is_set():
            return
        with self._lock:
            if self._paused_at is None:
                self._paused_at = time.monotonic()
        self._running.clear()

    def resume(self) -> None:
        with self._lock:
            if self._paused_at is not None:
                self.paused_seconds += time.monotonic() - self._paused_at
                self._paused_at = None
        self._running.set()

    @property
    def paused(self) -> bool:
        return not self._running.is_set() and not self._stop.is_set()

    def is_cancelled(self) -> bool:
        """Between batches: wait while paused; True when the repair should stop."""

        while not self._running.wait(0.1):
            if self._stop.is_set():
                return True
        return self._stop.is_set()


def move_genre(listing: QListWidget, step: int) -> None:
    """Move the current genre of the pick one place up (-1) or down (1); its tick stays."""

    row = listing.currentRow()
    target = row + step
    if row < 0 or not 0 <= target < listing.count():
        return
    item = listing.takeItem(row)
    listing.insertItem(target, item)
    listing.setCurrentRow(target)


class GenresPage(QWidget):
    """The five-step genre repair tool."""

    back_requested = Signal()
    help_requested = Signal(str)
    wrote = Signal()

    def __init__(
        self,
        service_factory: Callable[[], AutomationService],
        *,
        register_job: Callable[[WindowJob[QObject]], None] | None = None,
        parent: QWidget | None = None,
        session_factory: SessionFactory | None = None,
        write_blocked: WriteBlocked | None = None,
        genre_order_on: Callable[[], bool] = lambda: True,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("genresToolPage")
        self._service_factory = service_factory
        # 0.9.8 (owner ruling): the page opens in a read-only window. Each of its steps stores
        # what it finds (or writes), so each click asks whether to switch this window to
        # writing first.
        self._write_blocked = write_blocked
        # 0.9.8: Audit genre order needs Settings > Genres > Genre order (else it is refused).
        self._genre_order_on = genre_order_on
        # 0.9.8: the Undo step shows while nothing newer (an audit) was read after the repair.
        self._undo_current = False
        self._session_factory = session_factory
        self._plan: Mapping[str, Any] | None = None
        self._preview: Mapping[str, Any] | None = None
        self._undo_ids: list[str] = []
        self._continuation: tuple[str, int, bool] | None = None
        self._execution: tuple[str, int, bool] | None = None
        self._write_blocker: Callable[[], str | None] = lambda: None
        self._token: PauseToken | None = None
        self._started_at = 0.0
        self._closed = False
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_succeeded)
        self._runner.failed.connect(self._on_failed)
        self._runner.progress.connect(self._on_progress)
        # 0.8.22: the repair as a job with the shared controls and progress line. 0.8.61:
        # Pause ends after the batch being written and keeps the rest of the confirmed repair
        # (the repair lets go of the Library); Continue repairs the rest; Cancel forgets it.
        self.job: WindowJob[QObject] = WindowJob(
            "genre_repair",
            label=words.GENRE_JOB.text,
            controls=JobControls(
                pause=True,
                stop=True,
                continue_after_stop=True,
                pause_note=(words.GENRE_PAUSE_NOTE()),
                stop_note=(words.GENRE_STOP_NOTE()),
                continue_note=words.GENRE_CONTINUE_NOTE(),
                writes_files=True,
            ),
            busy=lambda: (
                self.running
                and (
                    self._runner.phase in {"plan", "read", "execute"}
                    or (self._runner.phase == "preview" and self._hierarchy_plan)
                )
            ),
            on_stop=self.stop,
            on_continue=self._continue_repair,
            continue_ready=lambda: self._continuation is not None and not self.running,
            on_state=self._job_state_changed,
            on_cancel=self._cancel_token,
            on_discard=self._forget_continuation,
        )
        register = register_job or getattr(parent, "register_tool_job", None)
        if callable(register):
            register(self.job)

        heading = QLabel(words.TOOLS_CATALOG_GENRES_NAME())
        heading.setObjectName("toolRunTitle")
        what = QLabel(words.GENRE_EXPLAIN())
        what.setObjectName("genresWhatLabel")
        what.setWordWrap(True)
        self.counts_label = QLabel(words.GENRE_START())
        self.counts_label.setObjectName("genresCountsLabel")
        self.counts_label.setProperty("typeStyle", "bodyStrong")
        self.counts_label.setWordWrap(True)
        self.recovery_label = QLabel("")
        self.recovery_label.setObjectName("genresRecoveryLabel")
        self.recovery_label.setProperty("typeStyle", "caption")
        self.recovery_label.setWordWrap(True)
        self.reason_filter = QComboBox()
        self.reason_filter.setObjectName("genresReasonFilter")
        self.reason_filter.setAccessibleName(words.GENRE_REASON())
        self.source_filter = QComboBox()
        self.source_filter.setObjectName("genresSourceFilter")
        self.source_filter.setAccessibleName(words.GENRE_SOURCE())
        self._set_audit_filters(hierarchy=False)
        self.reason_filter.currentIndexChanged.connect(self._filter_changed)
        self.source_filter.currentIndexChanged.connect(self._filter_changed)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setObjectName("genresPlanTable")
        self.table.setAccessibleName(words.GENRE_CHANGES())
        self.table.setHorizontalHeaderLabels([header() for header in _HEADERS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.cellDoubleClicked.connect(lambda row, _column: self.choose_genres(row))
        self.table.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        fit_table(self.table, RESULTS_FIT, default_widths=(220, 160, 220, 140, 280))
        remember_table_layout(
            self.table, self._session_factory, "genre-repair-results", column_ids=COLUMNS
        )
        self.progress_bar = QProgressBar()
        self.progress_bar.setObjectName("genresProgressBar")
        self.progress_bar.setAccessibleName(words.GENRE_PROGRESS())
        self.progress_bar.setVisible(False)
        self.status_label = QLabel("")
        self.status_label.setObjectName("genresStatusLabel")
        self.status_label.setProperty("typeStyle", "caption")
        self.status_label.setWordWrap(True)
        self.status_label.setAccessibleName(words.GENRE_STATUS())
        self.preview_label = QLabel()
        self.preview_label.setObjectName("genresPreviewDetails")
        self.preview_label.setTextFormat(Qt.TextFormat.PlainText)
        self.preview_label.setWordWrap(True)
        self.preview_label.setAccessibleName(words.GENRE_PREVIEW())
        self.preview_label.hide()

        self.steps = StepIndicator(write_step="Apply")
        if viewing_draft():
            for step_label in self.steps.labels:
                step_label.setWordWrap(True)
        self.plan_button = QPushButton(words.TOOL_RUN_AUDIT())
        self.plan_button.setObjectName("genresPlanButton")
        self.plan_button.setToolTip(words.GENRE_AUDIT_TIP())
        self.plan_button.clicked.connect(lambda: self.start_plan())
        self.order_audit_button = QPushButton(words.GENRE_ORDER_AUDIT())
        self.order_audit_button.setObjectName("genresOrderAuditButton")
        self.order_audit_button.setToolTip(words.GENRE_ORDER_TIP())
        self.order_audit_button.clicked.connect(lambda: self.start_plan(compare_hierarchy=True))
        self.preview_button = QPushButton(words.TOOL_RUN_PREVIEW())
        self.preview_button.setObjectName("genresPreviewButton")
        self.preview_button.setToolTip(words.GENRE_PREVIEW_TIP())
        self.preview_button.clicked.connect(self.start_preview)
        self.repair_button = QPushButton(words.TOOL_RUN_APPLY_BUTTON())
        self.repair_button.setObjectName("genresRepairButton")
        self.repair_button.setProperty("kind", "write")
        self.repair_button.setToolTip(words.GENRE_APPLY_TIP())
        self.repair_button.clicked.connect(self.apply_preview)
        self.undo_button = QPushButton(words.GENRE_UNDO_LAST())
        self.undo_button.setObjectName("genresUndoButton")
        self.undo_button.setProperty("kind", "write")
        self.undo_button.clicked.connect(self.undo_last_batch)
        # 0.8.36 part LM: the pre-review's pick of a track's genres.
        self.choose_button = QPushButton(words.GENRE_CHOOSE())
        self.choose_button.setObjectName("genresChooseButton")
        self.choose_button.setToolTip(words.GENRE_CHOOSE_TIP())
        self.choose_button.clicked.connect(lambda: self.choose_genres(self.table.currentRow()))
        self._choices: dict[str, list[str]] = {}
        # 0.8.36 part LM: rows read before 0.8.36 hold their first genre only.
        self.read_button = QPushButton(words.GENRE_READ())
        self.read_button.setObjectName("genresReadButton")
        self.read_button.setToolTip(words.GENRE_READ_TIP())
        self.read_button.clicked.connect(self.start_read)
        # 0.8.22: the shared controls (genresPauseButton, genresContinueButton,
        # genresCancelButton); the status line below shows the progress.
        self.controls_bar = JobControlBar("genres", lambda: [self.job], show_line=False)
        self.pause_button = self.controls_bar.pause_button
        self.continue_button = self.controls_bar.continue_button
        self.cancel_button = self.controls_bar.cancel_button
        back = QPushButton(words.TOOL_RUN_BACK())
        back.setObjectName("genresBackButton")
        back.setProperty("kind", "quiet")
        back.clicked.connect(self.back_requested)
        help_button = QPushButton(words.TOOL_RUN_HELP())
        help_button.setObjectName("genresHelpButton")
        help_button.setProperty("kind", "quiet")
        help_button.clicked.connect(lambda: self.help_requested.emit("tool-genres"))

        if viewing_draft():
            from beatneat.ui.documentation_rendering import FlowLayout

            filters: QHBoxLayout | FlowLayout = FlowLayout(center_rows=True)
            buttons: QHBoxLayout | FlowLayout = FlowLayout(center_rows=True)
        else:
            filters = QHBoxLayout()
            buttons = QHBoxLayout()
        filters.addWidget(QLabel(words.LIBRARY_SHOW()))
        filters.addWidget(self.reason_filter)
        filters.addWidget(self.source_filter)
        if isinstance(filters, QHBoxLayout):
            filters.addStretch(1)
        filters.addWidget(self.order_audit_button)
        buttons.addWidget(self.read_button)
        buttons.addWidget(self.plan_button)
        buttons.addWidget(self.choose_button)
        buttons.addWidget(self.preview_button)
        buttons.addWidget(self.repair_button)
        buttons.addWidget(self.undo_button)
        buttons.addWidget(self.controls_bar)
        if isinstance(buttons, QHBoxLayout):
            buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        header_row = QHBoxLayout()
        header_row.addWidget(back)
        header_row.addStretch(1)
        header_row.addWidget(help_button)
        layout.addLayout(header_row)
        layout.addWidget(heading)
        layout.addWidget(what)
        layout.addWidget(self.steps)
        layout.addWidget(self.counts_label)
        layout.addWidget(self.recovery_label)
        layout.addLayout(filters)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.preview_label)
        layout.addWidget(self.progress_bar)
        layout.addWidget(self.status_label)
        layout.addLayout(buttons)
        self._update_buttons()

    # -- state ---------------------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._runner.busy

    @property
    def writing(self) -> bool:
        return self.running and self._runner.phase in {"execute", "undo"}

    @property
    def paused(self) -> bool:
        return self._token is not None and self._token.paused

    @property
    def _hierarchy_plan(self) -> bool:
        return (self._plan or {}).get("kind") == "hierarchy"

    def _busy_reason(self) -> str:
        if not self.running:
            return ""
        return {
            "plan": words.GENRE_WAIT_PLAN,
            "read": words.GENRE_WAIT_READ,
            "preview": words.GENRE_WAIT_PREVIEW,
            "execute": words.GENRE_WAIT_EXECUTE,
            "undo": words.GENRE_WAIT_UNDO,
        }.get(self._runner.phase, words.GENRE_WAIT_OTHER)()

    def _update_buttons(self) -> None:
        running = self.running
        wait = self._busy_reason()
        fillable = int((self._plan or {}).get("counts", {}).get("fillable") or 0)
        set_action_blocker(self.plan_button, wait, enabled=not self._closed)
        self.plan_button.setText(
            words.TOOL_RUN_AGAIN()
            if self._plan is not None and not self._hierarchy_plan
            else words.TOOL_RUN_AUDIT()
        )
        set_action_blocker(
            self.order_audit_button,
            wait or ("" if self._genre_order_on() else words.GENRE_ORDER_OFF()),
            enabled=not self._closed,
        )
        set_action_blocker(self.read_button, wait, enabled=not self._closed)
        review_ready = not running and not self._closed
        set_action_blocker(
            self.choose_button,
            wait,
            enabled=review_ready and self._plan is not None and not self._hierarchy_plan,
        )
        audit_finished = not self._hierarchy_plan or (self._plan or {}).get("status") != "stopped"
        set_action_blocker(
            self.preview_button, wait, enabled=review_ready and fillable > 0 and audit_finished
        )
        self.repair_button.setEnabled(
            review_ready and bool((self._preview or {}).get("confirmation_id"))
        )
        phase = self._runner.phase if running else ""
        if phase == "execute" or self._continuation is not None:
            step = STEP_APPLY
        elif phase == "preview" or self._preview is not None:
            step = STEP_PREVIEW
        elif phase == "undo" or (self._undo_ids and self._undo_current):
            step = STEP_UNDO
        elif phase in {"plan", "read"}:
            step = STEP_AUDIT
        else:
            step = STEP_REVIEW if self._plan is not None else STEP_AUDIT
        if self.steps.current != step:
            self.steps.set_current(step)
        self.preview_button.setVisible(step != STEP_AUDIT)
        self.repair_button.setVisible(bool((self._preview or {}).get("confirmation_id")))
        # 0.9.8: the last batch's Undo stays offered after a new audit (not on step 5).
        self.undo_button.setVisible(
            bool(self._undo_ids) and step in {STEP_AUDIT, STEP_REVIEW, STEP_UNDO}
        )
        set_action_blocker(self.undo_button, wait, enabled=bool(self._undo_ids))
        for button, primary in (
            (self.plan_button, step == STEP_AUDIT),
            (self.preview_button, step == STEP_REVIEW),
        ):
            kind = "primary" if primary else "quiet"
            if button.property("kind") != kind:
                button.setProperty("kind", kind)
                restyle(button)
        self.controls_bar.refresh()
        self.controls_bar.setVisible(True)
        self.reason_filter.setEnabled(self._plan is not None and not running)
        self.source_filter.setEnabled(self._plan is not None and not running)

    def _set_audit_filters(self, *, hierarchy: bool) -> None:
        for combo, all_label, options in (
            (
                self.reason_filter,
                words.GENRE_EVERY_REASON(),
                HIERARCHY_REASON if hierarchy else REASON_LABELS,
            ),
            (
                self.source_filter,
                words.GENRE_EVERY_SOURCE(),
                HIERARCHY_SOURCE if hierarchy else SOURCE_LABELS,
            ),
        ):
            was_blocked = combo.blockSignals(True)
            try:
                combo.clear()
                combo.addItem(all_label, "")
                for key in options:
                    combo.addItem(_label(key, options), key)
            finally:
                combo.blockSignals(was_blocked)

    def _filters(self) -> tuple[list[str] | None, list[str] | None]:
        reason = str(self.reason_filter.currentData() or "")
        source = str(self.source_filter.currentData() or "")
        return ([reason] if reason else None, [source] if source else None)

    # -- plan ----------------------------------------------------------------------------------

    def _refused(self, action: str, retry: Callable[[], object], button: QPushButton) -> bool:
        """0.9.8 (owner ruling): a click while this window may not write: it says why and,
        read-only, asks whether to switch this window to writing (the click then starts
        again, unless what it was made on changed)."""

        blocked = self._write_blocked
        if blocked is None:
            return False

        def again() -> None:
            retry()

        def targets() -> tuple[object, ...]:
            # Read at the click and again before the retry (0.9.8: it compared the values
            # captured at the click with themselves).
            plan, preview = self._plan, self._preview
            return (
                None if plan is None else plan.get("plan_id"),
                None if preview is None else preview.get("confirmation_id"),
                self._filters(),
            )

        return blocked(action, SameClick(again, targets, button.text().replace("&", "")))

    def start_plan(self, plan_id: str | None = None, *, compare_hierarchy: bool = False) -> bool:
        """Plan (or page a kept plan) off the GUI thread."""

        if self._closed or report_blocker(self._busy_reason(), self.status_label.setText):
            return False
        # 0.9.8: a kept plan (another page of it, other filters) is only read: no question.
        if plan_id is None and self._refused(
            "audit genres",
            lambda: self.start_plan(plan_id, compare_hierarchy=compare_hierarchy),
            self.order_audit_button if compare_hierarchy else self.plan_button,
        ):
            return False
        self._discard_preview()
        factory = self._service_factory
        reasons, sources = self._filters() if plan_id else (None, None)
        token = PauseToken()
        self._token = token

        def work(progress: Callable[[int, int, str], None]) -> object:
            service = factory()
            if compare_hierarchy:
                return service.plan_genre_repair(
                    compare_hierarchy=True,
                    limit=PAGE_ROWS,
                    is_cancelled=token.is_cancelled,
                    progress=progress,
                )
            return service.plan_genre_repair(
                plan_id=plan_id,
                reasons=reasons,
                sources=sources,
                limit=PAGE_ROWS,
                is_cancelled=token.stopped,
                progress=progress,
            )

        started = self._runner.start("plan", work)
        if started:
            # 0.9.8: the audit is the job while it runs: its Pause and Cancel end it (they
            # were shown, and did nothing).
            self.job.begin(None)
            self._started_at = time.monotonic()
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setVisible(not plan_id)
            status = words.GENRE_COMPARING() if compare_hierarchy else (words.GENRE_READING())
            self.status_label.setText(status if not plan_id else "")
        self._update_buttons()
        return started

    def start_read(self) -> bool:
        """Read the genres of the rows read before 0.8.36, off the GUI thread."""

        if self._closed or report_blocker(self._busy_reason(), self.status_label.setText):
            return False
        if self._refused("read genres", self.start_read, self.read_button):
            return False
        self._discard_preview()
        factory = self._service_factory
        token = PauseToken()
        self._token = token

        def work(progress: Callable[[int, int, str], None]) -> object:
            return factory().read_genres(is_cancelled=token.stopped, progress=progress)

        started = self._runner.start("read", work)
        if started:
            self.job.begin(None)
            self._started_at = time.monotonic()
            self.progress_bar.setRange(0, 0)
            self.progress_bar.setVisible(True)
            self.status_label.setText(words.GENRE_READING_OLD())
        self._update_buttons()
        return started

    @Slot(int)
    def _filter_changed(self, _index: int) -> None:
        if self._plan is not None and not self.running:
            self.start_plan(str(self._plan["plan_id"]))

    def show_plan(self, plan: Mapping[str, Any]) -> None:
        if self._plan is None or self._plan.get("plan_id") != plan.get("plan_id"):
            self._choices = {}
        hierarchy = plan.get("kind") == "hierarchy"
        if hierarchy != self._hierarchy_plan:
            self._set_audit_filters(hierarchy=hierarchy)
        self._plan = plan
        counts = plan.get("counts") or {}
        if hierarchy:
            stats = plan.get("stats") or {}
            examined = int(stats.get("examined") or 0)
            total = int(stats.get("total") or 0)
            read_required = int(stats.get("read_required") or 0)
            suggested = int(counts.get("fillable") or 0)
            summary = words.GENRE_CHECKED(done=examined, total=total, count=suggested)
            if read_required:
                summary += " " + words.GENRE_REQUIRED(n=read_required)
            self.counts_label.setText(summary)
            self.recovery_label.clear()
        else:
            self.counts_label.setText(counts_text(counts))
            self.recovery_label.setText(recovery_text(plan.get("recovery")))
        rows: Sequence[Mapping[str, Any]] = plan.get("rows") or ()
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            held = row.get("held")
            picked = self._choices.get(str(row.get("record_id")))
            proposed = GENRE_JOINER.join(str(v) for v in picked or row.get("values") or ()) or "—"
            if picked is not None:
                proposed = words.GENRE_CHOICE(genres=proposed)
            elif row.get("choices"):
                proposed = words.GENRE_POSSIBLE(genres=proposed, n=len(row["choices"]))
            if held == "refused":
                proposed = words.GENRE_KEPT()
            elif held == "replaced":
                # 0.8.37 part QX: lost genres of a file whose first genre changed since.
                proposed = words.GENRE_LISTED(genres=proposed)
            current = GENRE_JOINER.join(
                str(value) for value in row.get("current_genres") or ()
            ) or str(row.get("current") or words.GENRE_REASON_MISSING())
            source = str(row.get("source"))
            details = evidence_text(row)
            if hierarchy and (hold := HIERARCHY_HOLDS.get(str(held))):
                details = " ".join(part for part in (hold(), details) if part)
            cells = (
                PureWindowsPath(str(row.get("path") or "")).name,
                current,
                proposed
                if hierarchy or row.get("proposed") or held == "refused"
                else words.GENRE_SOURCE_NONE(),
                _label(source, HIERARCHY_SOURCE if hierarchy else SOURCE_LABELS),
                details,
            )
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if column == 0:
                    item.setToolTip(str(row.get("path") or ""))
                elif column == 4:
                    evidence = row.get("evidence") or {}
                    item.setToolTip(str(evidence.get("path") or evidence.get("backup") or text))
                self.table.setItem(index, column, item)
        total = int(plan.get("rows_total") or 0)
        if total > len(rows):
            self.status_label.setText(words.GENRE_SHOWING(done=len(rows), total=total))
        self._update_buttons()

    # -- the pre-review's pick (0.8.36 part LM) -------------------------------------------------

    def genre_options(self, index: int) -> tuple[str, list[tuple[str, bool]]] | None:
        """The record id and the genres a row offers (ticked: what it writes now)."""

        if self._plan is None or self._hierarchy_plan:
            return None
        rows: Sequence[Mapping[str, Any]] = self._plan.get("rows") or ()
        if not 0 <= index < len(rows):
            return None
        row = rows[index]
        if not row.get("proposed") or row.get("held"):
            return None
        record = str(row.get("record_id"))
        values = [str(value) for value in row.get("values") or ()]
        choices = [str(value) for value in row.get("choices") or ()]
        chosen = self._choices.get(record, values)
        ticked = set(chosen)
        # 0.9.8: the genres picked come first, in the order picked (reopened, the pick listed
        # the row's own order, and OK wrote another main genre).
        offered = list(dict.fromkeys([*chosen, *values, *choices]))
        return record, [(name, name in ticked) for name in offered]

    def set_choice(self, record: str, genres: Sequence[str]) -> None:
        """Keep the user's pick for a row (an empty pick restores the row's own genres)."""

        self._discard_preview()
        if genres:
            self._choices[record] = list(genres)
        else:
            self._choices.pop(record, None)
        if self._plan is not None:
            self.show_plan(self._plan)

    def choose_genres(self, index: int) -> bool:
        """Open the pick for one row; True when the user changed it."""

        if report_blocker(self._busy_reason(), self.status_label.setText):
            return False
        found = self.genre_options(index)
        if found is None:
            self.status_label.setText(words.GENRE_SELECT())
            return False
        record, options = found
        single = (
            self._plan is not None
            and (self._plan.get("settings") or {}).get("genre_values") == "single"
        )
        dialog = QDialog(self)
        dialog.setObjectName("genresChooseDialog")
        dialog.setWindowTitle(words.GENRE_PICK())
        listing = QListWidget(dialog)
        listing.setObjectName("genresChooseList")
        listing.setAccessibleName(words.GENRE_OPTIONS())
        # 0.9.8: the order of the list is the order written ("in this order" was not true).
        listing.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        for name, ticked in options:
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
            listing.addItem(item)
        listing.setCurrentRow(0)
        hint = QLabel(words.GENRE_SINGLE() if single else words.GENRE_MULTIPLE())
        hint.setWordWrap(True)
        # 0.9.8: the order can be changed with the keyboard too (Move up and Move down, or
        # Alt+Up and Alt+Down), not only by dragging.
        order = QHBoxLayout()
        for step, text, name, keys in (
            (-1, words.GENRE_MOVE_UP(), "genresChooseUpButton", "Alt+Up"),
            (1, words.GENRE_MOVE_DOWN(), "genresChooseDownButton", "Alt+Down"),
        ):
            move = QPushButton(text, dialog)
            move.setObjectName(name)
            sequence = QKeySequence(keys)
            move.setToolTip(sequence.toString(QKeySequence.SequenceFormat.NativeText))
            move.clicked.connect(lambda _checked=False, step=step: move_genre(listing, step))
            shortcut = QShortcut(sequence, dialog)
            shortcut.activated.connect(lambda step=step: move_genre(listing, step))
            order.addWidget(move)
        order.addStretch(1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout = QVBoxLayout(dialog)
        layout.addWidget(hint)
        layout.addWidget(listing)
        layout.addLayout(order)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        picked = [
            listing.item(position).data(Qt.ItemDataRole.UserRole)
            for position in range(listing.count())
            if listing.item(position).checkState() == Qt.CheckState.Checked
        ]
        if single and len(picked) > 1:
            picked = picked[:1]
        self.set_choice(record, picked)
        return True

    # -- preview and repair --------------------------------------------------------------------

    def start_preview(self) -> bool:
        if (
            self._closed
            or report_blocker(self._busy_reason(), self.status_label.setText)
            or self._plan is None
            or (self._hierarchy_plan and self._plan.get("status") == "stopped")
        ):
            return False
        if self._refused("preview genre repairs", self.start_preview, self.preview_button):
            return False
        # 0.8.61: a paused repair asks first: Continue it, or Start over (it is forgotten).
        if self._continuation is not None and not guard_start(self, self.job):
            return False
        self._discard_preview()
        factory = self._service_factory
        plan_id = str(self._plan["plan_id"])
        reasons, sources = self._filters()

        shown = {str(row.get("record_id")) for row in self._plan.get("rows") or ()}
        choices = {key: value for key, value in self._choices.items() if key in shown} or None

        token = PauseToken() if self._hierarchy_plan else None

        def work(progress: Callable[[int, int, str], None]) -> object:
            service = factory()
            if token is not None:
                return service.preview_genre_repair(
                    plan_id=plan_id,
                    reasons=reasons,
                    sources=sources,
                    is_cancelled=token.stopped,
                    progress=progress,
                )
            return service.preview_genre_repair(
                plan_id=plan_id, reasons=reasons, sources=sources, genre_choices=choices
            )

        started = self._runner.start("preview", work)
        if started:
            if token is not None:
                self._token = token
                self.job.begin(None)
                self._started_at = time.monotonic()
                self.progress_bar.setRange(0, 0)
                self.progress_bar.show()
            self.status_label.setText(words.GENRE_CHECKING())
        self._update_buttons()
        return started

    def _discard_preview(self) -> None:
        self._preview = None
        self._continuation = None
        self.preview_label.clear()
        self.preview_label.hide()

    def apply_preview(self) -> None:
        if self._preview is not None and not self._refused(
            "repair genres", self.apply_preview, self.repair_button
        ):
            self.confirm_preview(self._preview)

    def confirmation_spec(
        self,
        preview: Mapping[str, Any],
        *,
        exact_paths: bool = False,
        synchronize_plex: bool = True,
    ) -> WriteConfirmationSpec:
        """The one write confirmation: the counts, a sample of each source, the backups."""

        count = int(preview.get("file_count") or 0)
        rows: list[ChangeRow] = []
        source_labels = HIERARCHY_SOURCE if preview.get("kind") == "hierarchy" else SOURCE_LABELS
        for source, samples in (preview.get("samples") or {}).items():
            for sample in samples if exact_paths else list(samples)[:SAMPLE_ROWS]:
                path = str(sample.get("path") or "")
                rows.append(
                    ChangeRow(
                        PureWindowsPath(path).name,
                        words.GENRE_FIELD(source=_label(str(source), source_labels)),
                        GENRE_JOINER.join(sample.get("current_genres") or ())
                        or sample.get("current")
                        or None,
                        GENRE_JOINER.join(sample.get("values") or ())
                        or sample.get("proposed")
                        or None,
                        kind="genres",
                        tooltip=f"{path}\n{evidence_text(sample)}"
                        if exact_paths
                        else evidence_text(sample),
                    )
                )
        sources = _counts(preview.get("by_source") or {}, source_labels)
        problems: list[str] = []
        recovery = preview.get("recovery") or {}
        if recovery.get("fits") is False:
            problems.append(recovery_text(recovery))
        held_orders = int(preview.get("hierarchy_held_count") or 0)
        if held_orders:
            problems.append(words.GENRE_HELD(n=held_orders))
        changed = int(preview.get("changed_since_plan") or 0)
        if changed:
            problems.append(words.GENRE_CHANGED(n=changed))
        # 0.8.x (unreleased; over_long_paths): paths too long to keep, found before any write.
        fitted = list(preview.get("renamed_to_fit") or [])
        for item in fitted[:SAMPLE_ROWS]:
            rows.append(
                ChangeRow(
                    str(item.get("from") or ""),
                    words.GENRE_SHORTENED(),
                    str(item.get("from") or "") or None,
                    str(item.get("to") or "") or None,
                    tooltip=f"{item.get('path')} → {item.get('target_path')}",
                )
            )
        for item in list(preview.get("path_skipped") or [])[:SAMPLE_ROWS]:
            name = PureWindowsPath(str(item.get("path") or "")).name
            problems.append(
                words.GENRE_SKIPPED(
                    file=name, reason=str(item.get("message") or item.get("reason"))
                )
            )
        skipped = int(preview.get("path_skipped_count") or 0)
        if skipped > SAMPLE_ROWS:
            problems.append(words.GENRE_SKIPPED_MORE(n=skipped - SAMPLE_ROWS))
        fitted_count = int(preview.get("renamed_to_fit_count") or 0)
        renamed = (
            f" {words.GENRE_RENAME(n=fitted_count)} " + str(preview.get("rename_note") or "")
            if fitted_count
            else ""
        )
        kept = words.GENRE_KEEP() if not fitted_count else words.GENRE_KEEP_RENAME()
        return WriteConfirmationSpec(
            title=words.GENRE_TITLE(n=count),
            summary=(
                f"{kept} {words.GENRE_SOURCES(sources=sources)} {recovery_text(recovery)}{renamed}"
            ),
            rows=tuple(rows),
            steps=(
                words.GENRE_BATCH(),
                words.GENRE_VERIFY(),
                words.GENRE_SYNC(provider="Plex") if synchronize_plex else words.GENRE_RECORD(),
            ),
            confirm_label=words.GENRE_CONFIRM(n=count),
            problems=tuple(problems),
            unchanged=(
                (words.GENRE_TAGS(), words.AUDIO_TRIM_NAMES(), words.TOOL_ADAPTER_AUDIO())
                if not fitted_count
                else (words.GENRE_TAGS(), words.GENRE_OTHER_NAMES(), words.TOOL_ADAPTER_AUDIO())
            ),
            reversibility=words.GENRE_REVERSIBLE(),
        )

    def confirm_preview(
        self,
        preview: Mapping[str, Any],
        *,
        exact_paths: bool = False,
        synchronize_plex: bool = True,
        write_blocker: Callable[[], str | None] = lambda: None,
    ) -> bool:
        if self._closed or self.running:
            return False
        confirmation = preview.get("confirmation_id")
        if not confirmation:
            self.status_label.setText(words.GENRE_NONE())
            return False
        if reason := write_blocker():
            self.status_label.setText(reason)
            return False
        page_preview = preview is self._preview
        if not confirm_write(
            self,
            self.confirmation_spec(
                preview, exact_paths=exact_paths, synchronize_plex=synchronize_plex
            ),
        ):
            self.status_label.setText(words.GENRE_NO_WRITE())
            return False
        if page_preview and self._preview is not preview:
            self.status_label.setText(words.GENRE_STALE())
            return False
        if reason := write_blocker():
            self.status_label.setText(reason)
            return False
        self._write_blocker = write_blocker
        return self.start_execute(
            str(confirmation),
            int(preview.get("file_count") or 0),
            synchronize_plex=synchronize_plex,
        )

    def start_execute(
        self,
        confirmation_id: str,
        total: int,
        *,
        synchronize_plex: bool = True,
        continuing: bool = False,
    ) -> bool:
        if self._closed or self.running:
            return False
        factory = self._service_factory
        token = PauseToken()
        self._token = token
        self._execution = (confirmation_id, total, synchronize_plex)

        def work(progress: Callable[[int, int, str], None]) -> object:
            return factory().execute_genre_repair(
                confirmation_id=confirmation_id,
                synchronize_plex=synchronize_plex,
                is_cancelled=token.is_cancelled,
                progress=progress,
            )

        started = self._runner.start("execute", work)
        if started:
            self._discard_preview()
            already_done = min(total, self.job.progress.done) if continuing else 0
            self.job.begin(total, done=already_done)
            self._started_at = time.monotonic()
            self.progress_bar.setRange(0, max(1, total))
            self.progress_bar.setValue(already_done)
            self.progress_bar.setVisible(True)
            self.status_label.setText(self.job.line())
        self._update_buttons()
        return started

    def _continue_repair(self) -> bool:
        if self._continuation is None:
            return False
        if self._refused("repair genres", self._continue_repair, self.continue_button):
            return False
        if reason := ask_at_click(self._write_blocker()):
            self.status_label.setText(reason)
            return False
        confirmation, total, sync = self._continuation
        return self.start_execute(confirmation, total, synchronize_plex=sync, continuing=True)

    def undo_last_batch(self) -> None:
        if report_blocker(self._busy_reason(), self.status_label.setText):
            return
        if not self._undo_ids:
            self.status_label.setText(words.GENRE_NO_UNDO())
            return
        if self._refused("undo the genre repair", self.undo_last_batch, self.undo_button):
            return
        spec = WriteConfirmationSpec(
            title=words.GENRE_UNDO_TITLE(),
            summary=words.GENRE_UNDO_SUMMARY(),
            rows=(),
            steps=(words.GENRE_UNDO_VERIFY(),),
            confirm_label=words.GENRE_UNDO_BATCH(),
        )
        operation_id = self._undo_ids[-1]
        if confirm_write(self, spec) and not self.running and self._undo_ids[-1:] == [operation_id]:
            self._discard_preview()
            factory = self._service_factory
            if self._runner.start(
                "undo", lambda _progress: factory().undo_genre_repair(operation_id)
            ):
                # 0.9.8: the Undo says that it runs (it showed nothing until it ended).
                self.progress_bar.setRange(0, 0)
                self.progress_bar.setVisible(True)
                self.status_label.setText(words.GENRE_UNDOING())
            self._update_buttons()

    def toggle_pause(self) -> None:
        """Pause, or Continue while paused (the shared job controls)."""

        if self.job.state in {"stopped", "paused"} and not self.running:
            self.job.continue_()
        elif self._token is not None and self.running:
            self.job.pause()
        self._update_buttons()

    def _job_state_changed(self, state: str) -> None:
        if state in {"stopping", "cancelling"} and self._runner.phase in {
            "plan",
            "read",
            "preview",
        }:
            # 0.9.8: an audit ends at once and shows what it read.
            self.status_label.setText(words.GENRE_AUDIT_STOPPING())
        elif state == "stopping":
            self.status_label.setText(words.GENRE_PAUSING())
        elif state == "cancelling":
            self.status_label.setText(words.GENRE_CANCELLING())
        elif state == "running":
            self.status_label.setText(words.GENRE_CONTINUING())
        self._update_buttons()

    def stop(self) -> None:
        """End after the batch being written, keeping the rest for Continue (0.8.61: what
        Pause does; the window closing too)."""

        if self._token is not None and self.running:
            self._token.stop()
            if self.job.state == "running":
                self.job.state = "stopping"
                self._job_state_changed("stopping")
        self._update_buttons()

    def _cancel_token(self) -> None:
        """0.8.61: Cancel (asked first): end after the batch being written."""

        if self._token is not None and self.running:
            self._token.stop()

    def _forget_continuation(self) -> None:
        """0.8.61: after a Cancel nothing is left to continue."""

        self._continuation = None
        if not self.running:
            self._update_buttons()

    # -- results -------------------------------------------------------------------------------

    def _active_seconds(self) -> float:
        paused = self._token.paused_seconds if self._token is not None else 0.0
        return max(0.0, time.monotonic() - self._started_at - paused)

    @Slot(str, int, int, str)
    def _on_progress(self, phase: str, done: int, total: int, text: str) -> None:
        if self._closed:
            return
        if total > 0:
            if phase == "execute":
                done = max(self.job.progress.done, done)
                self.job.advance(done, total)
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(done)
        if self.paused:
            return
        if phase == "execute":
            # The shared line: the share of the whole repair and the smoothed time left.
            self.status_label.setText(self.job.line())
        elif phase in {"plan", "preview"} and total > 0:
            noun = "tracks planned" if phase == "plan" else "tracks checked"
            self.status_label.setText(progress_text(done, total, self._active_seconds(), noun=noun))
        else:
            self.status_label.setText(text)

    def _end_audit_job(self, phase: str) -> None:
        if phase in {"plan", "read", "preview"} and self.job.state in {
            "running",
            "stopping",
            "cancelling",
        }:
            self.job.state = "finished"
            self.job.progress.pause()

    @Slot(str, object)
    def _on_succeeded(self, phase: str, result: object) -> None:
        self._end_audit_job(phase)
        if phase == "execute":
            document = result if isinstance(result, Mapping) else {}
            stopped = document.get("status") == "stopped"
            cancelled = self.job.cancel_requested
            self._continuation = (
                self._execution if stopped and document.get("resume") and not cancelled else None
            )
            self._execution = None
            self.job.state = "finished" if cancelled or not stopped else "stopped"
            self.job.progress.pause()
        self._token = None
        if self._closed:
            return
        self.progress_bar.setVisible(False)
        document = result if isinstance(result, Mapping) else {}
        if phase == "plan":
            self.status_label.setText(
                words.GENRE_PLANNED() if document.get("status") == "planned" else ""
            )
            # 0.9.8: a new audit is the step now, not the last repair's Undo.
            self._undo_current = False
            self.show_plan(document)
        elif phase == "preview":
            self._preview = document
            if document.get("confirmation_id"):
                count = int(document.get("file_count") or 0)
                spec = self.confirmation_spec(document)
                self.preview_label.setText("\n".join((spec.summary, *spec.problems)))
                self.preview_label.show()
                self.status_label.setText(words.GENRE_READY(n=count))
            else:
                held = int(document.get("hierarchy_held_count") or 0)
                self.status_label.setText(
                    words.GENRE_BLOCKED(n=held) if held else words.GENRE_NONE()
                )
        elif phase == "execute":
            self.status_label.setText(result_text(document, cancelled=self._continuation is None))
            undo = document.get("undo") or {}
            if undo.get("available"):
                self._undo_ids.extend(str(key) for key in undo.get("operation_ids") or ())
                self._undo_current = True
            if document.get("written"):
                self.wrote.emit()
        elif phase == "read":
            self.status_label.setText(read_text(document))
        elif phase == "undo":
            self._undo_ids.pop()
            count = int(document.get("restored_count") or 0)
            self.status_label.setText(words.GENRE_RESTORED(n=count))
            self.wrote.emit()
        self._update_buttons()

    @Slot(str, str)
    def _on_failed(self, phase: str, message: str) -> None:
        self._end_audit_job(phase)
        if phase == "execute":
            self._execution = None
            self.job.state = "stopped"
            self.job.progress.pause()
        self._token = None
        if self._closed:
            return
        self.progress_bar.setVisible(False)
        failure = {
            "plan": words.GENRE_FAIL_PLAN,
            "preview": words.GENRE_FAIL_PREVIEW,
            "execute": words.GENRE_FAIL_EXECUTE,
            "read": words.GENRE_FAIL_READ,
            "undo": words.GENRE_FAIL_UNDO,
        }.get(phase)
        self.status_label.setText(
            failure(message=message)
            if failure
            else words.GENRE_FAIL_OTHER(phase=phase, message=message)
        )
        self._update_buttons()

    def shutdown(self) -> None:
        """The main window is closing: stop the repair; later results go nowhere."""

        self._closed = True
        if self._token is not None:
            self._token.stop()
        self._runner.discard()
        self.hide()


def read_text(result: Mapping[str, Any]) -> str:
    """0.8.36 part LM: what Read every genre found, in plain words."""

    stored = int(result.get("stored") or 0)
    several = int(result.get("several_genres") or 0)
    remaining = int(result.get("remaining") or 0)
    if not int(result.get("selected") or 0):
        return words.GENRE_ALL_READ()
    parts = [words.GENRE_READ_RESULT(count=stored, several=several)]
    if remaining:
        parts.append(words.GENRE_READ_LEFT(n=remaining))
    parts.append(words.GENRE_READ_NEXT())
    return " ".join(parts)


def result_text(result: Mapping[str, Any], *, cancelled: bool = False) -> str:
    """The finished line of a repair (``cancelled``: a Cancel ended it, so nothing is left to
    continue)."""

    written = int(result.get("written") or 0)
    remaining = int(result.get("remaining") or 0)
    parts = [words.GENRE_WRITTEN(n=written)]
    outcomes = result.get("outcomes") or {}
    changed = int(outcomes.get("changed_since_preview") or 0)
    if changed:
        parts.append(words.GENRE_CHANGED_PREVIEW(n=changed))
    failed = int(outcomes.get("failed") or 0)
    if failed:
        parts.append(words.GENRE_FAILED(n=failed))
    # 0.8.x (unreleased; over_long_paths): renamed to fit, and left out with a reason.
    fitted = int(result.get("renamed_to_fit_count") or 0)
    if fitted:
        parts.append(words.GENRE_FITTED(n=fitted))
    refused = int(result.get("refused_count") or 0) - changed
    if refused > 0:
        parts.append(words.GENRE_EXCLUDED(n=refused))
    if result.get("status") == "stopped" and cancelled and result.get("resume"):
        parts.append(words.GENRE_CANCELLED(n=remaining))
    elif result.get("status") == "stopped":
        parts.append(words.GENRE_PAUSED(n=remaining))
        if result.get("stop_reason") == "recovery_capacity":
            parts.append(words.GENRE_CAPACITY())
    parts.append(words.GENRE_UNDO_INFO())
    return " ".join(parts)


__all__ = [
    "GenresPage",
    "PauseToken",
    "counts_text",
    "duration_text",
    "evidence_text",
    "progress_text",
    "recovery_text",
    "result_text",
]
