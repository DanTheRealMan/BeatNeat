"""The window's side of the Activity workspace (0.8.9, Activity and Tools).

``ActivityController`` reads Activity's rows and a row's details off the GUI thread in the
desktop application (on it in tests and embedders, like History and Home), and routes the rows'
actions to the paths that already exist:

* **Undo…** of a Review write goes through the window's own Undo slot for that journal (the same
  route Home uses, ``ShellWiring.undo_route``), which asks through the one structured
  confirmation. A tool's write (artist names, credits, release IDs, comment frames, a conversion
  to FLAC, a final-frame repair, a Plex artist repair) is undone by that tool's Undo operation
  after the same structured confirmation, off the GUI thread.
* **Revoke** withdraws approvals not applied yet (``review.unapprove``'s repository call, the
  Review key U), never touching a file.
* **Continue scan** continues an interrupted scan from its saved folders.
* **Undo everything this batch wrote…** (0.8.65) of a stopped Bulk Apply that kept files it
  wrote previews ``review.stopped_batch_undo`` off the GUI thread (with progress while it reads
  the files), asks whether to undo the repairs too when the files sit on repairs (the same
  default as every Undo: keep them), asks through the one structured confirmation, which names
  every file, and runs the batch Undo as a job with Pause, Continue and Cancel
  (``ui/dialog_write_job``): each file through its own Undo, newest first; a file changed since,
  or without a backup, is listed, not undone.
* The interrupted-changes banner offers the existing recovery choices: settle each item through
  the inventory reconciliation (no media write) or open the affected files in Review.

0.8.69: the rows follow changes made elsewhere (the automation server writes for an AI app or a
script). Each visit, and every ``LOOK_SECONDS`` while the page is open, a worker asks for the
journals' newest numbers (``application/activity_changes``: 2 ms) and reads the rows again only
when something is new (``look``). Rows that come back the same are not built again, open rows
stay open with their details read again, and nothing is replaced under an open menu or question.

It also opens Activity at the right row for the activity strip, Home's recent changes and the
completion messages' View (``open_latest``, ``focus_operation``). Closing the window stops it
(``shutdown``): the result of a read still running arrives nowhere.
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from beatneat.application.activity_changes import NewestNumbers, newest_numbers, still_waiting
from beatneat.application.activity_feed import (
    CONVERSION_UNDO_OPERATION,
    LEVELING_UNDO_OPERATION,
    SETTLEMENT_EXECUTE,
    SETTLEMENT_PREVIEW,
    SETTLEMENT_UNDO,
    TOOL_UNDO_OPERATIONS,
    ActivityChunk,
    ActivityDetail,
    ActivityEntry,
    ActivityFeed,
    ActivityTrack,
    read_activity,
    read_activity_detail,
)
from beatneat.application.gui_yield import wait_for_drawing
from beatneat.application.recovery_attention import RecoveryAttentionReport
from beatneat.application.saved_cover_writes import owed_saved_covers
from beatneat.application.saved_covers import SavedCover
from beatneat.automation.desktop_server import (
    LONG_PREVIEW_TIMEOUT_SECONDS,
    DesktopServerUnavailable,
)
from beatneat.db.ui_state_repository import (
    ActivityJournalState,
    ActivityJournalStateRepository,
    ListLayoutState,
)
from beatneat.ui.activity_workspace import (
    ActivityWorkspace,
    InterruptedSummary,
    UndoState,
)
from beatneat.ui.album_picture_undo import REVIEW as PICTURE_REVIEW
from beatneat.ui.album_picture_undo import UNDO as PICTURE_UNDO
from beatneat.ui.album_picture_undo import PictureControls, PictureReview, picture_review
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.dialog_write_job import stopped_batch_undo_job
from beatneat.ui.home_workspace import plural
from beatneat.ui.library_delete_controller import read_restorable_removals
from beatneat.ui.list_layout_store import layout_store
from beatneat.ui.navidrome_undo import confirm_apply_undo, waiting_for_navidrome
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.recovery_notice import named_entries
from beatneat.ui.repair_cleanup_controller import check_repair_cleanups
from beatneat.ui.repair_undo_words import undo_result
from beatneat.ui.review_items import saved_cover_backup_words
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.sidecar_settlement_dialog import ask_sidecar_choice, checked_preview
from beatneat.ui.table_widgets import save_list_preferences
from beatneat.ui.window_jobs import JobControls, WindowJob
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.db.writer_lease import LeaseHolder
    from beatneat.ui.writer_lease_controller import WriterLeaseController

# 0.8.69: how long an open page waits between two looks for changes made elsewhere, and how many
# times as long as its last read of the rows took (2.5 s with 300,000 songs: every 50 s at most).
LOOK_SECONDS: float = 5.0
LOOKS_PER_READ: Final = 20.0

# The journal ``open_latest`` focuses for each name a completion message's View passes.
_LATEST_JOURNALS: Final[dict[str, frozenset[str]]] = {
    "file": frozenset({"file"}),
    "bulk": frozenset({"bulk"}),
    "artwork": frozenset({"artwork"}),
    "filename": frozenset({"filename"}),
    "operations": frozenset({"recovery", "workflow"}),
    "decisions": frozenset({"decisions"}),
    "scan": frozenset({"scan"}),
}
_TOOL_UNDOS: Final = frozenset((*TOOL_UNDO_OPERATIONS.values(), SETTLEMENT_PREVIEW))
# 0.8.59: the source of one file's Undo in a leveling or conversion run's details (the
# confirmation's words and what Tools reads again after it).
_FILE_UNDO_SOURCES: Final[dict[str, str]] = {
    LEVELING_UNDO_OPERATION: "audio_leveling",
    CONVERSION_UNDO_OPERATION: "format_conversion",
}
_FRAME_UNDO: Final = "audio.repair.undo"
_LOSSLESS_UNDO: Final = "audio.lossless_repairs.undo"
# 0.9.1: every song of a trim at once.
_TRIM_RUN_UNDO: Final = TOOL_UNDO_OPERATIONS["audio_trim_run"]
_ALBUM_COVER_UNDO: Final = TOOL_UNDO_OPERATIONS["album_cover_file"]
_SIDECAR_UNDO: Final = "plex.nfo.undo"
_REVIEW_UNDOS: Final = frozenset({"review.undo", "review.bulk_undo"})
_SERVER_UNDOS: Final = frozenset(
    {
        _FRAME_UNDO,
        _LOSSLESS_UNDO,
        _TRIM_RUN_UNDO,
        _SIDECAR_UNDO,
        _ALBUM_COVER_UNDO,
        PICTURE_REVIEW,
        SETTLEMENT_PREVIEW,
        SETTLEMENT_UNDO,
    }
)
# 0.8.65: a stopped Bulk Apply's batch Undo (``application/stopped_batch_undo``).
BATCH_UNDO_PREVIEW: Final = "review.stopped_batch_undo.preview"
BATCH_UNDO_EXECUTE: Final = "review.stopped_batch_undo.execute"
_TRANSACTION_KINDS: Final[dict[str, str]] = {
    "file_apply": "a tag or path change",
    "file_undo": "an Undo of a tag or path change",
    "bulk_file_apply": "a batch of tag or path changes",
    "bulk_file_undo": "an Undo of a batch",
    "artwork_apply": "a cover embed",
    "artwork_undo": "an Undo of a cover embed",
    "duplicate_remove": "a duplicate removal",
    "duplicate_restore": "a restore of a duplicate copy",
    "library_delete": "a file removal",
}


@dataclass(frozen=True, slots=True)
class _DetailRead:
    key: str
    detail: ActivityDetail


@dataclass(frozen=True, slots=True)
class _FeedRead:
    """One read of the rows and (0.8.37, part LE) of their Library removals that Undo can
    restore: earlier sessions' removals into managed recovery too."""

    feed: ActivityFeed
    spec: tuple[str, str | None, int, int]
    removals_asked: tuple[str, ...] = ()
    restorable: dict[str, str] = field(default_factory=dict)
    # 0.8.65 review: the covers approvals saved that a write applied and never embedded.
    owed_covers: tuple[SavedCover, ...] = ()
    # 0.8.69: what the rows' sources held when this read began, the approvals these rows show as
    # waiting although they no longer wait, and how long the read took.
    numbers: NewestNumbers | None = None
    withdrawn: frozenset[str] = frozenset()
    seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class _CoverPreview:
    owed: tuple[SavedCover, ...]
    backup_retained: bool
    write: Callable[[object], dict[str, Any]]


def interrupted_summary(report: RecoveryAttentionReport) -> InterruptedSummary | None:
    """The banner's words for the transactions that need recovery attention, or None."""

    if report.total <= 0 or not report.items:
        return None
    # Read defensively: the banner must never stop the window's banner that shares the report.
    first = report.items[0]
    count = report.total
    if count == 1:
        sentence = "1 change was interrupted and needs your choice."
    else:
        sentence = f"{count:,} changes were interrupted and need your choice."
    path = str(getattr(first, "path", "") or "")
    # Library paths are Windows paths; PureWindowsPath splits on both separators on every platform.
    name = (PureWindowsPath(path).name or path) if path else "A file"
    kind = _TRANSACTION_KINDS.get(str(getattr(first, "transaction_kind", "")), "a change")
    explanation = str(getattr(first, "detail", "") or "")
    if count > 1:
        # 0.8.61: name the files so each notice identifies them.
        try:
            named = named_entries(report.items)
        except (AttributeError, TypeError):
            named = ""
        detail = (
            f"The changes of {named} were interrupted when BeatNeat stopped. "
            if named
            else f"“{name}” was in the middle of {kind} when BeatNeat stopped. "
        ) + "Check and resolve shows each file as it is now; Details lists each one."
    else:
        detail = f"“{name}” was in the middle of {kind} when BeatNeat stopped. {explanation}"
    return InterruptedSummary(
        total=count,
        sentence=sentence,
        detail=" ".join(detail.split()),
        can_settle=any(
            "reconcile_inventory" in getattr(item, "resolution_options", ())
            for item in report.items
        ),
        can_review=any(getattr(item, "affected_paths", ()) for item in report.items),
    )


def _in_use() -> bool:
    """A menu, a question or a held mouse button: no row is replaced under it."""

    return (
        QApplication.activePopupWidget() is not None
        or QApplication.activeModalWidget() is not None
        or QApplication.mouseButtons() != Qt.MouseButton.NoButton
    )


_LIST_ID = "activity-timeline"
_LIST_COLUMNS = ("entry",)


