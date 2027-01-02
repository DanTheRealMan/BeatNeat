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
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from beatneat.application.activity_changes import NewestNumbers, newest_numbers, still_waiting
from beatneat.application.activity_feed import (
    CHUNK_RUN_PREFIX,
    CONVERSION_UNDO_OPERATION,
    COVER_UNDO,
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
    WorkflowDescription,
    WriteDescription,
    read_activity,
    read_activity_detail,
)
from beatneat.application.external_edits import ExternalEdit, collect_external_edits
from beatneat.application.filename_rename import FilenameRenameError
from beatneat.application.format_conversion_transactions import ORIGINAL_BACK
from beatneat.application.gui_yield import wait_for_drawing
from beatneat.application.program_activity import ProgramChange
from beatneat.application.recovery_attention import RecoveryAttentionReport
from beatneat.application.saved_cover_writes import owed_saved_covers
from beatneat.application.saved_covers import SavedCover
from beatneat.application.sound_activity import SOUND_SOURCES
from beatneat.application.split_activity import SPLIT_ALBUM
from beatneat.application.stopped_batch_undo import preview_scope
from beatneat.automation.desktop_server import (
    LONG_PREVIEW_TIMEOUT_SECONDS,
    DesktopServerUnavailable,
)
from beatneat.db.activity_search import song_index
from beatneat.db.bulk_write_runs import MOOD_FILL, TEMPO_KEY_FILL, BulkWriteRuns
from beatneat.db.engine import SessionFactory
from beatneat.db.lyric_exports import ExportEvent, LyricExportStore
from beatneat.db.ui_state_repository import (
    ActivityJournalState,
    ActivityJournalStateRepository,
    ListLayoutState,
)
from beatneat.domain.format_conversion import left_as_changed
from beatneat.messages import viewing_draft
from beatneat.ui import messages_activity as activity
from beatneat.ui import plex_undo
from beatneat.ui import review_messages as msg
from beatneat.ui.action_availability import ask_at_click, report_blocker
from beatneat.ui.activity_jobs import blocked_words
from beatneat.ui.activity_labels import entry_words, track_words
from beatneat.ui.activity_workspace import (
    ActivityWorkspace,
    InterruptedSummary,
    UndoState,
)
from beatneat.ui.album_notes import rename_failure
from beatneat.ui.album_picture_undo import REVIEW as PICTURE_REVIEW
from beatneat.ui.album_picture_undo import UNDO as PICTURE_UNDO
from beatneat.ui.album_picture_undo import PictureControls, PictureReview, picture_review
from beatneat.ui.apply_undo_question import recorded_undo_rows
from beatneat.ui.background_workers import ScanCancellationToken
from beatneat.ui.change_undo import (
    CHANGE_UNDOS,
    change_undo_answer,
    change_undo_question,
    taken_back,
    undo_covers,
)
from beatneat.ui.dialog_write_job import stopped_batch_undo_job
from beatneat.ui.library_delete_controller import read_restorable_removals
from beatneat.ui.list_layout_store import layout_store
from beatneat.ui.messages_playlist_additions import ADD_CHECK
from beatneat.ui.messages_tools_plex import PLAYLIST_ADD_UNCONFIRMED, PLAYLIST_OPEN_CHOICES
from beatneat.ui.navidrome_undo import confirm_apply_undo, waiting_for_navidrome
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.notices import show_notice
from beatneat.ui.playlists_left_words import playlists_left_words
from beatneat.ui.program_undo import (
    ADDITION_PREVIEW,
    ADDITION_UNDO,
    PROGRAM_UNDOS,
    UndoAnswer,
    addition_answer,
    addition_question,
    undo_answer,
    undo_arguments,
    undo_question,
)
from beatneat.ui.recovery_notice import named_entries
from beatneat.ui.repair_cleanup_controller import check_repair_cleanups
from beatneat.ui.repair_undo_words import undo_result
from beatneat.ui.review_items import saved_cover_backup_words
from beatneat.ui.service_task import Progress, TaskRunner, Work
from beatneat.ui.shell_banners import BannerAction
from beatneat.ui.sidecar_settlement_dialog import ask_sidecar_choice, checked_preview
from beatneat.ui.sound_activity_words import sound_undo_done, sound_undo_spec, sound_undo_target
from beatneat.ui.split_album_words import split_undo_spec, split_undone
from beatneat.ui.system_error_words import plain_words
from beatneat.ui.table_widgets import save_list_preferences
from beatneat.ui.tool_server_service import NoAnswer, ToolWriteRoute
from beatneat.ui.window_jobs import JobControls, WindowJob
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write
from beatneat.ui.write_dialog import WriteDialogSpec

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
_FILE_SOURCES: Final = frozenset(_FILE_UNDO_SOURCES.values()) | SOUND_SOURCES
_FRAME_UNDO: Final = "audio.repair.undo"
_INBOX_PREVIEW: Final = "library.intake.undo.preview"
_INBOX_UNDO: Final = "library.intake.undo.execute"
_RENAME_UNDO: Final = "library.rename.undo"
_RENAME_PREVIEW: Final = "library.rename.undo.preview"
_LOSSLESS_UNDO: Final = "audio.lossless_repairs.undo"
# 0.9.1: every song of a trim at once.
_TRIM_RUN_UNDO: Final = TOOL_UNDO_OPERATIONS["audio_trim_run"]
# 0.9.10: everything that one Apply of Mood, or of BPM and key, wrote.
_APPLY_UNDOS: Final = frozenset(
    {TOOL_UNDO_OPERATIONS[MOOD_FILL], TOOL_UNDO_OPERATIONS[TEMPO_KEY_FILL]}
)
# 0.9.13: all songs of an album that was split.
_SPLIT_UNDO: Final = TOOL_UNDO_OPERATIONS[SPLIT_ALBUM]
# These name what they take back by its run.
_RUN_UNDOS: Final = _APPLY_UNDOS | {_TRIM_RUN_UNDO, _SPLIT_UNDO}
_ALBUM_COVER_UNDO: Final = TOOL_UNDO_OPERATIONS["album_cover_file"]
_SIDECAR_UNDO: Final = "plex.nfo.undo"
_REVIEW_UNDOS: Final = frozenset({"review.undo", "review.bulk_undo"})
# 0.9.10: these put back tags that Plex shows. The artist names' own Undo tells Plex by itself.
_PLEX_UNDOS: Final = _REVIEW_UNDOS | {
    "library.tags.undo",
    "library.credits.repair.undo",
    "library.genres.repair.undo",
}
# 0.9.9: through the automation server each of these is a run with progress, never one request that
# the window gives up on. These go from item to item, so their Cancel works in between, here too;
# the others put one change back in one piece, so theirs works only while their run waits.
_STEPPED_UNDOS: Final = frozenset(
    {
        "library.tags.undo",
        *_RUN_UNDOS,
        COVER_UNDO,
        PICTURE_REVIEW,
        PICTURE_UNDO,
        ADDITION_PREVIEW,
        ADDITION_UNDO,
    }
)
# These only read: a stop, or a lost server, has changed nothing.
_UNDO_CHECKS: Final = frozenset(
    {PICTURE_REVIEW, SETTLEMENT_PREVIEW, _RENAME_PREVIEW, ADDITION_PREVIEW}
)
# 0.8.65: a stopped Bulk Apply's batch Undo (``application/stopped_batch_undo``).
BATCH_UNDO_PREVIEW: Final = "review.stopped_batch_undo.preview"
BATCH_UNDO_EXECUTE: Final = "review.stopped_batch_undo.execute"
_TRANSACTION_KINDS: Final = {
    "album_move": msg.ACTIVITY_RECOVERY_FILENAME_APPLY,
    "album_move_undo": msg.ACTIVITY_RECOVERY_FILENAME_UNDO,
    "file_apply": msg.ACTIVITY_BANNER_FILE_APPLY,
    "file_undo": msg.ACTIVITY_BANNER_FILE_UNDO,
    "bulk_file_apply": msg.ACTIVITY_BANNER_BULK_FILE_APPLY,
    "bulk_file_undo": msg.ACTIVITY_BANNER_BULK_FILE_UNDO,
    "artwork_apply": msg.ACTIVITY_BANNER_ARTWORK_APPLY,
    "artwork_undo": msg.ACTIVITY_BANNER_ARTWORK_UNDO,
    "duplicate_remove": msg.ACTIVITY_BANNER_DUPLICATE_REMOVE,
    "duplicate_restore": msg.ACTIVITY_BANNER_DUPLICATE_RESTORE,
    "library_delete": msg.ACTIVITY_BANNER_LIBRARY_DELETE,
}


