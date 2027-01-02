"""Read cover facts: the desktop's page for the cover facts read (0.8.14).

The Albums view flags Small cover and Mixed covers from each track's cover facts (what its
embedded picture is: size, type, SHA-256, difference hash). This page reads them for the
Library files that have none (``automation/cover_facts_runs``: the tag picture only, never the
audio; no file changes) and says how far the Library is covered.

0.9.9: ``CoverFactsPage`` stands on the shared frame of the tool pages (``ToolShell``):

* the coverage card: how much of the Library has cover facts, how many tracks are left, how many
  changed since they were read, and when a read last stored some (read off the window's thread);
* one button, **Read N tracks**. It is off when nothing is left to read, and gone while a read
  runs or is paused: then **Pause**, **Continue** and **Cancel…** (it asks first) stand in the
  running line;
* the result card: the finished read's sentence, and the albums it found a small cover or mixed
  covers in, each with a button that opens Albums on them.

0.8.62 (Pause keeps the progress on disk, lets go of the workers and the
writer, and survives a restart): the read is an operation run, ``library.cover_facts.read``
(``CoverFactsRead``), in this window's own service while it holds the writer, else on the
automation server, like the API's, MCP's and the command line's read. So:

* **Pause** ends the run's segment after the files being read; the facts read are stored, the
  read's workers stop, and the paused run stays in the database. **Continue** (here, in the
  activity strip, on Home, also after a restart) reads exactly the files still missing, and the
  line goes on over the whole read.
* **Cancel** ends the read and discards its place: the facts already read stay stored (they are
  results), and the next start reads the rest as a new read.
* Closing the main window pauses a read of its own service (``CoverFactsRead.shutdown``); a
  read on the automation server follows the server-job close setting.
* At start-up a read an earlier session left paused or interrupted is found (one small read off
  the GUI thread, ``CoverFactsRead.follow_paused``), so the activity strip offers its Continue.
* While a media write of this window runs, the read waits between files.

``facts_changed`` is emitted whenever a read ended after storing facts (paused, cancelled or
finished), so the Albums view can refresh its "covers read for N of M" line; ``finished_reading
(result)`` when a read finishes or is cancelled.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from contextlib import suppress
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.messages import display_number
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import set_action_blocker
from beatneat.ui.operation_run_job import OperationRunJob, ServerFactory
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_scope import SongScope
from beatneat.ui.tool_shell import ToolShell
from beatneat.ui.tool_status_line import Tone
from beatneat.ui.tool_steps import PAGE_CHECK, PAGE_REVIEW, PAGE_SCOPE
from beatneat.ui.wrapping_row import EqualColumnsLayout

if TYPE_CHECKING:
    from sqlalchemy.orm import Session, sessionmaker

    from beatneat.automation.service import AutomationService

WRITE_POLL_MS: Final = 1_000
# The read as an operation run (``automation/cover_facts_runs.OPERATION``) and its job.
OPERATION: Final = "library.cover_facts.read"
JOB_KEY: Final = "cover_facts_read"
JOB_LABEL: Final = words.COVERS_FACTS_JOB.text
# How long closing the window waits for a read of its own service to pause.
CLOSE_WAIT_SECONDS: Final = 5.0
RESULT_WIDTH: Final = 160
_ACTIVE: Final = frozenset({"queued", "running"})
_FOLLOWED: Final = frozenset({"queued", "running", "paused", "interrupted"})
WHAT_IS_READ: Final = words.COVERS_FACTS_ABOUT.text
# The outcomes of a track whose cover is known after its read, and of one that nobody can read.
_KNOWN: Final = ("picture", "no_picture")
_UNREADABLE: Final = ("picture_unreadable", "tag_unreadable")


def coverage_text(coverage: Mapping[str, Any] | None) -> str:
    """'Covers read for 120,345 of 147,907 tracks · last read today 22:10' (local time)."""

    if not coverage:
        return words.COVERS_FACTS_COUNTING()
    total = _count(coverage, "tracks_in_scope")
    text = words.COVERS_FACTS_COVERAGE(covered=_covered(coverage), n=total)
    changed = int(coverage.get("tracks_changed_since_read") or 0)
    if changed:
        # 0.8.15: stale facts, counted apart; a read reads them again.
        text += words.COVERS_FACTS_CHANGED(n=changed)
    last = coverage.get("last_read_at")
    if isinstance(last, str) and last:
        from beatneat.ui.home_workspace import format_when

        with suppress(ValueError):
            text += words.COVERS_FACTS_LAST(when=format_when(datetime.fromisoformat(last)))
    more = [*_not_read(coverage), *_gone(coverage)]
    return " ".join((f"{text}." if more else text, *more))


def _count(document: Mapping[str, Any], key: str) -> int:
    return int(document.get(key) or 0)


def _covered(coverage: Mapping[str, Any]) -> int:
    """The tracks whose cover is known. 0.9.9: not one whose tag or picture could not be read."""

    known = _count(coverage, "tracks_with_facts") - _count(coverage, "tracks_unreadable")
    return max(0, min(_count(coverage, "tracks_in_scope"), known))


def _unreadable(coverage: Mapping[str, Any]) -> int:
    """The tracks nobody could read: their tag or picture, or the whole file at the scan."""

    return _count(coverage, "tracks_unreadable") + _count(coverage, "scan_errors")


def percent_covered(coverage: Mapping[str, Any]) -> int:
    """How much of the Library has cover facts. 100 only when the cover of every track is known:
    none is left to read and none could not be read."""

    total = _count(coverage, "tracks_in_scope") + _count(coverage, "scan_errors")
    return _covered(coverage) * 100 // total if total else 0


def _not_read(coverage: Mapping[str, Any]) -> list[str]:
    """0.9.9: the tracks and files whose cover is not known although no read takes them, each
    reason a sentence: also those of earlier reads and those the last scan left out."""

    return [
        message(n=count)
        for key, message in (
            ("tracks_unreadable", words.COVER_FACTS_CANT_READ),
            ("scan_errors", words.COVER_FACTS_SCAN_ERRORS),
            ("not_found", words.COVER_FACTS_NOT_FOUND),
        )
        if (count := _count(coverage, key))
    ]


def _gone(coverage: Mapping[str, Any]) -> list[str]:
    """0.9.9: how many files somebody deleted or moved since (``db/left_out_files.py``). Nobody
    has to do anything about them, so they stand against nothing the page says."""

    return [words.TAGS_GONE(n=gone)] if (gone := _count(coverage, "gone")) else []


def _library_counts(result: Mapping[str, Any]) -> dict[str, Any] | None:
    """The Library's counts after a read (they hold the tracks of earlier reads too), with at
    least the tracks this read itself could not read; None when the read brought none."""

    counts, outcomes = result.get("coverage"), result.get("by_outcome")
    if not isinstance(counts, Mapping):
        return None
    met = outcomes if isinstance(outcomes, Mapping) else {}
    bad = sum(_count(met, key) for key in _UNREADABLE)
    return {**counts, "tracks_unreadable": max(bad, _count(counts, "tracks_unreadable"))}


def every_cover_known(coverage: object) -> bool:
    """Whether the cover of every track of the Library is known. Only then may the page say
    "every track" or "no album"."""

    return (
        isinstance(coverage, Mapping)
        and _count(coverage, "tracks_in_scope") > 0
        and not _count(coverage, "tracks_without_facts")
        and not _not_read(coverage)
    )


def _nothing_left(coverage: Mapping[str, Any]) -> str:
    """Why there is no track to read."""

    if not (more := _not_read(coverage)):
        return words.COVERS_FACTS_ALREADY()
    return " ".join((words.COVER_FACTS_NO_MORE(), *more))


def _read_note(job: OperationRunJob) -> str:
    """What the read says beside its numbers: that it waits for a write, or a text of its own.
    The numbers ("Read 5 of 12 tracks.") stand in the running line already."""

    if job.run.get("control") == "pause":
        return words.COVERS_FACTS_PAUSING()
    if job.run.get("control") == "cancel":
        return words.COVERS_FACTS_STOPPING()
    progress = job.run.get("progress") or {}
    detail = str(progress.get("message") or "")
    done, total = progress.get("done"), progress.get("total")
    if not detail and not total:
        return words.COVERS_FACTS_CHOOSING()
    if detail == words.COVERS_FACTS_WRITING.text:
        return words.COVERS_FACTS_WRITING()
    if type(total) is int and detail in {
        f"Reading the cover facts of {total:,} {'track' if total == 1 else 'tracks'}.",
        f"Read {done:,} of {total:,} tracks." if type(done) is int else "",
    }:
        return ""
    return detail


class CoverFactsRead(QObject):
    """The window's cover facts read: an operation run it follows (see the module).

    It outlives the Read cover facts window (the activity strip and Home follow it), and is made
    by the main window. ``run_job`` is the ``OperationRunJob``; its ``job`` is the activity
    strip's."""

    def __init__(
        self,
        service_factory: Callable[[], AutomationService],
        *,
        writes_running: Callable[[], bool] | None = None,
        server_factory: ServerFactory = lambda: None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._factory = service_factory
        self._writes_running = writes_running
        # Set on the GUI thread while a media write of the window runs; read by the run.
        self._writes = threading.Event()
        self._closed = False
        self.run_job = OperationRunJob(
            self,
            self._service,
            OPERATION,
            key=JOB_KEY,
            label=JOB_LABEL,
            unit="tracks",
            server_factory=server_factory,
            poll_milliseconds=500,
        )
        from beatneat.ui.cover_facts_idle import IdleCoverFacts

        self.idle = IdleCoverFacts(self, lambda: False)
        self._write_timer = QTimer(self)
        self._write_timer.setInterval(WRITE_POLL_MS)
        self._write_timer.timeout.connect(self._poll_writes)
        self.run_job.changed.connect(self._follow_writes)
        self._probe = TaskRunner(self)
        self._probe.succeeded.connect(self._on_probe)

    def _service(self) -> AutomationService:
        """This window's service (on a worker thread): its read waits for the window's writes."""

        service = self._factory()
        service.desktop_writes_running = self._writes.is_set
        return service

    @Slot()
    def _poll_writes(self) -> None:
        running = bool(self._writes_running()) if self._writes_running is not None else False
        if running:
            self._writes.set()
        else:
            self._writes.clear()

    @Slot()
    def _follow_writes(self) -> None:
        if self._closed:
            return
        if self.run_job.active:
            self._poll_writes()
            if not self._write_timer.isActive():
                self._write_timer.start()
        else:
            self._write_timer.stop()

    def follow_paused(self, session_factory: sessionmaker[Session]) -> None:
        """Look for the newest cover facts read (one row, off the GUI thread); one left
        paused or interrupted, or running elsewhere, is followed, so the activity strip and
        Home offer its Continue (after a restart)."""

        if self._closed or self._probe.busy or self.run_job.run:
            return

        def read(_progress: Any) -> tuple[str, str] | None:
            from sqlalchemy import text

            with session_factory() as session:
                row = session.execute(
                    text(
                        "SELECT run_id, status FROM operation_runs WHERE operation = :operation "
                        "ORDER BY submitted_at DESC LIMIT 1"
                    ),
                    {"operation": OPERATION},
                ).first()
            return None if row is None else (str(row[0]), str(row[1]))

        self._probe.start("cover_facts_probe", read)

    @Slot(str, object)
    def _on_probe(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, tuple) or self.run_job.run:
            return
        run_id, status = result
        if status in _FOLLOWED:
            self.run_job.attach(run_id)

    def shutdown(self) -> None:
        """The main window is closing: a read of its own service pauses before its next file
        and is waited for (a few seconds), so it is kept for Continue; later results go
        nowhere."""

        if self._closed:
            return
        self._closed = True
        self._write_timer.stop()
        self.idle.shutdown()
        self._probe.discard()
        self.run_job.pause_for_close(CLOSE_WAIT_SECONDS)
        self.run_job.shutdown()


class _Figure(QWidget):
    """A number with what it counts, below it."""

    def __init__(self, name: str, caption: str) -> None:
        super().__init__()
        self.setObjectName(name)
        self.setStyleSheet(f"QWidget#{name} {{ background: transparent; }}")
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.number = QLabel()
        self.number.setProperty("typeStyle", "heading")
        column.addWidget(self.number)
        self.caption = QLabel(caption)
        self.caption.setProperty("typeStyle", "caption")
        self.caption.setWordWrap(True)
        column.addWidget(self.caption)

    def show_count(self, count: int | None) -> None:
        self.number.setText("…" if count is None else display_number(count))
        self.setAccessibleName(f"{self.number.text()} {self.caption.text()}")


class CoverageCard(QFrame):
    """How much of the Library has cover facts, and what is left to read."""

    def __init__(self) -> None:
        super().__init__()
        # The frame of the shared line above a tool's results. Its words stand on the card, not
        # on boxes of the page's colour.
        self.setObjectName("toolPageSummary")
        self.setStyleSheet("QLabel, QWidget#coverFactsFigures { background: transparent; }")
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 10, 12, 10)
        column.setSpacing(8)
        self.headline_label = QLabel()
        self.headline_label.setObjectName("coverFactsHeadline")
        self.headline_label.setProperty("typeStyle", "heading")
        self.headline_label.setWordWrap(True)
        column.addWidget(self.headline_label)
        self.bar = QProgressBar()
        self.bar.setObjectName("coverFactsCoverageBar")
        self.bar.setAccessibleName(words.COVER_FACTS_COVERAGE_BAR())
        self.bar.setTextVisible(False)
        self.bar.setMaximumHeight(8)
        column.addWidget(self.bar)
        figures = QWidget()
        figures.setObjectName("coverFactsFigures")
        row = EqualColumnsLayout(figures, minimum=130)
        row.setSpacing(12)
        self.read = _Figure("coverFactsRead", words.COVER_FACTS_WITH())
        self.left = _Figure("coverFactsLeft", words.COVER_FACTS_WITHOUT())
        self.changed = _Figure("coverFactsChanged", words.COVER_FACTS_CHANGED())
        self.unreadable = _Figure("coverFactsUnreadable", words.COVER_FACTS_UNREADABLE())
        self._figures = (self.read, self.left, self.changed, self.unreadable)
        for figure in self._figures:
            row.addWidget(figure)
        column.addWidget(figures)
        self.last_label = QLabel()
        self.last_label.setObjectName("coverFactsLastRead")
        self.last_label.setProperty("typeStyle", "caption")
        self.last_label.setWordWrap(True)
        column.addWidget(self.last_label)
        note = QLabel(words.COVER_FACTS_NOTE())
        note.setObjectName("coverFactsNote")
        note.setProperty("typeStyle", "caption")
        note.setWordWrap(True)
        column.addWidget(note)
        self.settings_button = QPushButton(words.COVER_FACTS_SETTINGS())
        self.settings_button.setObjectName("coverFactsSettingsButton")
        self.settings_button.setProperty("kind", "quiet")
        self.settings_button.setProperty("actionIcon", "none")
        self.settings_button.setToolTip(words.COVER_FACTS_SETTINGS_TIP())
        column.addWidget(self.settings_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.show_coverage(None)

    def show_coverage(self, coverage: Mapping[str, Any] | None) -> None:
        self.setAccessibleName(coverage_text(coverage))
        self.bar.setVisible(bool(coverage))
        self.last_label.hide()
        if not coverage:
            self.headline_label.setText(coverage_text(None))
            for figure in self._figures:
                figure.show_count(None)
            return
        changed = int(coverage.get("tracks_changed_since_read") or 0)
        left = int(coverage.get("tracks_without_facts") or 0)
        percent = percent_covered(coverage)
        self.headline_label.setText(
            words.COVER_FACTS_PERCENT(percent=percent)
            if int(coverage.get("tracks_in_scope") or 0)
            else words.COVER_FACTS_NO_TRACKS()
        )
        self.bar.setRange(0, 100)
        self.bar.setValue(percent)
        self.read.show_count(_covered(coverage))
        self.unreadable.show_count(_unreadable(coverage))
        self.left.show_count(left - changed)
        self.changed.show_count(changed)
        small = []
        last = coverage.get("last_read_at")
        if isinstance(last, str) and last:
            from beatneat.ui.home_workspace import format_when

            with suppress(ValueError):
                small.append(words.COVER_FACTS_LAST(when=format_when(datetime.fromisoformat(last))))
        small.extend(sentence.rstrip(".") for sentence in _gone(coverage))
        self.last_label.setText(" · ".join(small))
        self.last_label.setVisible(bool(small))


class CoverFactsPage(ToolShell):
    """The Read cover facts page (see the module)."""

    facts_changed = Signal()
    finished_reading = Signal(object)
    # Albums, on "small_cover" or "mixed_covers"; Settings, on the cover facts.
    albums_requested = Signal(str)
    settings_requested = Signal()

    def __init__(
        self,
        service_factory: Callable[[], AutomationService],
        *,
        writes_running: Callable[[], bool] | None = None,
        read: CoverFactsRead | None = None,
        start_blocked: Callable[[Callable[[], None]], bool] | None = None,
        on_server: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(
            words.TOOLS_CATALOG_COVER_FACTS_NAME(),
            "cover-facts",
            description=words.COVER_FACTS_SUBTITLE(),
            touches=("reads",),
        )
        # 0.9.7: while another program writes, the page opens and shows the coverage; Start
        # and Continue ask whether to switch to writing when neither this window nor the
        # automation server can read (``WriterLeaseController.refuse_without_server``).
        self._start_blocked = start_blocked
        self._on_server = on_server
        self._service_factory = service_factory
        self._owns_read = read is None
        self.read = (
            read
            if read is not None
            else CoverFactsRead(service_factory, writes_running=writes_running, parent=self)
        )
        self._closed = False
        self._coverage: Mapping[str, Any] | None = None
        self._uncounted = False  # the count failed: a read can still start
        self._finished = False
        self._selected_read = 0
        self._all_read = False  # the finished read left no track of the Library unread
        self._coverage_runner = TaskRunner(self)
        self._coverage_runner.succeeded.connect(self._on_coverage)
        self._coverage_runner.failed.connect(self._on_coverage_failed)
        self._albums_runner = TaskRunner(self)
        self._albums_runner.succeeded.connect(self._on_albums)

        # Two buttons beside the result leave its sentence a readable width in a narrow window.
        self.outcome.message_label.setMinimumWidth(RESULT_WIDTH)
        self.card = CoverageCard()
        self.card.settings_button.clicked.connect(self.settings_requested)
        self.songs = SongScope()
        self.songs.changed.connect(self._scope_changed)
        self.add_scope(self.songs, self.card)
        self.start_button = self.summary.check_button
        self.start_button.setToolTip(words.COVERS_FACTS_START_TIP())
        self.start_button.clicked.connect(self.start)
        line = self.run_line
        self.progress_bar = line.progress_bar
        self.progress_bar.setAccessibleName(words.COVERS_FACTS_PROGRESS())
        self.pause_button = line.pause_button
        self.pause_button.setToolTip(words.COVERS_FACTS_PAUSE_TIP())
        self.pause_button.clicked.connect(self.pause)
        self.continue_button = line.continue_button
        self.continue_button.clicked.connect(self.resume)
        self.cancel_button = line.cancel_button
        self.cancel_button.setAccessibleName(words.COVERS_FACTS_CANCEL())
        self.cancel_button.setToolTip(words.COVERS_FACTS_CANCEL_TIP())
        self.cancel_button.clicked.connect(self.cancel)
        self.read.run_job.changed.connect(self._show_run)
        self.read.run_job.finished.connect(self._run_ended)
        self._show_run()

    # -- state ---------------------------------------------------------------------------------

    @property
    def _job(self) -> OperationRunJob:
        return self.read.run_job

    @property
    def running(self) -> bool:
        """A read is on its way or runs (not paused)."""

        return self._job.active

    @property
    def paused(self) -> bool:
        """A read is paused (or was interrupted) and can continue."""

        return not self._job.active and self._job.can_continue

    @property
    def left(self) -> int | None:
        """The tracks without current cover facts (None until they are counted)."""

        if self._coverage is None:
            return None
        return int(self._coverage.get("tracks_without_facts") or 0)

    def open_selection(self, paths: tuple[Path, ...]) -> None:
        if not self.running and not self.paused:
            self.songs.offer(paths)

    def _scope_changed(self) -> None:
        self._finished = self._all_read = False
        self.card.setVisible(not self.songs.paths)
        self.outcome.show_outcome("")
        self._update()

    def _controls(self) -> Mapping[str, Any]:
        controls = self._job.run.get("controls")
        return controls if isinstance(controls, Mapping) else {}

    def _update(self) -> None:
        running, paused, left = self.running, self.paused, self.left
        total = int((self._coverage or {}).get("tracks_in_scope") or 0)
        under_way = running or paused
        self.songs.setEnabled(not under_way)
        if self.songs.paths:
            left = len(self.songs.paths)
        coverage = self._coverage or {}
        done = self._finished or (left == 0 and total > 0)
        self.steps.set_facts(self._facts(left, total))
        complete = (
            self._finished and self._selected_read == len(self.songs.paths)
            if self.songs.paths
            else every_cover_known(coverage)
        )
        self.steps.set_current(
            PAGE_REVIEW
            if done and not under_way
            else PAGE_SCOPE
            if self.songs.paths and not under_way
            else PAGE_CHECK,
            # 0.9.9: no green check while the cover of a track is not known.
            partial=() if complete else (PAGE_CHECK, PAGE_REVIEW),
        )
        controls, pending = self._controls(), self._job.command_pending
        self.pause_button.setVisible(not paused)
        self.pause_button.setEnabled(running and not pending and bool(controls.get("pause")))
        self.continue_button.setVisible(paused)
        self.continue_button.setEnabled(not pending and bool(controls.get("resume")))
        self.cancel_button.setEnabled(not pending and bool(controls.get("cancel")))
        self.run_line.setVisible(under_way)
        # One button at a time: Read stands here while no read runs or waits.
        summary = self.summary
        summary.setVisible(not under_way and (left is not None or self._uncounted))
        blocker = ""
        if under_way:
            blocker = words.COVERS_FACTS_WAIT() if running else words.COVERS_FACTS_PAUSED()
        elif left == 0:
            blocker = _nothing_left(coverage) if total else words.COVER_FACTS_NO_TRACKS()
        set_action_blocker(self.start_button, blocker, enabled=not self._closed)
        self.start_button.setText(
            words.COVER_FACTS_READ(n=left) if left else words.TOOLS_CATALOG_COVER_FACTS_NAME()
        )
        if left:
            headline = words.COVER_FACTS_READY(n=left)
        elif left is None:
            headline = words.COVER_FACTS_SCOPE()
        else:
            headline = blocker if total else words.COVER_FACTS_EMPTY()
        summary.headline_label.setText(self.songs.describe(headline))
        server = self._on_server is not None and self._on_server()
        summary.note_label.setText(
            words.COVER_FACTS_ON_SERVER() if server else words.COVER_FACTS_HERE()
        )
        summary.note_label.setVisible(bool(left))

    def _facts(self, left: int | None, total: int) -> dict[int, str]:
        """The small line under each step."""

        if self.running:
            check = words.TOOL_PAGE_FACT_CHECKING()
        elif self.paused:
            check = words.TOOL_PAGE_FACT_PAUSED()
        elif self.songs.paths and self._finished:
            check = words.TOOL_PAGE_FACT_READ(n=self._selected_read)
        elif left is None:
            check = ""
        elif left:
            check = words.COVER_FACTS_READY(n=left)
        else:
            check = self._nothing_left_fact() if total else words.COVER_FACTS_EMPTY()
        return {
            PAGE_SCOPE: self.songs.describe(words.COVER_FACTS_SCOPE()),
            PAGE_CHECK: check,
            PAGE_REVIEW: words.COVER_FACTS_FOR(),
        }

    def _nothing_left_fact(self) -> str:
        coverage = self._coverage or {}
        if every_cover_known(coverage):
            return words.COVER_FACTS_NOTHING_LEFT()
        return words.TOOL_PAGE_UNREAD(n=_unreadable(coverage) + _count(coverage, "not_found"))

    # -- coverage ------------------------------------------------------------------------------

    def refresh_coverage(self) -> None:
        """Count the tracks again, off the window's thread."""

        if self._closed or self._coverage_runner.busy:
            return
        factory = self._service_factory

        def work(_progress: Callable[[int, int, str], None]) -> object:
            from beatneat.automation.cover_facts_runs import coverage_document

            return coverage_document(factory().session_factory)

        self._coverage_runner.start("coverage", work)

    @Slot(str, object)
    def _on_coverage(self, _phase: str, result: object) -> None:
        if self._closed or not isinstance(result, Mapping):
            return
        self._coverage, self._uncounted = result, False
        self.card.show_coverage(result)
        self._update()

    @Slot(str, str)
    def _on_coverage_failed(self, _phase: str, message: str) -> None:
        if not self._closed:
            self._uncounted = True
            self.outcome.show_outcome(words.COVERS_FACTS_ERROR(error=message), "danger")
            self._update()

    def _read_albums(self) -> None:
        """What the facts are for: count the albums with a small cover and with mixed covers."""

        if self._closed or self._albums_runner.busy:
            return
        factory = self._service_factory

        def work(_progress: Callable[[int, int, str], None]) -> object:
            return factory().cover_facts_summary(limit=1)

        self._albums_runner.start("albums", work)

    @Slot(str, object)
    def _on_albums(self, _phase: str, result: object) -> None:
        """The buttons beside the finished read's sentence (another read may run by now)."""

        if self._closed or not isinstance(result, Mapping) or self.running or not self._finished:
            return
        actions: list[tuple[str, Callable[[], object]]] = []
        for key, text, album_filter in (
            ("small_albums", words.COVER_FACTS_SMALL, "small_cover"),
            ("mixed_albums", words.COVER_FACTS_MIXED, "mixed_covers"),
        ):
            if count := int(result.get(key) or 0):
                actions.append((text(n=count), partial(self.albums_requested.emit, album_filter)))
        said = self.outcome.message_label.text()
        # Nothing is known about the covers of a track that could not be read, in this read or
        # an earlier one.
        if not actions and self._all_read and every_cover_known(result.get("coverage")):
            said = f"{said} {words.COVER_FACTS_NO_ALBUMS()}"
        self.outcome.show_outcome(said, "ok" if self._all_read else "neutral", actions)

    # -- the read ------------------------------------------------------------------------------

    def start(self) -> bool:
        """Start the read (False while one runs or after shutdown). While one is paused it asks
        first: Continue from where it paused, or Start over (``ui/job_choices``)."""

        if self._closed:
            return False
        if self.running:
            self._say(words.COVERS_FACTS_WAIT())
            return False
        if self._start_blocked is not None and self._start_blocked(lambda: self._start_again()):
            return False
        self._finished = False
        self.outcome.show_outcome("")
        args: dict[str, Any] = {}
        if paths := self.songs.paths:
            args.update(paths=[str(p) for p in paths], reread=True)
        started = self._job.start_or_continue(self, args)
        if started:
            self.progress_bar.setRange(0, 0)
            self._say(words.COVERS_FACTS_CHOOSING())
        self._update()
        return started

    def _start_again(self) -> None:
        self.start()

    def pause(self) -> None:
        """End the read after the tracks being read; Continue goes on from there."""

        if self._closed:
            return
        if self.running:
            self._job.pause()
            self._update()
            self._say(words.COVERS_FACTS_PAUSING())

    def resume(self) -> None:
        """Continue a paused read with exactly the tracks still missing."""

        if self._closed or not self.paused:
            return
        if self._start_blocked is not None and self._start_blocked(self.resume):
            return
        if self._job.resume():
            self._say(words.COVERS_FACTS_RESUME())
        self._update()

    def cancel(self) -> bool:
        """Cancel (it asks first): end the read and forget its place. The facts already read
        stay stored, so a new start reads the rest."""

        if self._closed or not bool(self._controls().get("cancel")):
            return False
        from beatneat.ui.job_choices import confirm_run_cancel

        if not confirm_run_cancel(self, words.COVERS_FACTS_JOB(), self._job.run, unit="tracks"):
            return False
        self._job.cancel()
        self._update()
        self._say(words.COVERS_FACTS_STOPPING())
        return True

    def _say(self, note: str) -> None:
        """The line under the running read's numbers."""

        self.run_line.note_label.setText(note)
        self.run_line.note_label.setVisible(bool(note))

    @Slot()
    def _show_run(self) -> None:
        if self._closed:
            return
        progress = self._job.run.get("progress") or {}
        total, done = progress.get("total"), progress.get("done") or 0
        if self.running or self.paused:
            if isinstance(total, int) and total > 0:
                self.progress_bar.setRange(0, total)
                self.progress_bar.setValue(min(int(done), total))
            elif self.running:
                self.progress_bar.setRange(0, 0)
        if self._job.error:
            self.outcome.show_outcome(self._job.error, "danger")
        if self.running or self.paused:
            title = words.TOOL_PAGE_FACT_PAUSED() if self.paused else words.COVERS_FACTS_JOB()
            if self._job.on_server:
                title = f"{title} · {words.COVER_FACTS_SERVER()}"
            note = words.COVER_FACTS_KEPT() if self.paused else _read_note(self._job)
            self.run_line.set_step(title, note, writes=False)
            line = self._job.job.line() or words.COVERS_FACTS_STARTING()
            self.run_line.progress_label.setText(line)
        self._update()

    @Slot(object)
    def _run_ended(self, run: object) -> None:
        """A read ended, paused or was cancelled: the facts it stored reach the Albums view."""

        if self._closed:
            return
        document = run if isinstance(run, Mapping) else {}
        status = document.get("status")
        result = document.get("result")
        result = result if isinstance(result, Mapping) else {}
        progress = document.get("progress") or {}
        done = int(progress.get("done") or 0)
        if done or int(result.get("stored") or 0):
            self.facts_changed.emit()
        if status == "paused":
            self._show_run()
        elif status in {"completed", "cancelled"}:
            ended = dict(result)
            if self.songs.paths:
                # Keep the card and the window announcement scoped to this read.
                ended.pop("coverage", None)
                ended["selected"] = len(self.songs.paths)
            if status == "cancelled":
                ended["status"] = "stopped"
                total = progress.get("total")
                of = (
                    words.COVERS_FACTS_OF(total=total)
                    if isinstance(total, int) and total > 0
                    else ""
                )
                self.outcome.show_outcome(words.COVERS_FACTS_CANCELLED(n=done, scope=of))
            else:
                self._finished = True
                if self.songs.paths:
                    counts = ended.get("by_outcome") or {}
                    self._selected_read = sum(int(counts.get(key) or 0) for key in _KNOWN)
                self._all_read = not self.songs.paths and read_everything(ended)
                tone: Tone = "ok" if self._all_read else "neutral"
                self.outcome.show_outcome(result_text(ended), tone)
                if not self.songs.paths:
                    self._read_albums()
            self.finished_reading.emit(ended)
        self._update()
        if (coverage := _library_counts(result)) is not None:
            self._on_coverage("coverage", coverage)
        else:
            self.refresh_coverage()

    # -- the page ------------------------------------------------------------------------------

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        if not self.running:
            self.refresh_coverage()
        self._show_run()

    def shutdown(self) -> None:
        """The main window is closing: a read of this window's service pauses (kept for
        Continue after the next start, ``CoverFactsRead.shutdown``); later results go
        nowhere."""

        self._closed = True
        self._coverage_runner.discard()
        self._albums_runner.discard()
        if self._owns_read:
            self.read.shutdown()
        self.hide()


def read_everything(result: Mapping[str, Any]) -> bool:
    """0.9.9: whether a read ended by itself and the cover of every track of the Library is known
    since. Only then is its card green."""

    counts = result.get("by_outcome")
    outcomes = counts if isinstance(counts, Mapping) else {}
    read = sum(int(outcomes.get(key) or 0) for key in _KNOWN)
    return (
        result.get("status", "completed") == "completed"
        and read == sum(int(count or 0) for count in outcomes.values())
        and read >= _count(result, "selected")
        and every_cover_known(_library_counts(result))
    )


def result_text(result: Mapping[str, Any]) -> str:
    """One plain sentence about a finished read."""

    outcomes = result.get("by_outcome")
    counts = outcomes if isinstance(outcomes, Mapping) else {}
    read = sum(int(counts.get(key) or 0) for key in _KNOWN)
    since_scan = int(counts.get("changed_since_scan") or 0)
    bad = sum(int(counts.get(key) or 0) for key in _UNREADABLE)
    # Whatever else a track met (its file was gone, or the read of it failed), it has no facts,
    # so the next read takes it.
    reached = sum(int(count or 0) for count in counts.values())
    left = max(reached, int(result.get("selected") or 0)) - read - since_scan - bad
    coverage = _library_counts(result) or {"tracks_unreadable": bad}
    more = _not_read(coverage)
    if result.get("status") == "stopped":
        text = words.COVERS_FACTS_STOPPED(n=read)
    elif not int(result.get("selected") or 0):
        text, more = _nothing_left(coverage), []
    else:
        text = words.COVERS_FACTS_FINISHED(n=read)
    text = " ".join((text, *more, *_gone(coverage)))
    if left:
        text += words.COVERS_FACTS_LEFT(n=left)
    if since_scan:
        text += words.COVERS_FACTS_SCAN(n=since_scan)
    if int(result.get("write_waits") or 0):
        text += words.COVERS_FACTS_WAITED()
    return text + words.COVERS_FACTS_UNCHANGED()


__all__ = [
    "JOB_KEY",
    "OPERATION",
    "WHAT_IS_READ",
    "CoverFactsPage",
    "CoverFactsRead",
    "CoverageCard",
    "coverage_text",
    "percent_covered",
    "result_text",
]