class ActivityController(QObject):
    """Reads Activity off the GUI thread and routes its rows' actions."""

    def __init__(self, window: Any, workspace: ActivityWorkspace) -> None:
        super().__init__(window)
        self._window = window
        self.workspace = workspace
        self._feed_runner = TaskRunner(window)
        self._feed_runner.succeeded.connect(self._on_feed_read)
        self._feed_runner.failed.connect(self._on_feed_failed)
        # 0.8.69: asks whether anything is new (``look``). A failed look changes nothing.
        self._look_runner = TaskRunner(window, asked=False)
        self._look_runner.succeeded.connect(self._on_looked)
        self._look_runner.failed.connect(lambda _phase, _message: self._wait_to_look())
        self._look_timer = QTimer(self)
        self._look_timer.setSingleShot(True)
        self._look_timer.timeout.connect(self._look_by_itself)
        self._look_again = False
        self._numbers: NewestNumbers | None = None
        self._withdrawn: frozenset[str] = frozenset()
        self._read_seconds = 0.0
        self._detail_runner = TaskRunner(window)
        self._detail_runner.succeeded.connect(self._on_detail_read)
        self._detail_runner.failed.connect(self._on_detail_failed)
        self._undo_runner = TaskRunner(window)
        self._undo_runner.succeeded.connect(self._on_tool_undone)
        self._undo_runner.failed.connect(self._on_tool_undo_failed)
        # 0.8.65 review: Write them now through the automation server when it holds writing.
        self._covers_runner = TaskRunner(window)
        self._covers_runner.succeeded.connect(self._on_saved_covers_written)
        self._covers_runner.failed.connect(self._on_saved_covers_failed)
        # 0.8.23: the Undo of a tool write on the job base (the activity strip and a bar
        # under Activity's status line).
        self.undo_job: WindowJob[QObject] = WindowJob(
            "activity_undo",
            label="Undoing a change",
            busy=lambda: self._undo_runner.busy,
            controls=JobControls(
                pause_note=(
                    "An Undo restores one recorded change's files together (a chunked run, chunk "
                    "by chunk): it can't hold part-way."
                ),
                stop_note=(
                    "An Undo of one recorded change finishes in one piece so the files are never "
                    "half restored, so it can't be cancelled part-way; a chunked run's Undo ends "
                    "by itself at a refusal."
                ),
            ),
        )
        self._ordinary_controls = self.undo_job.controls
        self._undo_runner.progress.connect(self._picture_progress)
        window.register_tool_job(self.undo_job)
        # 0.8.65: a stopped Bulk Apply's batch Undo (its preview, then its run) and its job.
        self._batch_runner = TaskRunner(window)
        self._batch_runner.succeeded.connect(self._on_batch_undo_result)
        self._batch_runner.failed.connect(self._on_batch_undo_failed)
        self._batch_runner.progress.connect(self._on_batch_undo_progress)
        # The batch, its title, whether it continues a paused run, and the automation server
        # that holds writing when the Undo runs there (0.8.65 verification; None: here).
        self._batch_request: tuple[str, str, bool, LeaseHolder | None] | None = None
        self.batch_undo = stopped_batch_undo_job(window, self._continue_batch_undo)
        self._feed_wanted = False
        self._stale = True
        self._details_wanted: list[ActivityEntry] = []
        self._pending_focus: tuple[str, str] | None = None
        self._report: RecoveryAttentionReport | None = None
        self._owed_covers: tuple[SavedCover, ...] = ()
        self._local_cover_notice = ""
        self._local_cover_ids: set[int] = set()
        self._undo_entry: ActivityEntry | None = None
        self._comparison_holder: LeaseHolder | None = None
        self._comparison_token: str | None = None
        self._picture_review: PictureReview | None = None
        self._comparison_choice: str | None = None
        self._closed = False
        # 0.8.59: "Always show the journal", remembered as interface state (not a setting):
        # read once and written when switched, off the GUI thread in the desktop application;
        # a newer choice made while one is written waits for it.
        self._journal_runner = TaskRunner(window)
        self._journal_runner.succeeded.connect(self._on_journal_state)
        self._journal_runner.failed.connect(lambda _phase, _message: self._save_waiting_journal())
        self._journal_waiting: bool | None = None
        self._journal_chosen = False
        self._page_size_chosen = False
        workspace.page_size_changed.connect(self._save_page_size)
        workspace.always_show_journal_changed.connect(self.save_journal_preference)
        self._read_journal_preference()

        if layout_store(window._session_factory).save_failed:
            workspace.set_list_layout_save_failed(True)

    # The journal's sticky "always show" ------------------------------------------------------

    def _background(self) -> bool:
        return bool(getattr(self._window, "_defer_startup_work", False))

    def _read_journal_preference(self) -> None:
        factory = self._window._session_factory

        def work(_progress: object) -> tuple[ActivityJournalState, int | None]:
            try:
                with factory() as session:
                    journal = ActivityJournalStateRepository(session).load()
                layout = layout_store(factory).list_layout(factory, _LIST_ID, _LIST_COLUMNS)
                return journal, layout.page_size if layout else None
            except Exception:  # an unreadable database keeps the defaults
                return ActivityJournalState(), None

        if not self._background():
            self._on_journal_state("read", work(None))
            return
        self._journal_runner.start("read", work)

    def save_journal_preference(self, always: bool) -> None:
        """The user switched "Always show the journal": remember it (interface state; a window
        that may not write keeps it for this session, as Review's other remembered layouts)."""

        self._journal_chosen = True
        factory = self._window._session_factory

        def work(_progress: object) -> object:
            try:
                with factory.begin() as session:
                    ActivityJournalStateRepository(session).save(ActivityJournalState(always))
            except Exception:  # read-only or unwritable: this session keeps the choice
                return False
            return True

        if not self._background():
            work(None)
            return
        if not self._journal_runner.start("save", work):
            self._journal_waiting = always

    def _on_journal_state(self, phase: str, result: object) -> None:
        if phase == "read" and isinstance(result, tuple) and not self._closed:
            journal, page_size = result
            if not self._journal_chosen:
                self.workspace.set_always_show_journal(journal.always_show)
            if not self._page_size_chosen and page_size is not None:
                self.workspace.set_page_size(page_size)
        self._save_waiting_journal()

    def _save_page_size(self, size: int) -> None:
        self._page_size_chosen = True
        save_list_preferences(
            self._window._session_factory,
            _LIST_ID,
            ListLayoutState(_LIST_COLUMNS, {}, None, False, size),
        )

    def _save_waiting_journal(self) -> None:
        waiting, self._journal_waiting = self._journal_waiting, None
        if waiting is not None and not self._closed:
            self.save_journal_preference(waiting)

    # Reading ---------------------------------------------------------------------------------

    def mark_stale(self) -> None:
        self._stale = True
        if self._visible():
            self.refresh()

    def on_workspace_changed(self, index: int) -> None:
        if index == Workspace.ACTIVITY:
            self.update_undo_state()
            if self._stale or not self.workspace.loaded:
                self.refresh()
            else:
                self.look()

    def refresh(self) -> None:
        """Read the rows again (off the GUI thread in the desktop application)."""

        if self._closed:
            return
        window = self._window
        self._stale = False
        if not getattr(window, "_defer_startup_work", False):
            try:
                result = self._read_feed(self.workspace.read_spec(), self._pending_focus)
            except Exception as error:
                self._on_feed_failed("activity", str(error))
            else:
                self._apply_feed(result)
            return
        self._feed_wanted = True
        window._when_constructed(self._start_feed_read)

    # Changes made elsewhere (0.8.69) ---------------------------------------------------------

    @property
    def reading(self) -> bool:
        """The rows are being read, or asked about."""

        return self._feed_runner.busy or self._feed_wanted or self._look_runner.busy

    def look(self) -> None:
        """Read the rows again if anything was added to what they come from since they were
        read. The page stays as it is meanwhile, and as it is when nothing is new."""

        if self._closed or self._stale or not self.workspace.loaded or self._numbers is None:
            return
        if self.reading:
            self._look_again = True  # what runs may have begun before the change
            return
        spec = self.workspace.read_spec()
        shown, withdrawn = self._numbers, self._withdrawn
        waiting = frozenset(path for entry in self.workspace.entries for path in entry.revoke_paths)
        factory = self._window._session_factory

        def work(_progress: object) -> _FeedRead | None:
            wait_for_drawing()
            with factory() as session:
                numbers = newest_numbers(session)
                gone = waiting - still_waiting(session, waiting) if waiting else waiting
            if numbers == shown and gone <= withdrawn:
                return None
            return self._read_feed(spec, None, gone=gone)

        if self._background():
            self._look_runner.start("look", work)
            return
        try:
            result = work(None)
        except Exception:  # the rows stay as they are, as after a failed look on a worker
            return
        self._on_looked("look", result)

    def _look_by_itself(self) -> None:
        if self._closed or not self._visible():
            return  # the next visit looks
        if self._window.isVisible() and not self._window.isMinimized() and not _in_use():
            self.look()
        else:
            self._wait_to_look()

    def _wait_to_look(self) -> None:
        if not self._closed and self._background():
            seconds = max(LOOK_SECONDS, LOOKS_PER_READ * self._read_seconds)
            self._look_timer.start(int(1000 * seconds))

    def _on_looked(self, _phase: str, result: object) -> None:
        if self._closed:
            return
        again, self._look_again = self._look_again, False
        if (
            isinstance(result, _FeedRead)
            and not self._stale
            and not self._feed_wanted
            and not self._feed_runner.busy
            and result.spec == self.workspace.read_spec()
            and self._visible()
        ):
            if _in_use():  # asked again when it is over: the numbers shown stay the old ones
                self._look_timer.start(int(1000 * min(LOOK_SECONDS, 1.0)))
                return
            self._show_changes(result)
        if again:
            self.look()
        else:
            self._wait_to_look()

    def _show_changes(self, read: _FeedRead) -> None:
        page = self.workspace
        feed = read.feed
        if page.shows(feed.entries, feed.total, feed.offset):
            self._remember_read(read)
        else:
            page.carry_open_rows(feed.entries)
            self._apply_feed(read, in_place=True)  # keeps the reader's place and the focus
        page.read_details_again()

    def _remember_read(self, read: _FeedRead) -> None:
        self._numbers = read.numbers
        self._withdrawn = read.withdrawn
        self._read_seconds = read.seconds

    def _read_feed(
        self,
        spec: tuple[str, str | None, int, int],
        pending: tuple[str, str] | None,
        *,
        gone: frozenset[str] = frozenset(),
    ) -> _FeedRead:
        """``gone`` (0.8.69): approvals that no longer wait. One these rows still show as
        waiting is not asked about again (a file renamed since, for example)."""

        activity_filter, query, limit, offset = spec
        factory = self._window._session_factory
        started = time.monotonic()
        # Before the rows: what is added while they are read is found by the next look.
        with factory() as session:
            numbers = newest_numbers(session)

        def focus(entry: ActivityEntry) -> bool:
            if pending is None:
                return False
            kind, value = pending
            if kind == "operation":
                return value in entry.operation_ids
            journals = _LATEST_JOURNALS.get(value)
            return journals is not None and entry.journal in journals

        feed = read_activity(
            factory,
            limit=limit,
            offset=offset,
            focus=focus if pending is not None else None,
            activity_filter=activity_filter,
            query=query,
        )
        try:
            asked, restorable = read_restorable_removals(
                factory, (entry.change for entry in feed.entries if entry.change is not None)
            )
        except Exception:  # Undo is offered for this session's removals only, as before
            asked, restorable = (), {}
        try:
            with factory() as session:
                owed = tuple(owed_saved_covers(session))
        except Exception:  # the banner stays as it was; the covers stay saved
            owed = self._owed_covers
        return _FeedRead(
            feed=feed,
            spec=spec,
            removals_asked=asked,
            restorable=restorable,
            owed_covers=owed,
            numbers=numbers,
            withdrawn=gone.intersection(
                path for entry in feed.entries for path in entry.revoke_paths
            ),
            seconds=time.monotonic() - started,
        )

    def _start_feed_read(self) -> None:
        if self._closed or self._feed_runner.busy or not self._feed_wanted:
            return  # a read running takes the request once it has ended
        self._feed_wanted = False
        spec = self.workspace.read_spec()
        pending = self._pending_focus
        self._feed_runner.start("activity", lambda _progress: self._read_feed(spec, pending))

    def _on_feed_read(self, _phase: str, result: object) -> None:
        # A newer filter or search supersedes this read's rows.
        if (
            isinstance(result, _FeedRead)
            and not self._closed
            and not self._feed_wanted
            and result.spec == self.workspace.read_spec()
        ):
            self._apply_feed(result)
        if self._feed_wanted:
            self._start_feed_read()
        elif self._look_again:
            self._look_again = False
            self.look()
        else:
            self._wait_to_look()

    def _on_feed_failed(self, _phase: str, message: str) -> None:
        if self._closed:
            return
        if self._feed_wanted:
            self._start_feed_read()
            return
        self.workspace.page_read_failed(message)
        self._stale = True

    def _apply_feed(self, read: _FeedRead, *, in_place: bool = False) -> None:
        delete = getattr(self._window, "library_delete_controller", None)
        if delete is not None:
            delete.remember_restorable(read.removals_asked, read.restorable)
        feed = read.feed
        self._remember_read(read)
        self.workspace.set_feed(
            feed.entries,
            feed.read_at,
            truncated=feed.truncated,
            total_rows=feed.total,
            offset=feed.offset,
            undo=self._undo_state(),
            in_place=in_place,
        )
        self._owed_covers = read.owed_covers
        self.workspace.set_saved_covers([saved.path.name for saved in read.owed_covers])
        pending = self._pending_focus
        if pending is None:
            return
        kind, value = pending
        found = (
            self.workspace.focus_operation(value)
            if kind == "operation"
            else self._focus_latest(value)
        )
        self._pending_focus = None
        if not found:
            self.workspace.scroll_to_top()

    def load_detail(self, entry: ActivityEntry) -> None:
        if self._closed:
            return
        window = self._window
        if not getattr(window, "_defer_startup_work", False):
            try:
                detail = read_activity_detail(window._session_factory, entry)
            except Exception:
                self.workspace.detail_failed(entry.key)
                return
            self.workspace.set_detail(entry.key, detail)
            return
        self._details_wanted.append(entry)
        self._start_detail_read()

    def _start_detail_read(self) -> None:
        if self._closed or self._detail_runner.busy or not self._details_wanted:
            return
        entry = self._details_wanted.pop(0)
        factory = self._window._session_factory
        self._detail_runner.start(
            entry.key,
            lambda _progress: _DetailRead(entry.key, read_activity_detail(factory, entry)),
        )

    def _on_detail_read(self, _phase: str, result: object) -> None:
        if isinstance(result, _DetailRead) and not self._closed:
            self.workspace.set_detail(result.key, result.detail)
        self._start_detail_read()

    def _on_detail_failed(self, phase: str, _message: str) -> None:
        if not self._closed:
            self.workspace.detail_failed(phase)
        self._start_detail_read()

    def _visible(self) -> bool:
        stack = getattr(self._window, "workspace_stack", None)
        return stack is not None and stack.currentWidget() is self.workspace

    # Opening at the right row ----------------------------------------------------------------

    def open(self) -> None:
        self._window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
        self.workspace.show_feed()

    def focus_operation(self, operation_id: str) -> None:
        """Open Activity at the row that holds this operation (Home's recent changes)."""

        self.open()
        if (
            self.workspace.loaded
            and not self._stale
            and self.workspace.read_spec()[:2] == ("everything", None)
            and self.workspace.focus_operation(operation_id)
        ):
            return
        self.workspace.reset_view()
        self._pending_focus = ("operation", operation_id)
        self.refresh()

    def open_latest(self, journal: str | None = None) -> None:
        """Open Activity at the newest row (of one journal): the strip, a message's View."""

        self.open()
        if journal == "recovery_attention":
            self.open_journal("recovery_attention")
            return
        self.workspace.reset_view()
        self._pending_focus = ("journal", journal or "")
        self.refresh()

    def _focus_latest(self, journal: str) -> bool:
        journals = _LATEST_JOURNALS.get(journal)
        entry = next(
            (
                entry
                for entry in self.workspace.entries
                if journals is None or entry.journal in journals
            ),
            None,
        )
        if entry is not None and entry.operation_ids:
            return self.workspace.focus_operation(entry.operation_ids[0])
        return False

    def open_journal(self, tab: str) -> None:
        """Show the step-level journal (All journal entries) at one tab."""

        window = self._window
        if window.navigation.currentRow() != int(Workspace.ACTIVITY):
            window.navigation.setCurrentRow(int(Workspace.ACTIVITY))
        self.workspace.show_journal()
        window.shell.select_journal_tab(tab)

    # Undo ------------------------------------------------------------------------------------

    @staticmethod
    def _tool_undo(entry: ActivityEntry) -> bool:
        """A tool's write is undone by the tool's own Undo (an artist-name Undo also forgets
        the spellings it recorded), never by the plain Review Undo of its transaction."""

        return entry.undo_operation in _TOOL_UNDOS and bool(entry.undo_operation_id)

    def can_undo(self, entry: ActivityEntry) -> bool:
        if entry.undo_operation == SETTLEMENT_PREVIEW:
            return entry.outcome == "failed" and bool(entry.undo_operation_id)
        if not entry.undo_applies:
            return False
        if self._tool_undo(entry):
            return True
        return entry.change is not None and self._window.shell.undo_route(entry.change) is not None

    def open_recycle_bin(self) -> None:
        if sys.platform == "win32":
            try:
                # Windows Shell namespace constant, independent of file and journal data.
                os.startfile("shell:RecycleBinFolder")  # nosec B606, B607
            except OSError:
                self.workspace.show_notice("Open the Recycle Bin from the Windows desktop.")

    def _undo_state(self) -> UndoState:
        reason = self._window.shell.undo_blocked_reason()
        if self._undo_runner.busy:
            reason = "Undo waits for the running Undo to finish."
        return UndoState(
            self.can_undo,
            enabled=not reason,
            blocked_reason=reason,
            entry_blocker=self._undo_writer_blocker,
        )

    def _undo_writer_blocker(self, entry: ActivityEntry) -> str | None:
        if entry.undo_operation not in _SERVER_UNDOS:
            if entry.batch_undo_operation_id:
                return self._batch_undo_writer_blocker()
            return None
        lease: WriterLeaseController = self._window.writer_lease_controller
        if entry.undo_operation in {_LOSSLESS_UNDO, _TRIM_RUN_UNDO}:
            connected = lease.tool_server_connected()
        else:
            connected = lease.tool_server_holder() is not None
        return None if connected else lease.unrouted_tool_reason()

    def undo_state(self) -> UndoState:
        """What Undo can reverse now (0.8.59: Home's Recent activity offers it on the same rows)."""

        return self._undo_state()

    def update_undo_state(self) -> None:
        self.workspace.set_undo_state(self._undo_state())

    def undo(self, entry: ActivityEntry) -> None:
        window = self._window
        blocked = window.shell.undo_blocked_reason() or (
            "Undo waits for the running Undo to finish." if self._undo_runner.busy else ""
        )
        if blocked := blocked or self._undo_writer_blocker(entry):
            self.workspace.show_notice(blocked)
            return
        route = None if entry.change is None else window.shell.undo_route(entry.change)
        if route is not None and not self._tool_undo(entry):
            route()  # the window's own Undo and its one confirmation
            return
        operation = entry.undo_operation
        operation_id = entry.undo_operation_id
        if not operation or not operation_id or not self._tool_undo(entry):
            self.workspace.show_notice("That change can no longer be undone from here")
            self.refresh()
            return
        lease = window.writer_lease_controller if operation in _SERVER_UNDOS else None
        holder = lease.tool_server_holder() if lease is not None else None
        if operation in {SETTLEMENT_PREVIEW, PICTURE_REVIEW}:
            self._picture_review = None
            self._comparison_holder = holder
            self._comparison_token = self._comparison_choice = None
        elif not confirm_write(window, tool_undo_spec(entry)):
            self.workspace.show_notice("Undo cancelled · nothing changed")
            return
        if (
            lease is not None
            and holder is None
            and lease.change_refused(self.workspace.show_notice)
        ):
            return
        factory = window._create_ui_automation_service
        arguments = (
            {"group_id": operation_id}
            if operation == PICTURE_REVIEW
            else {"repair_ids": [operation_id]}
            if operation == _LOSSLESS_UNDO
            else {"run_id": operation_id}
            if operation == _TRIM_RUN_UNDO
            else {"operation_id": operation_id}
        )

        def work(_progress: Callable[[int, int, str], None]) -> object:
            if holder is not None and lease is not None:
                server = lease.connect_tool_server(expected_holder=holder)
                if server is None:
                    raise DesktopServerUnavailable(
                        "The database writer changed. Review Undo again."
                    )
                if operation in {PICTURE_REVIEW, _TRIM_RUN_UNDO}:
                    return server.call(operation, arguments, timeout=LONG_PREVIEW_TIMEOUT_SECONDS)
                return server.call(operation, arguments)
            service = factory()
            try:
                if operation == PICTURE_REVIEW:
                    return service.invoke(operation, arguments, controls=PictureControls(_progress))
                return service.invoke(operation, arguments)
            finally:
                close = getattr(service, "close", None)
                if callable(close):
                    close()

        self._undo_entry = entry
        self.workspace.show_notice(
            "Checking the saved pictures…"
            if operation == PICTURE_REVIEW
            else "Reading both file states…"
            if operation == SETTLEMENT_PREVIEW
            else f"Undoing: {entry.title}…"
        )
        self._undo_runner.start(operation, work)
        self.update_undo_state()

    def _picture_progress(self, phase: str, done: int, total: int, text: str) -> None:
        if phase == PICTURE_UNDO and not self._closed and self._picture_review is not None:
            self.undo_job.advance(done, total)
            self.workspace.show_notice(f"{text} · {self.undo_job.line()}")

    def _finish_picture_job(self) -> None:
        self.undo_job.cancellation = None
        self.undo_job.controls = self._ordinary_controls
        self.undo_job.progress.pause()
        self.undo_job.state = "idle"
        self.undo_job.label = "Undoing a change"
        self.undo_job.unit = "files"

    def _confirm_picture_group(self, entry: ActivityEntry, result: object) -> None:
        window = self._window
        holder = self._comparison_holder
        try:
            expected = {
                op: track.path or ""
                for op, track in zip(entry.operation_ids, entry.tracks, strict=True)
            }
            review = picture_review(entry.undo_operation_id or "", expected, result)
        except ValueError as error:
            self._on_tool_undo_failed(PICTURE_REVIEW, str(error))
            return
        if not confirm_write(window, review.spec):
            self.workspace.show_notice("Undo cancelled · nothing changed")
            self.update_undo_state()
            return
        if self._closed or self._undo_entry is not entry:
            return
        lease = window.writer_lease_controller
        if (
            self._undo_runner.busy
            or window.shell.undo_blocked_reason()
            or holder != lease.tool_server_holder()
        ):
            self._on_tool_undo_failed(
                PICTURE_REVIEW, "The writer changed. Review the pictures again."
            )
            return
        if holder is None and lease.change_refused(self.workspace.show_notice):
            self.update_undo_state()
            return
        self._picture_review = review
        boundary = ScanCancellationToken() if holder is None else None
        self.undo_job.cancellation = boundary
        self.undo_job.label = "Undoing album pictures"
        self.undo_job.unit = "pictures"
        self.undo_job.controls = JobControls(
            pause=boundary is not None, stop=boundary is not None, writes_files=True
        )
        self.undo_job.begin(len(review.operations))
        arguments = {"confirmation_id": review.confirmation}
        factory = window._create_ui_automation_service

        def work(progress: Callable[[int, int, str], None]) -> object:
            if holder is not None:
                server = lease.connect_tool_server(expected_holder=holder)
                if server is None:
                    raise DesktopServerUnavailable("The writer changed. Review the pictures again.")
                return server.run_operation(PICTURE_UNDO, arguments, progress=progress)
            service = factory()
            try:
                return service.invoke(
                    PICTURE_UNDO,
                    arguments,
                    controls=PictureControls(
                        progress,
                        lambda: boundary is not None and not boundary.wait_for_permission(),
                    ),
                )
            finally:
                service.close()

        self.workspace.show_notice("Moving confirmed pictures to recovery…")
        self._undo_runner.start(PICTURE_UNDO, work)
        self.update_undo_state()

    def _choose_sidecar(self, entry: ActivityEntry, result: object) -> None:
        try:
            preview = checked_preview(entry, result)
        except ValueError as error:
            self._on_tool_undo_failed(SETTLEMENT_PREVIEW, str(error))
            return
        window = self._window
        holder = self._comparison_holder
        choice = ask_sidecar_choice(window, preview)
        if self._closed or self._undo_entry is not entry:
            return
        if choice is None:
            self.workspace.show_notice("Comparison closed · nothing changed")
            self.update_undo_state()
            return
        lease = window.writer_lease_controller
        if (
            self._undo_runner.busy
            or window.shell.undo_blocked_reason()
            or holder != lease.tool_server_holder()
            or choice not in {option["choice"] for option in preview["choices"]}
        ):
            self._on_tool_undo_failed(
                SETTLEMENT_PREVIEW, "The choice is no longer available. Check the folder again."
            )
            return
        if holder is None and lease.change_refused(self.workspace.show_notice):
            self.update_undo_state()
            return
        self._comparison_token = preview["confirmation_id"]
        self._comparison_choice = choice
        arguments = {"confirmation_id": preview["confirmation_id"], "choice": choice}
        factory = window._create_ui_automation_service

        def work(_progress: Callable[[int, int, str], None]) -> object:
            if holder is not None:
                server = lease.connect_tool_server(expected_holder=holder)
                if server is None:
                    raise DesktopServerUnavailable(
                        "The database writer changed. Check the folder again."
                    )
                return server.call(SETTLEMENT_EXECUTE, arguments)
            service = factory()
            try:
                return service.invoke(SETTLEMENT_EXECUTE, arguments)
            finally:
                service.close()

        self.workspace.show_notice("Verifying the folder and recording your choice…")
        self._undo_runner.start(SETTLEMENT_EXECUTE, work)
        self.update_undo_state()

    def undo_chunk(self, entry: ActivityEntry, chunk: ActivityChunk) -> None:
        """0.8.23: undo one chunk of a chunked run (its bulk receipt), after the one
        structured confirmation. 0.8.59: also one file of an Audio leveling or Format
        conversion run (its row's details), with that tool's own Undo of the file
        (``library.leveling.undo`` or ``library.convert_formats.undo``), after the same
        confirmation and on the same path."""

        window = self._window
        blocked = window.shell.undo_blocked_reason() or (
            "Undo waits for the running Undo to finish." if self._undo_runner.busy else ""
        )
        if blocked:
            self.workspace.show_notice(blocked)
            return
        if chunk.undo_operation == _ALBUM_COVER_UNDO:
            if (
                chunk.undone
                or entry.source != "album_cover_group"
                or chunk.operation_id not in entry.operation_ids
            ):
                return
            index = entry.operation_ids.index(chunk.operation_id)
            if index >= len(entry.tracks) or entry.tracks[index].path != chunk.title:
                return
            track = entry.tracks[index]
            self.undo(
                replace(
                    entry,
                    source="album_cover_file",
                    count=1,
                    tracks=(track,),
                    title=f"Saved an album cover · {track.title}",
                    detail=chunk.title,
                    operation_ids=(chunk.operation_id,),
                    undo_operation=_ALBUM_COVER_UNDO,
                    undo_operation_id=chunk.operation_id,
                )
            )
            return
        if chunk.undo_operation == _LOSSLESS_UNDO:
            # 0.9.1: one song of a trim, with the single repair's own Undo.
            if chunk.undone:
                self.workspace.show_notice("That song was undone already · nothing changed")
                return
            self.undo(
                replace(
                    entry,
                    title=f"Trim of {chunk.title}",
                    detail=f"One song of this trim: {chunk.title}",
                    count=1,
                    tracks=(ActivityTrack(chunk.title, "trimmed"),),
                    operation_ids=(chunk.operation_id,),
                    undo_operation=_LOSSLESS_UNDO,
                    undo_operation_id=chunk.operation_id,
                )
            )
            return
        file_source = _FILE_UNDO_SOURCES.get(chunk.undo_operation)
        if chunk.with_repairs or chunk.review_path:
            self._undo_review_item(entry, chunk)
            return
        if file_source is not None:
            if chunk.undone:
                self.workspace.show_notice("That file was undone already · nothing changed")
                return
            part = replace(
                entry,
                title=f"{entry.title} · {chunk.title or 'one file'}",
                count=1,
                source=file_source,
                tracks=(ActivityTrack(chunk.title or "One file", "its original"),),
                detail=f"One file of this run: {chunk.title}" if chunk.title else entry.detail,
            )
        else:
            part = replace(
                entry,
                title=f"{entry.title} · one chunk",
                count=chunk.count,
                tracks=(),
                detail=f"One chunk of {chunk.count:,} files of this run",
            )
        arguments: dict[str, Any] = {"operation_id": chunk.operation_id}
        if chunk.undo_operation in _REVIEW_UNDOS:
            write_now = confirm_apply_undo(
                window,
                tool_undo_spec(part),
                tuple(Path(track.path) for track in part.tracks if track.path) or None,
                ask=confirm_write,
            )
            if write_now is None:
                self.workspace.show_notice("Undo cancelled · nothing changed")
                return
            if write_now:
                arguments["navidrome_write_now"] = True
        elif not confirm_write(window, tool_undo_spec(part)):
            self.workspace.show_notice("Undo cancelled · nothing changed")
            return
        factory = window._create_ui_automation_service

        def work(_progress: Callable[[int, int, str], None]) -> object:
            service = factory()
            try:
                return service.invoke(chunk.undo_operation, arguments)
            finally:
                close = getattr(service, "close", None)
                if callable(close):
                    close()

        self._undo_entry = part
        self.workspace.show_notice(f"Undoing: {part.title}…")
        self._undo_runner.start(chunk.undo_operation, work)
        self.update_undo_state()

    def _undo_review_item(self, entry: ActivityEntry, chunk: ActivityChunk) -> None:
        """Confirm the named write on its own, with repairs only for that separate choice."""

        window = self._window
        if chunk.undone:
            self.workspace.show_notice("That change was undone already · nothing changed")
            return
        if chunk.review_path and (
            chunk.undo_operation != "review.undo"
            or chunk.operation_id not in entry.operation_ids
            or not (entry.batch_undo_operation_id or "").startswith("activity-")
        ):
            self.workspace.show_notice("The group changed. Open Activity again.")
            return
        if blocked := self._batch_undo_blocked() or self._batch_undo_writer_blocker():
            self.workspace.show_notice(blocked)
            return
        lease = window.writer_lease_controller
        holder = lease.tool_server_holder()
        if holder is not None and (reason := lease.review_request_blocker()):
            self.workspace.show_notice(reason)
            return
        if chunk.review_path:
            path = chunk.review_path
            part = replace(
                entry,
                title=f"Review · {path}",
                count=1,
                detail=path,
                operation_ids=(chunk.operation_id,),
                undo_operation=chunk.undo_operation,
                undo_operation_id=chunk.operation_id,
                batch_undo_operation_id=None,
                tracks=(ActivityTrack(path, "One Review write", path),),
            )
        else:
            part = replace(
                entry,
                title=f"{entry.title} · with its repair",
                count=max(1, chunk.count),
                detail="The tag change first, then the repair Apply ran before it.",
            )
        spec = repair_undo_spec(part, chunk) if chunk.with_repairs else review_song_undo_spec(part)
        write_now = confirm_apply_undo(
            window,
            spec,
            tuple(Path(track.path) for track in part.tracks if track.path) or None,
            ask=confirm_write,
        )
        if write_now is None:
            self.workspace.show_notice("Undo cancelled · nothing changed")
            return
        if (
            holder != lease.tool_server_holder()
            or self._batch_undo_blocked()
            or self._batch_undo_writer_blocker()
        ):
            self.workspace.show_notice("The writer changed or is busy. Review Undo again.")
            return
        factory = window._create_ui_automation_service
        arguments: dict[str, Any] = {"operation_id": chunk.operation_id}
        if chunk.with_repairs:
            arguments["with_repairs"] = True
        if write_now:
            arguments["navidrome_write_now"] = True

        def work(progress: Callable[[int, int, str], None]) -> object:
            if holder is not None:
                server = lease.connect_tool_server(expected_holder=holder)
                if server is None:
                    raise DesktopServerUnavailable(
                        "The database writer changed. Review Undo again."
                    )
                return server.run_operation(
                    chunk.undo_operation,
                    arguments,
                    progress=progress,
                    reconnect_while=lambda: not self._closed,
                    identified_review=True,
                )
            service = factory()
            try:
                return service.invoke(chunk.undo_operation, arguments)
            finally:
                close = getattr(service, "close", None)
                if callable(close):
                    close()

        self._undo_entry = part
        self.workspace.show_notice(f"Undoing: {part.title}…")
        self._undo_runner.start(chunk.undo_operation, work)
        self.update_undo_state()

    def _on_tool_undone(self, phase: str, result: object) -> None:
        if self._closed:
            return
        entry = self._undo_entry
        window = self._window
        if entry is not None:
            # 0.8.59: the row's details (a file's Undo, a chunk's) are read again when shown.
            self.workspace.forget_detail(entry.key)
        if phase in {PICTURE_REVIEW, PICTURE_UNDO}:
            if entry is None or entry.undo_operation != PICTURE_REVIEW:
                return
            if phase == PICTURE_REVIEW:
                self._confirm_picture_group(entry, result)
                return
            review = self._picture_review
            self._finish_picture_job()
            self._picture_review = None
            if review is None or review.group != entry.undo_operation_id:
                return
            try:
                message = review.result(result)
            except ValueError as error:
                self._on_tool_undo_failed(phase, str(error))
                return
            window.tools_wiring.after_tool_write("album_cover_file")
            self.workspace.show_notice(message)
            window.shell.announce("Album picture Undo", message, view=lambda: self.open_latest())
            self.mark_stale()
            self.update_undo_state()
            return
        if phase in _REVIEW_UNDOS and isinstance(result, dict) and result.get("cancelled"):
            # The server returns a result for Cancel and Pause as well as a completed Undo.
            self.workspace.show_notice(
                "Undo paused" if result.get("desktop_paused_run_id") else "Undo cancelled"
            )
            self.mark_stale()
            self.update_undo_state()
            return
        if phase in {SETTLEMENT_PREVIEW, SETTLEMENT_EXECUTE, SETTLEMENT_UNDO}:
            if entry is None:
                return
            if phase == SETTLEMENT_PREVIEW:
                if entry.undo_operation == SETTLEMENT_PREVIEW:
                    self._choose_sidecar(entry, result)
                return
            undoing = phase == SETTLEMENT_UNDO
            status = (
                "undone" if undoing else "kept" if self._comparison_choice == "keep" else "settled"
            )
            operation = entry.undo_operation_id if undoing else self._comparison_token
            if (
                not operation
                or not isinstance(result, dict)
                or result.get("operation_id") != operation
                or result.get("status") != status
                or not entry.tracks
                or result.get("target") != entry.tracks[0].path
                or result.get("parent_operation_id") not in entry.operation_ids
            ):
                self._on_tool_undo_failed(
                    phase, "The folder change could not be verified. Check Activity."
                )
                return
            if status != "kept":
                window.tools_wiring.after_tool_write(entry.source)
            window.shell.announce(
                "Choice undone" if undoing else "Folder choice recorded",
                str(result.get("message") or "The folder was verified."),
                view=lambda: self.open_latest(),
            )
            self.mark_stale()
            self.update_undo_state()
            return
        if (
            entry is not None
            and entry.source in _FILE_UNDO_SOURCES.values()
            and isinstance(result, dict)
            and result.get("state") != "UNDONE"
        ):
            # A leveling or conversion Undo that could not restore the file says why; it is a
            # warning, never a completion message.
            reason = str(result.get("message") or "The file was not restored.")
            window._show_operation_warning("Undo did not finish", reason[:2000])
            self.workspace.show_notice("Undo did not finish · nothing more was changed")
            self.mark_stale()
            self.update_undo_state()
            return
        if (
            entry is not None
            and isinstance(result, dict)
            and "repairs_found" in result
            and result.get("repairs_undo_problems")
        ):
            # 0.8.61: the tags came back but a repair could not be undone: say which.
            problems = " ".join(str(item) for item in result["repairs_undo_problems"])
            window._show_operation_warning(
                "Undo did not finish",
                (
                    "The tag change was undone, but a repair could not be: "
                    f"{problems} Undo it from its own row in Activity."
                )[:2000],
            )
            self.workspace.show_notice("Tags undone · a repair is still in place")
            self.mark_stale()
            self.update_undo_state()
            return
        undone = undo_result(result) if isinstance(result, dict) else undo_result({})
        if phase == _TRIM_RUN_UNDO and entry is not None:
            if undone.back:
                window.tools_wiring.after_tool_write(entry.source)
            if undone.left or not undone.back:
                window._show_operation_warning(
                    "Undo did not finish", (undone.words or "The result could not be read.")[:2000]
                )
                self.workspace.show_notice("Undo did not finish · Activity names the songs")
            else:
                title = f"Undone: {entry.title}"
                self.workspace.show_notice(f"{title} · {undone.words}")
                window.shell.announce(title, undone.words, view=lambda: self.open_latest())
            self.mark_stale()
            self.update_undo_state()
            return
        restored = result.get("restored_count") if isinstance(result, dict) else None
        detail = (
            f"{restored:,} {'file' if restored == 1 else 'files'} came back from their verified "
            "backups."
            if isinstance(restored, int)
            else "The files came back from their verified backups."
        )
        if entry is not None and entry.source in _FILE_UNDO_SOURCES.values():
            detail = "The changed file went to managed recovery; the original is in its place."
        if entry is not None and entry.undo_operation == _SIDECAR_UNDO:
            if not isinstance(result, dict) or result.get("status") != "undone":
                self._on_tool_undo_failed(phase, "The sidecar Undo did not verify.")
                return
            detail = "The written sidecar was saved to managed recovery."
        elif entry is not None and entry.undo_operation in {_FRAME_UNDO, _LOSSLESS_UNDO}:
            if entry.undo_operation == _LOSSLESS_UNDO and (
                not isinstance(result, dict)
                or (result.get("undone_count") != 1 and not (undone.back and not undone.left))
            ):
                self._on_tool_undo_failed(
                    phase,
                    undone.words or "The repair Undo is incomplete. Check Activity for its result.",
                )
                return
            detail = "The original file was restored and verified."
            if entry.undo_operation == _FRAME_UNDO:
                if isinstance(result, dict) and result.get("projection_pending"):
                    # 0.8.64: its cleanup waits; Needs you shows it with its choices.
                    detail += (
                        " Its cleanup is waiting: the file could not be read to check it, so "
                        "both copies of the original are kept."
                    )
                # Read again either way: an Undo that finished its cleanup ends the notice.
                check_repair_cleanups(window)
        elif entry is not None and entry.undo_operation == _ALBUM_COVER_UNDO:
            if (
                not isinstance(result, dict)
                or result.get("status") != "undone"
                or not entry.undo_operation_id
                or result.get("operation_id") != entry.undo_operation_id
            ):
                self._on_tool_undo_failed(
                    _ALBUM_COVER_UNDO, "The album cover Undo could not be verified. Check Activity."
                )
                return
            detail = str(result.get("message") or "Album cover Undo verified.")
        if isinstance(result, dict) and result.get("saved_covers_note"):
            detail += f" {result['saved_covers_note']}"
        if isinstance(result, dict) and result.get("navidrome_note"):
            detail += f" {result['navidrome_note']}"
        if entry is not None and entry.source == "artist_image":
            detail = "The previous artist image state was restored and verified."
        else:
            window.tools_wiring.after_tool_write(entry.source if entry is not None else "")
        title = f"Undone: {entry.title}" if entry is not None else "Undone."
        self.workspace.show_notice(f"{title} · {detail}")
        window.shell.announce(
            title,
            detail,
            view=lambda: self.open_latest(),
        )
        if isinstance(result, dict):
            window.report_media_server_refresh(result.get("media_server_refresh"))
        self.mark_stale()
        self.update_undo_state()

    def _on_tool_undo_failed(self, phase: str, message: str) -> None:
        if self._closed:
            return
        if phase == PICTURE_UNDO:
            self._finish_picture_job()
            self._picture_review = None
        # Errors stay banners and dialogs, never completion messages.
        # The parent row need not name the Undo run by its "with its repair" chunk.
        review = phase in _REVIEW_UNDOS
        if review and waiting_for_navidrome(message):
            if "Undo the rest" in message:
                self._window.tools_wiring.after_tool_write("review_apply")
            self._window._show_operation_warning("Undo waiting for Navidrome", message[:2000])
            self.workspace.show_notice(message[:2000])
            if self._undo_entry is not None:
                self.workspace.forget_detail(self._undo_entry.key)
            self.mark_stale()
            self.update_undo_state()
            return
        refused = review and message.startswith(("Nothing was undone", "Undo refused"))
        settling = phase in {SETTLEMENT_PREVIEW, SETTLEMENT_EXECUTE}
        title = "Undo result unavailable" if review else "Undo did not finish"
        if refused:
            title = "Undo refused"
        elif settling:
            title = "Check the folder again"
        self._window._show_operation_warning(title, message[:2000])
        if refused:
            self.workspace.show_notice(message[:2000])
        elif settling:
            self.workspace.show_notice("Could not confirm the folder choice · check Activity")
        elif review or (
            self._undo_entry is not None
            and self._undo_entry.undo_operation
            in {
                _LOSSLESS_UNDO,
                _TRIM_RUN_UNDO,
                _SIDECAR_UNDO,
                _ALBUM_COVER_UNDO,
                PICTURE_REVIEW,
                SETTLEMENT_UNDO,
            }
        ):
            self.workspace.show_notice("Undo result unavailable · check Activity")
        else:
            self.workspace.show_notice("Undo did not finish · nothing more was changed")
        if self._undo_entry is not None:
            self.workspace.forget_detail(self._undo_entry.key)
        self.mark_stale()
        self.update_undo_state()

    # A stopped Bulk Apply's batch Undo (0.8.65) ---------------------------------------------

    def undo_stopped_batch(self, entry: ActivityEntry) -> None:
        """Put back everything the stopped Bulk Apply of ``entry`` wrote and kept: its preview
        off the GUI thread, the one structured confirmation, then the run as a job."""

        operation_id = entry.batch_undo_operation_id
        if entry.batch_undo_blocked:
            # 0.8.65 review: nothing can be put back; the row says why, and so does this.
            self.workspace.show_notice(entry.batch_undo_blocked)
            return
        if operation_id:
            self._preview_batch_undo(operation_id, entry.title, carried=False)

    def _continue_batch_undo(self, checkpoint: Any) -> bool:
        """Continue a paused batch Undo: preview what is left again and ask again (a write job
        never renews its confirmation silently)."""

        details = getattr(checkpoint, "details", None) or {}
        operation_id = details.get("operation_id")
        if not isinstance(operation_id, str) or not operation_id:
            return False
        title = str(details.get("title") or "Bulk Apply stopped")
        members = details.get("group_members")
        return self._preview_batch_undo(
            operation_id,
            title,
            carried=True,
            members=members if isinstance(members, list) else None,
        )

    def _batch_undo_writer_blocker(self) -> str | None:
        """Why the batch Undo cannot reach the process that writes, else None (0.8.65
        verification). It runs here when this window writes, and on the automation server when
        that holds writing, as the other Undo actions here do. Otherwise (another window holds
        writing, Safe Mode) the row's button is unavailable and says why before anything is
        read or asked."""

        lease: WriterLeaseController = self._window.writer_lease_controller
        if lease.tool_server_holder() is not None:
            return None
        return lease.unrouted_tool_reason()

    def _batch_undo_blocked(self) -> str:
        return self._window.shell.undo_blocked_reason() or (
            "Undo waits for the running Undo to finish."
            if self._undo_runner.busy or self._batch_runner.busy or self.batch_undo.running
            else ""
        )

    def _preview_batch_undo(
        self, operation_id: str, title: str, *, carried: bool, members: list[str] | None = None
    ) -> bool:
        """``members``: every write of a Review group whose Undo was paused. The songs that are
        back took places in Activity's window, so the row alone may not name the group again."""

        if blocked := self._batch_undo_blocked() or self._batch_undo_writer_blocker():
            self.workspace.show_notice(blocked)
            return False
        lease: WriterLeaseController = self._window.writer_lease_controller
        holder = lease.tool_server_holder()
        factory = self._window._create_ui_automation_service
        arguments: dict[str, Any] = {"operation_id": operation_id}
        if members:
            arguments["group_members"] = members

        def work(progress: Callable[[int, int, str], None]) -> object:
            if holder is not None:
                # 0.8.65 verification: the server holds writing, so it checks the files and
                # runs the Undo; its confirmation binds what it offered.
                server = lease.connect_tool_server(expected_holder=holder)
                if server is None:
                    raise DesktopServerUnavailable(
                        "The database writer changed. Review Undo again."
                    )
                if reason := server.review_request_blocker():
                    raise ValueError(reason)
                return server.call(
                    BATCH_UNDO_PREVIEW,
                    arguments,
                    timeout=LONG_PREVIEW_TIMEOUT_SECONDS,
                )
            service = factory()
            try:
                # 0.8.65 review: each file's check is counted (a large batch hashes many files).
                preview = getattr(service, "preview_stopped_batch_undo", None)
                if callable(preview):
                    return preview(**arguments, progress=progress)
                return service.invoke(BATCH_UNDO_PREVIEW, arguments)
            finally:
                close = getattr(service, "close", None)
                if callable(close):
                    close()

        self._batch_request = (operation_id, title, carried, holder)
        self.workspace.show_notice("Checking the files for Undo…")
        if self._batch_runner.start("preview", work):
            return True
        self._batch_request = None
        self.workspace.show_notice("The Undo preview could not start. Try again.")
        return False

    def _on_batch_undo_result(self, phase: str, result: object) -> None:
        if self._closed:
            return
        if phase == "preview":
            self._confirm_batch_undo(result)
        else:
            self._batch_undo_done(result)

    def _confirm_batch_undo(self, preview: object) -> None:
        request, self._batch_request = self._batch_request, None
        if request is None or not isinstance(preview, dict):
            return
        operation_id, title, carried, holder = request
        if not preview.get("offered"):
            self.workspace.show_notice(str(preview.get("reason") or "Nothing is left to undo."))
            if carried and _nothing_left(preview):
                self.batch_undo.failed()  # nothing is left: the paused Undo is over
            self.mark_stale()
            return
        with_repairs = False
        if preview.get("repairs_note"):
            # 0.8.65 review: the same choice as every Undo of a repaired file, the same default.
            answer = ask_batch_undo_repairs(self._window, str(preview["repairs_note"]))
            if answer is None:
                self.workspace.show_notice("Undo cancelled · nothing changed")
                return
            with_repairs = answer
        if not confirm_write(
            self._window, batch_undo_spec(title, preview, with_repairs=with_repairs)
        ):
            self.workspace.show_notice("Undo cancelled · nothing changed")
            return
        files = preview.get("files")
        scope = [
            str(item["member_operation_id"])
            for item in (files if isinstance(files, list) else [])
            if isinstance(item, dict) and item.get("member_operation_id")
        ]
        confirmation = str(preview.get("confirmation_id") or "")
        members = preview.get("group_members")
        group = {"group_members": members} if isinstance(members, list) and members else {}
        job = self.batch_undo
        job.begin(
            scope,
            carried=carried,
            details={"operation_id": operation_id, "title": title, **group},
        )
        factory = self._window._create_ui_automation_service
        lease: WriterLeaseController = self._window.writer_lease_controller

        def on_server(progress: Callable[[int, int, str], None]) -> dict[str, Any]:
            # 0.8.65 verification: the same run on the server that holds writing. A Pause or a
            # Cancel stops it between files; Continue previews what is left and asks again, as
            # here (this window keeps what is left).
            server = lease.connect_tool_server(expected_holder=holder)
            if server is None:
                raise DesktopServerUnavailable("The database writer changed. Review Undo again.")
            return server.run_operation(
                BATCH_UNDO_EXECUTE,
                {
                    "operation_id": operation_id,
                    "confirmation_id": confirmation,
                    "with_repairs": with_repairs,
                    **(group if carried else {}),
                },
                progress=progress,
                control=lambda: "cancel" if job.stop.is_set() else None,
                reconnect_while=lambda: not self._closed,
                identified_review=True,
            )

        def work(progress: Callable[[int, int, str], None]) -> object:
            if holder is not None:
                result: object = on_server(progress)
            else:
                service = factory()
                try:
                    result = service.execute_stopped_batch_undo(
                        operation_id,
                        confirmation,
                        with_repairs=with_repairs,
                        is_cancelled=job.stop.is_set,
                        progress=progress,
                        **(group if carried else {}),
                    )
                finally:
                    close = getattr(service, "close", None)
                    if callable(close):
                        close()
            if self._closed:
                # The window went during the run: keep exactly what is left for Continue.
                job.keep_from_worker(_left_ids(result), cancelled=job.job.cancel_requested)
            return result

        self.workspace.show_notice(f"Undoing: {title}…")
        if not self._batch_runner.start("execute", work):
            job.failed()
            self.workspace.show_notice("Undo could not start. Check Activity and try again.")
        self.update_undo_state()

    def _on_batch_undo_progress(self, phase: str, done: int, total: int, _text: str) -> None:
        if phase == "execute":
            self.batch_undo.advance(done, total)
        elif phase == "preview" and total and not self._closed:
            self.workspace.show_notice(
                f"Checking the files for Undo · {done:,} of {total:,} done · {done * 100 // total}%"
            )

    def _batch_undo_done(self, result: object) -> None:
        left = _left_ids(result)
        # Pause and Cancel both stop the run; the job tells them apart (read before it ends).
        paused = bool(left) and not self.batch_undo.job.cancel_requested
        self.batch_undo.ended(left)
        document = result if isinstance(result, dict) else {}
        message = str(document.get("message") or "")
        if not message:
            message = (
                "The files came back from their backups."
                if document.get("undone_count")
                else "Nothing was undone."
            )
        if document.get("saved_covers_note"):
            message += f" {document['saved_covers_note']}"
        problems = [
            f"{note.get('name')}: {note.get('reason')}"
            for key in ("refused", "failed", "not_offered", "repair_problems")
            for note in document.get(key) or []
            if isinstance(note, dict)
        ]
        if problems:
            self._window._show_operation_warning(
                "Some files were not put back",
                (
                    f"{message} Left as they are: "
                    + "; ".join(problems[:20])
                    + (f"; and {len(problems) - 20:,} more." if len(problems) > 20 else ".")
                )[:2000],
            )
        title = batch_undo_notice_title(document, paused=paused)
        self.workspace.show_notice(f"{title} · {message}")
        self._window.shell.announce(
            title,
            message,
            view=lambda: self.open_latest(),
        )
        self._window.report_media_server_refresh(document.get("media_server_refresh"))
        self.mark_stale()
        self.update_undo_state()

    def _on_batch_undo_failed(self, phase: str, message: str) -> None:
        if self._closed:
            return
        self._batch_request = None
        if phase == "execute":
            self.batch_undo.failed()
        self._window._show_operation_warning("Undo did not finish", message[:2000])
        self.workspace.show_notice("Undo did not finish · check Activity")
        self.mark_stale()
        self.update_undo_state()

    # Revoke and resume -----------------------------------------------------------------------

    def revoke(self, entry: ActivityEntry) -> None:
        window = self._window
        paths = tuple(Path(path) for path in entry.revoke_paths)
        if not paths:
            self.workspace.show_notice("This Activity row has no approval left to revoke.")
            return
        message = window.review_queue_controller._withdraw_approvals(paths)
        self.workspace.show_notice(message)
        self.mark_stale()

    def resume_scan(self, entry: ActivityEntry) -> None:
        if not entry.scan_job_id:
            self.workspace.show_notice("This Activity row has no scan to continue.")
            return
        self._window.job_surface_controller.resume_scan_job(entry.scan_job_id)
        self.mark_stale()

    # Interrupted changes ---------------------------------------------------------------------

    def set_recovery(self, report: RecoveryAttentionReport) -> None:
        self._report = report
        summary = interrupted_summary(report)
        self.workspace.set_interrupted(summary)
        # 0.8.59: Home's Recent activity lists the interrupted changes first too.
        home = getattr(getattr(self._window, "shell", None), "home", None)
        if home is not None and hasattr(home, "set_interrupted"):
            home.set_interrupted(summary)

    def settle_interrupted(self) -> None:
        report = self._report
        if report is None:
            return
        eligible = tuple(
            item.operation_id
            for item in report.items
            if "reconcile_inventory" in item.resolution_options
        )
        if eligible:
            self._window.history_controller._reconcile_recovery_attention(eligible)
            self.mark_stale()

    def open_interrupted_in_review(self) -> None:
        report = self._report
        if report is not None and report.items:
            self._window.history_controller._open_recovery_items_in_review(report.items)

    def check_interrupted(self) -> None:
        """0.8.61: Check and resolve, from the first interrupted change."""

        report = self._report
        if report is not None and report.items:
            self._window.open_recovery_check([item.operation_id for item in report.items])

    # Covers waiting to be written ------------------------------------------------------------

    def write_saved_covers(self) -> None:
        """0.8.65 review: Write them now, for the covers approvals saved whose Apply could not
        write them. One confirmation lists the files; each is then written as an Apply's saved
        cover is (``ArtworkApplyController``: its own backup, journal and Undo)."""

        window = self._window
        owed = self._owed_covers
        if not owed or self._covers_runner.busy:
            return
        reason = window.shell.undo_blocked_reason().replace("Undo", "Writing the covers", 1)
        if reason:
            self.workspace.show_notice(reason)
            return
        lease = window.writer_lease_controller
        if lease.tool_server_connected():
            # Ask the writer for its own backup choice and exact scope before the dialog.
            expected = sorted(str(saved.path) for saved in owed)

            def check(_progress: object) -> _CoverPreview:
                writer = lease.connect_tool_server()
                if writer is None:
                    raise RuntimeError("The database writer changed. Open Activity again.")
                preview = dict(
                    writer.call(
                        "review.saved_covers.preview", {}, timeout=LONG_PREVIEW_TIMEOUT_SECONDS
                    )
                )
                if not preview.get("offered"):
                    reason = preview.get("reason") or "No confirmed cover is waiting to be written."
                    raise RuntimeError(str(reason))
                offered = sorted(
                    str(cover.get("path"))
                    for cover in preview.get("covers") or ()
                    if isinstance(cover, dict) and cover.get("problem") is None
                )
                if offered != expected:
                    raise RuntimeError("The waiting covers changed. Open Activity again.")
                confirmation = preview.get("confirmation_id")
                retained = preview.get("backup_retained")
                if (
                    not isinstance(retained, bool)
                    or not isinstance(confirmation, str)
                    or not confirmation.strip()
                ):
                    raise RuntimeError("Update the automation server to confirm the cover backups.")

                def write(_progress: object) -> dict[str, Any]:
                    return dict(
                        writer.call(
                            "review.saved_covers.execute",
                            {"confirmation_id": confirmation},
                            timeout=LONG_PREVIEW_TIMEOUT_SECONDS,
                        )
                    )

                return _CoverPreview(owed, retained, write)

            if self._covers_runner.start("check covers", check):
                self.workspace.show_notice(
                    "Checking the waiting covers with the automation server…"
                )
            return
        retained = window._user_settings.backup_strategy == "full_file"
        if not confirm_write(window, saved_covers_spec(owed, retained)):
            return
        if (
            self._closed
            or self._owed_covers != owed
            or not window.artwork_apply_controller.window_writes()
        ):
            self.workspace.show_notice("The waiting covers or writer changed. Open Activity again.")
            return
        # A fresh confirmation can add to an earlier promise, never take one away.
        confirmed = tuple(
            replace(
                saved,
                backup_retained=retained or saved.backup_promised,
            )
            for saved in owed
        )
        window.artwork_apply_controller.write_owed_saved_covers(confirmed)
        self._local_cover_ids = {cover.inventory_record_id for cover in owed}
        self._local_cover_notice = (
            f"Writing {plural(len(owed), 'confirmed cover')} · each gets its own Activity row"
        )
        self.workspace.show_notice(self._local_cover_notice)
        self.mark_stale()

    def local_covers_finished(self, covers: Sequence[SavedCover], message: str) -> None:
        """Only finish this notice for its own covers. A busy song may finish separately."""
        if self._closed or not self._local_cover_ids:
            return
        finished = self._local_cover_ids.intersection(c.inventory_record_id for c in covers)
        if not finished:
            return
        self._local_cover_ids.difference_update(finished)
        if self.workspace.status_label.text() == self._local_cover_notice:
            if self._local_cover_ids:
                message += f" · {len(self._local_cover_ids):,} still waiting"
            self._local_cover_notice = message
            self.workspace.show_notice(message)
        self.mark_stale()

    def _on_saved_covers_written(self, _phase: str, result: object) -> None:
        if self._closed:
            return
        if isinstance(result, _CoverPreview):
            if result.owed != self._owed_covers:
                self.workspace.show_notice("The waiting covers changed. Open Activity again.")
                return
            if not confirm_write(
                self._window, saved_covers_spec(result.owed, result.backup_retained)
            ):
                self.workspace.show_notice("Cover write cancelled.")
                return
            if (
                self._closed
                or result.owed != self._owed_covers
                or not self._window.writer_lease_controller.tool_server_connected()
            ):
                self.workspace.show_notice(
                    "The waiting covers or writer changed. Open Activity again."
                )
                return
            if self._covers_runner.start("saved covers", result.write):
                count = plural(len(result.owed), "confirmed cover")
                self.workspace.show_notice(f"Writing {count} through the automation server…")
            return
        self.workspace.show_notice(_saved_covers_words(result))
        self._read_newest_cover_undo()
        self.mark_stale()

    def _on_saved_covers_failed(self, _phase: str, message: str) -> None:
        if self._closed:
            return
        self.workspace.show_notice(
            message[:500]
            if _phase == "check covers"
            else "Could not confirm which covers were written. Check Activity."
        )
        self.workspace.status_label.setToolTip(message[:500])
        self._read_newest_cover_undo()
        self.mark_stale()

    def _read_newest_cover_undo(self) -> None:
        """0.8.65: the server wrote the covers, so this window has no receipt of its own: their
        row offered Undo only after the next start."""

        window = self._window
        if not window._defer_startup_work:
            window._restore_restart_safe_artwork_undo()
        elif not window._undo_restore_runner.busy:
            window._restore_restart_safe_undo_in_background()

    # Teardown --------------------------------------------------------------------------------

    def shutdown(self) -> None:
        """The window is closing: results of reads still running arrive nowhere."""

        self._closed = True
        self._feed_wanted = False
        self._details_wanted.clear()
        self._look_again = False
        self._look_timer.stop()
        self._feed_runner.discard()
        self._look_runner.discard()
        self._detail_runner.discard()
        # 0.8.65: a batch Undo pauses at its next file; what is left is kept for Continue.
        self.undo_job.request_cancel()
        self.batch_undo.closing()
        self._covers_runner.discard()

    @property
    def busy(self) -> bool:
        """An Undo of a tool's write, or a batch Undo, is running (closing waits for it)."""

        return self._undo_runner.busy or self._batch_runner.busy