@dataclass(frozen=True, slots=True)
class _Stoppable:
    """The Cancel of an Undo of added songs in this window, before a playlist changes."""

    is_cancelled: Callable[[], bool]

    def hooks(self, _kind: str) -> dict[str, Any]:
        return {"is_cancelled": self.is_cancelled}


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
    interrupted_lyrics: ExportEvent | None = None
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
    sentence = msg.ACTIVITY_BANNER_COUNT(n=count)
    path = str(getattr(first, "path", "") or "")
    # Library paths are Windows paths; PureWindowsPath splits on both separators on every platform.
    name = (PureWindowsPath(path).name or path) if path else msg.ACTIVITY_RECOVERY_FILE()
    kind = _TRANSACTION_KINDS.get(
        str(getattr(first, "transaction_kind", "")), msg.ACTIVITY_RECOVERY_CHANGE
    )()
    explanation = str(getattr(first, "detail", "") or "")
    if count > 1:
        # 0.8.61: name the files so each notice identifies them.
        try:
            named = named_entries(report.items)
        except (AttributeError, TypeError):
            named = ""
        subject = (
            msg.ACTIVITY_BANNER_NAMES(names=named)
            if named
            else msg.ACTIVITY_BANNER_WHAT(name=name, kind=kind)
        )
        detail = (
            subject
            if any(getattr(item, "journal_settles", False) for item in report.items)
            else f"{subject} {msg.ACTIVITY_BANNER_GUIDE()}"
        )
    else:
        detail = f"{msg.ACTIVITY_BANNER_WHAT(name=name, kind=kind)} {explanation}"
    return InterruptedSummary(
        total=count,
        sentence=sentence,
        detail=" ".join(detail.split()),
        can_settle=any(
            "reconcile_inventory" in getattr(item, "resolution_options", ())
            for item in report.items
        ),
        can_review=any(getattr(item, "affected_paths", ()) for item in report.items),
        can_check=any(not getattr(item, "journal_settles", False) for item in report.items),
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


@dataclass(frozen=True, slots=True)
class _ComparedUndo:
    edits: list[ExternalEdit]
    result: object = None
    failure: str = ""


def _compare_undo(work: Work) -> Work:
    """Keep the worker's original result or error with comparisons for this call only."""

    def run(progress: Progress) -> object:
        with collect_external_edits() as edits:
            try:
                result = work(progress)
            except Exception as error:
                if not edits:
                    raise
                return _ComparedUndo(edits, failure=str(error) or type(error).__name__)
        return _ComparedUndo(edits, result) if edits else result

    return run


class ActivityController(QObject):
    """Reads Activity off the GUI thread and routes its rows' actions."""

    def __init__(self, window: Any, workspace: ActivityWorkspace) -> None:
        super().__init__(window)
        self._window = window
        self.workspace = workspace
        if getattr(getattr(window, "_user_settings", None), "intake_folders", ()):
            workspace.connect_inbox(
                window._create_ui_automation_service,
                lambda: not window._safe_mode and window.database_writer_state == "ready",
            )
        self._index_runner = TaskRunner(window, asked=False)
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
        self._batch_runner.time_label(workspace.status_label)
        self._batch_runner.succeeded.connect(self._on_batch_undo_result)
        self._batch_runner.failed.connect(self._on_batch_undo_failed)
        self._batch_runner.progress.connect(self._on_batch_undo_progress)
        # The batch, its title, whether it continues a paused run, and the automation server
        # that holds writing when the Undo runs there (0.8.65 verification; None: here).
        self._batch_request: tuple[str, str, bool, LeaseHolder | None] | None = None
        # 0.9.10: its row is the newest part of a longer series, and the question says so.
        self._batch_goes_on = False
        self.batch_undo = stopped_batch_undo_job(window, self._continue_batch_undo)
        self._feed_wanted = False
        self._stale = True
        self._details_wanted: list[ActivityEntry] = []
        self._pending_focus: tuple[str, str] | None = None
        self._report: RecoveryAttentionReport | None = None
        self._owed_covers: tuple[SavedCover, ...] = ()
        self._interrupted_lyrics: ExportEvent | None = None
        workspace.keep_lyrics.clicked.connect(self._keep_lyrics)
        self._local_cover_notice = -1
        self._local_cover_ids: set[int] = set()
        self._undo_entry: ActivityEntry | None = None
        self._comparison_holder: LeaseHolder | None = None
        self._comparison_token: str | None = None
        self._picture_review: PictureReview | None = None
        # The albums of a Rename that can't go back, by operation: their songs and the reason.
        self._albums_left: Mapping[str, tuple[int, str]] = {}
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
            if self._background() and not self._index_runner.busy:
                factory = self._window._session_factory
                self._index_runner.start(
                    "names", lambda _: song_index(factory).update(factory, lambda: self._closed)
                )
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
        if getattr(getattr(window, "_user_settings", None), "intake_folders", ()):
            self.workspace.connect_inbox(
                window._create_ui_automation_service,
                lambda: not window._safe_mode and window.database_writer_state == "ready",
            )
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

    @property
    def searching(self) -> bool:
        return bool(self.workspace.search.text().strip()) and (
            self._feed_runner.busy or self._feed_wanted
        )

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
        # The export journal can change without changing a single displayed Activity row.
        previous, current = self._interrupted_lyrics, read.interrupted_lyrics
        if previous is current or (
            previous is not None
            and current is not None
            and previous.operation_id == current.operation_id
            and previous.event_index == current.event_index
        ):
            return
        self._interrupted_lyrics = current
        self.workspace.lyrics_file.setText(
            msg.ACTIVITY_LYRICS_INTERRUPTED() + "\n" + current.target_path if current else ""
        )
        self.workspace.lyrics_banner.setVisible(current is not None)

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
            interrupted_lyrics=next(iter(LyricExportStore(factory).unresolved(limit=1)), None),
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

        if entry.journal == "inbox":
            return entry.undo_operation == _INBOX_PREVIEW and bool(entry.undo_operation_id)
        if entry.source in {"review_run", "full_auto"}:
            return entry.undo_operation == "review.bulk_undo" and bool(entry.undo_operation_id)
        if entry.source == "whole_rename":
            members = set(entry.operation_ids)
            return (
                entry.outcome == "done"
                and entry.journal == "filename"
                and entry.undo_operation == _RENAME_UNDO
                and bool(entry.undo_operation_id)
                and (
                    entry.operation_ids == (entry.undo_operation_id,)
                    or (
                        entry.change is not None
                        and entry.change.batch == entry.undo_operation_id
                        and bool(entry.undo_parts)
                        and all(
                            p.operation_id in members and p.undo_operation == _RENAME_UNDO
                            for p in entry.undo_parts
                        )
                    )
                )
            )
        return entry.undo_operation in _TOOL_UNDOS and bool(
            entry.undo_operation_id or entry.undo_parts
        )

    def can_undo(self, entry: ActivityEntry) -> bool:
        if entry.undo_operation == SETTLEMENT_PREVIEW:
            return entry.outcome == "failed" and bool(entry.undo_operation_id)
        if not entry.undo_applies:
            return False
        if entry.source == "whole_rename":
            return self._tool_undo(entry)
        if self._tool_undo(entry):
            return True
        return entry.change is not None and self._window.shell.undo_route(entry.change) is not None

    def open_recycle_bin(self) -> None:
        if sys.platform == "win32":
            try:
                # Windows Shell namespace constant, independent of file and journal data.
                os.startfile("shell:RecycleBinFolder")  # nosec B606, B607
            except OSError:
                self.workspace.show_notice(msg.ACTIVITY_NOTICE_BIN())

    def _undo_state(self) -> UndoState:
        reason = self._window.shell.undo_blocked_reason()
        if self._undo_runner.busy:
            reason = msg.ACTIVITY_BLOCK_UNDO_UNDO.text
        return UndoState(
            self.can_undo,
            enabled=not reason,
            blocked_reason=blocked_words(reason),
            entry_blocker=self._undo_writer_blocker,
        )

    def _undo_writer_blocker(self, entry: ActivityEntry) -> str | None:
        if entry.source == "whole_rename":
            return self._batch_undo_writer_blocker()
        if entry.undo_operation not in _TOOL_UNDOS:
            if entry.batch_undo_operation_id:
                return self._batch_undo_writer_blocker()
            if self._window.database_writer_state == "read_only" and entry.change is not None:
                writer: WriterLeaseController = self._window.writer_lease_controller
                if writer.tool_server_holder() is None:
                    return writer.unrouted_tool_reason("undo this change")
            if self._window.database_writer_state == "recovering":
                # 0.9.9: the start still settles interrupted changes and refuses every write.
                # Said here, before the question, never as the database's own words after it.
                holder: WriterLeaseController = self._window.writer_lease_controller
                return holder.unrouted_tool_reason()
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
            msg.ACTIVITY_BLOCK_UNDO_UNDO.text if self._undo_runner.busy else ""
        )
        if blocked:
            self.workspace.show_notice(blocked_words(blocked))
            return
        if writer_blocked := self._undo_writer_blocker(entry):
            self.workspace.show_notice(blocked_words(writer_blocked))
            # 0.9.7: the click asks whether to switch this window to writing.
            self._window.writer_lease_controller.ask_to_write(
                "undo this change", retry=lambda: self.undo(entry)
            )
            return
        if self._window.writer_lease_controller.server_click(
            "undo this change", lambda: self.undo(entry)
        ):
            return
        if entry.journal == "inbox":
            if self._tool_undo(entry):
                self._inbox_undo(entry)
            return
        if entry.source == "whole_rename":
            if self._tool_undo(entry):
                self._album_undo(entry, _RENAME_PREVIEW)
            return
        route = None if entry.change is None else window.shell.undo_route(entry.change)
        if route is not None and not self._tool_undo(entry):
            route()  # the window's own Undo and its one confirmation
            return
        operation = entry.undo_operation
        # A row of several covers has no single one: each of its parts is undone on its own.
        operation_id = entry.undo_operation_id or ""
        if not operation or not self._tool_undo(entry):
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_UNAVAILABLE())
            self.refresh()
            return
        if operation == ADDITION_PREVIEW:
            self._addition_undo(entry, operation)
            return
        # 0.9.10: the server takes back each of them when it holds writing.
        lease = window.writer_lease_controller
        holder = lease.tool_server_holder()
        if operation in {SETTLEMENT_PREVIEW, PICTURE_REVIEW}:
            self._picture_review = None
            self._comparison_holder = holder
            self._comparison_token = self._comparison_choice = None
        elif not confirm_write(window, _undo_question(window, entry, operation)):
            self.workspace.show_notice(msg.ACTIVITY_UNDO_CANCELLED())
            return
        if holder is None and lease.change_refused(
            self.workspace.show_notice, action="undo this change", ask=True
        ):
            return
        factory = window._create_ui_automation_service
        arguments = (
            {"group_id": operation_id}
            if operation == PICTURE_REVIEW
            else {"run_id": operation_id}
            if operation == _LOSSLESS_UNDO and entry.undo_parts
            else {"repair_ids": [operation_id]}
            if operation == _LOSSLESS_UNDO
            else {"run_id": operation_id}
            if operation in _RUN_UNDOS
            else undo_arguments(operation, operation_id)
            if operation in PROGRAM_UNDOS
            else {"operation_id": operation_id}
        )

        stepped = operation in _STEPPED_UNDOS or (
            operation == _LOSSLESS_UNDO and bool(entry.undo_parts)
        )
        boundary = self._begin_undo(
            operation, entry.undo_asked, cancellable=stepped or holder is not None
        )

        def work_covers(progress: Callable[[int, int, str], None]) -> object:
            if holder is not None:
                return undo_covers(
                    entry.undo_parts,
                    lambda cover: _on_server(
                        lease,
                        holder,
                        operation,
                        {"operation_id": cover},
                        lambda _done, _total, _name: None,
                        boundary,
                        msg.ACTIVITY_NOTICE_WRITER(),
                    ),
                    progress,
                    boundary.is_cancelled if boundary is not None else lambda: False,
                )
            service = factory()
            try:
                return undo_covers(
                    entry.undo_parts,
                    lambda cover: service.invoke(operation, {"operation_id": cover}),
                    progress,
                    boundary.is_cancelled if boundary is not None else lambda: False,
                )
            finally:
                service.close()

        def work(progress: Callable[[int, int, str], None]) -> object:
            if operation == COVER_UNDO:
                return work_covers(progress)
            if holder is not None:
                return _on_server(
                    lease,
                    holder,
                    operation,
                    arguments,
                    progress,
                    boundary,
                    msg.ACTIVITY_NOTICE_WRITER(),
                )
            service = factory()
            try:
                if stepped:
                    return service.invoke(
                        operation,
                        arguments,
                        controls=PictureControls(
                            progress, lambda: boundary is not None and boundary.is_cancelled()
                        ),
                    )
                return service.invoke(operation, arguments)
            finally:
                close = getattr(service, "close", None)
                if callable(close):
                    close()

        self._undo_entry = entry
        self.workspace.show_notice(
            msg.ACTIVITY_NOTICE_CHECK_PICTURES()
            if operation == PICTURE_REVIEW
            else msg.ACTIVITY_NOTICE_READ_STATES()
            if operation == SETTLEMENT_PREVIEW
            else msg.ACTIVITY_UNDO_RUNNING(title=entry_words(entry)[0])
        )
        self._undo_runner.start(operation, _compare_undo(work))
        self.update_undo_state()

    def _inbox_undo(self, entry: ActivityEntry, confirmation: str = "") -> None:
        window = self._window
        if (
            self._closed
            or self._undo_runner.busy
            or window._safe_mode
            or window.database_writer_state != "ready"
            or window.shell.undo_blocked_reason()
        ):
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_WRITER())
            return
        phase = _INBOX_UNDO if confirmation else _INBOX_PREVIEW
        args = (
            {"confirmation_id": confirmation}
            if confirmation
            else {"run_id": entry.undo_operation_id}
        )
        factory = window._create_ui_automation_service

        def work(_progress: object) -> object:
            service = factory()
            try:
                return service.invoke(phase, args)
            finally:
                service.close()

        self._undo_entry = entry
        self._undo_runner.start(phase, work)
        self.update_undo_state()

    def _album_undo(self, entry: ActivityEntry, phase: str) -> None:
        """Only a completed album's own receipt, including on a server-owned library."""
        window = self._window
        lease: WriterLeaseController = window.writer_lease_controller
        holder = lease.tool_server_holder()
        if phase == _RENAME_PREVIEW:
            self._comparison_holder = holder
        elif holder != self._comparison_holder or window.shell.undo_blocked_reason():
            self._on_tool_undo_failed(phase, msg.ACTIVITY_NOTICE_WRITER())
            return
        if holder is None and lease.change_refused(
            self.workspace.show_notice, action="undo this change", ask=True
        ):
            self.update_undo_state()
            return
        factory = window._create_ui_automation_service
        # The question named the albums that can't go back: the Undo leaves those alone.
        left = self._albums_left if phase == _RENAME_UNDO else {}
        boundary = self._begin_undo(
            phase, entry.undo_asked, cancellable=holder is not None or bool(entry.undo_parts)
        )

        def work(progress: Callable[[int, int, str], None]) -> object:
            service = None if holder is not None else factory()

            def call(operation: str) -> object:
                arguments = {"operation_id": operation}
                if holder is not None:
                    return _on_server(
                        lease,
                        holder,
                        phase,
                        arguments,
                        progress if not entry.undo_parts else lambda *_: None,
                        boundary,
                        msg.ACTIVITY_NOTICE_WRITER(),
                    )
                if service is None or not service.derived_writes_allowed():
                    raise DesktopServerUnavailable(msg.ACTIVITY_NOTICE_WRITER())
                return service.invoke(phase, arguments)

            try:
                if not entry.undo_parts:
                    return call(entry.undo_operation_id or "")
                return _selected_rename_undo(entry, phase, call, progress, boundary, left)
            finally:
                if service is not None:
                    service.close()

        self._undo_entry = entry
        self.workspace.show_notice(
            msg.WHOLE_CHECK() if phase == _RENAME_PREVIEW else msg.WHOLE_RESTORE()
        )
        self._undo_runner.start(phase, work)
        self.update_undo_state()

    def _addition_undo(
        self, entry: ActivityEntry, phase: str, confirmed: Mapping[str, str] | None = None
    ) -> None:
        """0.9.13: the songs that one click added to playlists. ``ADDITION_PREVIEW`` asks each
        playlist what it can give back, and after the one question ``ADDITION_UNDO`` takes back what
        ``confirmed`` names: the confirmation of each addition."""

        window = self._window
        lease: WriterLeaseController = window.writer_lease_controller
        holder = lease.tool_server_holder()
        if phase == ADDITION_PREVIEW:
            self._comparison_holder = holder
        elif holder != self._comparison_holder or window.shell.undo_blocked_reason():
            self._on_tool_undo_failed(phase, msg.ACTIVITY_NOTICE_WRITER())
            return
        if holder is None and lease.change_refused(
            self.workspace.show_notice, action="undo this change", ask=True
        ):
            self.update_undo_state()
            return
        asked = [part.operation_id for part in entry.undo_parts] or [entry.undo_operation_id or ""]
        calls = (
            {addition: {"confirmation_id": token} for addition, token in confirmed.items()}
            if confirmed is not None
            else {addition: {"addition_id": addition} for addition in asked}
        )
        factory = window._create_ui_automation_service
        boundary = self._begin_undo(phase, len(calls), cancellable=True)
        controls = _Stoppable(lambda: boundary is not None and boundary.is_cancelled())

        def work(progress: Callable[[int, int, str], None]) -> object:
            service = None if holder is not None else factory()
            replies: dict[str, Any] = {}

            def call(arguments: dict[str, Any]) -> object:
                if holder is not None:
                    return _on_server(
                        lease,
                        holder,
                        phase,
                        arguments,
                        lambda *_: None,
                        boundary,
                        msg.ACTIVITY_NOTICE_WRITER(),
                    )
                if service is None or not service.derived_writes_allowed():
                    raise DesktopServerUnavailable(msg.ACTIVITY_NOTICE_WRITER())
                return service.invoke(phase, arguments, controls=controls)

            try:
                for done, (addition, arguments) in enumerate(calls.items()):
                    progress(done, len(calls), "")
                    reply = {"status": "stopped"} if controls.is_cancelled() else call(arguments)
                    if isinstance(reply, NoAnswer) or not isinstance(reply, dict):
                        return reply
                    replies[addition] = reply
                return replies
            finally:
                if service is not None:
                    service.close()

        self._undo_entry = entry
        self.workspace.show_notice(
            ADD_CHECK()
            if phase == ADDITION_PREVIEW
            else msg.ACTIVITY_UNDO_RUNNING(title=entry_words(entry)[0])
        )
        self._undo_runner.start(phase, work)
        self.update_undo_state()

    def _addition_answered(self, phase: str, entry: ActivityEntry | None, result: object) -> None:
        change = None if entry is None else entry.description
        if entry is None or not isinstance(change, ProgramChange) or not isinstance(result, dict):
            self._on_tool_undo_failed(phase, msg.ACTIVITY_NOTICE_RESULT_MISSING())
            return
        ready = {
            addition: str(reply["confirmation_id"])
            for addition, reply in result.items()
            if reply.get("status") == "ready"
        }
        stopped = any(reply.get("status") in {"stopped", "cancelled"} for reply in result.values())
        if phase == ADDITION_UNDO:
            self._tell_undone(entry, addition_answer(change, result), {})
            return
        if not ready and not stopped:
            said = addition_answer(change, result).text
            self._window._show_operation_warning(msg.ACTIVITY_NOTICE_REFUSED(), said)
            self.workspace.show_notice(said)
            self.mark_stale()  # it can have been undone elsewhere
            self.update_undo_state()
            return
        if stopped or not confirm_write(self._window, addition_question(change, result)):
            self.workspace.show_notice(msg.ACTIVITY_UNDO_CANCELLED())
            self.update_undo_state()
            return
        if not self._closed and self._undo_entry is entry and not self._undo_runner.busy:
            self._addition_undo(entry, ADDITION_UNDO, ready)

    def _confirm_album_undo(self, entry: ActivityEntry, result: object) -> None:
        if (
            not isinstance(result, dict)
            or result.get("operation_id") != entry.undo_operation_id
            or not isinstance(result.get("restored_paths"), list)
            or not result["restored_paths"]
            or len(result["restored_paths"]) + _songs_left(result) != entry.undo_asked
        ):
            self._on_tool_undo_failed(_RENAME_PREVIEW, msg.WHOLE_INVALID())
            return
        self._albums_left = result.get("albums_left", {})
        notes = (
            _albums_left_words(result)
            + tuple(
                str(value)
                for name in (
                    "restored_paths",
                    "restored_companion_paths",
                    "folder_image_notes",
                    "lyrics_notes",
                    "restored_playlist_paths",
                )
                for value in result.get(name, ())
            )
            + tuple(filter(None, [playlists_left_words([result])]))
        )
        spec = WriteDialogSpec(
            title=msg.WHOLE_UNDO(),
            operation=msg.WHOLE_RESTORE(),
            scope=msg.WHOLE_SONGS(n=len(result["restored_paths"])),
            changes=notes,
            unchanged=(msg.WHOLE_UNCHANGED_TAGS(),),
            sequence=(msg.WHOLE_VERIFY(),),
            reversibility=msg.WHOLE_NOCOPY()
            if result.get("move_without_copy")
            else msg.WHOLE_HISTORY(),
            confirm_label=msg.WHOLE_UNDO(),
        )
        if not confirm_write(self._window, spec):
            self.workspace.show_notice(msg.ACTIVITY_UNDO_CANCELLED())
            self.update_undo_state()
            return
        if not self._closed and self._undo_entry is entry and not self._undo_runner.busy:
            self._album_undo(entry, _RENAME_UNDO)

    def _begin_undo(
        self, operation: str, count: int, *, cancellable: bool
    ) -> ScanCancellationToken | None:
        """The Undo's job begins, with its Cancel; None: it is one piece here (see
        ``_STEPPED_UNDOS``)."""

        if not cancellable:
            return None
        boundary = ScanCancellationToken()
        job = self.undo_job
        job.cancellation = boundary
        if operation in {PICTURE_REVIEW, PICTURE_UNDO}:
            job.label, job.unit = "Undoing album pictures", "pictures"
        job.controls = (
            JobControls(stop=True, writes_files=operation not in _UNDO_CHECKS)
            if operation in _STEPPED_UNDOS
            else JobControls(stop=True, stop_note=msg.ACTIVITY_UNDO_WAITING_TIP())
        )
        job.begin(count)
        return boundary

    def _picture_progress(self, phase: str, done: int, total: int, text: str) -> None:
        if not self._closed and self.undo_job.cancellation is not None:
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
            self.workspace.show_notice(msg.ACTIVITY_UNDO_CANCELLED())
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
            self._on_tool_undo_failed(PICTURE_REVIEW, msg.ACTIVITY_NOTICE_PICTURES_WRITER())
            return
        if holder is None and lease.change_refused(
            self.workspace.show_notice, action="undo this change", ask=True
        ):
            self.update_undo_state()
            return
        self._picture_review = review
        boundary = self._begin_undo(PICTURE_UNDO, len(review.operations), cancellable=True)
        if holder is None:
            self.undo_job.controls = JobControls(pause=True, stop=True, writes_files=True)
        arguments = {"confirmation_id": review.confirmation}
        factory = window._create_ui_automation_service

        def work(progress: Callable[[int, int, str], None]) -> object:
            if holder is not None:
                return _on_server(
                    lease,
                    holder,
                    PICTURE_UNDO,
                    arguments,
                    progress,
                    boundary,
                    msg.ACTIVITY_NOTICE_PICTURES_WRITER(),
                )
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

        self.workspace.show_notice(msg.ACTIVITY_NOTICE_RECOVER_PICTURES())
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
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_COMPARISON_CLOSED())
            self.update_undo_state()
            return
        lease = window.writer_lease_controller
        if (
            self._undo_runner.busy
            or window.shell.undo_blocked_reason()
            or holder != lease.tool_server_holder()
            or choice not in {option["choice"] for option in preview["choices"]}
        ):
            self._on_tool_undo_failed(SETTLEMENT_PREVIEW, msg.ACTIVITY_NOTICE_CHOICE_GONE())
            return
        if holder is None and lease.change_refused(
            self.workspace.show_notice, action="undo this change", ask=True
        ):
            self.update_undo_state()
            return
        self._comparison_token = preview["confirmation_id"]
        self._comparison_choice = choice
        arguments = {"confirmation_id": preview["confirmation_id"], "choice": choice}
        factory = window._create_ui_automation_service
        boundary = self._begin_undo(SETTLEMENT_EXECUTE, 1, cancellable=holder is not None)

        def work(progress: Callable[[int, int, str], None]) -> object:
            if holder is not None:
                return _on_server(
                    lease,
                    holder,
                    SETTLEMENT_EXECUTE,
                    arguments,
                    progress,
                    boundary,
                    msg.ACTIVITY_NOTICE_FOLDER_WRITER(),
                )
            service = factory()
            try:
                return service.invoke(SETTLEMENT_EXECUTE, arguments)
            finally:
                service.close()

        self.workspace.show_notice(msg.ACTIVITY_NOTICE_FOLDER_CHECK())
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
            msg.ACTIVITY_BLOCK_UNDO_UNDO.text if self._undo_runner.busy else ""
        )
        if blocked:
            self.workspace.show_notice(blocked_words(blocked))
            return
        if window.writer_lease_controller.server_click(
            "undo this change", lambda: self.undo_chunk(entry, chunk)
        ):
            return
        if chunk.undo_operation == _RENAME_PREVIEW:
            if (
                entry.source != "whole_rename"
                or chunk.album_parent != entry.undo_operation_id
                or not self._tool_undo(entry)
                or not any(
                    part.operation_id == chunk.operation_id and part.count == chunk.count
                    for part in entry.undo_parts
                )
            ):
                self.workspace.show_notice(msg.ACTIVITY_NOTICE_GROUP_CHANGED())
                return
            self.undo(
                replace(
                    entry,
                    count=chunk.count,
                    title=chunk.title,
                    operation_ids=(chunk.operation_id,),
                    undo_operation_id=chunk.operation_id,
                    undo_parts=(),
                )
            )
            return
        if chunk.undo_operation == ADDITION_PREVIEW:
            if chunk.undone or chunk.operation_id not in entry.operation_ids:
                self.workspace.show_notice(msg.ACTIVITY_NOTICE_GROUP_CHANGED())
                return
            self.undo(replace(entry, undo_operation_id=chunk.operation_id, undo_parts=()))
            return
        if chunk.undo_operation == BATCH_UNDO_PREVIEW:
            if (
                not chunk.album_parent
                or chunk.album_parent != entry.batch_undo_operation_id
                or entry.source != "review"
                or entry.at_least
                or entry.batch_undo_blocked
                or not chunk.operation_id.startswith("activity-")
                or chunk.undone
            ):
                self.workspace.show_notice(msg.ACTIVITY_NOTICE_GROUP_CHANGED())
                return
            self._preview_batch_undo(
                chunk.operation_id, activity.ALBUM_SCOPE(album=chunk.title), carried=False
            )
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
                    title=msg.ACTIVITY_NOTICE_ALBUM(title=track.title),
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
                self.workspace.show_notice(msg.ACTIVITY_NOTICE_SONG_DONE())
                return
            self.undo(
                replace(
                    entry,
                    description=None,
                    title=msg.ACTIVITY_TRIM_TITLE(title=chunk.title),
                    detail=msg.ACTIVITY_TRIM_DETAIL(title=chunk.title),
                    count=1,
                    tracks=(ActivityTrack(chunk.title, msg.ACTIVITY_FRAME_TRIMMED()),),
                    operation_ids=(chunk.operation_id,),
                    undo_operation=_LOSSLESS_UNDO,
                    undo_operation_id=chunk.operation_id,
                )
            )
            return
        if chunk.undo_operation == COVER_UNDO:
            # 0.9.9: one song of a row of several covers.
            if chunk.undone:
                self.workspace.show_notice(msg.ACTIVITY_NOTICE_SONG_DONE())
                return
            self.undo(
                replace(
                    entry,
                    description=None,
                    title=PureWindowsPath(chunk.title).name or entry_words(entry)[0],
                    detail=chunk.title or entry_words(entry)[1],
                    count=1,
                    tracks=(),
                    operation_ids=(chunk.operation_id,),
                    undo_parts=(chunk,),
                    excluded_covers=(),
                    at_least=False,
                    undo_operation=COVER_UNDO,
                    undo_operation_id=chunk.operation_id,
                )
            )
            return
        file_source = _FILE_UNDO_SOURCES.get(chunk.undo_operation)
        if file_source is not None and entry.source in SOUND_SOURCES:
            file_source = entry.source
        if chunk.with_repairs or chunk.review_path:
            self._undo_review_item(entry, chunk)
            return
        if file_source is not None and chunk.undone:
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_FILE_DONE())
            return
        # 0.9.10: why it can't be written now comes before the question.
        lease = window.writer_lease_controller
        if writer_blocked := self._batch_undo_writer_blocker():
            self.workspace.show_notice(blocked_words(writer_blocked))
            lease.ask_to_write("undo this change", retry=lambda: self.undo_chunk(entry, chunk))
            return
        holder = lease.tool_server_holder()
        review = chunk.undo_operation in _REVIEW_UNDOS
        if review and holder is not None and (reason := lease.review_request_blocker()):
            self.workspace.show_notice(reason)
            return
        if file_source is not None:
            part = replace(
                entry,
                description=None,
                title=f"{entry_words(entry)[0]} · {chunk.title or msg.ACTIVITY_UNDO_FILE_LOWER()}",
                count=1,
                source=file_source,
                tracks=(
                    ActivityTrack(
                        chunk.title or msg.ACTIVITY_UNDO_FILE_UPPER(),
                        sound_undo_target(file_source)
                        if file_source in SOUND_SOURCES
                        else msg.ACTIVITY_UNDO_ORIGINAL_FILE(),
                    ),
                ),
                detail=msg.ACTIVITY_UNDO_SCOPE_FILE(title=chunk.title)
                if chunk.title
                else entry_words(entry)[1],
                undo_operation_id=chunk.operation_id,
            )
        else:
            part = replace(
                entry,
                description=None,
                title=msg.ACTIVITY_UNDO_TITLE_CHUNK(title=entry_words(entry)[0]),
                count=chunk.count,
                tracks=(),
                detail=msg.ACTIVITY_UNDO_SCOPE_CHUNK(n=chunk.count),
            )
        arguments: dict[str, Any] = {"operation_id": chunk.operation_id}
        if review:
            write_now = confirm_apply_undo(
                window,
                _plex_question(window, tool_undo_spec(part)),
                tuple(Path(track.path) for track in part.tracks if track.path) or None,
                ask=confirm_write,
            )
            if write_now is None:
                self.workspace.show_notice(msg.ACTIVITY_UNDO_CANCELLED())
                return
            if write_now:
                arguments["navidrome_write_now"] = True
        elif not confirm_write(window, _undo_question(window, part, chunk.undo_operation)):
            self.workspace.show_notice(msg.ACTIVITY_UNDO_CANCELLED())
            return
        if holder is None and lease.change_refused(
            self.workspace.show_notice, action="undo this change", ask=True
        ):
            return
        factory = window._create_ui_automation_service
        boundary = self._begin_undo(
            chunk.undo_operation, part.undo_asked, cancellable=holder is not None and not review
        )

        def work(progress: Callable[[int, int, str], None]) -> object:
            if holder is not None:
                if review:
                    return self._review_on_server(holder, chunk.undo_operation, arguments, progress)
                return _on_server(
                    lease,
                    holder,
                    chunk.undo_operation,
                    arguments,
                    progress,
                    boundary,
                    msg.ACTIVITY_NOTICE_WRITER(),
                )
            service = factory()
            try:
                return service.invoke(chunk.undo_operation, arguments)
            finally:
                close = getattr(service, "close", None)
                if callable(close):
                    close()

        self._undo_entry = part
        self.workspace.show_notice(msg.ACTIVITY_UNDO_RUNNING(title=part.title))
        self._undo_runner.start(chunk.undo_operation, _compare_undo(work))
        self.update_undo_state()

    def _undo_review_item(self, entry: ActivityEntry, chunk: ActivityChunk) -> None:
        """Confirm the named write on its own, with repairs only for that separate choice."""

        window = self._window
        if chunk.undone:
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_CHANGE_DONE())
            return
        if chunk.review_path:
            grouped = (entry.batch_undo_operation_id or "").startswith(
                "activity-"
            ) and chunk.operation_id in entry.operation_ids
            # Mood and BPM runs have their own batch identity. An older detail page
            # can name songs beyond the Activity feed's window.
            run = entry.undo_operation_id
            in_run = (
                entry.source in {MOOD_FILL, TEMPO_KEY_FILL}
                and entry.undo_operation == TOOL_UNDO_OPERATIONS[entry.source]
                and bool(run)
                and entry.key == f"{CHUNK_RUN_PREFIX}:{run}"
                and BulkWriteRuns(window._session_factory).run_of(chunk.operation_id) == run
            )
            if chunk.undo_operation != "review.undo" or not (grouped or in_run):
                self.workspace.show_notice(msg.ACTIVITY_NOTICE_GROUP_CHANGED())
                return
        if blocked := self._batch_undo_blocked() or ask_at_click(self._batch_undo_writer_blocker()):
            # 0.9.7: a read-only refusal at the click also asks to switch.
            self.workspace.show_notice(blocked_words(blocked))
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
                description=None,
                title=msg.ACTIVITY_SONG_GROUP(path=path),
                count=1,
                detail=path,
                operation_ids=(chunk.operation_id,),
                undo_operation=chunk.undo_operation,
                undo_operation_id=chunk.operation_id,
                batch_undo_operation_id=None,
                tracks=(ActivityTrack(path, msg.ACTIVITY_SONG_SCOPE(), path),),
            )
        else:
            part = replace(
                entry,
                description=None,
                title=msg.ACTIVITY_SONG_REPAIRED_TITLE(title=entry_words(entry)[0]),
                count=max(1, chunk.count),
                detail=msg.ACTIVITY_SONG_REPAIRED_DETAIL(),
            )
        spec = repair_undo_spec(part, chunk) if chunk.with_repairs else review_song_undo_spec(part)
        if chunk.review_path and not chunk.with_repairs:
            values = recorded_undo_rows(window._session_factory, part.operation_ids)
            if chunk.operation_id in values:
                spec = replace(spec, rows=values[chunk.operation_id])
        write_now = confirm_apply_undo(
            window,
            _plex_question(window, spec),
            tuple(Path(track.path) for track in part.tracks if track.path) or None,
            ask=confirm_write,
        )
        if write_now is None:
            self.workspace.show_notice(msg.ACTIVITY_UNDO_CANCELLED())
            return
        if (
            holder != lease.tool_server_holder()
            or self._batch_undo_blocked()
            or self._batch_undo_writer_blocker()
        ):
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_BUSY_WRITER())
            return
        factory = window._create_ui_automation_service
        arguments: dict[str, Any] = {"operation_id": chunk.operation_id}
        if chunk.with_repairs:
            arguments["with_repairs"] = True
        if write_now:
            arguments["navidrome_write_now"] = True

        def work(progress: Callable[[int, int, str], None]) -> object:
            if holder is not None:
                return self._review_on_server(holder, chunk.undo_operation, arguments, progress)
            service = factory()
            try:
                return service.invoke(chunk.undo_operation, arguments)
            finally:
                close = getattr(service, "close", None)
                if callable(close):
                    close()

        self._undo_entry = part
        self.workspace.show_notice(msg.ACTIVITY_UNDO_RUNNING(title=part.title))
        self._undo_runner.start(chunk.undo_operation, _compare_undo(work))
        self.update_undo_state()

    def _review_on_server(
        self,
        holder: LeaseHolder,
        operation: str,
        arguments: dict[str, Any],
        progress: Callable[[int, int, str], None],
    ) -> object:
        """A Review change's Undo on the server that holds writing. The server knows the request
        again, so it goes on after a lost connection."""

        lease: WriterLeaseController = self._window.writer_lease_controller
        server = lease.connect_tool_server(expected_holder=holder)
        if server is None:
            raise DesktopServerUnavailable(msg.ACTIVITY_NOTICE_WRITER())
        return server.run_operation(
            operation,
            arguments,
            progress=progress,
            reconnect_while=lambda: not self._closed,
            identified_review=True,
        )

    def _keep_lyrics(self) -> None:
        event = self._interrupted_lyrics
        if self._closed or event is None:
            return
        if report_blocker(blocked_words(self._batch_undo_blocked()), self.workspace.show_notice):
            return
        window = self._window
        lease = window.writer_lease_controller
        holder = lease.tool_server_holder()
        if holder is None and lease.change_refused(
            self.workspace.show_notice, action="undo this change", ask=True
        ):
            return
        spec = WriteConfirmationSpec(
            title=msg.ACTIVITY_LYRICS_KEEP(),
            summary=msg.ACTIVITY_LYRICS_CLOSE(),
            eyebrow=msg.NAV_ACTIVITY(),
            scope=event.target_path,
            rows=(),
            show_details=True,
            steps=(msg.ACTIVITY_LYRICS_CLOSE(),),
            problems=(msg.ACTIVITY_LYRICS_NO_UNDO(),),
            kind="change",
        )
        if not confirm_write(window, spec) or self._closed or self._interrupted_lyrics != event:
            return
        if report_blocker(blocked_words(self._batch_undo_blocked()), self.workspace.show_notice):
            return
        factory = window._create_ui_automation_service
        operation = "library.lyrics.local.keep"
        arguments = {
            "operation_id": event.operation_id,
            "event_index": event.event_index,
            "confirm": True,
        }

        def keep(_progress: object) -> object:
            if holder is not None:
                writer = lease.connect_tool_server(expected_holder=holder)
                if writer is None:
                    raise DesktopServerUnavailable(msg.ACTIVITY_NOTICE_WRITER())
                return writer.call(operation, arguments)
            service = factory()
            try:
                return service.invoke(operation, arguments)
            finally:
                service.close()

        self._undo_entry = None
        self._undo_runner.start(operation, keep)
        self.update_undo_state()

    def _on_tool_undone(self, phase: str, result: object) -> None:
        if self._closed:
            return
        if isinstance(result, _ComparedUndo):
            from beatneat.ui.external_edits import show_external_edits

            show_external_edits(self._window, result.edits)
            if result.failure:
                self._on_tool_undo_failed(phase, result.failure)
                return
            result = result.result
        if phase == "library.lyrics.local.keep":
            self.refresh()
            self.update_undo_state()
            return
        entry = self._undo_entry
        window = self._window
        if entry is not None:
            # 0.8.59: the row's details (a file's Undo, a chunk's) are read again when shown.
            self.workspace.forget_detail(entry.key)
        self._finish_picture_job()
        if phase in {_INBOX_PREVIEW, _INBOX_UNDO}:
            from beatneat.ui import messages_inbox as inbox
            from beatneat.ui.inbox_activity import _left_words, confirm_list, run_summary

            self.update_undo_state()
            if entry is None or entry.journal != "inbox" or not isinstance(result, dict):
                self.workspace.show_notice(inbox.INBOX_RECHECK())
                return
            token = result.get("confirmation_id")
            if phase == _INBOX_UNDO:
                done = result.get("status") == "undone"
                self.workspace.show_notice(
                    _left_words(result) or (inbox.INBOX_UNDONE() if done else inbox.INBOX_RECHECK())
                )
                self.mark_stale()
                self.refresh()
            elif (
                result.get("status") == "ready"
                and not result.get("problem")
                and result.get("can_undo", True) is True
                and result.get("items")
                and isinstance(token, str)
                and token.strip()
            ):
                if (
                    confirm_list(window, inbox.INBOX_UNDO(), run_summary(result))
                    and self._undo_entry is entry
                    and not self._closed
                ):
                    self._inbox_undo(entry, token)
            else:
                self.workspace.show_notice(_left_words(result) or inbox.INBOX_UNAVAILABLE())
            return
        if isinstance(result, NoAnswer):
            self._undo_unanswered(phase, entry)
            return
        if entry is not None and entry.source == "full_auto" and phase == "review.bulk_undo":
            if isinstance(result, dict) and result.get("status") == "undone":
                window.full_auto_controller.forget_run(entry.undo_operation_id)
            if not window._undo_restore_runner.busy:
                window._restore_restart_safe_undo_in_background()
        if phase == "plex.sync.undo" and entry is not None and isinstance(result, dict):
            answer = UndoAnswer(
                plex_undo.field_result(result),
                "done" if result.get("status") == "undone" else "open",
            )
            self._tell_undone(entry, answer, result)
            return
        if phase in {ADDITION_PREVIEW, ADDITION_UNDO}:
            self._addition_answered(phase, entry, result)
            return
        if phase in PROGRAM_UNDOS and entry is not None:
            self._program_undone(entry, result)
            return
        if isinstance(result, dict) and _ended_early(phase, result):
            self._undo_stopped(entry, result)
            return
        if phase in CHANGE_UNDOS and entry is not None:
            if not isinstance(result, dict):
                self._on_tool_undo_failed(phase, msg.ACTIVITY_NOTICE_RESULT_MISSING())
                return
            window.tools_wiring.undone_in_activity(taken_back(entry, result))
            self._tell_undone(entry, change_undo_answer(entry, result), result)
            return
        if phase in {_RENAME_PREVIEW, _RENAME_UNDO}:
            if entry is None or entry.source != "whole_rename":
                return
            if phase == _RENAME_PREVIEW:
                self._confirm_album_undo(entry, result)
                return
            if (
                not isinstance(result, dict)
                or not result.get("operation_id")
                or result.get("parent_operation_id") != entry.undo_operation_id
                or result.get("restored_count", 0) + _songs_left(result) != entry.undo_asked
            ):
                self._on_tool_undo_failed(phase, msg.ACTIVITY_NOTICE_RESULT_MISSING())
                return
            window.library_page._after_whole_rename()
            if result.get("albums_left") or result.get("unfinished"):
                self._some_albums_back(result)
                return
            self.workspace.show_notice(
                f"{msg.WHOLE_RESTORED()} {playlists_left_words([result])}".strip()
            )
            window.report_media_server_refresh(result.get("media_server_refresh"))
            self.mark_stale()
            self.update_undo_state()
            return
        if phase == "library.tags.undo":
            if entry is None or entry.undo_operation != phase:
                return
            if isinstance(result, dict) and result.get("cancelled"):
                detail = msg.ACTIVITY_NOTICE_INCOMPLETE_STOPPED()
                if result.get("restored_count"):
                    detail += " · " + msg.ACTIVITY_UNDO_RETURNED(n=result["restored_count"])
                self.workspace.show_notice(detail)
                window.tools_wiring.after_tool_write(entry.source)
                self.mark_stale()
                self.update_undo_state()
                return
        if phase in {PICTURE_REVIEW, PICTURE_UNDO}:
            if entry is None or entry.undo_operation != PICTURE_REVIEW:
                return
            if phase == PICTURE_REVIEW:
                self._confirm_picture_group(entry, result)
                return
            review, self._picture_review = self._picture_review, None
            if review is None or review.group != entry.undo_operation_id:
                return
            try:
                message = review.result(result)
            except ValueError as error:
                self._on_tool_undo_failed(phase, str(error))
                return
            window.tools_wiring.after_tool_write("album_cover_file")
            self.workspace.show_notice(message)
            window.shell.announce(
                msg.ACTIVITY_NOTICE_UNDO_PICTURES(), message, view=lambda: self.open_latest()
            )
            self.mark_stale()
            self.update_undo_state()
            return
        if phase in _REVIEW_UNDOS and isinstance(result, dict) and result.get("cancelled"):
            # The server returns a result for Cancel and Pause as well as a completed Undo.
            self.workspace.show_notice(
                msg.ACTIVITY_NOTICE_PAUSED()
                if result.get("desktop_paused_run_id")
                else msg.ACTIVITY_NOTICE_CANCELLED()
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
                self._on_tool_undo_failed(phase, msg.ACTIVITY_NOTICE_FOLDER_FAILED())
                return
            if status != "kept":
                window.tools_wiring.after_tool_write(entry.source)
            window.shell.announce(
                msg.ACTIVITY_NOTICE_CHOICE_UNDONE()
                if undoing
                else msg.ACTIVITY_NOTICE_CHOICE_RECORDED(),
                str(result.get("message") or msg.ACTIVITY_NOTICE_FOLDER_VERIFIED()),
                view=lambda: self.open_latest(),
            )
            self.mark_stale()
            self.update_undo_state()
            return
        if (
            entry is not None
            and entry.source in _FILE_SOURCES
            and isinstance(result, dict)
            and (result.get("state") == "FAILED" or result.get("already_undone"))
        ):
            reason = str(result.get("message") or msg.ACTIVITY_NOTICE_FILE_FAILED())
            back = not result.get("already_undone") and result.get("message") == ORIGINAL_BACK
            window.tools_wiring.after_tool_write(entry.source)
            if entry.undo_operation_id:
                if result.get("already_undone"):
                    window.tools_wiring.undone_in_activity((entry.undo_operation_id,))
                else:
                    window.tools_wiring.conversion_failed_in_activity(
                        entry.undo_operation_id, reason
                    )
            if back:
                # The conversion had stopped in the middle, and its song is as it was before.
                title = msg.ACTIVITY_UNDO_FINISHED(title=entry_words(entry)[0])
                detail = msg.ACTIVITY_TRIM_RESTORED(n=1)
                self.workspace.show_notice(f"{title} · {detail}")
                window.shell.announce(title, detail, view=lambda: self.open_latest())
            else:
                self.workspace.show_notice(reason)
                window._show_operation_warning(msg.ACTIVITY_NOTICE_INCOMPLETE(), reason)
            self.mark_stale()
            self.update_undo_state()
            return
        if (
            entry is not None
            and entry.source in _FILE_UNDO_SOURCES.values()
            and (
                not isinstance(result, dict)
                or result.get("state") not in {"UNDONE", "FAILED"}
                or left_as_changed(result)
            )
        ):
            # A leveling or conversion Undo that could not restore the file says why; it is a
            # warning, never a completion message. 0.9.9: "FAILED" is a write that had stopped in
            # the middle and is taken back now, which is what the person asked for.
            reason = str(
                (result.get("message") if isinstance(result, dict) else None)
                or msg.ACTIVITY_NOTICE_FILE_FAILED()
            )
            window._show_operation_warning(msg.ACTIVITY_NOTICE_INCOMPLETE(), reason[:2000])
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_INCOMPLETE_STOPPED())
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
            plex_note, _compare = self._plex_after(phase, result)
            window._show_operation_warning(
                msg.ACTIVITY_NOTICE_INCOMPLETE(),
                (msg.ACTIVITY_NOTICE_REPAIR_FAILED(problems=problems) + plex_note)[:2000],
            )
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_REPAIR_KEPT())
            self.mark_stale()
            self.update_undo_state()
            return
        in_words = split_undone if phase == _SPLIT_UNDO else undo_result
        undone = in_words(result if isinstance(result, dict) else {})
        if phase in _RUN_UNDOS and entry is not None:
            if undone.back:
                window.tools_wiring.after_tool_write(entry.source)
            if isinstance(result, dict):
                window.report_media_server_refresh(result.get("media_server_refresh"))
            if undone.left or not (undone.back or undone.before):
                window._show_operation_warning(
                    msg.ACTIVITY_NOTICE_INCOMPLETE(),
                    (undone.words or msg.ACTIVITY_NOTICE_RESULT_MISSING())[:2000],
                )
                self.workspace.show_notice(msg.ACTIVITY_NOTICE_SONGS())
            else:
                title = msg.ACTIVITY_UNDO_FINISHED(title=entry_words(entry)[0])
                self.workspace.show_notice(f"{title} · {undone.words}")
                window.shell.announce(title, undone.words, view=lambda: self.open_latest())
            self.mark_stale()
            self.update_undo_state()
            return
        if (
            entry is not None
            and (
                entry.source in {"full_auto", "review_run"}
                or entry.undo_operation in {"library.tags.undo", "library.artist_names.unify.undo"}
            )
            and isinstance(result, dict)
            and (result.get("left_out") or result.get("refusal"))
        ):
            # 0.9.9: an artist-name Undo names the files it left as they are too.
            paths = [
                " · ".join(filter(None, (str(item["path"]), str(item.get("reason") or ""))))
                for item in (*result.get("left_out", ()), *result.get("files_not_undone", ()))
            ]
            if entry.source == "review_run":
                paths.append(msg.RUN_RETRY_UNDO())
            if result.get("refusal"):
                paths.append(str(result["refusal"]))
            paths.extend(filter(None, [playlists_left_words([result])]))
            plex_note, _compare = self._plex_after(phase, result)
            paths.extend(filter(None, [plex_note.strip()]))
            window._show_operation_warning(msg.ACTIVITY_NOTICE_INCOMPLETE(), "\n".join(paths))
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_INCOMPLETE())
            window.tools_wiring.after_tool_write(entry.source)
            self.mark_stale()
            self.update_undo_state()
            return
        restored = result.get("restored_count") if isinstance(result, dict) else None
        detail = (
            msg.ACTIVITY_UNDO_RETURNED(n=restored)
            if type(restored) is int and restored >= 0
            else msg.ACTIVITY_UNDO_RETURNED_FILES()
        )
        if entry is not None and entry.source in _FILE_SOURCES:
            detail = msg.ACTIVITY_NOTICE_ORIGINAL()
            if entry.source in SOUND_SOURCES:
                detail = sound_undo_done(entry.source)
            if isinstance(result, dict) and result.get("state") == "FAILED":
                # No changed file got into place. An original that a conversion kept can be edited
                # or gone since, so then only the service knows what to say.
                said = str(result.get("message") or "")
                detail = msg.ACTIVITY_TRIM_RESTORED(n=1) if said == ORIGINAL_BACK else said
        if entry is not None and entry.undo_operation == _SIDECAR_UNDO:
            if not isinstance(result, dict) or result.get("status") != "undone":
                self._on_tool_undo_failed(phase, msg.ACTIVITY_NOTICE_SIDECAR_FAILED())
                return
            detail = msg.ACTIVITY_NOTICE_SIDECAR_RECOVERED()
        elif entry is not None and entry.undo_operation in {_FRAME_UNDO, _LOSSLESS_UNDO}:
            if entry.undo_operation == _LOSSLESS_UNDO and (
                not isinstance(result, dict)
                or (
                    result.get("undone_count") != entry.undo_asked
                    and (bool(entry.undo_parts) or not (undone.back and not undone.left))
                )
            ):
                self._on_tool_undo_failed(
                    phase,
                    undone.words or msg.ACTIVITY_NOTICE_REPAIR_INCOMPLETE(),
                )
                return
            hidden = entry.tracks and entry.tracks[0].operation == "hidden_songs"
            detail = activity.HIDDEN_UNDONE() if hidden else msg.ACTIVITY_NOTICE_RESTORED()
            if entry.undo_operation == _FRAME_UNDO:
                if isinstance(result, dict) and result.get("projection_pending"):
                    # 0.8.64: its cleanup waits; Needs you shows it with its choices.
                    detail += " " + msg.ACTIVITY_NOTICE_PENDING_CLEANUP()
                # Read again either way: an Undo that finished its cleanup ends the notice.
                check_repair_cleanups(window)
        elif entry is not None and entry.undo_operation == _ALBUM_COVER_UNDO:
            if (
                not isinstance(result, dict)
                or result.get("status") != "undone"
                or not entry.undo_operation_id
                or result.get("operation_id") != entry.undo_operation_id
            ):
                self._on_tool_undo_failed(_ALBUM_COVER_UNDO, msg.ACTIVITY_NOTICE_ALBUM_FAILED())
                return
            detail = str(result.get("message") or msg.ACTIVITY_NOTICE_ALBUM_VERIFIED())
        if isinstance(result, dict) and result.get("new_file_note"):
            # 0.9.10: the song can be there twice now.
            detail += f" {plain_words(str(result['new_file_note']))}"
        if isinstance(result, dict) and result.get("saved_covers_note"):
            detail += f" {result['saved_covers_note']}"
        if isinstance(result, dict) and result.get("navidrome_note"):
            detail += f" {result['navidrome_note']}"
        if isinstance(result, dict) and (playlists := playlists_left_words([result])):
            detail += f" {playlists}"
        if entry is not None and entry.source == "artist_image":
            detail = msg.ACTIVITY_NOTICE_ARTIST_RESTORED()
        else:
            window.tools_wiring.after_tool_write(entry.source if entry is not None else "")
        if entry is not None and entry.undo_operation_id:
            songs = entry.undo_parts if entry.undo_operation == _LOSSLESS_UNDO else ()
            window.tools_wiring.undone_in_activity(
                (entry.undo_operation_id, *(song.operation_id for song in songs))
            )
        title = (
            msg.ACTIVITY_UNDO_FINISHED(title=entry_words(entry)[0])
            if entry is not None
            else msg.ACTIVITY_NOTICE_DONE()
        )
        plex_note, compare = self._plex_after(phase, result)
        detail += plex_note
        self.workspace.show_notice(f"{title} · {detail}")
        window.shell.announce(
            title,
            detail,
            view=compare or self.open_latest,
            view_label=plex_undo.compare_label() if compare else "View",
        )
        if isinstance(result, dict):
            window.report_media_server_refresh(result.get("media_server_refresh"))
        self.mark_stale()
        self.update_undo_state()

    def _some_albums_back(self, result: Mapping[str, Any]) -> None:
        """0.9.12: one album that can't go back does not keep the others from it."""

        back = msg.RENAME_UNDO_BACK(n=result["restored_count"])
        _songs, unfinished = result.get("unfinished", (0, ""))
        lines = (
            back,
            rename_failure(plain_words(unfinished)),
            *_albums_left_words(result),
            playlists_left_words([result]),
        )
        self._window._show_operation_warning(
            msg.ACTIVITY_NOTICE_INCOMPLETE(), "\n".join(filter(None, lines))[:2000]
        )
        self.workspace.show_notice(f"{msg.ACTIVITY_NOTICE_INCOMPLETE()} · {back}")
        self._window.report_media_server_refresh(result.get("media_server_refresh"))
        self.mark_stale()
        self.update_undo_state()

    def _plex_after(self, phase: str, result: object) -> tuple[str, Callable[[], None] | None]:
        """What Plex learns of the files that this Undo put back, all of them or some."""

        if phase not in _PLEX_UNDOS or not isinstance(result, dict):
            return "", None
        return plex_undo.after_restore(self._window, plex_undo.restored_pairs(result))

    def _program_undone(self, entry: ActivityEntry, result: object) -> None:
        """An Undo in another program, of a playlist file or of given-back approvals ended."""

        change = entry.description
        if not isinstance(result, dict) or not isinstance(change, ProgramChange):
            self._on_tool_undo_failed(
                entry.undo_operation or "", msg.ACTIVITY_NOTICE_RESULT_MISSING()
            )
            return
        answer = undo_answer(change, result)
        if answer.end == "done" and entry.undo_operation_id:
            self._window.tools_wiring.undone_in_activity((entry.undo_operation_id,))
        self._tell_undone(entry, answer, result)

    def _tell_undone(
        self, entry: ActivityEntry, answer: UndoAnswer, result: Mapping[str, Any]
    ) -> None:
        window = self._window
        window.tools_wiring.after_tool_write(entry.source)
        if answer.end == "done":
            title = msg.ACTIVITY_UNDO_FINISHED(title=entry_words(entry)[0])
            self.workspace.show_notice(f"{title} · {answer.text}")
            window.shell.announce(title, answer.text, view=lambda: self.open_latest())
        else:
            if answer.end == "open":
                window._show_operation_warning(msg.ACTIVITY_NOTICE_INCOMPLETE(), answer.text)
            self.workspace.show_notice(answer.text)
        window.report_media_server_refresh(result.get("media_server_refresh"))
        self.mark_stale()
        self.update_undo_state()

    def _undo_unanswered(self, phase: str, entry: ActivityEntry | None) -> None:
        """0.9.9: the server was lost meanwhile, which is not an Undo that failed."""

        reading = phase in _UNDO_CHECKS
        text = msg.ACTIVITY_CHECK_LOST() if reading else msg.ACTIVITY_UNDO_LOST()
        self._picture_review = None
        self._window._show_operation_warning(msg.ACTIVITY_NOTICE_INCOMPLETE(), text)
        self.workspace.show_notice(text)
        if not reading:
            self._window.tools_wiring.after_tool_write(entry.source if entry is not None else "")
        self.mark_stale()
        self.update_undo_state()

    def _undo_stopped(self, entry: ActivityEntry | None, result: dict[str, Any]) -> None:
        """0.9.9: a Cancel ended the Undo (or its check) before it was whole, or its server run
        was paused elsewhere: what is back stays back."""

        if entry is not None and entry.undo_operation == _SPLIT_UNDO:
            undone = split_undone({"total": len(entry.tracks), **result})
        else:
            undone = undo_result(result)
        paused = bool(result.get("desktop_paused_run_id"))
        self._picture_review = None
        # 0.9.10: one of a song's covers can be back, and the song's original not yet.
        some = entry is not None and entry.undo_operation == COVER_UNDO and result.get("results")
        if undone.back or undone.left or some:
            if entry is not None and entry.undo_operation in CHANGE_UNDOS:
                self._window.tools_wiring.undone_in_activity(taken_back(entry, result))
            said = msg.ACTIVITY_NOTICE_PAUSED() if paused else msg.ACTIVITY_NOTICE_CANCELLED()
            rest = " ".join(filter(None, (undone.words, msg.ACTIVITY_UNDO_REST())))
            self.workspace.show_notice(f"{said} · {rest}")
            self._window.tools_wiring.after_tool_write(entry.source if entry is not None else "")
        else:
            self.workspace.show_notice(
                msg.ACTIVITY_NOTICE_PAUSED() if paused else msg.ACTIVITY_UNDO_CANCELLED()
            )
        self.mark_stale()
        self.update_undo_state()

    def _on_tool_undo_failed(self, phase: str, message: str) -> None:
        from beatneat.ui.join_status import display_status

        if self._closed:
            return
        self._finish_picture_job()
        self._picture_review = None
        # Errors stay banners and dialogs, never completion messages.
        # The parent row need not name the Undo run by its "with its repair" chunk.
        review = phase in _REVIEW_UNDOS
        if review and waiting_for_navidrome(message):
            if "Undo the rest" in message:
                self._window.tools_wiring.after_tool_write("review_apply")
            self._window._show_operation_warning(msg.ACTIVITY_NOTICE_NAVIDROME(), message[:2000])
            self.workspace.show_notice(message[:2000])
            if self._undo_entry is not None:
                self.workspace.forget_detail(self._undo_entry.key)
            self.mark_stale()
            self.update_undo_state()
            return
        # 0.9.10: a tool's Undo that was refused says so too, with its reason (0.9.12: known from
        # the record itself, before its words are in the desktop's language).
        refused = message.startswith(("Nothing was undone", "Undo refused", "Undo was refused"))
        message = plain_words(message)
        if refused:
            message = rename_failure(message)
        missing_repair = message == msg.JRIVER_REPAIR_ADDRESS.text
        refused = refused or missing_repair
        settling = phase in {SETTLEMENT_PREVIEW, SETTLEMENT_EXECUTE}
        title = msg.ACTIVITY_NOTICE_UNREADABLE() if review else msg.ACTIVITY_NOTICE_INCOMPLETE()
        if refused:
            title = msg.ACTIVITY_NOTICE_REFUSED()
        elif settling:
            title = msg.ACTIVITY_NOTICE_CHECK_FOLDER()
        playlist_choice = (
            phase in PROGRAM_UNDOS
            and phase.startswith("plex.playlists.")
            and PLAYLIST_ADD_UNCONFIRMED.text in message
        )
        if missing_repair:
            message = msg.JRIVER_REPAIR_ADDRESS()
        if playlist_choice:
            message = PLAYLIST_ADD_UNCONFIRMED()
            self._window._show_operation_failure(
                msg.ACTIVITY_NOTICE_REFUSED(),
                message,
                actions=(
                    BannerAction(
                        PLAYLIST_OPEN_CHOICES(),
                        self._window.tools_wiring.open_plex_playlists,
                        name="activityOpenPlexPlaylists",
                    ),
                ),
            )
        else:
            message = display_status(message)
            self._window._show_operation_warning(title, message[:2000])
        if refused or playlist_choice:
            self.workspace.show_notice(message[:2000])
        elif settling:
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_FOLDER_UNCONFIRMED())
        elif review or (
            self._undo_entry is not None
            and self._undo_entry.undo_operation
            in {
                _LOSSLESS_UNDO,
                *_RUN_UNDOS,
                _SIDECAR_UNDO,
                _ALBUM_COVER_UNDO,
                PICTURE_REVIEW,
                SETTLEMENT_UNDO,
                *CHANGE_UNDOS,
            }
        ):
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_CHECK_RESULT())
        else:
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_INCOMPLETE_STOPPED())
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
        if operation_id and self._preview_batch_undo(operation_id, entry.title, carried=False):
            self._batch_goes_on = entry.at_least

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

    def _retry_batch_undo_preview(
        self, operation_id: str, title: str, *, carried: bool, members: list[str] | None
    ) -> None:
        self._preview_batch_undo(operation_id, title, carried=carried, members=members)

    def _batch_undo_blocked(self) -> str:
        return self._window.shell.undo_blocked_reason() or (
            msg.ACTIVITY_BLOCK_UNDO_UNDO.text
            if self._undo_runner.busy or self._batch_runner.busy or self.batch_undo.running
            else ""
        )

    def _preview_batch_undo(
        self, operation_id: str, title: str, *, carried: bool, members: list[str] | None = None
    ) -> bool:
        """``members``: every write of a Review group whose Undo was paused. The songs that are
        back took places in Activity's window, so the row alone may not name the group again."""

        if blocked := self._batch_undo_blocked():
            self.workspace.show_notice(blocked_words(blocked))
            return False
        if writer_blocked := self._batch_undo_writer_blocker():
            self.workspace.show_notice(blocked_words(writer_blocked))
            # 0.9.7: the click asks whether to switch this window to writing.
            self._window.writer_lease_controller.ask_to_write(
                "undo these changes",
                retry=lambda: self._retry_batch_undo_preview(
                    operation_id, title, carried=carried, members=members
                ),
            )
            return False
        if self._window.writer_lease_controller.server_click(
            "undo these changes",
            lambda: self._retry_batch_undo_preview(
                operation_id, title, carried=carried, members=members
            ),
        ):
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
                    raise DesktopServerUnavailable(msg.ACTIVITY_NOTICE_WRITER())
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
        self.workspace.show_notice(msg.ACTIVITY_NOTICE_PREVIEW())
        if self._batch_runner.start("preview", work):
            return True
        self._batch_request = None
        self.workspace.show_notice(msg.ACTIVITY_NOTICE_PREVIEW_FAILED())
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
        goes_on, self._batch_goes_on = self._batch_goes_on, False
        if request is None or not isinstance(preview, dict):
            return
        operation_id, title, carried, holder = request
        if not preview.get("offered"):
            self.workspace.show_notice(str(preview.get("reason") or msg.ACTIVITY_NOTICE_NONE()))
            if problems := _batch_problems(preview):
                self._window._show_operation_warning(
                    msg.ACTIVITY_NOTICE_NONE(), "\n".join(problems)
                )
            if carried and _nothing_left(preview):
                self.batch_undo.failed()  # nothing is left: the paused Undo is over
            self.mark_stale()
            return
        scope = preview_scope(operation_id, preview)
        if not scope:
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_GROUP_CHANGED())
            return
        with_repairs = False
        if preview.get("repairs_note"):
            # 0.8.65 review: the same choice as every Undo of a repaired file, the same default.
            answer = ask_batch_undo_repairs(self._window, str(preview["repairs_note"]))
            if answer is None:
                self.workspace.show_notice(msg.ACTIVITY_UNDO_CANCELLED())
                return
            with_repairs = answer
        question = batch_undo_spec(
            title, preview, with_repairs=with_repairs, factory=self._window._session_factory
        )
        question = _plex_question(self._window, question)
        if goes_on:
            rest = msg.ACTIVITY_SERIES_STAY()
            question = replace(question, problems=(rest, *question.problems))
        if not confirm_write(self._window, question):
            self.workspace.show_notice(msg.ACTIVITY_UNDO_CANCELLED())
            return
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
                raise DesktopServerUnavailable(msg.ACTIVITY_NOTICE_WRITER())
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

        self.workspace.show_notice(msg.ACTIVITY_UNDO_RUNNING(title=title))
        if not self._batch_runner.start("execute", work):
            job.failed()
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_START_FAILED())
        self.update_undo_state()

    def _on_batch_undo_progress(self, phase: str, done: int, total: int, _text: str) -> None:
        if phase == "execute":
            self.batch_undo.advance(done, total)
        elif phase == "preview" and total and not self._closed:
            self.workspace.show_notice(
                msg.ACTIVITY_NOTICE_CHECKING(done=done, total=total, percent=done * 100 // total)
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
                msg.ACTIVITY_NOTICE_RESTORED_FILES()
                if document.get("undone_count")
                else msg.ACTIVITY_NOTICE_NONE_DONE()
            )
        if document.get("saved_covers_note"):
            message += f" {document['saved_covers_note']}"
        problems = [
            f"{note.get('name')}: {note.get('reason')}"
            for key in ("refused", "failed", "not_offered", "repair_problems")
            for note in document.get(key) or []
            if isinstance(note, dict)
        ]
        problems += filter(None, [playlists_left_words([document])])
        if problems:
            files = "; ".join(problems[:20])
            explanation = (
                msg.ACTIVITY_NOTICE_MORE(outcome=message, files=files, n=len(problems) - 20)
                if len(problems) > 20
                else msg.ACTIVITY_NOTICE_LEFT(outcome=message, files=files)
            )
            self._window._show_operation_warning(
                msg.ACTIVITY_NOTICE_SOME_LEFT(), explanation[:2000]
            )
        title = batch_undo_notice_title(document, paused=paused)
        plex_note, compare = plex_undo.after_restore(
            self._window, plex_undo.restored_pairs(document)
        )
        message += plex_note
        self.workspace.show_notice(f"{title} · {message}")
        self._window.shell.announce(
            title,
            message,
            view=compare or self.open_latest,
            view_label=plex_undo.compare_label() if compare else "View",
        )
        self._window.report_media_server_refresh(document.get("media_server_refresh"))
        self.mark_stale()
        self.update_undo_state()

    def _on_batch_undo_failed(self, phase: str, message: str) -> None:
        if self._closed:
            return
        self._batch_request, self._batch_goes_on = None, False
        if phase == "execute":
            self.batch_undo.failed()
        self._window._show_operation_warning(msg.ACTIVITY_NOTICE_INCOMPLETE(), message[:2000])
        self.workspace.show_notice(msg.ACTIVITY_NOTICE_CHECK_FAILED())
        self.mark_stale()
        self.update_undo_state()

    # Revoke and resume -----------------------------------------------------------------------

    def revoke(self, entry: ActivityEntry) -> None:
        window = self._window
        paths = tuple(Path(path) for path in entry.revoke_paths)
        if not paths:
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_NO_APPROVAL())
            return
        message = window.review_queue_controller._withdraw_approvals(paths)
        self.workspace.show_notice(message)
        self.mark_stale()

    def resume_scan(self, entry: ActivityEntry) -> None:
        if not entry.scan_job_id:
            self.workspace.show_notice(msg.ACTIVITY_NOTICE_NO_SCAN())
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
            ids = [item.operation_id for item in report.items if not item.journal_settles]
            if ids:
                self._window.open_recovery_check(ids)

    # Covers waiting to be written ------------------------------------------------------------

    def write_saved_covers(self) -> None:
        """0.8.65 review: Write them now, for the covers approvals saved whose Apply could not
        write them. One confirmation lists the files; each is then written as an Apply's saved
        cover is (``ArtworkApplyController``: its own backup, journal and Undo)."""

        window = self._window
        owed = self._owed_covers
        if not owed or self._covers_runner.busy:
            return
        reason = window.shell.undo_blocked_reason()
        if reason:
            self.workspace.show_notice(blocked_words(reason, covers=True))
            return
        lease = window.writer_lease_controller
        if lease.server_click("write covers", self.write_saved_covers):
            return
        if lease.tool_server_connected():
            # Ask the writer for its own backup choice and exact scope before the dialog.
            expected = sorted(str(saved.path) for saved in owed)

            writer_changed = msg.ACTIVITY_COVERS_WRITER()
            none_waiting = msg.ACTIVITY_COVERS_NONE()
            covers_changed = msg.ACTIVITY_COVERS_CHANGED()
            update_needed = msg.ACTIVITY_COVERS_UPDATE()

            def check(_progress: object) -> _CoverPreview:
                writer = lease.connect_tool_server()
                if writer is None:
                    raise RuntimeError(writer_changed)
                preview = dict(
                    writer.call(
                        "review.saved_covers.preview", {}, timeout=LONG_PREVIEW_TIMEOUT_SECONDS
                    )
                )
                if not preview.get("offered"):
                    reason = preview.get("reason") or none_waiting
                    raise RuntimeError(str(reason))
                offered = sorted(
                    str(cover.get("path"))
                    for cover in preview.get("covers") or ()
                    if isinstance(cover, dict) and cover.get("problem") is None
                )
                if offered != expected:
                    raise RuntimeError(covers_changed)
                confirmation = preview.get("confirmation_id")
                retained = preview.get("backup_retained")
                if (
                    not isinstance(retained, bool)
                    or not isinstance(confirmation, str)
                    or not confirmation.strip()
                ):
                    raise RuntimeError(update_needed)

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
                self.workspace.show_notice(msg.ACTIVITY_COVERS_CHECKING())
            return
        retained = window._user_settings.backup_strategy == "full_file"
        if not confirm_write(window, saved_covers_spec(owed, retained)):
            return
        if (
            self._closed
            or self._owed_covers != owed
            or not window.artwork_apply_controller.window_writes()
        ):
            self.workspace.show_notice(msg.ACTIVITY_COVERS_INTERRUPTED())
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
        self.workspace.show_notice(msg.ACTIVITY_COVERS_WRITING(n=len(owed)))
        self._local_cover_notice = self.workspace.notice_revision
        self.mark_stale()

    def local_covers_finished(self, covers: Sequence[SavedCover], message: str) -> None:
        """Only finish this notice for its own covers. A busy song may finish separately."""
        if self._closed or not self._local_cover_ids:
            return
        finished = self._local_cover_ids.intersection(c.inventory_record_id for c in covers)
        if not finished:
            return
        self._local_cover_ids.difference_update(finished)
        # Distinct actions can have identical captions. Replace only this run's notice.
        if self.workspace.notice_revision == self._local_cover_notice:
            if self._local_cover_ids:
                message += " · " + msg.ACTIVITY_COVERS_PENDING(n=len(self._local_cover_ids))
            self.workspace.show_notice(message)
            self._local_cover_notice = self.workspace.notice_revision
        self.mark_stale()

    def _on_saved_covers_written(self, _phase: str, result: object) -> None:
        if self._closed:
            return
        if isinstance(result, _CoverPreview):
            if result.owed != self._owed_covers:
                self.workspace.show_notice(msg.ACTIVITY_COVERS_CHANGED())
                return
            if not confirm_write(
                self._window, saved_covers_spec(result.owed, result.backup_retained)
            ):
                self.workspace.show_notice(msg.ACTIVITY_COVERS_CANCELLED())
                return
            if (
                self._closed
                or result.owed != self._owed_covers
                or not self._window.writer_lease_controller.tool_server_connected()
            ):
                self.workspace.show_notice(msg.ACTIVITY_COVERS_INTERRUPTED())
                return
            if self._covers_runner.start("saved covers", result.write):
                self.workspace.show_notice(msg.ACTIVITY_COVERS_SENDING(n=len(result.owed)))
            return
        self.workspace.show_notice(_saved_covers_words(result))
        self._read_newest_cover_undo()
        self.mark_stale()

    def _on_saved_covers_failed(self, _phase: str, message: str) -> None:
        if self._closed:
            return
        self.workspace.show_notice(
            message[:500] if _phase == "check covers" else msg.ACTIVITY_COVERS_UNKNOWN()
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
        self._index_runner.discard()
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


def _selected_rename_undo(
    entry: ActivityEntry,
    phase: str,
    call: Callable[[str], object],
    progress: Callable[[int, int, str], None],
    boundary: ScanCancellationToken | None,
    leave: Mapping[str, tuple[int, str]] | None = None,
) -> object:
    """Validate every album receipt in newest-first order, in preview and again in Undo.

    0.9.12: each album is one Rename in the journal, so an album that is refused stays whole at
    its new names and the others go back. ``albums_left`` has its songs and the reason. The Undo
    passes over the albums of ``leave``, which the question already named. An album that stopped
    in the middle ends the Undo: ``unfinished`` has the reason and the songs not asked for, because
    nobody can say of them yet that they keep their new names."""
    result: dict[str, Any] = {}
    left = dict(leave or {})
    done = 0
    total = entry.undo_asked
    last_operation = None
    if not entry.undo_parts:
        raise ValueError(msg.WHOLE_INVALID())
    for part in entry.undo_parts:
        progress(
            done, total, msg.WHOLE_CHECK() if phase == _RENAME_PREVIEW else msg.WHOLE_RESTORE()
        )
        if boundary and boundary.checkpoint():
            return {"cancelled": True, "restored_count": done if phase == _RENAME_UNDO else 0}
        if part.operation_id in left:
            continue
        try:
            reply = call(part.operation_id)
        except FilenameRenameError as error:
            if error.code == "filename_rename_recovery_required":
                if not done:
                    raise
                if phase == _RENAME_UNDO:
                    rest = total - done - sum(count for count, _reason in left.values())
                    result["unfinished"] = (rest, str(error))
                    break
            left[part.operation_id] = (part.count, str(error))
            continue
        if isinstance(reply, NoAnswer):
            return reply
        if not isinstance(reply, dict) or reply.get("cancelled"):
            return {"cancelled": True}
        paths = reply.get("restored_paths")
        if (
            not isinstance(paths, list)
            or len(paths) != part.count
            or reply.get("move_without_copy")
        ):
            raise ValueError(msg.WHOLE_INVALID())
        if phase == _RENAME_PREVIEW:
            if reply.get("operation_id") != part.operation_id:
                raise ValueError(msg.WHOLE_INVALID())
        elif (
            reply.get("parent_operation_id") != part.operation_id
            or not reply.get("operation_id")
            or reply.get("restored_count") != part.count
        ):
            raise ValueError(msg.WHOLE_INVALID())
        last_operation = reply.get("operation_id")
        for key in (
            "restored_paths",
            "restored_companion_paths",
            "folder_image_notes",
            "lyrics_notes",
            "restored_playlist_paths",
            "playlists_left",
        ):
            result.setdefault(key, []).extend(reply.get(key, ()))
        done += part.count
    if not done:
        # What the question already named is no news: the first new reason, when there is one.
        new = [reason for key, (_count, reason) in left.items() if key not in (leave or {})]
        raise FilenameRenameError(next(iter(new or [reason for _, reason in left.values()])))
    if left:
        result["albums_left"] = left
    result.update(
        operation_id=entry.undo_operation_id if phase == _RENAME_PREVIEW else last_operation,
        parent_operation_id=entry.undo_operation_id,
        restored_count=done,
    )
    return result


def _songs_left(result: Mapping[str, Any]) -> int:
    unfinished, _reason = result.get("unfinished", (0, ""))
    left = result.get("albums_left", {})
    return int(unfinished + sum(count for count, _reason in left.values()))


def _albums_left_words(result: Mapping[str, Any]) -> tuple[str, ...]:
    left = result.get("albums_left", {})
    if not left:
        return ()
    reasons = (rename_failure(plain_words(reason)) for _count, reason in left.values())
    return (msg.RENAME_UNDO_ALBUMS_LEFT(n=len(left)), *reasons)


def _ended_early(phase: str, result: Mapping[str, Any]) -> bool:
    """The Undo was cancelled or paused. A Review's Undo, a tag edit's, and pictures some of which
    are back tell it in their own words."""

    if phase in _APPLY_UNDOS and result.get("stopped"):
        return True
    return bool(
        result.get("cancelled")
        and phase not in _REVIEW_UNDOS
        and phase != "library.tags.undo"
        and not (phase == PICTURE_UNDO and result.get("group_id"))
    )


def _on_server(
    lease: WriterLeaseController,
    holder: LeaseHolder,
    operation: str,
    arguments: dict[str, Any],
    progress: Callable[[int, int, str], None],
    boundary: ScanCancellationToken | None,
    changed: str,
) -> object:
    """``operation`` as a run of the automation server that holds writing: its progress and
    ``boundary``'s Cancel go with it, and a server lost meanwhile gives ``NoAnswer``. ``changed``
    says that another writer holds the database now."""

    server = lease.connect_tool_server(expected_holder=holder)
    if server is None:
        raise DesktopServerUnavailable(changed)
    return ToolWriteRoute(lease, holder).answered(
        lambda: server.run_operation(
            operation,
            arguments,
            progress=progress,
            control=lambda: "cancel" if boundary is not None and boundary.is_cancelled() else None,
        )
    )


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
        summary = msg.ACTIVITY_BATCH_RETURNED(n=count)
        if paused:
            return msg.ACTIVITY_BATCH_PAUSED(summary=summary)
        if result.get("cancelled"):
            return msg.ACTIVITY_BATCH_CANCELLED(summary=summary)
        return summary
    if paused:
        return msg.ACTIVITY_BATCH_APPLY_PAUSED()
    if result.get("cancelled"):
        return msg.ACTIVITY_BATCH_APPLY_CANCELLED()
    if not result.get("undone_count"):
        return msg.ACTIVITY_BATCH_NOTHING()
    return msg.ACTIVITY_BATCH_DONE()


def ask_batch_undo_repairs(parent: QWidget, note: str) -> bool | None:
    """Whether to undo the repairs too (0.8.65 review): True, False, or None when cancelled.

    The same choice every Undo of a repaired file offers, with the same default: keep them."""

    box = show_notice("box", parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(msg.ACTIVITY_BATCH_ASK())
    box.setText(note)
    keep = box.addButton(msg.ACTIVITY_BATCH_KEEP(), QMessageBox.ButtonRole.AcceptRole)
    undo = box.addButton(msg.ACTIVITY_BATCH_INCLUDE(), QMessageBox.ButtonRole.DestructiveRole)
    cancel = box.addButton(QMessageBox.StandardButton.Cancel)
    if viewing_draft() and cancel is not None:
        cancel.setText(msg.CANCEL())
    box.setDefaultButton(keep)
    box.exec()
    clicked = box.clickedButton()
    if clicked is keep:
        return False
    if clicked is undo:
        return True
    return None


def _plex_question(window: Any, spec: WriteConfirmationSpec) -> WriteConfirmationSpec:
    return replace(spec, problems=(*spec.problems, *plex_undo.question(window)))


def _undo_question(window: Any, entry: ActivityEntry, operation: str) -> WriteConfirmationSpec:
    if entry.source == "full_auto":
        from beatneat.messages import display_time
        from beatneat.ui import messages_full_auto as auto

        return WriteConfirmationSpec(
            title=auto.UNDO_TITLE(songs=auto.SONGS(n=entry.count)),
            scope=auto.WHEN(time=display_time(entry.at.astimezone())),
            summary=auto.AUTO_UNDO_INFO(),
            problems=plex_undo.question(window),
            steps=(auto.CHECK(), auto.RESTORE()),
            rows=tuple(
                ChangeRow(track.title, auto.AUTO_UNDO(), auto.CHANGED(), auto.OLD())
                for track in entry.tracks
            ),
            reversibility=auto.UNDO_NOTE(),
            confirm_label=auto.UNDO_RUN(),
        )
    if operation == _SPLIT_UNDO:
        from beatneat.automation.split_album_operations import plex_playlist_songs

        songs = [(track.title, track.path or "") for track in entry.tracks]
        known = plex_playlist_songs(
            window._session_factory,
            window._cache_dir,
            window._user_settings,
            [path for _, path in songs if path],
        )
        return split_undo_spec(songs, plex_playlist_songs=known)
    spec = tool_undo_spec(entry)
    return _plex_question(window, spec) if operation in _PLEX_UNDOS else spec


def _batch_problems(preview: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(
        f"{item.get('target') or item.get('name')}: {item.get('refused_reason')}"
        for item in preview.get("files") or []
        if isinstance(item, dict) and item.get("refused_reason")
    ) + tuple(
        f"{note.get('name')}: {note.get('reason')}"
        for note in preview.get("left_out") or []
        if isinstance(note, dict)
    )


def batch_undo_spec(
    title: str,
    preview: dict[str, Any],
    *,
    with_repairs: bool = False,
    factory: SessionFactory | None = None,
) -> WriteConfirmationSpec:
    """The one structured confirmation of a stopped Bulk Apply's batch Undo (0.8.65).

    0.8.65 review: every file is named (a batch has at most 256), each left-out file with its
    reason; with repairs it says so, and without them it says what stays."""

    grouped = str(preview.get("operation_id")).startswith("activity-")
    files = [item for item in preview.get("files") or [] if isinstance(item, dict)]
    refusals = {
        "no_backup": msg.ACTIVITY_BATCH_NO_BACKUP(),
        "backup_unreachable": msg.ACTIVITY_BATCH_UNREACHABLE(),
        "song_missing": msg.ACTIVITY_BATCH_MISSING(),
        "song_unreachable": msg.ACTIVITY_BATCH_OFFLINE(),
    }
    # Supply the original summary buckets explicitly. The fallback checks English field
    # names, including "Cover" for the saved-cover rows below, and defaults to "tags".
    rows = tuple(
        ChangeRow(
            str(item.get("name") or msg.ACTIVITY_BATCH_FILE()),
            msg.ACTIVITY_UNDO_RESTORED(),
            msg.ACTIVITY_BATCH_REVIEW() if grouped else msg.ACTIVITY_BATCH_APPLY(),
            (
                refusals.get(str(item.get("refused_kind")), msg.ACTIVITY_BATCH_CHANGED())
                if item.get("refused_reason")
                else msg.ACTIVITY_BATCH_REPAIRED()
                if with_repairs and item.get("repair_count")
                else msg.ACTIVITY_UNDO_ORIGINAL_FILE()
            ),
            str(item.get("source") or ""),
            kind="tags",
        )
        for item in files
    )
    ready_operations = [
        str(item["member_operation_id"])
        for item in files
        if item.get("member_operation_id") and not item.get("refused_reason")
    ]
    values = recorded_undo_rows(factory, ready_operations)
    if values:
        shown: list[ChangeRow] = []
        for item, fallback in zip(files, rows, strict=True):
            details = values.get(str(item.get("member_operation_id")), ())
            if not details or item.get("source") != item.get("target") or item.get("repair_count"):
                shown.append(fallback)
            shown.extend(details)
        rows = tuple(shown)
    problems = _batch_problems(preview)
    ready = len(files) - sum(1 for item in files if item.get("refused_reason"))
    repairs_note = str(preview.get("repairs_note") or "")
    if grouped:
        summary = msg.ACTIVITY_BATCH_GROUPED_REPAIRS if with_repairs else msg.ACTIVITY_BATCH_GROUPED
    else:
        summary = msg.ACTIVITY_BATCH_STOPPED_REPAIRS if with_repairs else msg.ACTIVITY_BATCH_STOPPED
    return WriteConfirmationSpec(
        title=msg.ACTIVITY_BATCH_REVIEW_TITLE() if grouped else msg.ACTIVITY_ACTION_UNDO_BATCH(),
        summary=summary(n=ready),
        rows=rows,
        steps=(
            msg.ACTIVITY_BATCH_CHECK_REVIEW() if grouped else msg.ACTIVITY_BATCH_CHECK_APPLY(),
            msg.ACTIVITY_BATCH_RESTORE_REPAIRS() if with_repairs else msg.ACTIVITY_BATCH_RESTORE(),
            msg.ACTIVITY_BATCH_LEAVE(),
            msg.ACTIVITY_BATCH_RECORD_REVIEW() if grouped else msg.ACTIVITY_BATCH_RECORD_APPLY(),
        ),
        confirm_label=(
            msg.ACTIVITY_BATCH_CONFIRM_REPAIRS(n=ready)
            if with_repairs
            else msg.ACTIVITY_BATCH_CONFIRM(n=ready)
        ),
        problems=problems,
        unchanged=((repairs_note,) if repairs_note and not with_repairs else ()),
        reversibility=(msg.ACTIVITY_BATCH_REVERSIBILITY()),
        scope=title,
    )


def _saved_covers_words(result: object) -> str:
    message = result.get("message") if isinstance(result, dict) else None
    return str(message or msg.ACTIVITY_COVERS_SENT())


def saved_covers_spec(owed: Sequence[SavedCover], backup_retained: bool) -> WriteConfirmationSpec:
    """The confirmation of Write them now (0.8.65 review): every waiting cover, by its file."""

    count = len(owed)
    return WriteConfirmationSpec(
        title=msg.ACTIVITY_COVERS_CONFIRM_TITLE(),
        summary=msg.ACTIVITY_COVERS_CONFIRM_SUMMARY(n=count),
        rows=tuple(
            ChangeRow(
                saved.path.name,
                msg.ACTIVITY_COVERS_FIELD(),
                None,
                msg.ACTIVITY_COVERS_SAVED(),
                str(saved.path),
                kind="covers",
            )
            for saved in owed
        ),
        steps=(
            msg.ACTIVITY_COVERS_CHECK(),
            msg.ACTIVITY_COVERS_EMBED(),
            msg.ACTIVITY_COVERS_RECORD(),
        ),
        reversibility=saved_cover_backup_words(
            count if backup_retained else sum(saved.backup_promised for saved in owed), count
        ),
        confirm_label=msg.ACTIVITY_COVERS_CONFIRM(n=count),
    )


def review_song_undo_spec(entry: ActivityEntry) -> WriteConfirmationSpec:
    """A grouped row's single-song action names only the chosen write."""
    return WriteConfirmationSpec(
        title=msg.ACTIVITY_SONG_TITLE(),
        scope=entry.detail,
        summary=(msg.ACTIVITY_SONG_SUMMARY()),
        rows=(
            ChangeRow(
                entry.detail,
                msg.ACTIVITY_SONG_RESTORE(),
                None,
                msg.ACTIVITY_SONG_PREVIOUS(),
                entry.detail,
                kind="tags",
            ),
        ),
        steps=(
            msg.ACTIVITY_SONG_CHECK(),
            msg.ACTIVITY_SONG_PATHS(),
            msg.ACTIVITY_SONG_RECORD(),
        ),
        unchanged=(msg.ACTIVITY_SONG_UNCHANGED(),),
        confirm_label=msg.ACTIVITY_SONG_CONFIRM(),
    )


def repair_undo_spec(entry: ActivityEntry, chunk: ActivityChunk) -> WriteConfirmationSpec:
    """The confirmation of a Review write's Undo together with its repairs (0.8.61)."""

    rows = tuple(
        ChangeRow(
            track.title,
            msg.ACTIVITY_UNDO_RESTORED(),
            None,
            msg.ACTIVITY_SONG_REPAIRED(),
            track.path or "",
            kind="tags",
        )
        for track in entry.tracks[:50]
    )
    return WriteConfirmationSpec(
        title=msg.ACTIVITY_UNDO_TITLE(title=entry_words(entry)[0]),
        summary=(msg.ACTIVITY_SONG_UNDO_REPAIRS()),
        rows=rows,
        steps=(
            msg.ACTIVITY_SONG_RESTORE_TAGS(),
            msg.ACTIVITY_SONG_RESTORE_REPAIRS(),
            msg.ACTIVITY_SONG_RECORD_BOTH(),
        ),
        reversibility=(msg.ACTIVITY_SONG_LEFT()),
        confirm_label=(
            msg.ACTIVITY_SONG_CONFIRM_REPAIR()
            if chunk.count <= 1
            else msg.ACTIVITY_SONG_CONFIRM_REPAIRS()
        ),
        scope=entry.detail,
    )


def _undo_rows(entry: ActivityEntry, index: int, track: ActivityTrack) -> tuple[ChangeRow, ...]:
    """A tag journal describes the original write. Undo goes in the other direction."""
    if track.tag_write is not None and track.path:
        if track.changes:
            return tuple(
                ChangeRow(
                    track.path,
                    change.label,
                    change.after,
                    change.before,
                    track.path,
                    kind="tags",
                    file=track.path,
                )
                for change in track.changes
            )
        return (
            ChangeRow(
                track.path,
                msg.ACTIVITY_UNDO_RESTORED(),
                msg.ACTIVITY_EDITED_TAGS(),
                msg.ACTIVITY_BACKUP_TAGS(),
                track.path,
                kind="tags",
                file=track.path,
            ),
        )
    return (
        ChangeRow(
            track.title,
            msg.ACTIVITY_UNDO_RESTORED(),
            None,
            track_words(entry, index, track)[1] or msg.ACTIVITY_UNDO_FROM_BACKUP(),
            track.path or "",
            kind="tags",
        ),
    )


def tool_undo_spec(entry: ActivityEntry) -> WriteConfirmationSpec:
    """The one structured confirmation of a tool write's Undo."""

    if isinstance(entry.description, ProgramChange):
        return undo_question(entry.description)
    count = entry.undo_asked
    shown_title, scope = entry_words(entry)
    if entry.undo_operation in CHANGE_UNDOS:
        return change_undo_question(entry, scope)
    rows = tuple(
        row
        for index, track in enumerate(entry.tracks[:50])
        for row in _undo_rows(entry, index, track)
    )
    title = msg.ACTIVITY_UNDO_TITLE(title=shown_title)
    if entry.undo_operation == "plex.sync.undo" and isinstance(
        entry.description, WorkflowDescription
    ):
        from beatneat.ui.messages_tools_plex import PLEX_LOCK_QUESTION, PLEX_SIDECARS_FIELD_COUNT

        total = PLEX_SIDECARS_FIELD_COUNT(n=len(entry.description.field_copies))
        return WriteConfirmationSpec(
            title=title,
            summary=PLEX_LOCK_QUESTION(),
            scope=f"{total} · {scope}" if scope else total,
            rows=tuple(
                ChangeRow(
                    field.item,
                    plex_undo.field_name(field.field),
                    plex_undo.value_and_lock(field.current, field.current_lock),
                    plex_undo.value_and_lock(field.previous, field.previous_lock),
                )
                for field in entry.description.field_copies
            ),
            steps=(msg.PLEX_SYNC_STEP_ACTIVITY(),),
            confirm_label=title,
        )
    if entry.source == "review_run" and entry.review_history:
        from beatneat.ui import messages_review as words

        return WriteConfirmationSpec(
            title=title,
            summary=words.RUN_HISTORY_UNDO(),
            scope=scope,
            rows=rows,
            steps=(words.RUN_UNDO(),),
            confirm_label=title,
        )
    if entry.undo_operation == SETTLEMENT_UNDO:
        return WriteConfirmationSpec(
            title=msg.ACTIVITY_CHOICE_TITLE(),
            summary=msg.ACTIVITY_CHOICE_SUMMARY(),
            scope=scope,
            rows=rows,
            steps=(
                msg.ACTIVITY_CHOICE_CHECK(),
                msg.ACTIVITY_CHOICE_RECOVER(),
                msg.ACTIVITY_CHOICE_RECORD(),
            ),
            unchanged=(msg.ACTIVITY_CHOICE_AUDIO(),),
            confirm_label=msg.ACTIVITY_CHOICE_CONFIRM(),
        )
    if entry.undo_operation == _FRAME_UNDO:
        return WriteConfirmationSpec(
            title=title,
            summary=msg.ACTIVITY_FRAME_SUMMARY(),
            rows=tuple(
                ChangeRow(
                    track.title,
                    msg.ACTIVITY_FRAME_FIELD(),
                    msg.ACTIVITY_FRAME_TRIMMED(),
                    msg.ACTIVITY_FRAME_ORIGINAL(),
                    track.path or "",
                    kind="tags",
                )
                for track in entry.tracks[:50]
            ),
            steps=(
                msg.ACTIVITY_FRAME_CHECK(),
                msg.ACTIVITY_FRAME_RESTORE(),
                msg.ACTIVITY_SONG_RECORD(),
            ),
            confirm_label=msg.ACTIVITY_FRAME_CONFIRM(),
            scope=scope,
        )
    if entry.source == "plex_nfo":
        from beatneat.ui.plex_nfo_dialog import sidecar_undo_spec

        return sidecar_undo_spec(entry.detail, rows, title=title)
    if entry.undo_operation == _ALBUM_COVER_UNDO:
        return WriteConfirmationSpec(
            title=title,
            summary=entry.tracks[0].detail if entry.tracks else msg.ACTIVITY_PICTURE_SUMMARY(),
            scope=scope,
            rows=tuple(
                ChangeRow(
                    track.title,
                    msg.ACTIVITY_PICTURE_FIELD(),
                    track.path,
                    track.detail,
                    track.path or "",
                    kind="tags",
                )
                for track in entry.tracks
            ),
            steps=(
                msg.ACTIVITY_PICTURE_CHECK(),
                msg.ACTIVITY_PICTURE_RECOVER(),
                msg.ACTIVITY_PICTURE_RECORD(),
            ),
            unchanged=(msg.ACTIVITY_CHOICE_AUDIO(), msg.ACTIVITY_PICTURE_CACHE()),
            confirm_label=msg.ACTIVITY_PICTURE_CONFIRM(),
        )
    if entry.source == "artist_image":
        plex = bool(entry.tracks and entry.tracks[0].path is None)
        return WriteConfirmationSpec(
            title=title,
            summary=msg.ACTIVITY_ARTIST_SUMMARY(),
            rows=(),
            steps=(
                msg.ACTIVITY_ARTIST_CHECK(),
                msg.ACTIVITY_ARTIST_RESTORE(),
            ),
            confirm_label=msg.ACTIVITY_ARTIST_CONFIRM(),
            scope=scope,
            kind="change" if plex else "write",
            eyebrow=msg.ACTIVITY_ARTIST_PLEX() if plex else msg.ACTIVITY_ARTIST_FILES(),
        )
    if entry.source in SOUND_SOURCES:
        return sound_undo_spec(entry, title=title, scope=scope)
    if entry.undo_operation == _SPLIT_UNDO:
        return split_undo_spec([(track.title, track.path or "") for track in entry.tracks])
    if entry.source in _FILE_UNDO_SOURCES.values():
        # 0.8.59: one file of an Audio leveling or Format conversion run, by its tool's own Undo.
        leveling = entry.source == "audio_leveling"
        return WriteConfirmationSpec(
            title=title,
            summary=msg.ACTIVITY_FILE_LEVEL_SUMMARY()
            if leveling
            else msg.ACTIVITY_FILE_CONVERT_SUMMARY(),
            rows=tuple(
                ChangeRow(
                    track.title,
                    msg.ACTIVITY_FILE_FIELD(),
                    msg.ACTIVITY_FILE_LEVELED() if leveling else msg.ACTIVITY_FILE_CONVERTED(),
                    msg.ACTIVITY_FRAME_ORIGINAL(),
                    track.path or "",
                    kind="tags",
                )
                for track in entry.tracks[:50]
            ),
            steps=(
                msg.ACTIVITY_FILE_LEVEL_CHECK() if leveling else msg.ACTIVITY_FILE_CONVERT_CHECK(),
                msg.ACTIVITY_FILE_RESTORE(),
                msg.ACTIVITY_FILE_RECORD(),
            ),
            confirm_label=msg.ACTIVITY_FILE_LEVEL_CONFIRM()
            if leveling
            else msg.ACTIVITY_FILE_CONVERT_CONFIRM(),
            unchanged=(msg.ACTIVITY_FILE_UNCHANGED(), msg.ACTIVITY_FILE_COPIES()),
            reversibility=msg.ACTIVITY_FILE_REVERSIBILITY(),
            scope=scope,
        )
    if entry.undo_operation == _TRIM_RUN_UNDO:
        return WriteConfirmationSpec(
            title=title,
            summary=msg.ACTIVITY_TRIM_SUMMARY(n=count),
            rows=tuple(
                ChangeRow(
                    track.title,
                    msg.ACTIVITY_FILE_FIELD(),
                    msg.ACTIVITY_FRAME_TRIMMED(),
                    msg.ACTIVITY_FRAME_ORIGINAL(),
                    track.path or "",
                    kind="tags",
                )
                for track in entry.tracks[: min(50, count)]
            ),
            steps=(
                msg.ACTIVITY_TRIM_CHECK(),
                msg.ACTIVITY_TRIM_RESTORE(),
                msg.ACTIVITY_TRIM_RECORD(),
            ),
            confirm_label=msg.ACTIVITY_TRIM_CONFIRM(n=count),
            unchanged=(msg.ACTIVITY_TRIM_OTHERS(), msg.ACTIVITY_TRIM_COPIES()),
            reversibility=msg.ACTIVITY_TRIM_REVERSIBILITY(),
            scope=scope,
        )
    if entry.source == "lossless_audio_repair":
        if entry.tracks and entry.tracks[0].operation == "hidden_songs":
            from beatneat.ui import messages_tools_audio as audio

            return WriteConfirmationSpec(
                title=title,
                summary=activity.HIDDEN_UNDO(),
                scope=scope,
                rows=tuple(
                    ChangeRow(
                        track.title,
                        audio.REPAIR_FILES_HIDDEN(),
                        audio.REPAIR_FILES_HIDDEN_AFTER(),
                        audio.REPAIR_FILES_HIDDEN_NOW(),
                        track.path or "",
                    )
                    for track in entry.tracks[:50]
                ),
                steps=(msg.ACTIVITY_REPAIR_CHECK(),),
                confirm_label=msg.ACTIVITY_REPAIR_CONFIRM(),
            )
        # 0.8.x (part D): the original comes back whole from managed recovery.
        return WriteConfirmationSpec(
            title=title,
            summary=msg.ACTIVITY_UNDO_SUMMARY(n=count)
            if entry.undo_parts
            else msg.ACTIVITY_REPAIR_SUMMARY(),
            rows=tuple(
                ChangeRow(
                    track.title,
                    msg.ACTIVITY_FILE_FIELD(),
                    msg.ACTIVITY_REPAIR_REPAIRED(),
                    msg.ACTIVITY_FRAME_ORIGINAL(),
                    track.path or "",
                    kind="tags",
                )
                for track in entry.tracks
            ),
            steps=(
                msg.ACTIVITY_REPAIR_CHECK(),
                msg.ACTIVITY_REPAIR_RESTORE(),
                msg.ACTIVITY_REPAIR_RECORD(),
            ),
            confirm_label=msg.ACTIVITY_REPAIR_CONFIRM(),
            unchanged=(msg.ACTIVITY_TRIM_OTHERS(), msg.ACTIVITY_TRIM_COPIES()),
            reversibility=msg.ACTIVITY_REPAIR_REVERSIBILITY(),
            scope=scope,
        )
    summary = msg.ACTIVITY_UNDO_SUMMARY(n=count)
    if isinstance(entry.description, WriteDescription) and entry.description.release_fill:
        summary += " " + msg.FILL_UNDO_APPROVALS()
    return WriteConfirmationSpec(
        title=title,
        summary=summary,
        rows=rows,
        steps=(
            msg.ACTIVITY_UNDO_CHECK(),
            msg.ACTIVITY_UNDO_REPLACE(),
            msg.ACTIVITY_UNDO_RECORD(),
        ),
        confirm_label=msg.ACTIVITY_UNDO_CONFIRM(n=count),
        unchanged=(msg.ACTIVITY_UNDO_AUDIO(), msg.ACTIVITY_UNDO_UNCHANGED()),
        reversibility=msg.ACTIVITY_UNDO_REVERSIBILITY(),
        scope=scope,
    )


__all__ = ["ActivityController", "interrupted_summary", "tool_undo_spec"]