def _left_ids(result: object) -> list[str]:
    """The files a batch Undo did not reach (a Pause or Cancel), in order."""

    items = result.get("not_attempted") if isinstance(result, dict) else None
    return [
        str(item["member_operation_id"])
        for item in (items if isinstance(items, list) else [])
        if isinstance(item, dict) and item.get("member_operation_id")
    ]


def _nothing_left(preview: dict[str, Any]) -> bool:
    """Whether a refused preview ends the paused Undo. It stays paused while its songs or their
    backups don't answer, one waits for recovery, or the group could not be read."""

    files = preview.get("files")
    kinds = {
        item.get("refused_kind")
        for item in (files if isinstance(files, list) else [])
        if isinstance(item, dict)
    }
    if preview.get("left_out") or kinds & {"song_unreachable", "backup_unreachable"}:
        return False
    if str(preview.get("operation_id")).startswith("activity-"):
        return bool(kinds or preview.get("put_back_count"))
    return True


def batch_undo_notice_title(result: dict[str, Any], *, paused: bool = False) -> str:
    """The completion notice's title for what the run did (0.8.65 review): before, it said
    "Undone" also when nothing was put back or the run was paused."""

    if str(result.get("operation_id")).startswith("activity-"):
        count = int(result.get("undone_song_count", result.get("undone_count")) or 0)
        summary = f"{plural(count, 'song')} put back"
        if paused:
            return f"Undo paused · {summary}"
        if result.get("cancelled"):
            return f"Undo cancelled · {summary}"
        return summary
    scope = "the files the stopped Bulk Apply wrote"
    if paused:
        return f"Undo paused: {scope}"
    if result.get("cancelled"):
        return f"Undo cancelled: {scope}"
    if not result.get("undone_count"):
        return f"Nothing put back: {scope}"
    return f"Put back: {scope}"


def ask_batch_undo_repairs(parent: QWidget, note: str) -> bool | None:
    """Whether to undo the repairs too (0.8.65 review): True, False, or None when cancelled.

    The same choice every Undo of a repaired file offers, with the same default: keep them."""

    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle("Undo the repairs too?")
    box.setText(note)
    keep = box.addButton("Keep the repairs", QMessageBox.ButtonRole.AcceptRole)
    undo = box.addButton("Undo the repairs too", QMessageBox.ButtonRole.DestructiveRole)
    box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(keep)
    box.exec()
    clicked = box.clickedButton()
    if clicked is keep:
        return False
    if clicked is undo:
        return True
    return None


def batch_undo_spec(
    title: str, preview: dict[str, Any], *, with_repairs: bool = False
) -> WriteConfirmationSpec:
    """The one structured confirmation of a stopped Bulk Apply's batch Undo (0.8.65).

    0.8.65 review: every file is named (a batch has at most 256), each left-out file with its
    reason; with repairs it says so, and without them it says what stays."""

    grouped = str(preview.get("operation_id")).startswith("activity-")
    files = [item for item in preview.get("files") or [] if isinstance(item, dict)]
    refusals = {
        "no_backup": "left as it is: no backup to go back to",
        "backup_unreachable": "left as it is · backup could not be reached",
        "song_missing": "left as it is · song missing",
        "song_unreachable": "left as it is · song could not be reached",
    }
    rows = tuple(
        ChangeRow(
            str(item.get("name") or "A file"),
            "Restored",
            "as Review wrote it" if grouped else "as the Bulk Apply wrote it",
            (
                refusals.get(str(item.get("refused_kind")), "left as it is: changed since")
                if item.get("refused_reason")
                else "its original, and its repair undone"
                if with_repairs and item.get("repair_count")
                else "its original"
            ),
            str(item.get("source") or ""),
        )
        for item in files
    )
    problems = tuple(
        f"{item.get('name')}: {item.get('refused_reason')}"
        for item in files
        if item.get("refused_reason")
    ) + tuple(
        f"{note.get('name')}: {note.get('reason')}"
        for note in preview.get("left_out") or []
        if isinstance(note, dict)
    )
    ready = len(files) - sum(1 for item in files if item.get("refused_reason"))
    noun = "file" if ready == 1 else "files"
    repairs_note = str(preview.get("repairs_note") or "")
    writer = "Review wrote" if grouped else "this Bulk Apply wrote and kept"
    return WriteConfirmationSpec(
        title="Undo these Review changes" if grouped else "Undo everything this batch wrote",
        summary=(
            f"Put back the {ready:,} {noun} {writer}, newest first, each "
            "from its verified backup and at its old place"
            + (", and undo the repairs Apply ran before their tags." if with_repairs else ".")
        ),
        rows=rows,
        steps=(
            "Check each file still holds exactly what Review wrote."
            if grouped
            else "Check each file still holds exactly what the Bulk Apply wrote.",
            "Restore it from its verified backup through its own Undo, newest first"
            + (", then undo its repairs, newest first." if with_repairs else "."),
            "Leave a file that changed since, or has no backup, as it is, and list it.",
            "Record each file's Undo in Activity."
            if grouped
            else "Record the counts and the files left on the batch's row in Activity.",
        ),
        confirm_label=f"Put back {ready:,} {noun}" + (" and their repairs" if with_repairs else ""),
        problems=problems,
        unchanged=((repairs_note,) if repairs_note and not with_repairs else ()),
        reversibility=(
            "Each file's own Undo is recorded; approve and apply a file again in Review to write "
            "it again."
        ),
        scope=title,
    )


def _saved_covers_words(result: object) -> str:
    message = result.get("message") if isinstance(result, dict) else None
    return str(message or "The confirmed covers were sent to the automation server.")


def saved_covers_spec(owed: Sequence[SavedCover], backup_retained: bool) -> WriteConfirmationSpec:
    """The confirmation of Write them now (0.8.65 review): every waiting cover, by its file."""

    count = len(owed)
    return WriteConfirmationSpec(
        title="Write the confirmed covers",
        summary=(
            f"Embed the cover chosen in Review in {plural(count, 'file')} whose approved tags "
            "were already applied."
        ),
        rows=tuple(
            ChangeRow(
                saved.path.name, "Cover", None, "the cover its approval saved", str(saved.path)
            )
            for saved in owed
        ),
        steps=(
            "Check each file is still the one its Apply left; a changed or missing file is left "
            "as it is and its cover stays saved.",
            "Back up each file, embed the cover and verify it, one file after the other.",
            "Record each cover write in Activity.",
        ),
        reversibility=saved_cover_backup_words(backup_retained),
        confirm_label=f"Write {plural(count, 'cover')}",
    )


def review_song_undo_spec(entry: ActivityEntry) -> WriteConfirmationSpec:
    """A grouped row's single-song action names only the chosen write."""
    return WriteConfirmationSpec(
        title="Undo the Review change for this song?",
        scope=entry.detail,
        summary=(
            "Restore one song from its verified backup. "
            "The other songs in this group stay as they are."
        ),
        rows=(ChangeRow(entry.detail, "Restore", None, "Previous tags and path", entry.detail),),
        steps=(
            "Check the saved change and its backup.",
            "Restore the tags, original path and any linked files or cover changed by this Apply.",
            "Record the Undo in Activity.",
        ),
        unchanged=("Any audio repair made before this change stays in place.",),
        confirm_label="Undo this song",
    )


def repair_undo_spec(entry: ActivityEntry, chunk: ActivityChunk) -> WriteConfirmationSpec:
    """The confirmation of a Review write's Undo together with its repairs (0.8.61)."""

    rows = tuple(
        ChangeRow(
            track.title,
            "Restored",
            None,
            "the tags, then the audio as it was before its repair",
            track.path or "",
        )
        for track in entry.tracks[:50]
    )
    return WriteConfirmationSpec(
        title=f"Undo: {entry.title}",
        summary=(
            "Undo the tag change, then the repair Apply ran before it, so the file is exactly as "
            "it was before Apply."
        ),
        rows=rows,
        steps=(
            "Restore the file from the tag change's verified backup.",
            "Then undo each repair, newest first, through its own Undo: each checks the file is "
            "exactly its result before it puts the original back.",
            "Record both Undos in Activity.",
        ),
        reversibility=(
            "A repair that cannot be undone stays in place and is named; its own row in Activity "
            "offers its Undo."
        ),
        confirm_label=(
            "Undo the change and its repair"
            if chunk.count <= 1
            else "Undo the changes and their repairs"
        ),
        scope=entry.detail,
    )


def tool_undo_spec(entry: ActivityEntry) -> WriteConfirmationSpec:
    """The one structured confirmation of a tool write's Undo."""

    count = max(1, entry.count)
    noun = "file" if count == 1 else "files"
    rows = tuple(
        ChangeRow(
            track.title, "Restored", None, track.detail or "from its backup", track.path or ""
        )
        for track in entry.tracks[:50]
    )
    title = f"Undo: {entry.title}"
    if entry.undo_operation == SETTLEMENT_UNDO:
        return WriteConfirmationSpec(
            title="Undo this choice?",
            summary="Restore the folder as it was just before you settled this change.",
            scope=entry.detail,
            rows=rows,
            steps=(
                "Check the file or its absence and verify the saved copy.",
                "Save any displaced file in recovery. Restore the previous file or its absence.",
                "Verify the folder and record the Undo in Activity.",
            ),
            unchanged=("audio files",),
            confirm_label="Undo this choice",
        )
    if entry.undo_operation == _FRAME_UNDO:
        return WriteConfirmationSpec(
            title=title,
            summary="Restore the original audio bytes recorded for this repair.",
            rows=tuple(
                ChangeRow(track.title, "Audio", "trimmed", "the original", track.path or "")
                for track in entry.tracks[:50]
            ),
            steps=(
                "Check the file still matches the repaired file.",
                "Restore the recorded original bytes and verify the file.",
                "Record the Undo in Activity.",
            ),
            confirm_label="Undo frame repair",
            scope=entry.detail,
        )
    if entry.source == "plex_nfo":
        from beatneat.ui.plex_nfo_dialog import sidecar_undo_spec

        return sidecar_undo_spec(entry.detail, rows, title=title)
    if entry.undo_operation == _ALBUM_COVER_UNDO:
        return WriteConfirmationSpec(
            title=title,
            summary=entry.tracks[0].detail if entry.tracks else "Undo this album cover change.",
            scope=entry.detail,
            rows=tuple(
                ChangeRow(track.title, "Album cover", track.path, track.detail, track.path or "")
                for track in entry.tracks
            ),
            steps=(
                "Check that the picture still matches the file that was written.",
                "Save it in managed recovery and restore any picture it replaced.",
                "Verify the album folder and record the Undo in Activity.",
            ),
            unchanged=("audio files", "Kodi's cover cache"),
            confirm_label="Undo album cover",
        )
    if entry.source == "artist_image":
        plex = bool(entry.tracks and entry.tracks[0].path is None)
        return WriteConfirmationSpec(
            title=title,
            summary="Restore the artist image state from before this change.",
            rows=(),
            steps=(
                "Verify the current image and save a recovery copy.",
                "Restore and verify the previous image state.",
            ),
            confirm_label="Undo artist image",
            scope=entry.detail,
            eyebrow="Changes Plex" if plex else "Changes files",
        )
    if entry.source in _FILE_UNDO_SOURCES.values():
        # 0.8.59: one file of an Audio leveling or Format conversion run, by its tool's own Undo.
        leveling = entry.source == "audio_leveling"
        what = "leveling" if leveling else "conversion"
        return WriteConfirmationSpec(
            title=title,
            summary=(
                f"The changed file goes to managed recovery and the original is in its place "
                f"again with its tags, as before the {what}. Activity keeps both the change and "
                "its Undo."
            ),
            rows=tuple(
                ChangeRow(
                    track.title,
                    "File",
                    "leveled" if leveling else "converted",
                    "the original",
                    track.path or "",
                )
                for track in entry.tracks[:50]
            ),
            steps=(
                f"Check the file is exactly as the {what} left it; a file changed since is "
                "refused.",
                "Save the changed file to managed recovery and put back an original it replaced, "
                "verified.",
                "Record the Undo in the journal and update the Library.",
            ),
            confirm_label="Undo leveling" if leveling else "Undo the conversion",
            unchanged=("the other files of this run", "the recovery copies"),
            reversibility="The changed copy stays in managed recovery.",
            scope=entry.detail,
        )
    if entry.undo_operation == _TRIM_RUN_UNDO:
        songs = "song" if count == 1 else "songs"
        return WriteConfirmationSpec(
            title=title,
            summary=(
                f"The original files of {count:,} {songs} come back from the backup folder, byte "
                "for byte, and the trimmed files go there. A song that changed after the trim is "
                "left as it is and named."
            ),
            rows=tuple(
                ChangeRow(track.title, "File", "trimmed", "the original", track.path or "")
                for track in entry.tracks[: min(50, count)]
            ),
            steps=(
                "Check that each file is exactly as the trim left it.",
                "Save the trimmed file in the backup folder and put the original back, verified.",
                "Record each Undo in Activity and read the file's facts again.",
            ),
            confirm_label=f"Undo {count:,} {songs}",
            unchanged=("other files", "the backup copies"),
            reversibility="The trimmed files stay in the backup folder.",
            scope=entry.detail,
        )
    if entry.source == "lossless_audio_repair":
        # 0.8.x (part D): the original comes back whole from managed recovery.
        return WriteConfirmationSpec(
            title=title,
            summary=(
                "The original file comes back from managed recovery, byte for byte; the repaired "
                "file goes to recovery in its place. Activity keeps both the repair and its Undo."
            ),
            rows=tuple(
                ChangeRow(track.title, "File", "repaired", "the original", track.path or "")
                for track in entry.tracks[:50]
            ),
            steps=(
                "Check the file is exactly as the repair left it; a file changed since is refused.",
                "Move the repaired file to managed recovery and copy the original back, verified.",
                "Record the Undo in the journal and read the file's facts again.",
            ),
            confirm_label="Undo the repair",
            unchanged=("other files", "the backup copies"),
            reversibility="The repaired file stays in managed recovery.",
            scope=entry.detail,
        )
    return WriteConfirmationSpec(
        title=title,
        summary=(
            f"The {count:,} {noun} this change wrote go back to their verified backups: tags "
            "and paths as they were before it. Activity keeps both the change and its Undo."
        ),
        rows=rows,
        steps=(
            "Check each file is exactly as the change left it; a file changed since is refused.",
            "Put the verified copy from before the change back in place and verify it.",
            "Record the Undo in the journal, so Activity keeps both.",
        ),
        confirm_label=f"Undo {count:,} {noun}",
        unchanged=("audio", "files the change did not write"),
        reversibility="The Undo is journaled; the files' backups stay until backup cleanup.",
        scope=entry.detail,
    )


__all__ = ["ActivityController", "interrupted_summary", "tool_undo_spec"]
