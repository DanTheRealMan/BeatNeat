"""Sync to Plex from the desktop, and Settings' Plex connection test.

``PlexSyncController`` runs Sync to Plex for the selected tracks or folders (Library, Tools and
the Albums view) and the automatic sync a write queues when Settings asks for it: it checks the
Plex setup (a verified connection for the current configuration), reads a preview off the GUI
thread (``MaintenanceWorker``), shows its differences (``_plex_difference_rows``) for one
confirmation, then runs the sync and reports what changed. **Test connection** in Settings >
Integrations checks the server and the folder mapping and records the verified configuration.

Nothing here changes a media file; the job's thread, worker and cancellation stay on the window,
where ``closeEvent`` waits for a running sync.

0.8.20 (Plex synchronization had stopped working):

* **One service per sync.** A sync's preview and its execute share one ``AutomationService``
  (``_SyncService``, built in the worker on first use), so the execute finds the preview it
  confirms in that service's preview cache. Before, each phase built its own service: the
  execute recomputed the comparison, found the just-written track by the identity the preview
  had cached instead of by its path, and refused ("confirmation does not match") before
  anything reached Plex, so no desktop write's automatic sync changed Plex.
* **The automatic sync starts on its own.** ``queue_automatic_plex_sync`` arms a timer that
  starts the pending sync once no media write (or queued Apply) is running, instead of relying
  on each write's completion handler to start it.
* **Never silent.** An automatic sync that cannot run (Plex set up only in part), cannot start,
  or fails says so in one banner, "Plex wasn't updated", with **Synchronize now**; every step is
  in the diagnostic log (``plex_automatic_sync``). The Plex folder rescan of a Recycle Bin move
  reports an unverified result the same way (``report_removal_rescan``).

0.8.37 (part LA):

* **The new-item watermark.** A desktop Apply, Bulk Apply or rename asks Plex for its
  highest track rating key as the write starts (``note_write_starting``, read beside the write on
  its own thread, ``TrackWatermark``), and the automatic sync that follows passes it on as
  ``new_items_after``, as Full Auto does: the renamed files are found in one listing of the items
  Plex created since, instead of one path lookup each, and the scan wait goes on while Plex indexes
  them instead of ending at its five-minute bound. Only a hint: without an answer the sync looks
  each file up by its path as before.
* **The former folders.** A write that moved a file to another folder hands the sync the
  file's former path too, and after the sync Plex is asked to scan the folders the files left
  (``AutomationService.rescan_former_plex_folders``, setting ``plex_rescan_former_folders``), so
  the old item and its playlist entry go now instead of at another scan of that folder.

0.9.9: **the page in Tools** (``PlexSyncForm``) lists a comparison (``plex_sync_rows``) and holds
it (``_tool_preview``). Update Plex can confirm a small, complete comparison as shown.
Otherwise it compares the selection again on the same job (``_tool_plan``).
Either way one confirmation lists exactly what is sent, and the setup, the writer and the
comparison are checked again before the execute. Library's own menu keeps its dialog.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from PySide6.QtCore import Qt, QThread, QTimer, Slot
from sqlalchemy.exc import SQLAlchemyError

from beatneat.application.home_overview import plural
from beatneat.application.plex_attention import (
    NOT_IN_PLEX,
    AttentionNote,
    can_keep,
    keep_artists,
    notes_for,
    reopen_artists,
    stored_notes,
)
from beatneat.application.plex_connection_check import ConnectionProblem, check_saved_connection
from beatneat.application.plex_followup import (
    MAX_NIGHTLY_ATTEMPTS,
    AutomaticTargets,
    NightlyAttempts,
    PlexNightlyProbe,
    automatic_plex_profile,
    automatic_targets,
    followup_failures,
    followup_notes,
    nightly_window,
    plan_nightly_scope,
    restrict_followup_scope,
    settle_nightly_retries,
)
from beatneat.application.plex_integration import (
    PlexClient,
    PlexTrack,
    discover_mapping,
    windows_root_candidates,
)
from beatneat.automation.desktop_server import (
    DesktopServer,
    DesktopServerDisconnected,
    DesktopServerUnavailable,
)
from beatneat.automation.plex_followup_nightly import probe_nightly_plex
from beatneat.automation.plex_followup_operations import (
    keep_activity_message,
    reopen_activity_message,
)
from beatneat.config import AppPaths, UserSettings
from beatneat.db.engine import database_path_of
from beatneat.db.plex_followup_repository import (
    MAX_PENDING_PATHS,
    PlexAttentionDocument,
    PlexAttentionNote,
    PlexAttentionRepository,
    PlexAwaitingProjection,
    PlexFollowUpCheckpoint,
    PlexFollowUpRepository,
    PlexFollowUpScope,
    PlexKeptArtist,
    PlexNightlyRetry,
)
from beatneat.db.repositories import RootRepository
from beatneat.db.settings_repository import (
    PlexVerificationRepository,
    plex_configuration_digest,
)
from beatneat.db.sync_tracks import PART
from beatneat.db.writer_lease import WriterLeaseUnavailableError
from beatneat.filesystem.path_identity import library_key
from beatneat.logging import diagnostic_event
from beatneat.messages import current_catalog, using_catalog, viewing_draft
from beatneat.providers.credentials import CredentialResolutionError, SecureCredentialResolver
from beatneat.ui import messages_tools_plex as plex_words
from beatneat.ui import review_messages as msg
from beatneat.ui import thread_lifetime
from beatneat.ui.activity_strip import say_progress
from beatneat.ui.background_workers import MaintenanceWorker, ScanCancellationToken
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.plex_sync_confirm import sync_confirmation
from beatneat.ui.plex_sync_parts import Progress as PartProgress
from beatneat.ui.plex_sync_parts import Sending, compare_parts, send_parts
from beatneat.ui.plex_sync_rows import (
    NEW,
    RECHECK_RETRIES,
    Left,
    Recheck,
    SyncReview,
    cancelled_text,
    folder_gaps_text,
    found_text,
    left_out_text,
    not_read_back,
    read_back,
    sync_review,
)
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.shell_banners import BannerAction
from beatneat.ui.window_jobs import NOTE_ONE_ITEM, JobController, JobControls, WindowJob
from beatneat.ui.window_text import folder_art_attention_notice, safe_status_error
from beatneat.ui.write_access_question import SameClick
from beatneat.ui.write_confirmation import WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.plex_sync_form import PlexSyncForm


# The banner of an automatic sync (or a removal's Plex rescan) that did not update Plex.
AUTOMATIC_SYNC_BANNER_KEY: Final = "plex-automatic-sync"
REMOVAL_RESCAN_BANNER_KEY: Final = "plex-removal-rescan"
NOT_UPDATED_TITLE: Final = "Plex wasn't updated"
SYNCHRONIZE_NOW_LABEL: Final = "Synchronize now"
# How often a pending automatic sync looks again while a media write is still running.
AUTOMATIC_RETRY_MS: Final = 1_000
# The window's jobs (``MainWindow.job_thread`` keys) a pending automatic sync waits for: the
# approvals and writes whose end can add files to it.
AUTOMATIC_SYNC_WAITS_FOR: Final = (
    "review_approval",
    "file_preflight",
    "file_mutation",
    "artwork_preflight",
    "artwork_mutation",
    "filename_preflight",
    "filename_mutation",
    "library_delete",
)
# The execute's refusal when the comparison it confirms changed (nothing reached Plex).
_CHECK_CHANGED_MARKER: Final = "does not match the current exact preview"
# 0.8.37 (part LA): how long a sync waits for the watermark read a write started beside it.
WATERMARK_WAIT_SECONDS: Final = 20.0


class TrackWatermark:
    """The Plex library's highest track rating key, read on its own thread as a write starts
    (0.8.37, part LA).

    Plex creates a renamed file as a new item above the key, so the sync after the write finds
    such files in one listing of the newer items (``new_items_after``). ``value`` waits for the
    read at most ``timeout`` seconds and gives ``None`` when Plex did not answer (the sync then
    looks each file up by its path). The first answer is kept, so a sync's preview and execute
    bind the same key.
    """

    def __init__(self, reader: Callable[[], str | None] | None, *, value: str | None = None):
        self._value = value
        self._done = threading.Event()
        if reader is None:
            self._done.set()
            return
        self._thread = threading.Thread(
            target=self._read, args=(reader,), name="plex-track-watermark", daemon=True
        )
        self._thread.start()

    def _read(self, reader: Callable[[], str | None]) -> None:
        try:
            value = reader()
        except Exception:
            value = None
        self._value = (
            value if isinstance(value, str) and value.isascii() and value.isdigit() else None
        )
        self._done.set()

    def value(self, timeout: float = WATERMARK_WAIT_SECONDS) -> str | None:
        self._done.wait(timeout)
        return self._value if self._done.is_set() else None


def track_watermark_reader(settings: Any) -> Callable[[], str | None]:
    """Read the configured Plex music library's highest track rating key (one request, no
    retry): what ``AutomationService._plex_track_watermark`` reads, without building a service."""

    server_url = str(settings.plex_server_url or "")
    reference = settings.plex_credential_ref
    library_key = str(settings.plex_library_key or "")

    def read() -> str | None:
        if not server_url or not library_key or not reference:
            return None
        token = SecureCredentialResolver().resolve(reference)
        if not token:
            return None
        return PlexClient(server_url, token=token).latest_track_rating_key(library_key)

    return read


@dataclass(frozen=True, slots=True)
class _AutomaticExtras:
    """What an automatic sync carries from its preview to its execute (0.8.37, part LA): the
    new-item watermark read as the writes started and the files' former paths."""

    watermark: TrackWatermark | None = None
    former_paths: tuple[Path, ...] = ()
    pending_discovery: tuple[Path, ...] = ()
    catalog_pending: tuple[Path, ...] = ()
    check_catalog: bool = False
    retry_window: date | None = None
    projections: tuple[PlexAwaitingProjection, ...] = ()
    apply_ids: Mapping[Path, str] | None = None

    def new_items_after(self) -> str | None:
        return None if self.watermark is None else self.watermark.value()


@dataclass(frozen=True, slots=True)
class _FailedAutomaticSync:
    paths: tuple[Path, ...]
    scan_required: bool
    extras: _AutomaticExtras

    def keeping(self, paths: tuple[Path, ...]) -> _FailedAutomaticSync | None:
        """The same failure for only these of its paths (0.9.7; None for none)."""

        if not paths:
            return None
        chosen = set(paths)
        extras = self.extras
        return _FailedAutomaticSync(
            paths,
            self.scan_required,
            replace(
                extras,
                pending_discovery=tuple(p for p in extras.pending_discovery if p in chosen),
                catalog_pending=tuple(p for p in extras.catalog_pending if p in chosen),
                projections=tuple(entry for entry in extras.projections if entry.path in chosen),
            ),
        )


# 0.9.7: the steps that compare a file with Plex again.
_RETRY_STEPS: Final = frozenset({"synchronize", "check_now"})
# 0.9.7: at most this many Activity rows name each file of one sync that still needs you; one
# more row counts the rest.
ATTENTION_ACTIVITY_ROWS: Final = 20


def counts_line(
    updates: int, scans: int, refreshes: int, fallbacks: int, *, still: int = 0, failed: int = 0
) -> str:
    """Report a verified sync only when nothing remains and no request failed."""

    head = (
        msg.PLEX_SYNC_LINE_NEEDS(n=still)
        if still
        else msg.PLEX_SYNC_LINE_FINISHED()
        if failed
        else msg.PLEX_SYNC_LINE_VERIFIED()
    )
    return " · ".join(
        (
            head,
            msg.PLEX_SYNC_COUNT_UPDATES(n=updates),
            *((msg.PLEX_SYNC_COUNT_SCANS(n=scans),) if scans else ()),
            *((msg.PLEX_SYNC_COUNT_ARTWORK(n=refreshes),) if refreshes else ()),
            *((msg.PLEX_SYNC_COUNT_FALLBACK(n=fallbacks),) if fallbacks else ()),
            *((msg.PLEX_SYNC_COUNT_FAILED(n=failed),) if failed else ()),
        )
    )


def _unfound_sentence(settings: UserSettings, catalog_pending: int, needs_you: bool) -> str:
    """What looks for the files Plex has not found: the overnight check or Check now."""

    if not catalog_pending:
        return ""
    if settings.plex_nightly_followup and not needs_you:
        return f" The overnight check will look for {plural(catalog_pending, 'unfound file')}."
    return f" Use Check now to look for {plural(catalog_pending, 'unfound file')}."


# An update that failed on the server: nothing was sent, or nobody knows (it may have gone on).
type StoppedRun = Literal["", "unsent", "lost"]
type _FollowUpRead = tuple[
    PlexFollowUpCheckpoint | None, PlexAttentionDocument | None, dict[Path, str]
]


def _read_followup(session_factory: Any, profile: str) -> _FollowUpRead:
    """The follow-up, its notes (a damaged notes document is read as none) and its failed
    files' library identities (worked out here, off the GUI thread)."""

    state = PlexFollowUpRepository(session_factory).load(profile)
    try:
        attention = PlexAttentionRepository(session_factory).load(profile)
    except ValueError as error:
        diagnostic_event(
            "plex_automatic_sync", stage="attention_read_failed", kind=type(error).__name__
        )
        attention = None
    failed = () if state is None or state.failed is None else state.failed.paths
    return state, attention, {path: library_key(path) for path in failed}


def _update_attention(
    session_factory: Any,
    profile: str,
    change: Callable[[PlexAttentionDocument], PlexAttentionDocument],
) -> None:
    """Keep Plex's artist or its Undo, on the follow-up's worker (one change at a time). An
    unreadable notes document is replaced (``PlexAttentionRepository.update``); a change that
    cannot be stored is logged, never a failed follow-up save."""

    try:
        PlexAttentionRepository(session_factory).update(profile, change)
    except ValueError as error:
        diagnostic_event(
            "plex_automatic_sync", stage="attention_write_failed", kind=type(error).__name__
        )


def _save_followup(
    session_factory: Any,
    profile: str,
    state: PlexFollowUpCheckpoint,
    notes: Mapping[Path, AttentionNote] | None,
) -> None:
    """Save the follow-up, and the notes of its failed files when they changed (``None``: they
    did not; the kept artists stay)."""

    if notes is None:
        PlexFollowUpRepository(session_factory).save(profile, state)
        return
    failed = () if state.failed is None else state.failed.paths
    stored: tuple[PlexAttentionNote, ...] = stored_notes(notes, failed)
    # One transaction for both (one commit on the worker).
    PlexAttentionRepository(session_factory).save_followup_notes(profile, state, stored)


def plex_failure_reason(phase: str | None, error: str) -> str:
    """Plain words for a sync that stopped: what happened, never "Plex refused" when Plex was
    never asked (the confirmation check runs before the first request)."""

    if _CHECK_CHANGED_MARKER in error:
        return "the check before the update changed, so nothing was sent to Plex."
    if phase == "preview":
        return "the comparison with Plex stopped before anything was sent to Plex."
    # Activity may know less than Plex received, so only a new comparison can say it.
    return (
        "the update stopped before it finished. Plex may have received a part of it. "
        "Compare again to see what is left."
    )


def automatic_setup_gap(settings: object) -> str | None:
    """Why an automatic sync cannot run with these settings (None: it can, or none is asked).

    ``None`` too when Plex is off or the sync mode is manual: the user chose no automatic sync.
    """

    if not getattr(settings, "plex_enabled", False):
        return None
    if getattr(settings, "plex_sync_mode", "") != "automatic":
        return None
    if not getattr(settings, "plex_library_key", None):
        return "no Plex music library is selected in Settings."
    if not getattr(settings, "plex_windows_root", None) or not getattr(
        settings, "plex_server_root", None
    ):
        return "the Windows-to-Plex folder mapping in Settings is incomplete."
    if not getattr(settings, "plex_credential_ref", None):
        return "no Plex token is stored in Settings."
    return None


class _HistoryCaptureFence:
    """Reserve a new observation before another Apply starts capturing history."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._generation = 0
        self._capturing = False

    def start_capture(self) -> None:
        with self._lock:
            self._generation += 1
            self._capturing = True

    def finish_capture(self) -> None:
        with self._lock:
            self._capturing = False

    def generation(self) -> int:
        with self._lock:
            return self._generation

    def can_carry(self, generation: int) -> bool:
        with self._lock:
            return not self._capturing and generation == self._generation


class _SyncService:
    """One ``AutomationService`` for a sync's preview and its execute, built on first use.

    Built in the worker (its constructor reads the Plex identity and artwork caches, tens of MB
    in production), then reused by the execute so that it finds the confirmed preview.
    """

    def __init__(
        self,
        factory: Callable[[], AutomationService],
        *,
        server_factory: Callable[[], DesktopServer | None] = lambda: None,
    ) -> None:
        self._factory = factory
        self._service: AutomationService | None = None
        self._server_factory = server_factory
        self._server: DesktopServer | None = None
        self._route_checked = False
        self.use_server = False
        self.paused_run_id: str | None = None
        self.paused_folders = False  # whether that run is of folders, not of tracks
        self.ended: StoppedRun = ""  # what is known of an update that failed on the server
        # 0.9.10: a comparison tested the saved connection, and what stood in the way.
        self.connection_tested = False
        self.connection_problem: ConnectionProblem = ""
        # 0.9.10: {file: the fields that the confirmed update leaves as they are}.
        self.leave_out: Mapping[str, list[str]] = {}
        self.grouped = False
        self.automatic_targets: AutomaticTargets | None = None
        self.history_generation: int | None = None
        self._lock = Lock()

    def get(self) -> AutomationService:
        with self._lock:
            if self._service is None:
                self._service = self._factory()
            return self._service

    def server(self) -> DesktopServer | None:
        with self._lock:
            if not self._route_checked:
                self._server = self._server_factory()
                self._route_checked = True
            return self._server


def _drop_kept_plex_lists() -> None:
    """Forget the albums and artists of Plex that this window keeps for other tools (0.9.9). The
    background server may have made the update, so its own lists are not the ones here."""

    from beatneat.automation import plex_album_duplicate_operations as albums
    from beatneat.automation import plex_artist_repair_operations as artists

    albums.invalidate_album_catalog_cache()
    artists.invalidate_plex_artist_cache()


def _with_former_folder_rescan(
    service: AutomationService,
    result: object,
    paths: tuple[Path, ...],
    extras: _AutomaticExtras | None,
) -> object:
    """After an automatic sync, ask Plex to scan the folders moved files left (0.8.37, part
    LA): the sync scanned the new folders only. Never for a stopped sync."""

    if (
        extras is None
        or not extras.former_paths
        or not isinstance(result, dict)
        or result.get("cancelled") is True
    ):
        return result
    former = service.rescan_former_plex_folders(
        list(extras.former_paths),
        covered=sorted({path.parent for path in paths}, key=str),
        origin="desktop.automatic_sync",
    )
    return result if former is None else {**result, "former_folder_rescan": former}


def _setup_notice(original: str) -> str:
    """Translate only built-in setup guidance at the point of display."""
    for message in (
        msg.SYNC_DIALOG_ENABLE,
        msg.SYNC_DIALOG_STORE,
        msg.SYNC_DIALOG_LIBRARY,
        msg.SYNC_DIALOG_MAPPING,
    ):
        if original == message.text:
            return message()
    return original


def _failure_notice(reason: str) -> str:
    original = reason[:1].upper() + reason[1:]
    for message in (
        msg.SYNC_DIALOG_CHANGED,
        msg.SYNC_DIALOG_COMPARE_STOPPED,
        msg.SYNC_DIALOG_UPDATE_STOPPED,
    ):
        if original == message.text:
            return message()
    return original


def _folder_art_notice(attention: object) -> str | None:
    if not viewing_draft() or not isinstance(attention, Mapping):
        return folder_art_attention_notice(attention)
    folders = attention.get("folder_count")
    tracks = attention.get("track_count")
    if not isinstance(folders, int) or folders <= 0:
        return None
    return msg.SYNC_DIALOG_FOLDER_ART(
        tracks=int(tracks) if isinstance(tracks, int) else 0, folders=int(folders)
    )


def _stopped_run(error: Exception, seen: str) -> StoppedRun:
    """0.9.9: what is known of an update that ended with ``error`` on the server, whose run was
    last ``seen`` in this state ("": the server never answered with one)."""

    if isinstance(error, ValueError):  # refused before any work
        return "unsent"
    if seen:
        return "lost" if seen in {"queued", "running"} else ""
    return "lost" if isinstance(error, DesktopServerDisconnected) else "unsent"


def _page_failure(phase: str, reason: str, error: str, part_sent: bool, ended: StoppedRun) -> str:
    """0.9.9: what a sync that stopped on the page may have sent to Plex. Activity has the
    update, but not which of its changes Plex received, so nothing points there for that."""

    if phase == "execute" and ended == "lost":
        return msg.PLEX_SYNC_SERVER_LOST()
    refused = ended == "unsent" or _CHECK_CHANGED_MARKER in error
    if part_sent or (phase == "execute" and not refused):
        return msg.PLEX_SYNC_STOPPED_PART()
    if phase == "execute" and _CHECK_CHANGED_MARKER not in error:
        return msg.PLEX_SYNC_LEFT_NOTHING()
    return _failure_notice(reason)


@dataclass(frozen=True, slots=True)
class _ToolSyncPreview:
    form: PlexSyncForm
    service: _SyncService
    paths: tuple[Path, ...]
    roots: tuple[Path, ...]
    scan_required: bool
    confirmation: str
    review: SyncReview
    settings_signature: tuple[str, ...]
    # Compared part by part: it has no confirmation of its own.
    parted: bool = False
    question: WriteConfirmationSpec | None = None


@dataclass(frozen=True, slots=True)
class _ToolPlan:
    """The ticked tracks of the comparison that a page shows, compared once more before the
    question.

    ``whole``: every change is ticked, so the same scope is compared again; its folders are
    scanned. ``left_out``: the ticked tracks that it goes without, with the reason;
    ``unlisted``: how many other files would change too.
    ``with_joined``: the albums that the tracks join are compared too."""

    shown: _ToolSyncPreview
    chosen: frozenset[int]
    whole: bool = False
    left_out: Mapping[int, Left] = field(default_factory=dict)
    unlisted: int = 0
    with_joined: bool = True
    retries: int = 0
    omitted: Mapping[str, frozenset[str]] = field(default_factory=dict)

    def notes(self, planned: SyncReview) -> tuple[str, ...]:
        """What the question about ``planned`` says first."""

        review = self.shown.review
        texts = [left_out_text(review, self.left_out)]
        if self.unlisted:
            texts.append(msg.PLEX_SYNC_LEFT_UNLISTED(n=self.unlisted))
        if apart := review.parted(self.chosen):
            texts.append(msg.PLEX_SYNC_PARTED(n=apart))
        # Plex still scans the folder of a track it has yet to list.
        if (
            self.shown.roots
            and not self.whole
            and not planned.folders
            and not planned.chips.get(NEW)
        ):
            texts.append(msg.PLEX_SYNC_FOLDERS_NOT_SCANNED())
        return tuple(text for text in texts if text)


@dataclass(frozen=True, slots=True)
class _ToolSyncComparison:
    result: dict[str, object]
    review: SyncReview
    # A plan: what its comparison says about the tracks the page shows.
    again: Recheck | None = None
    # A comparison in parts: whether it is one, and why it ended before the last of them.
    parted: bool = False
    question: WriteConfirmationSpec | None = None
    failure: str = ""


@dataclass(frozen=True, slots=True)
class _ToolSyncSent:
    """An update in parts, as far as it came."""

    sending: Sending
    result: dict[str, object]


class _PartCalls:
    """The service's two operations for the tracks of one part, here or on the server that
    writes."""

    def __init__(self, holder: _SyncService, stopped: Callable[[], bool]) -> None:
        self._holder, self._stopped = holder, stopped
        self._first = True
        self.display_only = False

    def _on_server(
        self, operation: str, arguments: dict[str, Any], progress: PartProgress
    ) -> Mapping[str, Any]:
        server, seen = self._holder.server(), ""
        if server is None:
            raise DesktopServerUnavailable("The write access changed meanwhile. Preview again.")

        run_id = ""

        def saw(run: Mapping[str, Any]) -> None:
            nonlocal seen, run_id
            seen = str(run.get("status") or "")
            run_id = str(run.get("run_id") or run_id)

        self._holder.ended = "unsent"
        try:
            return server.run_operation(
                operation,
                {**arguments, "scan_required": True},
                progress=progress,
                # A pause ends the part too: Continue goes on with the parts that are left.
                control=lambda: "cancel" if self._stopped() else None,
                on_document=saw,
            )
        except (DesktopServerUnavailable, ValueError) as failure:
            self._holder.ended = _stopped_run(failure, seen)
            if operation == "plex.sync.execute" and run_id:
                # The writer and the window share Activity even if the reply never arrived.
                from beatneat.automation.plex_moved_albums import AlbumStart, current_attempt
                from beatneat.db.workflow_activity_repository import WorkflowActivityEventStore

                if (attempt := current_attempt.get()) is not None:
                    store = WorkflowActivityEventStore(self._holder.get().session_factory)
                    first, asked = store.plex_album_history(run_id)
                    paths = set(arguments["paths"])
                    for path in paths.intersection(first):
                        entry = first[path]
                        attempt.first.setdefault(
                            path, AlbumStart(entry.key, entry.home, entry.titled)
                        )
                    attempt.dispatched.update(paths.intersection(asked))
            raise

    def compare(self, paths: Sequence[Path], progress: PartProgress) -> Mapping[str, Any]:
        if self._holder.use_server:
            files = {"paths": [str(path) for path in paths]}
            return self._on_server("plex.sync.preview", files, progress)
        refresh, self._first = self._first, False
        return self._holder.get().preview_plex_sync(
            list(paths),
            is_cancelled=self._stopped,
            progress=progress,
            refresh_catalog=refresh,
            _display_only=self.display_only,
        )

    def send(
        self,
        paths: Sequence[Path],
        confirmation: str,
        leave_out: Mapping[str, Sequence[str]],
        progress: PartProgress,
    ) -> Mapping[str, Any]:
        left = {path: list(fields) for path, fields in leave_out.items()} or None
        if self._holder.use_server:
            arguments = {
                "paths": [str(path) for path in paths],
                "confirmation_id": confirmation,
                **({"leave_out": left} if left else {}),
            }
            return self._on_server("plex.sync.execute", arguments, progress)
        return self._holder.get().execute_plex_sync(
            list(paths),
            confirmation_id=confirmation,
            merges_confirmed=True,
            is_cancelled=self._stopped,
            progress=progress,
            leave_out=left,
        )

    def list_tracks_by_rating_keys(self, keys: Sequence[str]) -> tuple[PlexTrack, ...]:
        """Read only, after the last part. The writer's confirmation is already spent."""
        client = self._holder.get()._configured_plex()[1]
        return client.list_tracks_by_rating_keys(keys, is_cancelled=self._stopped)

    def reached(self, failure: Exception) -> bool:
        if self._holder.use_server and self._holder.ended == "unsent":
            return False
        return _CHECK_CHANGED_MARKER not in str(failure)


@dataclass(frozen=True, slots=True)
class _PausedPlexSync:
    paths: tuple[Path, ...]
    roots: tuple[Path, ...]
    folder_mode: bool
    scan_required: bool
    service: _SyncService | None
    form: PlexSyncForm | None
    automatic: bool
    extras: _AutomaticExtras | None
    # What a page did part by part: its comparison (so far), and its update.
    rest: _ToolSyncPreview | None = None
    sending: Sending | None = None


def discovery_problem(reason: str) -> str:
    if reason == "missing":
        return plex_words.PLEX_DISCOVERY_MISSING()
    if reason in {"PlexAccessRefusedError", "401", "403"}:
        return plex_words.PLEX_DISCOVERY_REJECTED()
    return plex_words.PLEX_DISCOVERY_UNAVAILABLE()


class PlexSyncController(JobController):
    """Runs Sync to Plex (manual and automatic) and the Plex connection test."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self._discovery_timer = QTimer(self)
        self._discovery_timer.setInterval(500)
        self._discovery_timer.timeout.connect(self._discovery_elapsed)
        self._discovery_started = 0.0
        self._discovery_button = ""
        self._discovery_step = ""
        self.discovery_cancelled = False
        # 0.8.22, 0.8.61: the sync on the job base. Plex works on its own between two
        # requests, so a Pause ends the sync after its active request rather than holding;
        # Continue syncs what it left from a new comparison (what Plex already has is skipped,
        # and a write paused on the automation server waits for that comparison's
        # confirmation). Cancel asks first and forgets what is left.
        self.sync_job: WindowJob[MaintenanceWorker] = WindowJob(
            "plex_sync",
            closing_status="Waiting for Plex synchronization before exit...",
            disables_cancel_button=False,
            cancels_on_close=False,
            label="Syncing Plex",
            unit="steps",
            controls=JobControls(
                stop=True,
                continue_after_stop=True,
                pause_note=(
                    "Pause after the active Plex request (Plex goes on with requests it has "
                    "accepted); Continue syncs the rest from a new comparison."
                ),
                stop_note=(
                    "End after the active Plex request and forget what is left; requests Plex "
                    "accepted can't be recalled. It asks first."
                ),
                continue_note=(
                    "Sync the same tracks again from a new comparison: what Plex already has is "
                    "skipped."
                ),
            ),
            on_continue=self._continue_sync,
            continue_ready=lambda: self._stopped_sync is not None,
            on_discard=self._discard_stopped_sync,
        )
        self._local_sync_controls = self.sync_job.controls
        self._stopped_sync: _PausedPlexSync | None = None
        self._tool_sync_form: PlexSyncForm | None = None
        # 0.9.10: the saved connection that a comparison could not use, and why.
        self._connection_problem: tuple[tuple[str, ...], ConnectionProblem] | None = None
        # 0.9.9: the tracks of the albums that Library chose for the page (none: its selection).
        self.chosen_tracks: tuple[Path, ...] = ()
        self._tool_preview: _ToolSyncPreview | None = None
        self._tool_comparison: _ToolSyncComparison | None = None
        self._tool_sent: _ToolSyncSent | None = None
        # The newest state of a comparison in parts, from its worker to the page.
        self._tool_part: SyncReview | None = None
        self._sent_from: _ToolSyncPreview | None = None  # what an update in parts sends
        # 0.9.9: the comparison whose ticked tracks are compared alone before the confirmation,
        # and whether the person left the page meanwhile.
        self._tool_plan: _ToolPlan | None = None
        self._tool_plan_left = False
        self._tool_settings_signature: tuple[str, ...] | None = None
        self._plex_sync_phase: Literal["preview", "execute"] | None = None
        self._plex_sync_paths: tuple[Path, ...] = ()
        self._plex_sync_roots: tuple[Path, ...] = ()
        self._plex_sync_folder_mode = False
        self._plex_sync_scan_required = True
        self._plex_sync_confirmation_id: str | None = None
        self._plex_sync_result: dict[str, object] | None = None
        self._plex_sync_error: str | None = None
        self._plex_sync_automatic = False
        self._pending_automatic_plex_paths: tuple[Path, ...] = ()
        self._pending_apply_ids: dict[Path, str] = {}
        self._field_undos: list[tuple[tuple[Path, Path], ...]] = []
        self._field_result: object = None
        self._pending_automatic_plex_scan_required = False
        # 0.8.37 (part LA): the watermark read as the pending writes started, the pending files'
        # former paths, and what the running sync carries from its preview to its execute.
        self._pending_watermark: TrackWatermark | None = None
        self._pending_former_paths: tuple[Path, ...] = ()
        self._pending_discovery_paths: tuple[Path, ...] = ()
        self._pending_plex_projections: tuple[PlexAwaitingProjection, ...] = ()
        self._plex_sync_extras: _AutomaticExtras | None = None
        # 0.8.20: the running sync's service (preview and execute share it), the
        # paths of the running automatic sync, the last automatic sync (and removal rescan)
        # that did not update Plex (Synchronize now retries them), and the timer that starts a
        # pending automatic sync once no media write runs.
        self._plex_sync_service: _SyncService | None = None
        self._automatic_sync_paths: tuple[Path, ...] = ()
        self.history_capture_fence = _HistoryCaptureFence()
        self._failed_automatic: _FailedAutomaticSync | None = None
        # 0.9.7: why each failed file still needs you (its sync's own words and steps), and the
        # Plex artists kept for this configured library.
        self._attention_notes: dict[Path, AttentionNote] = {}
        self._kept_artists: tuple[PlexKeptArtist, ...] = ()
        # 0.9.7: a Keep or its Undo waiting for the follow-up to be read as this window's
        # writer (it was read while the window was read-only, or a read is under way).
        self._after_checkpoint_read: list[Callable[[], None]] = []
        # The notes are saved only when they (or the failed files) changed since the last save,
        # and each path's library identity is worked out once.
        self._notes_dirty = False
        self._saved_failed_paths: tuple[Path, ...] | None = None
        self._path_keys: dict[Path, str] = {}
        self._failed_keys_of: tuple[Path, ...] | None = None
        self._failed_keys_set: frozenset[str] = frozenset()
        self._failed_removal_paths: tuple[Path, ...] = ()
        # Synchronize now after a Recycle Bin move whose Plex rescan was not verified.
        self.removal_rescan_job: WindowJob[MaintenanceWorker] = WindowJob(
            "plex_removal_rescan",
            closing_status="Waiting for Plex's rescan of the removed files' folders…",
            disables_cancel_button=False,
            label="Asking Plex to rescan removed files' folders",
            unit="folders",
            controls=JobControls(
                pause_note=NOTE_ONE_ITEM,
                stop_note=(
                    "One request asks Plex to rescan the folders, then it checks Plex: it can't "
                    "pause or be cancelled part-way."
                ),
            ),
        )
        self._removal_rescan_paths: tuple[Path, ...] = ()
        self._removal_rescan_result: object | None = None
        self._removal_rescan_error: str | None = None
        self._automatic_timer = QTimer(self)
        self._automatic_timer.setSingleShot(True)
        self._automatic_timer.setInterval(0)
        self._automatic_timer.timeout.connect(self.start_pending_automatic_plex_sync)
        self._checkpoint_profile: str | None = None
        self._checkpoint_owns_writer = False
        self._checkpoint_reader: Future[_FollowUpRead] | None = None
        self._checkpoint_writes: deque[Future[None]] = deque()
        self._checkpoint_executor: ThreadPoolExecutor | None = None
        self._checkpoint_closed = False
        self._checkpoint_timer = QTimer(self)
        self._checkpoint_timer.setInterval(100)
        self._checkpoint_timer.timeout.connect(self._poll_automatic_checkpoint)
        QTimer.singleShot(0, self._load_automatic_checkpoint)
        self._nightly_checked: date | None = None
        self._nightly_watermark: str | None = None
        self._nightly_attempt: tuple[str, date] | None = None
        self._nightly_attempts = NightlyAttempts()
        self._nightly_retries: tuple[PlexNightlyRetry, ...] = ()
        self._nightly_runner = TaskRunner(self)
        self._nightly_runner.succeeded.connect(self._nightly_checked_plex)
        self._nightly_runner.failed.connect(self._nightly_plex_unavailable)
        self._nightly_timer = QTimer(self)
        self._nightly_timer.setInterval(60_000)
        self._nightly_timer.timeout.connect(self._check_plex_at_night)
        self._nightly_timer.start()
        from beatneat.ui.plex_preparation import PreparePlex

        self.preparation = PreparePlex(self, window)

    def _check_plex_at_night(self) -> None:
        self._load_automatic_checkpoint()
        profile = self._automatic_profile()
        if profile is None or self._checkpoint_reader is not None:
            return
        window = nightly_window(
            self._window._user_settings, datetime.now().astimezone(), self._nightly_checked
        )
        if (
            window is None
            or self._stopped_sync is not None
            or self._nightly_runner.busy
            or self._window._has_active_job()
            or self._pending_automatic_plex_paths
            or self._checkpoint_writes
        ):
            return
        holder = self._new_sync_service()
        if holder is None or not self._nightly_attempts.start(
            profile, window, now=time.monotonic()
        ):
            return
        previous = self._nightly_watermark
        self._nightly_attempt = profile, window
        self._nightly_runner.start(
            "nightly", lambda _progress: probe_nightly_plex(holder.get(), previous)
        )

    def _nightly_checked_plex(self, _phase: str, result: object) -> None:
        attempt, self._nightly_attempt = self._nightly_attempt, None
        if (
            not isinstance(result, PlexNightlyProbe)
            or attempt is None
            or attempt[0] != self._automatic_profile()
            or self._stopped_sync is not None
            or self._window._has_active_job()
            or self._pending_automatic_plex_paths
        ):
            return
        self._nightly_watermark = result.watermark or self._nightly_watermark
        diagnostic_event(
            "plex_automatic_sync",
            stage="nightly_check",
            new_items_seen=result.added,
            moves_waiting=len(result.unfinished_moves),
        )
        failed = self._failed_automatic
        saved = (
            self._saved_scope(failed.paths, failed.scan_required, failed.extras) if failed else None
        )
        scope = plan_nightly_scope(
            (saved,) if saved is not None else (), self._nightly_retries, result
        )
        if scope is None:
            self._nightly_checked = attempt[1]
        else:
            remaining = (
                restrict_followup_scope(
                    saved, tuple(path for path in saved.paths if path not in scope.paths)
                )
                if saved is not None
                else None
            )
            self._failed_automatic = (
                _FailedAutomaticSync(
                    remaining.paths, remaining.scan_required, self._restored_extras(remaining)
                )
                if remaining is not None
                else None
            )
            self.start_plex_sync_worker(
                "preview",
                scope.paths,
                automatic=True,
                scan_required=scope.scan_required,
                extras=replace(
                    self._restored_extras(scope), check_catalog=True, retry_window=attempt[1]
                ),
            )
        self._save_automatic_checkpoint()

    def _nightly_plex_unavailable(self, _phase: str, _message: str) -> None:
        self._nightly_attempt = None
        diagnostic_event("plex_automatic_sync", stage="nightly_check_unavailable")

    def _automatic_profile(self) -> str | None:
        if self._window.database_writer_state != "ready":
            return None
        return self._configured_followup_profile()

    def _configured_followup_profile(self) -> str | None:
        if self._window._safe_mode:
            return None
        return automatic_plex_profile(self._window._user_settings)

    def _checkpoint_worker(self) -> ThreadPoolExecutor:
        if self._checkpoint_executor is None:
            self._checkpoint_executor = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="plex-followup-checkpoint"
            )
        return self._checkpoint_executor

    def _load_automatic_checkpoint(self) -> None:
        profile = self._configured_followup_profile()
        owns_writer = self._window.database_writer_state == "ready"
        if (
            self._checkpoint_closed
            or profile is None
            or (profile == self._checkpoint_profile and owns_writer == self._checkpoint_owns_writer)
            or self._checkpoint_reader is not None
        ):
            return
        if self._checkpoint_profile is not None:
            self._failed_automatic = None
            self._attention_notes = {}
            self._kept_artists = ()
            self._notes_dirty = False
            self._saved_failed_paths = None
        self._checkpoint_profile = profile
        self._checkpoint_owns_writer = owns_writer
        self._nightly_checked = None
        self._nightly_watermark = None
        self._nightly_retries = ()
        self._checkpoint_reader = self._checkpoint_worker().submit(
            _read_followup, self._window._session_factory, profile
        )
        self._checkpoint_timer.start()

    @staticmethod
    def _saved_scope(
        paths: tuple[Path, ...], scan_required: bool, extras: _AutomaticExtras | None
    ) -> PlexFollowUpScope | None:
        if not paths:
            return None
        extras = extras or _AutomaticExtras()
        return PlexFollowUpScope.model_construct(
            paths=paths,
            scan_required=scan_required,
            former_paths=extras.former_paths,
            discovery=extras.pending_discovery,
            catalog_pending=extras.catalog_pending,
            projections=extras.projections,
            watermark=None if extras.watermark is None else extras.watermark.value(timeout=0),
        )

    @staticmethod
    def _restored_extras(scope: PlexFollowUpScope) -> _AutomaticExtras:
        return _AutomaticExtras(
            watermark=TrackWatermark(None, value=scope.watermark) if scope.watermark else None,
            former_paths=scope.former_paths,
            pending_discovery=scope.discovery,
            catalog_pending=scope.catalog_pending,
            projections=scope.projections,
        )

    def _finish_checkpoint_read(self) -> None:
        reader, self._checkpoint_reader = self._checkpoint_reader, None
        if reader is None:
            return
        try:
            state, attention, keys = reader.result()
        except Exception as error:
            diagnostic_event(
                "plex_automatic_sync", stage="checkpoint_read_failed", kind=type(error).__name__
            )
            return
        if self._checkpoint_profile != self._configured_followup_profile():
            return
        self._kept_artists = () if attention is None else attention.kept
        if state is None:
            return
        self._nightly_checked = state.overnight_window
        self._nightly_watermark = state.overnight_watermark
        self._nightly_retries = state.nightly_retries
        self._path_keys.update(keys)
        if (failed := state.failed) is not None:
            # 0.9.7: each file's own reason, as its sync gave it (kept beside the follow-up).
            self._notes_dirty = self._notes_dirty or bool(self._attention_notes)
            self._attention_notes = {
                **notes_for(attention, failed.paths),
                **self._attention_notes,
            }
        if failed is not None and self._failed_automatic is None:
            self._failed_automatic = _FailedAutomaticSync(
                failed.paths, failed.scan_required, self._restored_extras(failed)
            )
            # As stored: the next save need not write the notes again.
            self._saved_failed_paths = failed.paths
            if not self._show_attention_banner():
                self._show_automatic_problem(
                    "they still need Plex to finish the earlier update.",
                    len(failed.paths),
                    catalog_pending=len(failed.catalog_pending),
                )
        if not self._checkpoint_owns_writer or self._automatic_profile() is None:
            return
        for scope in state.pending:
            self._requeue_automatic(
                scope.paths,
                scope.scan_required,
                scope.former_paths,
                scope.discovery,
                scope.projections,
            )
        old_watermark = next((scope.watermark for scope in state.pending if scope.watermark), None)
        if old_watermark is not None:
            self._pending_watermark = TrackWatermark(None, value=old_watermark)
        if paused := state.paused:
            self._stopped_sync = _PausedPlexSync(
                paths=paused.paths,
                roots=(),
                folder_mode=False,
                scan_required=paused.scan_required,
                service=None,
                form=None,
                automatic=True,
                extras=self._restored_extras(paused),
            )
            self.sync_job.begin(len(paused.paths))
            self.sync_job.state = "stopped"

    def _poll_automatic_checkpoint(self) -> None:
        if self._checkpoint_reader is not None and self._checkpoint_reader.done():
            self._finish_checkpoint_read()
            self._save_automatic_checkpoint()
            if self._pending_automatic_plex_paths:
                self._automatic_timer.start(0)
            waiting, self._after_checkpoint_read = self._after_checkpoint_read, []
            for run in () if self._checkpoint_closed else waiting:
                run()
        completed = self._finish_checkpoint_writes()
        if self._checkpoint_reader is None and not self._checkpoint_writes:
            self._checkpoint_timer.stop()
            if completed and self._pending_automatic_plex_paths:
                self._automatic_timer.start(0)

    def _finish_checkpoint_writes(self) -> bool:
        completed = False
        while self._checkpoint_writes and self._checkpoint_writes[0].done():
            writer = self._checkpoint_writes.popleft()
            completed = True
            try:
                writer.result()
            except Exception as error:
                diagnostic_event(
                    "plex_automatic_sync",
                    stage="checkpoint_write_failed",
                    kind=type(error).__name__,
                )
                self._window.status_label.setText("Could not save the pending Plex update.")
        return completed

    def _save_automatic_checkpoint(self, *, closing: bool = False) -> None:
        if self._checkpoint_closed and not closing:
            return
        self._load_automatic_checkpoint()
        profile = self._automatic_profile()
        if (
            profile is None
            or profile != self._checkpoint_profile
            or self._checkpoint_reader is not None
        ):
            return
        pending = self._saved_scope(
            self._pending_automatic_plex_paths,
            self._pending_automatic_plex_scan_required,
            _AutomaticExtras(
                watermark=self._pending_watermark,
                former_paths=self._pending_former_paths,
                pending_discovery=self._pending_discovery_paths,
                projections=self._pending_plex_projections,
            ),
        )
        active = (
            self._saved_scope(
                self._plex_sync_paths, self._plex_sync_scan_required, self._plex_sync_extras
            )
            if self._plex_sync_automatic
            else None
        )
        paused = self._stopped_sync
        failed = self._failed_automatic
        state = PlexFollowUpCheckpoint(
            overnight_window=self._nightly_checked,
            overnight_watermark=self._nightly_watermark,
            nightly_retries=self._nightly_retries,
            pending=tuple(scope for scope in (active, pending) if scope is not None),
            paused=(
                self._saved_scope(paused.paths, paused.scan_required, paused.extras)
                if paused is not None and paused.automatic
                else None
            ),
            failed=(
                self._saved_scope(failed.paths, failed.scan_required, failed.extras)
                if failed is not None
                else None
            ),
        )
        # The notes, when they changed, are validated for the document on the worker (a copy:
        # the window goes on).
        failed_paths = None if failed is None else failed.paths
        notes: dict[Path, AttentionNote] | None = None
        if self._notes_dirty or failed_paths is not self._saved_failed_paths:
            notes = dict(self._attention_notes)
            self._notes_dirty = False
            self._saved_failed_paths = failed_paths
        self._checkpoint_writes.append(
            self._checkpoint_worker().submit(
                _save_followup, self._window._session_factory, profile, state, notes
            )
        )
        if not self._checkpoint_closed:
            self._checkpoint_timer.start()

    @property
    def _automatic_sync_paused(self) -> bool:
        return self._stopped_sync is not None and self._stopped_sync.automatic

    def _discard_stopped_sync(self) -> None:
        """0.8.61: Cancel forgets what a Pause left, so the next sync starts over."""

        if self._automatic_sync_paused and self._plex_sync_phase == "preview":
            # Cancel applies to the comparison currently using the worker.
            return
        stopped, self._stopped_sync = self._stopped_sync, None
        if stopped is None or stopped.form is None:
            pass
        elif stopped.sending is not None:
            result = stopped.sending.outcome
            stopped.form.leave_out(stopped.sending.left)
            stopped.form.show_stopped(result, cancelled_text(result))
        elif stopped.rest is None or not self._finish_parts(
            stopped.rest, failure="", paused=False, look_only=False
        ):
            stopped.form.show_cancelled()
        self._save_automatic_checkpoint()
        if self._pending_automatic_plex_paths:
            self._automatic_timer.start(0)

    def _continue_sync(self) -> bool:
        """Continue after a Pause: compare the same tracks (or folders) with Plex again."""

        stopped, self._stopped_sync = self._stopped_sync, None
        if stopped is None or self.sync_job.active():
            self._stopped_sync = stopped
            return False
        if stopped.automatic:
            extras = stopped.extras
            self._requeue_automatic(
                stopped.paths,
                stopped.scan_required,
                () if extras is None else extras.former_paths,
                () if extras is None else extras.pending_discovery,
                () if extras is None else extras.projections,
                None if extras is None else extras.apply_ids,
            )
            if extras is not None and self._pending_watermark is None:
                self._pending_watermark = extras.watermark
            self._save_automatic_checkpoint()
            self.start_pending_automatic_plex_sync()
            return self.sync_job.active() or bool(self._pending_automatic_plex_paths)
        if stopped.rest is not None and stopped.form is not None:
            if stopped.sending is None:
                review = stopped.rest.review
                self.start_plex_sync_worker(
                    "preview", (), roots=stopped.rest.roots, tool_form=stopped.form, songs=review
                )
            elif self._tool_writer_current(stopped.rest):
                self._send(stopped.sending, stopped.rest)
            else:
                result = stopped.sending.outcome
                stopped.form.show_stopped(result, cancelled_text(result))
            return self.sync_job.active()
        self.start_plex_sync_worker(
            "preview",
            stopped.paths,
            roots=stopped.roots,
            folder_mode=stopped.folder_mode,
            scan_required=stopped.scan_required,
            service=stopped.service,
            tool_form=stopped.form,
        )
        return self.sync_job.active()

    def shutdown(self) -> None:
        """Finish the small local checkpoint so the next window can pick up the work."""
        if self._checkpoint_closed:
            return
        self._checkpoint_closed = True
        self.preparation.close()
        self._automatic_timer.stop()
        self._checkpoint_timer.stop()
        self._nightly_timer.stop()
        self._nightly_runner.close()
        if self._checkpoint_executor is not None:
            self._finish_checkpoint_read()
            self._save_automatic_checkpoint(closing=True)
            self._checkpoint_executor.shutdown()
            self._finish_checkpoint_writes()
        self._pending_automatic_plex_paths = ()
        super().shutdown()

    def jobs(self) -> tuple[WindowJob[Any], ...]:
        return (self.sync_job, self.removal_rescan_job)

    def _saved_update_loaded(self) -> bool:
        """Whether a paused automatic update of an earlier session is known already."""

        if self._checkpoint_reader is not None:
            if not self._checkpoint_reader.done():
                self._window.status_label.setText(msg.TOOL_SYNC_LOADING())
                return False
            self._poll_automatic_checkpoint()
        return True

    def open_sync_page(self, scope: str, paths: tuple[Path, ...] = ()) -> None:
        """0.9.9: Library opens Sync to Plex with its scope, and compares it at once (it had a
        list and a question of its own, which named no merge). ``paths``: the tracks of the
        albums chosen there."""

        from beatneat.ui.tools_open_plex import open_plex_sync_scope  # on first use

        open_plex_sync_scope(self._window.tools_wiring, scope, paths)

    @Slot()
    def start_manual_plex_sync(self) -> None:
        setup_blocker = self.plex_setup_blocker()
        if setup_blocker is not None:
            self._window.status_label.setText(
                msg.SYNC_DIALOG_UNAVAILABLE(reason=_setup_notice(setup_blocker))
            )
            self._window.navigation_controller.setup_open_settings("plex_enabled")
            return
        if not self._window.library_actions_controller.inventory_selection_count():
            self._window.status_label.setText(msg.SYNC_DIALOG_SELECT())
            return
        self.open_sync_page("tracks")

    @Slot()
    def start_manual_plex_folder_sync(self) -> None:
        setup_blocker = self.plex_setup_blocker()
        if setup_blocker is not None:
            self._window.status_label.setText(
                msg.SYNC_DIALOG_FOLDERS_UNAVAILABLE(reason=_setup_notice(setup_blocker))
            )
            self._window.navigation_controller.setup_open_settings("plex_enabled")
            return
        if not self.selected_sync_roots():
            self._window.status_label.setText(msg.SYNC_DIALOG_SELECT_FOLDER())
            return
        self.open_sync_page("folders")

    def selected_sync_roots(self) -> tuple[Path, ...]:
        """Use the selected Library roots, or all saved roots when none are selected."""
        selected_rows = self._window.library_page.scope_view.selectionModel().selectedRows()
        roots = tuple(
            self._window.scan_controller.scope_path(
                self._window.scope_model.item(index.row(), 0)
            ).absolute()
            for index in selected_rows
            if self._window.scope_model.item(index.row(), 0).data(Qt.ItemDataRole.UserRole)
            == "root"
        )
        if not roots:
            roots = tuple(
                root.path.absolute() for root in self._window.scan_controller.roots_from_model()
            )
        return roots

    def owns_tool_job(self, form: PlexSyncForm) -> bool:
        return self._tool_sync_form is form or (
            self._stopped_sync is not None and self._stopped_sync.form is form
        )

    def setup_reason(self) -> str:
        """What Sync to Plex still needs before it can compare, in plain words ("": nothing)."""

        if self._window._safe_mode:
            return msg.TOOL_SYNC_SAFE()
        blocker = self.plex_setup_blocker()
        if blocker is None:
            return ""
        if self._window._plex_verified_configuration is not None:
            return msg.PLEX_SYNC_TEST_OTHER()  # Settings shows what Plex answered, not saved yet
        return _setup_notice(blocker)

    def connection_untested(self) -> bool:
        """0.9.10: Plex is set up, but nobody knows yet whether these settings work. A comparison
        tests them first: two requests that only read."""

        signature = self._window._plex_configuration_signature(self._window._user_settings)
        return all(signature) and self._window._plex_verified_configuration != signature

    def connection_problem(self) -> str:
        """Why the last comparison could not use the saved connection ("": it could, or these are
        other settings by now)."""

        settings = self._window._user_settings
        found = self._connection_problem
        if found is None or found[0] != self._window._plex_configuration_signature(settings):
            return ""
        return {
            "unreachable": msg.PLEX_SYNC_TEST_FAILED,
            "refused": msg.PLEX_SYNC_REFUSED,
            "token": msg.PLEX_SYNC_NO_TOKEN,
            "library": msg.PLEX_SYNC_NO_LIBRARY,
        }.get(found[1], lambda: msg.PLEX_SYNC_NO_FOLDER(folder=settings.plex_server_root or ""))()

    def _connection_check(self) -> Callable[[], ConnectionProblem]:
        """The test of the connection as it is saved now, for a comparison's worker."""

        settings = self._window._user_settings

        def check() -> ConnectionProblem:
            try:
                token = SecureCredentialResolver().resolve(settings.plex_credential_ref or "")
                client = PlexClient(settings.plex_server_url, token=token)
            except CredentialResolutionError:
                return "token"
            except ValueError:
                return "unreachable"
            if not token:
                return "token"
            return check_saved_connection(
                client,
                library_key=settings.plex_library_key or "",
                plex_root=settings.plex_server_root or "",
            )

        return check

    def _note_connection(self, service: _SyncService, signature: tuple[str, ...]) -> None:
        """What a comparison learned about the connection it used."""

        if signature != self._window._plex_configuration_signature(self._window._user_settings):
            return
        problem = service.connection_problem
        self._connection_problem = (signature, problem) if problem else None
        if service.connection_tested and not problem:
            self._window._plex_verified_configuration = signature
            self.remember_verification()
            self._window.library_actions_controller.update_library_actions()

    def remember_verification(self) -> bool:
        """True when the connection just tested is the saved one. It is kept at once then
        (0.9.10): Sync asked for the same test again after every start until Settings was saved."""

        window = self._window
        signature = window._plex_configuration_signature(window._user_settings)
        if window._plex_verified_configuration != signature:
            return False
        try:
            with window._session_factory.begin() as session:
                PlexVerificationRepository(session).save_digest(
                    plex_configuration_digest(signature)
                )
        except (WriterLeaseUnavailableError, SQLAlchemyError):
            pass  # this window knows it; the next start asks again
        return True

    def selected_track_count(self) -> int:
        """How many tracks Library chose for the page: its selection, or its chosen albums'."""

        return (
            len(self.chosen_tracks)
            or self._window.library_actions_controller.inventory_selection_count()
        )

    def selected_tracks(self) -> tuple[Path, ...]:
        """The tracks that ``selected_track_count`` counts."""

        return (
            self.chosen_tracks or self._window.library_actions_controller.selected_inventory_paths()
        )

    def compares_at_once(self) -> bool:
        """Whether a comparison can start by itself: no other sync runs, and no paused update
        would have to be asked about."""

        return not (self.sync_job.active() or self._automatic_sync_paused)

    def continue_paused_update(self, form: PlexSyncForm) -> None:
        """The page's Continue the update: go on with the paused automatic update."""

        if self._automatic_sync_paused and not self.sync_job.active():
            self.sync_job.continue_()
        self.clear_tool_preview(form)
        form.show_result(msg.PLEX_SYNC_CONTINUED())

    def leave_tool_plan(self, form: PlexSyncForm) -> None:
        """The person left the page while the ticked tracks were compared once more: end that
        without asking. Its confirmation would open over another page."""

        if self._tool_plan is not None and self._tool_plan.shown.form is form:
            self._tool_plan_left = True
            self.sync_job.cancel()

    def clear_tool_preview(self, form: PlexSyncForm) -> None:
        if self._tool_preview is not None and self._tool_preview.form is form:
            self._tool_preview = None

    def preview_tool_scope(
        self,
        form: PlexSyncForm,
        folders: bool,
        roots: tuple[Path, ...],
        *,
        tracks: int | None = None,
        look_only: bool = False,
    ) -> None:
        """Compare exact Library paths or saved folder roots on the existing sync job.

        0.9.8: ``tracks`` is the selection count the page shows; when Library's selection
        changed since, the page shows the new count and nothing is compared until Compare is
        clicked again (it compared the new selection under the old count). 0.9.9: while an
        automatic update is paused the page asks in place; ``look_only`` is its answer to
        compare without sending anything."""

        self.clear_tool_preview(form)
        if self._window._safe_mode:
            form.show_result(msg.TOOL_SYNC_SAFE())
            return
        if self.plex_setup_blocker():
            form.show_setup_needed()
            return
        if self.sync_job.active():
            form.show_result(msg.TOOL_SYNC_OTHER_SYNC())
            return
        paths: tuple[Path, ...] = ()
        if folders:
            if not roots:
                form.show_result(msg.TOOL_SYNC_FOLDER_NEEDED())
                return
        else:
            roots = ()
            count = self.selected_track_count()
            if tracks is not None and count != tracks:
                form.selection_changed(count)
                return
            paths = self.selected_tracks()
            if not paths:
                form.show_result(msg.TOOL_SYNC_TRACKS_NEEDED())
                return
        if not self._saved_update_loaded():
            form.show_result(msg.TOOL_SYNC_LOADING())
            return
        paused = self._stopped_sync
        if paused is not None and paused.automatic and not look_only:
            form.show_paused_update(len(paused.paths))
            return
        if (songs := form.compares_in_parts()) is not None:
            self.start_plex_sync_worker("preview", (), roots=roots, tool_form=form, songs=songs)
        else:
            self.start_plex_sync_worker(
                "preview", paths, roots=roots, folder_mode=folders, tool_form=form
            )
        if not self.sync_job.active():
            form.show_result(self._window.status_label.text())

    def apply_tool_preview(self, form: PlexSyncForm) -> None:
        """Update Plex with the comparison the page shows, after its one confirmation.

        0.9.9: what is ticked is compared once more before the question, because Plex may have
        split an album since and a merge has no Undo. What changed since is left out, with the
        reason; the confirmation lists what that comparison found. Only with merges off, and
        every change ticked, the shown comparison is confirmed as it is."""

        preview = self._tool_preview
        if preview is None or preview.form is not form or self.sync_job.active():
            form.show_result(msg.TOOL_SYNC_AGAIN())
            return
        if self._automatic_sync_paused:
            form.keep_comparison(msg.PLEX_SYNC_LOOK_ONLY())
            return
        # 0.9.8 (owner ruling of 0.9.7): a comparison made in this read-only window only read;
        # its Apply needs writing: say why and ask whether to switch, keeping the comparison.
        # Once the window writes, the same comparison is applied (after its confirmation).
        if (
            not preview.service.use_server
            and self._window.database_writer_state != "ready"
            and self._window.writer_lease_controller.change_refused(
                lambda text: form.tell(text, "danger"),
                action="synchronize Plex",
                retry=SameClick(
                    lambda: self.apply_tool_preview(form),
                    lambda: (self._tool_preview, frozenset(form.table.rows.off)),
                    "Update Plex",
                ),
            )
        ):
            return
        if not self._tool_writer_current(preview):
            self.clear_tool_preview(form)
            form.show_result(msg.TOOL_SYNC_WRITER_CHANGED())
            return
        if preview.service.use_server and self._window.writer_lease_controller.server_click(
            "synchronize Plex",
            SameClick(
                lambda: self.apply_tool_preview(form),
                lambda: (self._tool_preview, frozenset(form.table.rows.off)),
                "Update Plex",
            ),
        ):
            return
        if form.table.rows.partial_move():
            form.keep_comparison(msg.PLEX_SYNC_PAIR())
            return
        form.leave_out({})
        grouped = preview.service.grouped and not preview.review.waiting
        whole = form.everything_chosen() and (
            not preview.parted or (grouped and bool(preview.roots))
        )
        plan = _ToolPlan(
            preview,
            frozenset(form.table.rows.chosen),
            whole=whole,
            omitted=form.table.rows.omissions(),
        )
        as_shown = (
            plan.whole
            and not preview.parted
            and preview.review.as_compared
            and not preview.review.merges
            and len(preview.review.sent) <= PART
        )
        # A prepared comparison may have waited through other writes or a restart.
        # Even with merges off it gets a fresh read before the single question.
        if not form.prepared and (
            as_shown or (preview.parted and not grouped and len(plan.chosen) > PART)
        ):
            self._confirm_and_sync(
                plan, replace(preview, review=preview.review.excluding(plan.omitted))
            )
        elif plan.whole or plan.chosen:
            self._compare_ticked(plan)
        else:
            form.keep_comparison(msg.PLEX_SYNC_CHOOSE_TRACKS())

    def _compare_ticked(self, plan: _ToolPlan) -> None:
        """Compare what a plan sends (``_finish_tool_plan`` goes on from there): the whole scope
        again, or the ticked tracks with the albums that they join."""

        shown = plan.shown
        paths, roots = shown.paths, shown.roots
        if not plan.whole:
            review, roots = shown.review, ()
            joined = review.joined(plan.chosen) if plan.with_joined else frozenset()
            nearby = replace(review, omitted=plan.omitted).scan_neighbors(plan.chosen)
            paths = tuple(
                Path(review.tracks[one].path) for one in sorted(plan.chosen | joined | nearby)
            )
        self._tool_plan, self._tool_plan_left = plan, False
        self.start_plex_sync_worker(
            "preview",
            paths,
            roots=roots,
            folder_mode=bool(roots),
            service=shown.service,
            tool_form=shown.form,
        )
        if not self.sync_job.active():
            self._tool_plan = None
            shown.form.keep_comparison(self._window.status_label.text(), "danger")

    def _confirm_tool_sync(self, preview: _ToolSyncPreview, notes: tuple[str, ...]) -> bool:
        """The page's one confirmation: every change of ``preview``, or in a comparison that was
        made in parts those of the ticked tracks."""

        chosen = preview.form.table.rows.chosen if preview.parted else None
        spec = preview.question or sync_confirmation(preview.review, notes, chosen=chosen)
        return confirm_write(preview.form.window(), spec)

    def _confirm_and_sync(self, plan: _ToolPlan, planned: _ToolSyncPreview) -> None:
        """Confirm ``planned`` (the comparison the page shows, or the plan's own) and send it, if
        nothing it rests on changed while the question was open."""

        shown, form = plan.shown, plan.shown.form
        if not self._confirm_tool_sync(planned, plan.notes(planned.review)):
            form.keep_comparison(msg.TOOL_PAGE_PLAN_CANCELLED())
            return
        if (
            self._tool_preview is not shown
            or self.sync_job.active()
            or not self._tool_writer_current(shown)
            or not self._tool_writer_current(planned)
        ):
            self.clear_tool_preview(form)
            form.show_result(msg.TOOL_SYNC_PREVIEW_CHANGED())
            return
        self._tool_preview = None
        if planned.parted:
            self._send(Sending(planned.review, plan.chosen), planned)
            return
        planned.service.leave_out = planned.review.left_fields()
        self.start_plex_sync_worker(
            "execute",
            planned.paths,
            planned.confirmation,
            roots=planned.roots,
            folder_mode=bool(planned.roots),
            scan_required=planned.scan_required,
            service=planned.service,
            tool_form=form,
        )
        if not self.sync_job.active():
            form.show_result(self._window.status_label.text())

    def _send(self, sending: Sending, shown: _ToolSyncPreview) -> None:
        """Send a confirmed update part by part, or go on with one."""

        self._sent_from = shown
        self.start_plex_sync_worker(
            "execute", (), "", service=shown.service, tool_form=shown.form, sending=sending
        )
        if not self.sync_job.active():
            shown.form.show_result(self._window.status_label.text())

    def _finish_parts(
        self, found: _ToolSyncPreview, *, failure: str, paused: bool, look_only: bool
    ) -> bool:
        """A comparison in parts ended: list what it compared, also when it was stopped."""

        form, review = found.form, found.review
        label = self._window.status_label
        if paused:
            label.setText(msg.SYNC_DIALOG_PAUSED())
            form.show_part(review)
            form.show_result(label.text(), ending="paused")
            return True
        if not review.compared:
            return False  # nothing was compared: said as for every comparison
        self._tool_preview = None if look_only else found
        form.show_comparison(review, look_only=look_only)
        if review.waiting:
            reason = _failure_notice(plex_failure_reason("preview", failure)) if failure else ""
            form.tell_stopped(reason)
        label.setText(
            msg.TOOL_SYNC_COMPARISON_READY() if look_only else msg.TOOL_SYNC_REVIEW_READY()
        )
        return True

    def _tool_writer_current(self, preview: _ToolSyncPreview) -> bool:
        window = self._window
        if (
            window._safe_mode
            or self.plex_setup_blocker()
            or self.connection_untested()
            or preview.settings_signature
            != window._plex_configuration_signature(window._user_settings)
        ):
            return False
        writer = window.writer_lease_controller
        if preview.service.use_server:
            return writer.tool_server_holder() is not None
        # Reached only while this window writes (a refusal here is not a read-only one).
        return window.database_writer_state == "ready" and not writer.change_refused(
            window.status_label.setText, ask=False
        )

    def start_plex_sync_worker(
        self,
        phase: Literal["preview", "execute"],
        paths: tuple[Path, ...],
        confirmation_id: str | None = None,
        *,
        automatic: bool = False,
        roots: tuple[Path, ...] = (),
        folder_mode: bool = False,
        scan_required: bool = True,
        service: _SyncService | None = None,
        extras: _AutomaticExtras | None = None,
        tool_form: PlexSyncForm | None = None,
        songs: SyncReview | None = None,
        sending: Sending | None = None,
    ) -> None:
        """Start a sync's preview or (``confirmation_id``) its execute.

        ``service``: the execute passes the preview's (``_on_plex_sync_thread_finished``), so it
        finds the confirmed preview in that service's cache. ``extras`` (0.8.37): an automatic
        sync's watermark and former paths. 0.9.10, a page with many tracks: ``songs`` are
        compared, or ``sending`` is sent, part by part.
        """

        if automatic and self._window._user_settings.plex_sync_mode == "prepare":
            return
        if self.sync_job.thread is not None:
            self._window.status_label.setText(msg.SYNC_DIALOG_BUSY())
            if automatic:
                # The running sync's end starts it (``_on_plex_sync_thread_finished``).
                self._requeue_automatic(
                    paths,
                    scan_required,
                    () if extras is None else extras.former_paths,
                    () if extras is None else extras.pending_discovery,
                    () if extras is None else extras.projections,
                    None if extras is None else extras.apply_ids,
                )
                if extras is not None and self._pending_watermark is None:
                    self._pending_watermark = extras.watermark
            return
        compare_only = self._automatic_sync_paused
        if compare_only and (automatic or phase != "preview"):
            self._window.status_label.setText(msg.SYNC_DIALOG_RESUME())
            return
        writer = self._window.writer_lease_controller
        via_server = (
            service.use_server
            if service is not None
            else not automatic and writer.tool_server_holder() is not None
        )
        if (
            not automatic
            # 0.9.8 (owner ruling of 0.9.7): a comparison only reads (media, database and
            # Plex): it runs in a read-only window too; the write that follows it asks.
            and phase != "preview"
            and not via_server
            and self._window.database_writer_state != "ready"
            and writer.change_refused(
                self._window.status_label.setText,
                action="synchronize Plex",
                retry=lambda: self.start_plex_sync_worker(
                    phase,
                    paths,
                    confirmation_id,
                    roots=roots,
                    folder_mode=folder_mode,
                    scan_required=scan_required,
                    service=service,
                    extras=extras,
                    tool_form=tool_form,
                    songs=songs,
                    sending=sending,
                ),
            )
        ):
            return
        holder = service or self._new_sync_service()
        if holder is None:
            self._window.status_label.setText(msg.SYNC_DIALOG_DATABASE())
            if automatic:
                self._report_automatic_problem(
                    "the application database is unavailable.", paths, scan_required, extras=extras
                )
            return
        holder.use_server = via_server
        holder.ended = ""
        if phase == "preview" and automatic:
            holder.history_generation = self.history_capture_fence.generation()
        cancellation = ScanCancellationToken()

        def followup_scope() -> dict[str, Any]:
            targets = holder.automatic_targets
            if targets is None:
                return {"scan_required": scan_required}
            from beatneat.automation.service import _narrow_scan_roots

            scan_paths = (
                targets.pending_discovery
                if extras is not None and extras.pending_discovery
                else targets.paths
            )
            scan_now = scan_required and bool(scan_paths)
            return {
                "automatic_followup": True,
                "scan_required": scan_now,
                "scan_roots": (
                    list(_narrow_scan_roots([path.parent for path in scan_paths]))
                    if scan_now
                    else None
                ),
                "pending_discovery": targets.pending_discovery,
                **({"check_catalog": True} if extras is not None and extras.check_catalog else {}),
            }

        parts = _PartCalls(holder, cancellation.is_cancelled)
        action: Callable[..., object]
        if sending is not None:

            def send_action(progress_callback: Callable[[int, int, str], None]) -> object:
                sent = send_parts(
                    sending, parts, progress_callback, stopped=cancellation.is_cancelled
                )
                return _ToolSyncSent(sent, sent.outcome)

            action = send_action
        elif via_server:

            def server_action(progress_callback: Callable[[int, int, str], None]) -> object:
                holder.ended = "unsent"
                server = holder.server()
                if server is None:
                    raise DesktopServerUnavailable(
                        "The write access changed meanwhile. Preview again."
                    )
                arguments: dict[str, Any] = (
                    {"roots": [str(root) for root in roots]}
                    if folder_mode
                    else {"paths": [str(path) for path in paths], "scan_required": scan_required}
                )
                if phase == "execute":
                    if confirmation_id is None:
                        raise ValueError("Plex execution requires the current preview ID.")
                    arguments["confirmation_id"] = confirmation_id
                    if holder.leave_out:
                        arguments["leave_out"] = dict(holder.leave_out)

                def control() -> str | None:
                    # 0.8.61: a Pause keeps a write paused on the server (Continue resumes it
                    # after a new comparison); a Cancel, or a comparison, ends the run.
                    if cancellation.is_cancelled():
                        keep = phase == "execute" and not self.sync_job.cancel_requested
                        return "pause" if keep else "cancel"
                    return "pause" if cancellation.is_pause_requested() else None

                scope = "folder_sync" if folder_mode else "sync"
                held = holder.paused_run_id if phase == "execute" else None
                if held is not None and holder.paused_folders != folder_mode:
                    # 0.9.9: a paused update of folders can't go on as one of the tracks ticked
                    # since: end it (it holds nothing to keep), this update takes its place.
                    server.control(held, "cancel")
                    held = holder.paused_run_id = None
                seen = ""

                def saw(run: Mapping[str, Any]) -> None:
                    nonlocal seen
                    seen = str(run.get("status") or "")

                try:
                    return server.run_operation(
                        f"plex.{scope}.{phase}",
                        arguments,
                        progress=progress_callback,
                        control=control,
                        resume_id=held,
                        on_document=saw,
                    )
                except (DesktopServerUnavailable, ValueError) as failure:
                    holder.ended = _stopped_run(failure, seen)
                    raise

            action = server_action
        elif phase == "preview":

            def preview_action(progress_callback: Callable[[int, int, str], None]) -> object:
                service = holder.get()
                selected = paths
                if automatic:
                    targets = automatic_targets(
                        service.session_factory,
                        service._settings(),
                        paths,
                        () if extras is None else extras.pending_discovery,
                        () if extras is None else extras.projections,
                    )
                    holder.automatic_targets = targets
                    selected = targets.paths
                    if not selected:
                        return {"automatic_paths_skipped": True}
                return (
                    service.preview_plex_folder_sync(
                        list(roots),
                        is_cancelled=cancellation.is_cancelled,
                        progress=progress_callback,
                    )
                    if folder_mode
                    else service.preview_plex_sync(
                        list(selected),
                        is_cancelled=cancellation.is_cancelled,
                        progress=progress_callback,
                        new_items_after=None if extras is None else extras.new_items_after(),
                        **followup_scope(),
                    )
                )

            action = preview_action
        else:
            if confirmation_id is None:
                raise ValueError("Plex execution requires the current preview ID.")
            confirmed = confirmation_id
            leave_out: dict[str, Any] = {"leave_out": holder.leave_out} if holder.leave_out else {}

            def execute_action(progress_callback: Callable[[int, int, str], None]) -> object:
                service = holder.get()
                if folder_mode:
                    return service.execute_plex_folder_sync(
                        list(roots),
                        confirmation_id=confirmed,
                        is_cancelled=cancellation.is_cancelled,
                        progress=progress_callback,
                        **leave_out,
                    )
                targets = holder.automatic_targets
                selected = paths if targets is None else targets.paths
                fence = self.history_capture_fence
                generation = holder.history_generation
                result = service.execute_plex_sync(
                    list(selected),
                    _apply_ids=extras.apply_ids if automatic and extras else None,
                    can_carry_history=None
                    if generation is None
                    else lambda: fence.can_carry(generation),
                    confirmation_id=confirmed,
                    merges_confirmed=not automatic,
                    is_cancelled=cancellation.is_cancelled,
                    progress=progress_callback,
                    new_items_after=None if extras is None else extras.new_items_after(),
                    **followup_scope(),
                    **leave_out,
                )
                rescan = extras
                if extras is not None and targets is not None and targets.waiting_for_projection:
                    waiting = {entry.source for entry in targets.waiting_for_projection}
                    rescan = replace(
                        extras,
                        former_paths=tuple(
                            path for path in extras.former_paths if path not in waiting
                        ),
                    )
                return _with_former_folder_rescan(service, result, selected, rescan)

            action = execute_action

        if tool_form is not None and phase == "preview":
            compare = action
            catalog = current_catalog()
            plan = self._tool_plan
            check = self._connection_check()
            untested = self.connection_untested()
            holder.connection_tested, holder.connection_problem = False, ""
            testing = msg.PLEX_SYNC_TESTING()

            def test() -> ConnectionProblem:
                # The background server compares with its own access to Plex. A token that only
                # this window can't read says nothing about it.
                problem = check()
                return "" if via_server and problem == "token" else problem

            def add_comparison(progress_callback: Callable[[int, int, str], None]) -> object:
                # The server's comparison is the test of the server's connection.
                if untested and not via_server:
                    progress_callback(0, 0, testing)
                    if problem := test():
                        holder.connection_problem = problem
                        raise ValueError(f"The saved Plex connection failed its test: {problem}.")
                    holder.connection_tested = True
                if songs is not None:
                    group = (
                        None
                        if holder.use_server
                        else getattr(holder.get(), "plex_sync_comparison", None)
                    )
                    holder.grouped = group is not None
                    parts.display_only = holder.grouped
                    with using_catalog(catalog), group() if group else nullcontext():
                        found, failure = compare_parts(
                            songs,
                            parts.compare,
                            progress_callback,
                            stopped=cancellation.is_cancelled,
                            show=lambda review: setattr(self, "_tool_part", review),
                            size=PART,
                        )
                    if failure is not None and not cancellation.is_cancelled():
                        holder.connection_problem = test()
                        if found is songs:
                            raise failure
                    whole = not found.waiting
                    holder.connection_tested |= untested and via_server and whole
                    if whole and roots and holder.grouped:
                        found = replace(found, folders=len(roots))
                    said: dict[str, object] = {"preview": {}, "confirmation_id": ""}
                    return _ToolSyncComparison(
                        said if whole else {**said, "cancelled": True},
                        found,
                        parted=True,
                        failure=type(failure).__name__ if failure is not None else "",
                    )
                try:
                    result = compare(progress_callback)
                except Exception:
                    # Say what is wrong with the connection, if that is why it ended.
                    if not cancellation.is_cancelled():
                        holder.connection_problem = test()
                    raise
                if untested and via_server and not cancellation.is_cancelled():
                    holder.connection_tested = True
                comparison = result.get("preview") if isinstance(result, dict) else None
                if isinstance(result, dict) and isinstance(comparison, dict):
                    # The comparison is service evidence. Render only the table in this scope.
                    with using_catalog(catalog):
                        review = sync_review(result)
                    if plan is None:
                        return _ToolSyncComparison(result, review)
                    with using_catalog(catalog):
                        again = plan.shown.review.excluding(plan.omitted).recheck(
                            plan.chosen, review
                        )
                        question = None
                        if len(again.review.sent) > PART and not (again.left or again.unlisted):
                            question = sync_confirmation(again.review, plan.notes(again.review))
                    return _ToolSyncComparison(result, again.review, again, question=question)
                return result

            action = add_comparison

        if tool_form is not None:
            # A long update is busy even between responses. Let the desktop collect the
            # young objects on its timer, but postpone walking the whole library.
            action = long_lived_build()(action)
        self._tool_sync_form = tool_form
        self._tool_comparison = self._tool_sent = self._tool_part = None
        self._tool_settings_signature = (
            self._window._plex_configuration_signature(self._window._user_settings)
            if tool_form is not None
            else None
        )
        self._plex_sync_phase = phase
        self._plex_sync_paths = paths
        self._plex_sync_roots = roots
        self._plex_sync_folder_mode = folder_mode
        self._plex_sync_scan_required = scan_required
        self._plex_sync_confirmation_id = confirmation_id
        self._plex_sync_result = None
        self._plex_sync_error = None
        self._plex_sync_automatic = automatic
        self._plex_sync_service = holder
        self._plex_sync_extras = extras
        if automatic:
            self._automatic_sync_paths = paths
            diagnostic_event(
                "plex_automatic_sync",
                stage=phase,
                path_count=len(paths),
                scan_required=scan_required,
            )
        self.sync_job.cancellation = cancellation
        if compare_only:
            self.sync_job.controls = JobControls(stop=True)
        else:
            self.sync_job.controls = (
                JobControls(pause=True, stop=True, continue_after_stop=True)
                if via_server and phase == "execute" and sending is None
                else self._local_sync_controls
            )
            dropped, self._stopped_sync = self._stopped_sync, None
            if dropped is not None and dropped.form not in {None, tool_form}:
                dropped.form.refresh()  # another sync took the place of the paused one
        self.sync_job.unit = (
            "tracks"
            if songs is not None
            or sending is not None
            or (tool_form is not None and phase == "execute")
            else "steps"
        )
        self.sync_job.begin(None)
        self.sync_job.thread = QThread(self._window)
        self.sync_job.worker = MaintenanceWorker(
            self.sync_job.progress.waits.observe()(action), accepts_progress=True
        )
        self.sync_job.worker.moveToThread(self.sync_job.thread)
        self.sync_job.worker.finished.connect(self._on_plex_sync_result)
        self.sync_job.worker.failed.connect(self._on_plex_sync_failed)
        self.sync_job.worker.progress.connect(self._on_plex_sync_progress)
        self.sync_job.worker.finished.connect(self.sync_job.thread.quit)
        self.sync_job.worker.failed.connect(self.sync_job.thread.quit)
        self.sync_job.worker.finished.connect(self.sync_job.worker.deleteLater)
        self.sync_job.worker.failed.connect(self.sync_job.worker.deleteLater)
        self.sync_job.thread.finished.connect(self._on_plex_sync_thread_finished)
        self.sync_job.thread.finished.connect(self.sync_job.thread.deleteLater)
        self._window.status_label.setText(
            msg.SYNC_DIALOG_COMPARING_FOLDER()
            if phase == "preview" and folder_mode
            else msg.SYNC_DIALOG_COMPARING_TRACKS()
            if phase == "preview"
            else msg.SYNC_DIALOG_STARTING()
        )
        self._window.progress_bar.setRange(0, 0)
        self._window.progress_bar.show()
        self._window.cancel_button.setText(msg.SYNC_DIALOG_CANCEL())
        self._window.cancel_button.setAccessibleName(msg.SYNC_DIALOG_CANCEL_NAME())
        self._window.cancel_button.setToolTip(msg.SYNC_DIALOG_CANCEL_TIP())
        self._window.cancel_button.setEnabled(True)
        self._window.library_actions_controller.update_library_actions()
        self._window.cancel_button.setEnabled(True)
        if tool_form is not None:
            tool_form.begin("plan" if self._tool_plan is not None else phase, songs)
        thread_lifetime.start_worker(self.sync_job.thread, self.sync_job.worker)

    @Slot(int, int, str)
    def _on_plex_sync_progress(self, completed: int, total: int, message: str) -> None:
        """Render verbose stage, throughput, and rolling time-remaining feedback."""
        from beatneat.application.job_progress import plex_detail
        from beatneat.ui.plex_sync_form import _plain_step
        from beatneat.ui.window_widgets import set_counted_progress

        form = self._tool_sync_form
        if form is not None:
            message = _plain_step(message)
            if form.phase == "execute" and form.table.rows.chosen:
                total = len(form.table.rows.chosen)
                completed = min(completed, total)
        set_counted_progress(self._window.progress_bar, max(0, completed), total, live=True)
        if total <= 0:
            self.sync_job.progress.set_total(None)
        detail = plex_detail(message, completed, total)
        self.sync_job.progress.report(detail)
        self.sync_job.advance(completed, total if total > 0 else None)
        say_progress(self._window.status_label, detail)
        self._window.status_label.setToolTip(message)
        if self._tool_sync_form is not None:
            part, self._tool_part = self._tool_part, None
            if part is not None:
                if len(part.cuts) == 1:
                    # The first part may have read Plex's whole list: that is not its pace.
                    self.sync_job.progress.rebase(completed)
                self._tool_sync_form.show_part(part)
            self._tool_sync_form.progress(message, completed, total)
            self._window.job_surface_controller.strip_jobs.refresh()

    @Slot(object)
    def _on_plex_sync_result(self, result: object) -> None:
        if isinstance(result, _ToolSyncComparison):
            self._tool_comparison = result
            result = result.result
        elif isinstance(result, _ToolSyncSent):
            self._tool_sent = result
            result = result.result
        if isinstance(result, dict):
            self._plex_sync_result = cast(dict[str, object], result)
        else:
            self._plex_sync_error = "Plex returned an invalid result."

    @Slot(str)
    def _on_plex_sync_failed(self, error_kind: str) -> None:
        if not self._checkpoint_closed and self._plex_sync_phase != "preview":
            self.sync_job.notify_failure(self._window)
        self._plex_sync_error = error_kind

    @Slot()
    def _on_plex_sync_thread_finished(self) -> None:
        if self._checkpoint_closed:
            self.sync_job.release()
            return
        close_after = self._window._close_after_scan
        phase = self._plex_sync_phase
        if phase == "execute":
            _drop_kept_plex_lists()
        automatic = self._plex_sync_automatic
        paths = self._plex_sync_paths
        roots = self._plex_sync_roots
        folder_mode = self._plex_sync_folder_mode
        scan_required = self._plex_sync_scan_required
        result = self._plex_sync_result
        error = self._plex_sync_error
        service = self._plex_sync_service
        tool_form, self._tool_sync_form = self._tool_sync_form, None
        comparison, self._tool_comparison = self._tool_comparison, None
        sent, self._tool_sent = self._tool_sent, None
        self._tool_part = None
        settings_signature = self._tool_settings_signature
        self._tool_settings_signature = None
        if (
            tool_form is not None
            and service is not None
            and settings_signature is not None
            and phase == "preview"
        ):
            self._note_connection(service, settings_signature)
        tool_ready = False
        plan, self._tool_plan = self._tool_plan, None
        self._plex_sync_service = None
        extras = self._plex_sync_extras
        self._plex_sync_extras = None
        automatic_paths = self._automatic_sync_paths
        self._automatic_sync_paths = ()
        paused_id = (
            result.get("desktop_paused_run_id")
            if phase == "execute" and result is not None
            else None
        )
        paused = isinstance(paused_id, str) and service is not None
        cancelled = self.sync_job.cancel_requested or (
            result is not None and result.get("cancelled") is True
        )
        compare_only = self._automatic_sync_paused and not automatic
        stopped = (
            not compare_only
            and not self.sync_job.cancel_requested
            and (
                paused
                or bool(
                    self.sync_job.cancellation is not None
                    and self.sync_job.cancellation.is_cancelled()
                )
            )
        )
        if isinstance(paused_id, str) and service is not None:
            service.paused_run_id, service.paused_folders = paused_id, folder_mode
            self.sync_job.state = "paused"
        # 0.9.9: a plan that ended early keeps nothing for Continue: the page still has the
        # comparison and its ticks.
        plan_ended = plan is not None and (stopped or cancelled or self._tool_plan_left)
        stopped = stopped and plan is None

        compared_parts = (
            _ToolSyncPreview(
                tool_form,
                service,
                (),
                roots,
                scan_required,
                "",
                comparison.review,
                settings_signature,
                parted=True,
            )
            if comparison is not None
            and comparison.parted
            and tool_form is not None
            and service is not None
            and settings_signature is not None
            else None
        )
        sent_from, self._sent_from = self._sent_from, None
        if stopped:
            self._stopped_sync = _PausedPlexSync(
                paths=paths,
                roots=roots,
                folder_mode=folder_mode,
                scan_required=scan_required,
                service=service if paused else None,
                form=tool_form,
                automatic=automatic,
                extras=extras,
                rest=compared_parts or sent_from,
                sending=sent.sending if sent is not None else None,
            )
        self.sync_job.release()
        if compare_only:
            self.sync_job.controls = self._local_sync_controls
            self.sync_job.state = "stopped"
        if paused:
            # Resume needs a new exact preview and confirmation. The held run remains on the
            # server until that fresh comparison is approved.
            self.sync_job.state = "stopped"
        self._plex_sync_phase = None
        self._plex_sync_result = None
        self._plex_sync_error = None
        self._plex_sync_automatic = False
        self._plex_sync_roots = ()
        self._plex_sync_folder_mode = False
        self._plex_sync_scan_required = True
        self.sync_job.cancellation = None
        self._window.progress_bar.hide()
        self._window.library_actions_controller.update_library_actions()
        self._window._configure_cancel_action(fingerprinting=False)
        self._window.cancel_button.setEnabled(False)
        selected = None if service is None else service.automatic_targets
        compared = paths if selected is None else selected.paths
        moved_again = set(self._pending_former_paths)
        newer = set(self._pending_automatic_plex_paths) | moved_again
        superseded = (
            automatic
            and not stopped
            and not cancelled
            and (
                bool(newer.intersection((*paths, *compared)))
                or (result is not None and result.get("history_carries_deferred") is True)
            )
        )
        if (
            extras is not None
            and extras.retry_window is not None
            and not (stopped or cancelled or superseded)
            and (phase == "execute" or error is not None or not compared)
        ):
            nightly_result = result if result is not None else {"status": "failed"}
            waiting = (
                set()
                if selected is None
                else {entry.path for entry in selected.waiting_for_projection}
            )
            attempted = tuple(path for path in paths if path not in waiting)
            self._settle_overnight_plex(extras.retry_window, attempted, compared, nightly_result)
        if (
            automatic
            and selected is not None
            and selected.waiting_for_projection
            and not (stopped or cancelled or superseded)
            and (phase == "execute" or error is not None or not compared)
        ):
            waiting_paths = tuple(entry.path for entry in selected.waiting_for_projection)
            requested = extras or _AutomaticExtras()
            self._report_automatic_problem(
                "Library still needs to finish recording a kept file before Plex can check it.",
                waiting_paths,
                scan_required,
                extras=replace(
                    requested,
                    pending_discovery=tuple(
                        path for path in requested.pending_discovery if path in waiting_paths
                    ),
                    former_paths=tuple(
                        entry.source
                        for entry in selected.waiting_for_projection
                        if entry.source in requested.former_paths
                    ),
                    projections=selected.waiting_for_projection,
                ),
            )
        if plan is not None and plan_ended:
            left = self._tool_plan_left
            self._window.status_label.setText(
                msg.TOOL_PAGE_PLAN_LEFT() if left else msg.TOOL_PAGE_PLAN_CANCELLED()
            )
            plan.shown.form.keep_comparison(self._window.status_label.text())
            tool_ready = True
        elif (
            compared_parts is not None
            and comparison is not None
            and self._finish_parts(
                compared_parts,
                failure=comparison.failure,
                paused=stopped,
                look_only=compare_only,
            )
        ):
            tool_ready = True
        elif paused:
            self._window.status_label.setText(
                f"{msg.HOME_RUNNING_SERVER()} · {msg.SYNC_DIALOG_PAUSED_SERVER()}"
            )
            self._window.history_controller.reload_all_history()
        elif stopped:
            self._window.status_label.setText(msg.SYNC_DIALOG_PAUSED())
            if phase == "execute":
                self._window.history_controller.reload_all_history()
        elif superseded:
            # Compare the latest receipts together. Keep tracks from the old batch that did
            # not move again, and preserve the old watermark if no later write supplied one.
            awaiting = (
                ()
                if selected is None
                else tuple(entry.path for entry in selected.waiting_for_projection)
            )
            remaining = tuple(path for path in (*compared, *awaiting) if path not in moved_again)
            if remaining:
                self._requeue_automatic(
                    remaining,
                    scan_required,
                    () if extras is None else extras.former_paths,
                    () if selected is None else selected.pending_discovery,
                    () if extras is None else extras.projections,
                    None if extras is None else extras.apply_ids,
                )
            if self._pending_watermark is None and extras is not None:
                self._pending_watermark = extras.watermark
            self._window.status_label.setText("Plex will check the latest saved changes.")
            if phase == "execute":
                self._window.history_controller.reload_all_history()
        elif error is not None or result is None:
            self._window.status_label.setText(msg.SYNC_DIALOG_FAILED())
            reason = plex_failure_reason(phase, error or "invalid result")
            if automatic:
                self._report_automatic_problem(
                    reason,
                    compared,
                    scan_required,
                    diagnostic=error or "invalid result",
                    extras=extras,
                )
            elif tool_form is not None:
                self._window.status_label.setText(
                    (
                        self.connection_problem()
                        if phase == "preview" and not tool_form.part_sent
                        else ""
                    )
                    or (
                        _failure_notice(reason)
                        if plan is not None
                        else _page_failure(
                            phase or "",
                            reason,
                            error or "",
                            tool_form.part_sent,
                            service.ended if service is not None else "",
                        )
                    )
                )
                if plan is not None:
                    plan.shown.form.keep_comparison(
                        msg.TOOL_PAGE_PLAN_FAILED(detail=_failure_notice(reason)),
                        "danger",
                        safe_status_error(error) if error else "",
                    )
                    tool_ready = True
            elif _CHECK_CHANGED_MARKER in (error or ""):
                # 0.8.20: refused before any request reached Plex; say so.
                self._window._show_operation_warning(
                    msg.SYNC_DIALOG_NOT_UPDATED(),
                    f"{_failure_notice(reason)} {msg.SYNC_DIALOG_AGAIN()}\n\n"
                    + msg.SYNC_DIALOG_DIAGNOSTIC(detail=str(error)),
                )
            else:
                self._window._show_operation_warning(
                    msg.SYNC_DIALOG_FAILURE_TITLE(),
                    msg.SYNC_DIALOG_FAILURE_DETAIL()
                    + " "
                    + msg.SYNC_DIALOG_DIAGNOSTIC(detail=error or "invalid result"),
                )
        elif result.get("cancelled") is True:
            scan_value = result.get("targeted_scan_count", 0)
            refresh_value = result.get("item_refresh_count", 0)
            scans = (
                scan_value
                if isinstance(scan_value, int) and not isinstance(scan_value, bool)
                else 0
            )
            refreshes = (
                refresh_value
                if isinstance(refresh_value, int) and not isinstance(refresh_value, bool)
                else 0
            )
            if phase == "preview":
                self._window.status_label.setText(msg.SYNC_DIALOG_COMPARE_CANCELLED())
                detail = (
                    "The read-only comparison stopped and Plex received no scan or refresh request."
                )
            else:
                self._window.status_label.setText(
                    cancelled_text(
                        result,
                        msg.PLEX_SYNC_UPDATE_STOPPED()
                        if sent is not None and sent.sending.failure is not None
                        else "",
                    )
                    if "sent_paths" in result  # 0.9.10: what became of each track
                    else msg.PLEX_SYNC_LINE_SENT(
                        counts=", ".join(
                            (
                                msg.PLEX_SYNC_COUNT_SCANS(n=scans),
                                msg.PLEX_SYNC_COUNT_ARTWORK(n=refreshes),
                            )
                        )
                    )
                )
                detail = (
                    "No further requests were sent. Plex may still process "
                    f"{plural(scans, 'scan')} and {plural(refreshes, 'refresh', 'refreshes')} "
                    "accepted before cancellation."
                )
                self._window.history_controller.reload_all_history()
            if automatic:
                self._window.show_startup_notice(
                    "Plex synchronization cancelled",
                    detail,
                    warning=True,
                )
        elif automatic and result.get("automatic_paths_skipped") is True:
            self._window.status_label.setText(
                "Plex is waiting for Library to record the kept file."
                if selected is not None and selected.waiting_for_projection
                else "Plex update ended"
            )
            if selected is not None:
                self._show_automatic_skips(selected)
        elif phase == "preview":
            preview_scope = result.get("preview")
            confirmation = result.get("confirmation_id")
            if not isinstance(preview_scope, dict) or not isinstance(confirmation, str):
                self._window.status_label.setText(msg.SYNC_DIALOG_INVALID())
                if automatic:
                    self._report_automatic_problem(
                        "the comparison with Plex returned no usable result, so nothing was "
                        "sent to Plex.",
                        automatic_paths or paths,
                        scan_required,
                        extras=extras,
                    )
            elif (
                tool_form is not None
                and service is not None
                and comparison is not None
                and settings_signature is not None
            ):
                found = _ToolSyncPreview(
                    tool_form,
                    service,
                    paths,
                    roots,
                    scan_required,
                    confirmation,
                    comparison.review,
                    settings_signature,
                    question=comparison.question,
                )
                tool_ready = True
                if plan is not None and comparison.again is not None:
                    self._finish_tool_plan(
                        plan, found, comparison.again, compare_only or close_after
                    )
                elif compare_only:
                    tool_form.show_comparison(comparison.review, look_only=True)
                    self._window.status_label.setText(msg.TOOL_SYNC_COMPARISON_READY())
                else:
                    self._tool_preview = found
                    tool_form.show_comparison(comparison.review)
                    self._window.status_label.setText(msg.TOOL_SYNC_REVIEW_READY())
            elif automatic:
                self.start_plex_sync_worker(
                    "execute",
                    paths,
                    confirmation,
                    automatic=True,
                    scan_required=scan_required,
                    service=service,
                    extras=extras,
                )
            else:
                self._window.status_label.setText(msg.SYNC_DIALOG_NO_PREVIEW())
        elif (
            sent is not None
            and sent.sending.done
            and not result.get("sent_paths")
            and not result.get("part_sent_paths")
            and (
                sent.sending.chosen.issubset(sent.sending.left)
                or (result.get("matched_before_send") and result.keys() == {"matched_before_send"})
            )
        ):
            self._window.status_label.setText(
                f"{msg.PLEX_SYNC_LEFT_NOTHING()} {msg.PLEX_SYNC_COMPARE_AGAIN()}."
                if sent.sending.left
                else msg.PLEX_SYNC_MATCHES(n=len(sent.sending.chosen))
            )
        else:
            scan_value = result.get("targeted_scan_count", 0)
            refresh_value = result.get("item_refresh_count", 0)
            update_value = result.get("metadata_update_count", 0)
            fallback_value = result.get("library_scan_fallback_count", 0)
            attention_value = result.get("attention_count", result.get("failed_count", 0))
            failed_value = result.get("failed_count", 0)
            scans = (
                scan_value
                if isinstance(scan_value, int) and not isinstance(scan_value, bool)
                else 0
            )
            refreshes = (
                refresh_value
                if isinstance(refresh_value, int) and not isinstance(refresh_value, bool)
                else 0
            )
            updates = (
                update_value
                if isinstance(update_value, int) and not isinstance(update_value, bool)
                else 0
            )
            fallbacks = (
                fallback_value
                if isinstance(fallback_value, int) and not isinstance(fallback_value, bool)
                else 0
            )
            attention = (
                attention_value
                if isinstance(attention_value, int) and not isinstance(attention_value, bool)
                else 0
            )
            failed = (
                failed_value
                if isinstance(failed_value, int) and not isinstance(failed_value, bool)
                else 0
            )
            # 0.9.7: each file that still needs you, in its sync's own words; an artist
            # difference whose Plex artist was kept needs nothing.
            notes = (
                followup_notes(result, compared, self._kept_artists, self._attention_notes)
                if automatic
                else {}
            )
            still = len(notes) if automatic else attention
            unverified = False
            if tool_form is not None:
                back = read_back(result, tool_form.review)
                chosen = {
                    tool_form.table.rows.review.tracks[t].path for t in tool_form.table.rows.chosen
                }
                updates = len(chosen & back.matched)
                total = result.get("track_count")
                rows = cast(Sequence[Mapping[str, str]], result.get("sync_rows", ()))
                unverified = (
                    not back.checked
                    or not chosen.issubset(back.checked)
                    or bool(back.open)
                    or (isinstance(total, int) and total > len(back.checked))
                    or any(row["state"] != "verified" for row in rows)
                )
            if automatic:
                self._settle_failed_automatic(compared, notes)
                if self._failed_automatic is None:
                    self._window.banners.area.remove(AUTOMATIC_SYNC_BANNER_KEY)
                elif not notes:
                    self._show_failed_banner()
                diagnostic_event(
                    "plex_automatic_sync",
                    stage="finished",
                    path_count=len(automatic_paths or paths),
                    updates=updates,
                    attention=attention,
                    failed=failed,
                    needs_you=len(notes),
                )
            self._window.status_label.setText(
                (
                    f"{msg.HOME_RUNNING_SERVER()} · "
                    if self._window.writer_lease_controller.tool_server_connected()
                    and not automatic
                    else ""
                )
                + (
                    # 0.9.7: never "verified" while a file still needs you.
                    counts_line(updates, scans, refreshes, fallbacks, still=still, failed=failed)
                    if still or failed
                    # 0.9.9: nor while a track could not be read back.
                    else msg.PLEX_SYNC_FINISHED_PART(n=len(unread))
                    if (unread := not_read_back(result))
                    else msg.PLEX_SYNC_INCOMPLETE()
                    if unverified
                    # 0.9.8: only while nothing needs you and nothing failed, so it no longer
                    # says that 0 tracks need attention and 0 requests failed.
                    else counts_line(updates, scans, refreshes, fallbacks)
                )
                # 0.9.9: what the update's folders left out.
                + (f" · {beside}" if (beside := folder_gaps_text(result)) else "")
            )
            if automatic and selected is not None:
                self._show_automatic_skips(selected)
            # 0.7.43: synchronized tracks whose mixed-album folder lends its folder art to every
            # album in it (Library > Folder Artwork quarantines it).
            folder_art_notice = _folder_art_notice(result.get("folder_art_attention"))
            if folder_art_notice:
                self._window.status_label.setText(
                    f"{self._window.status_label.text()} · {folder_art_notice}"
                )
            # 0.8.37 (part LA): the scans of the folders moved files left.
            former = result.get("former_folder_rescan")
            if isinstance(former, dict):
                former_scans = int(former.get("scan_count") or 0)
                diagnostic_event(
                    "plex_former_folder_rescan",
                    status=str(former.get("status")),
                    path_count=int(former.get("path_count") or 0),
                    scan_count=former_scans,
                )
                if former_scans:
                    self._window.status_label.setText(
                        f"{self._window.status_label.text()} · "
                        + msg.PLEX_SYNC_COUNT_FORMER(n=former_scans)
                    )
            if automatic and notes:
                retry = tuple(path for path in compared if path in notes)
                missing_paths = {path for path, note in notes.items() if note.kind == NOT_IN_PLEX}
                self._report_automatic_problem(
                    "Plex still has changes that need attention.",
                    retry,
                    scan_required,
                    notes=notes,
                    extras=(
                        replace(
                            extras or _AutomaticExtras(),
                            pending_discovery=tuple(
                                path
                                for path in (
                                    selected.pending_discovery
                                    if selected
                                    else extras.pending_discovery
                                    if extras
                                    else ()
                                )
                                if path in retry
                            ),
                            catalog_pending=tuple(path for path in retry if path in missing_paths),
                            check_catalog=False,
                        )
                    ),
                )
            elif failed or (attention and not automatic):
                # 0.9.7: an automatic sync's files that still need you have the banner above;
                # its kept Plex artists need nothing, so only failed requests are told here.
                failure_items = result.get("failed_items", [])
                attention_items = [] if automatic else result.get("attention_items", [])
                detail_items = [
                    *(failure_items if isinstance(failure_items, list) else []),
                    *(attention_items if isinstance(attention_items, list) else []),
                ]
                messages = [
                    str(item.get("message", ""))
                    for item in detail_items[:5]
                    if isinstance(item, dict) and item.get("message")
                ]
                failure_details = (
                    "\n\n" + "\n".join(f"• {message}" for message in messages) if messages else ""
                )
                differs = still if automatic else attention
                self._window.show_startup_notice(
                    msg.SYNC_DIALOG_ATTENTION(),
                    " ".join(
                        (
                            msg.PLEX_SYNC_SENT_UPDATES(n=updates),
                            *((msg.PLEX_SYNC_STILL_DIFFERS(n=differs),) if differs else ()),
                            *((msg.PLEX_SYNC_DONE_FAILED(n=failed),) if failed else ()),
                            msg.PLEX_SYNC_KEEPS_STEPS(),
                        )
                    )
                    + failure_details,
                    warning=True,
                )
            self._window.history_controller.reload_all_history()
            if not (
                cancelled
                or failed
                or (still if automatic else attention)
                or close_after
                or unverified
            ):
                self._window.shell.offer_duplicate_plex_refresh("Plex Sync verified")
        if tool_form is not None and sent is not None:
            tool_form.leave_out(sent.sending.left)
        if tool_form is not None and not tool_ready:
            unfinished = not stopped and (error is not None or result is None)
            if cancelled and not stopped:
                # The person ended it: that is no failure. 0.9.9: an update that a Pause left
                # part-way has sent something, also when only its new comparison is cancelled.
                if phase != "execute" and not tool_form.part_sent:
                    self._window.status_label.setText(msg.PLEX_SYNC_CANCELLED())
                elif not (
                    phase == "execute"
                    and result is not None
                    and result.get("cancelled") is True
                    and (
                        result.get("targeted_scan_count")
                        or result.get("item_refresh_count")
                        or "sent_paths" in result  # said for each track
                    )
                ):
                    # The scans and refreshes that Plex took are counted; its tags are not, so
                    # without any "0 already sent" would not be true.
                    self._window.status_label.setText(msg.PLEX_SYNC_CANCELLED_SENT())
            failed_run = unfinished and not cancelled
            if (
                phase == "execute"
                and not stopped
                and result is not None
                and result.get("cancelled") is True
                and "sent_paths" in result
            ):
                tool_form.show_stopped(
                    result,
                    self._window.status_label.text(),
                    failure=(
                        safe_status_error(str(sent.sending.failure))
                        if sent is not None and sent.sending.failure is not None
                        else ""
                    ),
                )
                tool_ready = True
        if tool_form is not None and not tool_ready:
            done = (
                phase == "execute"
                and not (cancelled or stopped or unfinished)
                and result is not None
                and result.get("cancelled") is not True
            )
            tool_form.show_result(
                self._window.status_label.text(),
                verified=done,
                ending=(
                    "paused" if stopped else "failed" if failed_run else "done" if done else ""
                ),
                result=result if done or stopped else None,
                detail=safe_status_error(error) if failed_run and error else "",
            )
        if automatic:
            self._save_automatic_checkpoint()
        if close_after and self.sync_job.thread is None:
            self._window._close_after_scan = False
            self._window.close()
        elif (
            self.sync_job.thread is None
            and self._window.review_apply_controller._queued_review_applies
        ):
            # 0.8.20: an Apply queued while the sync ran starts now (it used to
            # wait for the next write); the pending automatic sync follows it.
            QTimer.singleShot(
                0, self._window.review_apply_controller.start_next_queued_review_apply
            )
        elif self._pending_automatic_plex_paths or self._field_undos:
            self._automatic_timer.start(0)

    def _finish_tool_plan(
        self, plan: _ToolPlan, planned: _ToolSyncPreview, again: Recheck, unavailable: bool
    ) -> None:
        """What is ticked was compared once more: confirm and send what that found.

        Nothing is sent that the page did not show: tracks that changed since are left out, and
        the rest is compared once more, because a confirmation is bound to its exact tracks."""

        form = plan.shown.form
        unlisted = again.unlisted
        if unavailable:  # an automatic update was paused meanwhile, or the window closes
            form.keep_comparison(msg.TOOL_PAGE_PLAN_CANCELLED())
            return
        silent = again.unread
        plan = replace(
            plan,
            chosen=plan.chosen - again.changed - silent,
            left_out={**plan.left_out, **again.left},
            # A joined album is only compared along: what changes in it was not asked for.
            unlisted=plan.unlisted + (unlisted if plan.whole else 0),
        )
        differs = bool(again.changed or silent or unlisted)
        if differs and plan.retries >= RECHECK_RETRIES:
            held = dict.fromkeys(plan.chosen - again.matched, Left.UNCONFIRMED)
            plan = replace(plan, chosen=again.matched, left_out={**plan.left_out, **held})
            if again.matched:
                form.table.rows.leave_out(again.matched, msg.PLEX_SYNC_MATCHING())
        form.leave_out(plan.left_out)
        if not plan.chosen - again.matched and (plan.chosen or differs):
            self._nothing_to_send(plan, planned, again)
        elif differs:
            self._compare_ticked(
                replace(
                    plan,
                    whole=False,
                    with_joined=plan.whole or not unlisted,
                    retries=plan.retries + 1,
                )
            )
        else:
            form.keep_comparison("")
            self._window.status_label.setText(msg.TOOL_SYNC_REVIEW_READY())
            if planned.question is None:
                self._confirm_and_sync(plan, planned)
                return

            # Finish releasing the worker's large result and let the page paint before
            # opening the question. Discard it if the person changed the selection.
            ticks = frozenset(form.table.rows.off)

            def ask() -> None:
                if (
                    self._tool_preview is plan.shown
                    and not self.sync_job.active()
                    and form.isVisible()
                    and ticks == form.table.rows.off
                ):
                    self._confirm_and_sync(plan, planned)

            QTimer.singleShot(0, form, ask)

    def _nothing_to_send(self, plan: _ToolPlan, planned: _ToolSyncPreview, again: Recheck) -> None:
        """The ticked tracks match by now, or all of them changed: say so, and keep the rest."""

        shown, form = plan.shown, plan.shown.form
        if plan.whole:  # the new comparison covers all that the page shows
            self._tool_preview = planned
            if again.changed or again.unlisted or (again.unread and planned.review.changing):
                form.show_new_list(planned.review)
            else:
                form.show_comparison(planned.review)
        elif plan.left_out:
            reasons = left_out_text(shown.review, plan.left_out)
            form.keep_comparison(f"{msg.PLEX_SYNC_LEFT_NOTHING()} {reasons}")
        elif (rest := shown.review.without(again.matched)).changing:
            self._tool_preview = replace(shown, review=rest)
            form.keep_rest(rest, msg.PLEX_SYNC_ALREADY(n=len(again.matched)))
        else:
            self.clear_tool_preview(form)
            form.show_result(found_text(rest))
        self._window.status_label.setText(msg.TOOL_SYNC_COMPARISON_READY())

    def _settle_overnight_plex(
        self,
        night: date,
        paths: tuple[Path, ...],
        compared: tuple[Path, ...],
        result: Mapping[str, object],
    ) -> None:
        self._nightly_checked = night
        failed = {
            library_key(path): reason
            for path, reason in followup_failures(result, compared, self._kept_artists).items()
        }
        self._nightly_retries = settle_nightly_retries(
            self._nightly_retries,
            night,
            paths,
            {path: failed[library_key(path)] for path in paths if library_key(path) in failed},
        )
        for entry in self._nightly_retries:
            if entry.attempts >= MAX_NIGHTLY_ATTEMPTS and entry.window == night:
                self._window._record_workflow_activity(
                    operation_kind="plex_sync",
                    event_type="FAILED",
                    source_path=entry.path,
                    # 0.9.7: the whole reason (the stored one is shortened).
                    message="Plex needs you after three overnight checks. "
                    + failed.get(library_key(entry.path), entry.reason),
                )

    def note_write_starting(self) -> None:
        """A desktop write that may rename files starts (0.8.37, part LA): read the
        Plex library's highest track rating key beside it, for the automatic sync that follows
        (``new_items_after``). Only with Plex synchronized automatically and fully set up, never
        in Safe Mode; a watermark already read for pending writes is kept (the oldest covers
        every later write)."""

        settings = self._window._user_settings
        if (
            self._pending_watermark is not None
            or getattr(self._window, "_safe_mode", False)
            or not settings.plex_enabled
            or settings.plex_sync_mode != "automatic"
            or automatic_setup_gap(settings) is not None
        ):
            return
        self._pending_watermark = TrackWatermark(track_watermark_reader(settings))

    @property
    def pending_automatic_count(self) -> int:
        return len(self._pending_automatic_plex_paths)

    def queue_field_undo(self, pairs: tuple[tuple[Path, Path], ...]) -> None:
        """Never turn a failed or interrupted Undo into an ordinary automatic sync."""
        self._field_undos.append(pairs)
        self._automatic_timer.start(0)

    def _start_field_undo(self) -> None:
        pairs = self._field_undos.pop(0)
        factory = self._window._create_ui_automation_service
        job = self.sync_job
        job.begin(None)
        self._field_result = None

        def restore(_progress: Any) -> object:
            service = factory()
            try:
                if (
                    not service.derived_writes_allowed()
                    or service._settings().plex_sync_mode != "automatic"
                ):
                    return {"unknown": True}
                return service.undo_plex_file_fields(pairs)
            finally:
                service.close()

        thread = QThread(self._window)
        worker = MaintenanceWorker(restore, accepts_progress=True)
        worker.moveToThread(thread)
        worker.finished.connect(self._fields_back)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(self._fields_finished)
        thread.finished.connect(thread.deleteLater)
        job.thread, job.worker = thread, worker
        thread_lifetime.start_worker(thread, worker)

    @Slot(object)
    def _fields_back(self, result: object) -> None:
        self._field_result = result

    @Slot()
    def _fields_finished(self) -> None:
        from beatneat.ui.plex_undo import field_result

        self.sync_job.release()
        if self._checkpoint_closed:
            return
        result = self._field_result
        note = (
            field_result(result) if isinstance(result, dict) else msg.PLEX_TOOLS_AGAIN_UNFINISHED()
        )
        self._window.status_label.setText(note)
        if not isinstance(result, dict) or result.get("status") != "undone":
            self._window.shell.announce(msg.ACTIVITY_SYNC_NAME(), note)
        self._automatic_timer.start(0)

    def queue_automatic_plex_sync(
        self,
        paths: tuple[Path, ...],
        *,
        scan_required: bool = False,
        former_paths: tuple[Path, ...] = (),
        pending_discovery: tuple[Path, ...] = (),
        projections: tuple[PlexAwaitingProjection, ...] = (),
        apply_ids: Mapping[Path, str] | None = None,
    ) -> None:
        """Queue the automatic sync of files a desktop write changed (``plex_sync_mode``
        automatic) and start it once no media write runs.

        Plex off or a manual sync mode: nothing (the user's choice). Plex set up only in part:
        the "Plex wasn't updated" banner says what is missing. ``former_paths`` (0.8.37): the
        moved files' former paths, whose folders Plex scans after the sync.
        """

        settings = self._window._user_settings
        if not paths or not settings.plex_enabled or settings.plex_sync_mode != "automatic":
            return
        gap = automatic_setup_gap(settings)
        if gap is not None:
            self._report_automatic_problem(
                gap,
                paths,
                scan_required,
                setup=True,
                extras=_AutomaticExtras(
                    former_paths=former_paths,
                    pending_discovery=pending_discovery,
                    projections=projections,
                ),
            )
            return
        self._requeue_automatic(
            paths, scan_required, former_paths, pending_discovery, projections, apply_ids
        )
        self._save_automatic_checkpoint()
        diagnostic_event(
            "plex_automatic_sync",
            stage="queued",
            path_count=len(paths),
            scan_required=scan_required,
        )
        self._automatic_timer.start(0)

    def _requeue_automatic(
        self,
        paths: tuple[Path, ...],
        scan_required: bool,
        former_paths: tuple[Path, ...] = (),
        pending_discovery: tuple[Path, ...] = (),
        projections: tuple[PlexAwaitingProjection, ...] = (),
        apply_ids: Mapping[Path, str] | None = None,
    ) -> None:
        self._pending_automatic_plex_paths = tuple(
            dict.fromkeys((*self._pending_automatic_plex_paths, *paths))
        )[:MAX_PENDING_PATHS]
        # A new write replaces the queued request for that path, including its owner.
        pending = set(self._pending_automatic_plex_paths)
        for path in paths:
            if path in pending and apply_ids and path in apply_ids:
                self._pending_apply_ids[path] = apply_ids[path]
            else:
                self._pending_apply_ids.pop(path, None)
        self._pending_former_paths = tuple(
            dict.fromkeys((*self._pending_former_paths, *former_paths))
        )[:MAX_PENDING_PATHS]
        self._pending_discovery_paths = tuple(
            dict.fromkeys((*self._pending_discovery_paths, *pending_discovery))
        )[:MAX_PENDING_PATHS]
        self._pending_automatic_plex_scan_required = (
            self._pending_automatic_plex_scan_required or scan_required
        )
        self._pending_plex_projections = tuple(
            {
                entry.path: entry for entry in (*self._pending_plex_projections, *projections)
            }.values()
        )[:MAX_PENDING_PATHS]

    @property
    def automatic_followup_running(self) -> bool:
        return self._plex_sync_automatic and self.sync_job.thread is not None

    def automatic_sync_waits(self) -> bool:
        """Whether a pending automatic sync waits: a media write (or a queued Apply, or the
        cover a metadata Apply carries) is still to finish, and its end adds its files."""

        window = self._window
        return bool(
            any(window.job_thread(key) is not None for key in AUTOMATIC_SYNC_WAITS_FOR)
            or window.review_apply_controller._queued_review_applies
            or window.review_apply_controller.has_queued_review_actions()
            or window._pending_bundled_artwork_source is not None
        )

    @Slot()
    def start_pending_automatic_plex_sync(self) -> None:
        """Start the pending automatic sync now, or look again shortly while a media write runs
        (a running sync's end starts it)."""

        if self._window._close_committed:
            return
        paths = self._pending_automatic_plex_paths
        if self._window._user_settings.plex_sync_mode == "prepare":
            return
        if (
            self._checkpoint_closed
            or self._window.database_writer_state != "ready"
            or self._window._safe_mode
            or not (paths or self._field_undos)
            or self.sync_job.thread is not None
            or self._stopped_sync is not None
        ):
            return
        if (
            self.automatic_sync_waits()
            or self._checkpoint_reader is not None
            or self._checkpoint_writes
        ):
            self._automatic_timer.start(AUTOMATIC_RETRY_MS)
            return
        if self._field_undos:
            self._start_field_undo()
            return
        scan_required = self._pending_automatic_plex_scan_required
        extras = _AutomaticExtras(
            watermark=self._pending_watermark,
            former_paths=self._pending_former_paths,
            pending_discovery=self._pending_discovery_paths,
            projections=self._pending_plex_projections,
            apply_ids=self._pending_apply_ids,
        )
        self._pending_apply_ids = {}
        self._pending_automatic_plex_paths = ()
        self._pending_automatic_plex_scan_required = False
        self._pending_watermark = None
        self._pending_former_paths = ()
        self._pending_discovery_paths = ()
        self._pending_plex_projections = ()
        try:
            self.start_plex_sync_worker(
                "preview",
                paths,
                automatic=True,
                scan_required=scan_required,
                extras=extras,
            )
        except Exception as exc:  # never silent: a sync that cannot start says so
            self._report_automatic_problem(
                "the sync could not start.",
                paths,
                scan_required,
                diagnostic=safe_status_error(str(exc) or type(exc).__name__),
                extras=extras,
            )

    def _show_automatic_skips(self, targets: AutomaticTargets) -> None:
        count = targets.skipped
        if not count:
            return
        skipped = (
            "1 queued path was skipped" if count == 1 else f"{count:,} queued paths were skipped"
        )
        if targets.outside_mapping == count:
            reason = "outside the configured Plex mapping"
        elif targets.outside_mapping:
            reason = "outside the Plex mapping or unavailable in Library"
        else:
            reason = "no longer available in Library"
        self._window.status_label.setText(
            f"{self._window.status_label.text()} · {skipped} · {reason}"
        )
        diagnostic_event("plex_automatic_sync", stage="paths_skipped", path_count=count)

    def _report_automatic_problem(
        self,
        reason: str,
        paths: tuple[Path, ...],
        scan_required: bool,
        *,
        setup: bool = False,
        diagnostic: str = "",
        extras: _AutomaticExtras | None = None,
        notes: Mapping[Path, AttentionNote] | None = None,
    ) -> None:
        """The "Plex wasn't updated" banner, with Synchronize now (and Open Plex settings when
        the setup is incomplete), and the diagnostic log's line.

        0.9.7: ``notes`` (a sync's files that still need you): one Activity row per file with
        its own reason, and the banner says the reason and offers what can work
        (``_show_attention_banner``)."""

        earlier = self._failed_automatic
        scope = extras or _AutomaticExtras()
        if earlier is not None:
            paths = tuple(dict.fromkeys((*earlier.paths, *paths)))[:MAX_PENDING_PATHS]
            scan_required = earlier.scan_required or scan_required
            scope = _AutomaticExtras(
                watermark=earlier.extras.watermark or scope.watermark,
                former_paths=tuple(
                    dict.fromkeys((*earlier.extras.former_paths, *scope.former_paths))
                )[:MAX_PENDING_PATHS],
                pending_discovery=tuple(
                    dict.fromkeys((*earlier.extras.pending_discovery, *scope.pending_discovery))
                )[:MAX_PENDING_PATHS],
                catalog_pending=tuple(
                    dict.fromkeys((*earlier.extras.catalog_pending, *scope.catalog_pending))
                )[:MAX_PENDING_PATHS],
                projections=tuple(
                    {
                        entry.path: entry
                        for entry in (*earlier.extras.projections, *scope.projections)
                    }.values()
                )[:MAX_PENDING_PATHS],
            )
        self._failed_automatic = _FailedAutomaticSync(paths, scan_required, scope)
        if notes:
            self._attention_notes.update(notes)
            self._notes_dirty = True
        self._save_automatic_checkpoint()
        count = len(paths)
        if notes:
            self._record_attention_activity(notes)
            self._show_failed_banner()
            diagnostic_event(
                "plex_automatic_sync",
                stage="needs_you",
                path_count=count,
                kinds=",".join(sorted({note.kind for note in notes.values()})),
            )
            return
        message = f"Automatic Plex update needs attention for {plural(count, 'file')}. {reason}"
        if diagnostic:
            message += f" {safe_status_error(diagnostic)}"
        self._window._record_workflow_activity(
            operation_kind="plex_sync",
            event_type="FAILED",
            source_path=paths[0] if count == 1 else f"{count:,} Plex library tracks",
            message=message,
        )
        self._show_automatic_problem(
            reason,
            count,
            setup=setup,
            diagnostic=diagnostic,
            catalog_pending=len(scope.catalog_pending),
        )
        diagnostic_event(
            "plex_automatic_sync",
            stage="not_updated",
            reason=reason,
            detail=safe_status_error(diagnostic) if diagnostic else "",
            path_count=count,
        )

    def _record_attention_activity(self, notes: Mapping[Path, AttentionNote]) -> None:
        """One Activity row per file that still needs you, with its own reason (0.9.7); past
        ``ATTENTION_ACTIVITY_ROWS`` one more row counts the rest."""

        items = list(notes.values())
        shown, rest = items[:ATTENTION_ACTIVITY_ROWS], items[ATTENTION_ACTIVITY_ROWS:]
        for index, note in enumerate(shown):
            self._window._record_workflow_activity(
                operation_kind="plex_sync",
                event_type="FAILED",
                source_path=note.path,
                message=note.message,
                refresh_views=not rest and index == len(shown) - 1,
            )
        if rest:
            self._window._record_workflow_activity(
                operation_kind="plex_sync",
                event_type="FAILED",
                source_path=f"{len(rest):,} Plex library tracks",
                message=(
                    f"{plural(len(rest), 'more file')} still "
                    f"{'needs' if len(rest) == 1 else 'need'} you in Plex, such as "
                    f"{rest[0].path.name}: {rest[0].message}"
                ),
            )

    def _settle_failed_automatic(
        self, compared: tuple[Path, ...], notes: Mapping[Path, AttentionNote]
    ) -> None:
        """After an automatic sync: the compared files that no longer need you leave the failed
        follow-up and their notes go (0.9.7: a fixed tag, a match fixed in Plex, a kept artist
        no longer bring the banner back)."""

        passed = [path for path in compared if path not in notes]
        if not passed:
            return
        done = {self._key(path) for path in passed}
        failed = self._failed_automatic
        if failed is None or done.isdisjoint(self._failed_keys(failed)):
            # None of them waited in the follow-up (the usual automatic sync): only the notes a
            # retry kept for them go.
            gone = [path for path in passed if path in self._attention_notes]
            for path in gone:
                del self._attention_notes[path]
            self._notes_dirty = self._notes_dirty or bool(gone)
            return
        key = self._key
        kept = {path: note for path, note in self._attention_notes.items() if key(path) not in done}
        if len(kept) != len(self._attention_notes):
            self._attention_notes = kept
            self._notes_dirty = True
        remaining = tuple(path for path in failed.paths if key(path) not in done)
        if len(remaining) != len(failed.paths):
            self._failed_automatic = failed.keeping(remaining)

    def _failed_keys(self, failed: _FailedAutomaticSync) -> frozenset[str]:
        """The library identities of the failed files, worked out again only when they
        change."""

        if self._failed_keys_of is not failed.paths:
            known = self._path_keys.get
            self._failed_keys_set = frozenset(
                known(path) or self._key(path) for path in failed.paths
            )
            self._failed_keys_of = failed.paths
        return self._failed_keys_set

    def _key(self, path: Path) -> str:
        """``library_key`` of a follow-up path, worked out once per path (a sync can leave
        many thousands of failed files, and settles them on the GUI thread)."""

        found = self._path_keys.get(path)
        if found is None:
            if len(self._path_keys) >= 2 * MAX_PENDING_PATHS:
                self._path_keys.clear()
            found = self._path_keys[path] = library_key(path)
        return found

    def _show_failed_banner(self) -> None:
        """The banner for what the failed follow-up still holds (or none)."""

        failed = self._failed_automatic
        if failed is None:
            self._window.banners.area.remove(AUTOMATIC_SYNC_BANNER_KEY)
            return
        if not self._show_attention_banner():
            self._show_automatic_problem(
                "they still need Plex to finish the earlier update.",
                len(failed.paths),
                catalog_pending=len(failed.extras.catalog_pending),
            )

    def _retryable(self, path: Path) -> bool:
        """Whether comparing a failed file with Plex again can change anything (0.9.7): a file
        without a note, or one whose note offers Synchronize now or Check now."""

        note = self._attention_notes.get(path)
        return note is None or bool(_RETRY_STEPS.intersection(note.steps))

    def _show_attention_banner(self) -> bool:
        """0.9.7: "Plex wasn't updated" with the first file's own reason, and only the actions
        that can work for it: Open in Review and Keep Plex's artist for an artist difference
        Plex keeps, Check now for a file Plex has not found, Synchronize now when comparing
        again can pass. False when no failed file has a note."""

        failed = self._failed_automatic
        if failed is None:
            return False
        # A file only a person can settle first (Review or Keep), then the rest (stops at the
        # first such file: a follow-up can hold many thousands).
        first: AttentionNote | None = None
        for failed_path in failed.paths:
            note = self._attention_notes.get(failed_path)
            if note is None:
                continue
            if not _RETRY_STEPS.intersection(note.steps):
                first = note
                break
            first = first or note
        if first is None:
            return False
        count = len(failed.paths)
        text = (
            first.message if count == 1 else f"{msg.SYNC_DIALOG_SEVERAL(n=count)} {first.message}"
        )
        if first.kind == NOT_IN_PLEX:
            text += _unfound_sentence(
                self._window._user_settings,
                len(failed.extras.catalog_pending),
                any(entry.attempts >= MAX_NIGHTLY_ATTEMPTS for entry in self._nightly_retries),
            )
        path = first.path
        offered = {
            "review_tags": BannerAction(
                msg.SYNC_DIALOG_OPEN_REVIEW(),
                lambda: self.open_attention_in_review(path),
                name="plexOpenInReviewButton",
                tooltip=msg.SYNC_DIALOG_OPEN_REVIEW_TIP(),
            ),
            "keep_plex_artist": BannerAction(
                msg.SYNC_DIALOG_KEEP_ARTIST(),
                lambda: self.keep_plex_artist(path),
                name="plexKeepArtistButton",
                tooltip=msg.SYNC_DIALOG_KEEP_ARTIST_TIP(),
            ),
            "check_now": BannerAction(
                msg.SCOPE_CHECK(),
                self.check_failed_automatic_catalog,
                name="plexCheckNowButton",
                tooltip=msg.SCOPE_RETRY(),
            ),
            "synchronize": BannerAction(
                SYNCHRONIZE_NOW_LABEL,
                self.synchronize_failed_automatic,
                name="plexSynchronizeNowButton",
                tooltip="Compare these files with Plex again and update Plex.",
                dismisses=True,
            ),
            "plex_settings": BannerAction(
                "Open Plex settings",
                lambda: self._window.navigation_controller.setup_open_settings("plex_enabled"),
                name="plexOpenSettingsButton",
                tooltip="Open Settings at the Plex connection.",
            ),
        }
        # The steps that can work for this file, in its sync's order (at most two).
        actions = [
            offered[step]
            for step in first.steps
            if step in offered and (step != "keep_plex_artist" or can_keep(first))
        ]
        self._window.banners.problem(
            NOT_UPDATED_TITLE,
            text,
            tone="warning",
            key=AUTOMATIC_SYNC_BANNER_KEY,
            name="plexNotUpdatedBanner",
            actions=tuple(actions[:2]),
        )
        return True

    def open_attention_in_review(self, path: Path) -> None:
        """Open in Review (0.9.7): the song's proposal when Review has one, else the song in
        Library, where Edit tags and Research can change its tags. Changes nothing."""

        window = self._window
        page = window.library_page
        if window.review_queue_controller.review_paths_in_queue((path.absolute(),)):
            page.show_paths_in_review((path,))
            return
        window.navigation.setCurrentRow(Workspace.LIBRARY)
        page.show_tracks_in_library((path,), path.name, source="Plex")
        window.status_label.setText(msg.SYNC_DIALOG_NOT_IN_REVIEW(name=path.name))

    def _attention_writer_profile(self, action: str, retry: Callable[[], None]) -> str | None:
        profile = self._automatic_profile()
        if profile is not None and (
            not self._checkpoint_owns_writer or self._checkpoint_reader is not None
        ):
            # 0.9.7: this window writes, but the follow-up was read while it was read-only (a
            # switch to writing just ended) or a read is under way: read it as the writer
            # first, then the same Keep or Undo starts on what the writer reads.
            self._load_automatic_checkpoint()
            if self._checkpoint_reader is not None:
                self._after_checkpoint_read.append(retry)
                return None
        if profile is None or profile != self._checkpoint_profile:
            window = self._window
            window.status_label.setText(msg.SYNC_DIALOG_KEEP_WRITER())
            if window.database_writer_state == "read_only" and not window._safe_mode:
                # 0.9.7: while another program writes, the click asks whether to switch to
                # writing; once this window writes, the same Keep or Undo starts again.
                window.writer_lease_controller.ask_to_write(action, retry=retry)
            return None
        return profile

    def _write_attention(
        self, profile: str, change: Callable[[PlexAttentionDocument], PlexAttentionDocument]
    ) -> None:
        self._checkpoint_writes.append(
            self._checkpoint_worker().submit(
                _update_attention, self._window._session_factory, profile, change
            )
        )
        if not self._checkpoint_closed:
            self._checkpoint_timer.start()

    @Slot()
    def keep_plex_artist(self, path: Path) -> None:
        """Keep Plex's artist (0.9.7): the follow-up stops asking about this file while Plex
        and its tags differ the same way. No file and nothing in Plex changes; the message
        that follows offers Undo."""

        if self._checkpoint_reader is not None:
            # 0.9.7: the follow-up is read again (its notes are empty meanwhile): Keep runs
            # once the read ends, never against the empty copy.
            self._after_checkpoint_read.append(lambda: self.keep_plex_artist(path))
            return
        note = self._attention_notes.get(path)
        failed = self._failed_automatic
        if note is None or failed is None or not can_keep(note):
            self._window.status_label.setText(msg.SYNC_DIALOG_KEEP_GONE())
            return
        profile = self._attention_writer_profile(
            "keep Plex's artist", lambda: self.keep_plex_artist(path)
        )
        if profile is None:
            return
        now = datetime.now(UTC)
        document, kept, _skipped = keep_artists(
            PlexAttentionDocument(kept=self._kept_artists), {path: note}, (path,), now
        )
        if not kept:
            return
        self._kept_artists = document.kept
        del self._attention_notes[path]
        self._notes_dirty = True
        key = self._key(path)
        self._failed_automatic = failed.keeping(
            tuple(item for item in failed.paths if self._key(item) != key)
        )
        self._clear_overnight_retries((path,))
        self._write_attention(
            profile, lambda stored: keep_artists(stored, {path: note}, (path,), now)[0]
        )
        self._save_automatic_checkpoint()
        self._window._record_workflow_activity(
            operation_kind="plex_sync",
            event_type="COMPLETED",
            source_path=path,
            message=keep_activity_message((path,), document.kept[-1:]),
        )
        self._show_failed_banner()
        self._window.shell.announce(
            msg.SYNC_DIALOG_KEPT(),
            msg.SYNC_DIALOG_KEPT_DETAIL(artist=str(note.plex_artist), name=path.name),
            view=lambda: self.reopen_plex_artist(path),
            view_label=msg.RECOVERY_UNDO(),
        )

    @Slot()
    def reopen_plex_artist(self, path: Path) -> None:
        """Undo of Keep Plex's artist (0.9.7): the follow-up asks about the file again."""

        if self._checkpoint_reader is not None:
            # 0.9.7: the follow-up is read again (its kept artists are empty meanwhile).
            self._after_checkpoint_read.append(lambda: self.reopen_plex_artist(path))
            return
        key = library_key(path)
        entry = next((item for item in self._kept_artists if library_key(item.path) == key), None)
        if entry is None:
            self._window.status_label.setText(msg.SYNC_DIALOG_REOPEN_GONE())
            return
        profile = self._attention_writer_profile(
            "undo Keep Plex's artist", lambda: self.reopen_plex_artist(path)
        )
        if profile is None:
            return
        document, reopened = reopen_artists(PlexAttentionDocument(kept=self._kept_artists), (path,))
        self._kept_artists = document.kept
        for note in reopened:
            self._attention_notes[note.path] = note
        self._notes_dirty = True
        failed = self._failed_automatic
        again = tuple(note.path for note in reopened)
        self._failed_automatic = (
            _FailedAutomaticSync(again, False, _AutomaticExtras())
            if failed is None
            else replace(failed, paths=tuple(dict.fromkeys((*failed.paths, *again))))
        )
        self._write_attention(profile, lambda stored: reopen_artists(stored, (path,))[0])
        self._save_automatic_checkpoint()
        self._window._record_workflow_activity(
            operation_kind="plex_sync",
            event_type="COMPLETED",
            source_path=path,
            message=reopen_activity_message((path,)),
        )
        self._show_failed_banner()
        self._window.status_label.setText(msg.SYNC_DIALOG_REOPENED(name=path.name))

    def _show_automatic_problem(
        self,
        reason: str,
        count: int,
        *,
        setup: bool = False,
        diagnostic: str = "",
        catalog_pending: int = 0,
    ) -> None:
        files = f"{count:,} file{'' if count == 1 else 's'}"
        text = f"{files} changed here, but {reason}"
        needs_you = tuple(
            entry for entry in self._nightly_retries if entry.attempts >= MAX_NIGHTLY_ATTEMPTS
        )
        if needs_you:
            first = self._attention_notes.get(needs_you[0].path)
            text += (
                f" {plural(len(needs_you), 'file')} "
                f"{'needs' if len(needs_you) == 1 else 'need'} you after three overnight checks. "
                f"{needs_you[0].reason if first is None else first.message}"
            )
        text += _unfound_sentence(self._window._user_settings, catalog_pending, bool(needs_you))
        if diagnostic:
            text += f"\n\nDiagnostic: {safe_status_error(diagnostic)}"
        actions = [
            BannerAction(
                SYNCHRONIZE_NOW_LABEL,
                self.synchronize_failed_automatic,
                name="plexSynchronizeNowButton",
                tooltip="Compare these files with Plex again and update Plex.",
                dismisses=True,
            )
        ]
        if (catalog_pending or needs_you) and not setup:
            actions = [
                BannerAction(
                    msg.SCOPE_CHECK(),
                    self.check_failed_automatic_catalog,
                    name="plexCheckNowButton",
                    tooltip=msg.SCOPE_RETRY(),
                )
            ]
        if setup:
            actions.append(
                BannerAction(
                    "Open Plex settings",
                    lambda: self._window.navigation_controller.setup_open_settings("plex_enabled"),
                    name="plexOpenSettingsButton",
                    tooltip="Open Settings at the Plex connection.",
                )
            )
        self._window.banners.problem(
            NOT_UPDATED_TITLE,
            text,
            tone="warning",
            key=AUTOMATIC_SYNC_BANNER_KEY,
            name="plexNotUpdatedBanner",
            actions=tuple(actions),
        )

    @Slot()
    def check_failed_automatic_catalog(self) -> None:
        """Retry automatic synchronization with a catalog lookup for the visible failed scope."""
        failed = self._failed_automatic
        if failed is None:
            return
        if self._automatic_profile() is None:
            if self._window.database_writer_state == "read_only":
                # 0.9.7: the click says why and asks whether to switch to writing.
                self._window.status_label.setText(
                    "Plex Check now not started · this window is read-only"
                )
                self._window.writer_lease_controller.ask_to_write(
                    "check Plex", retry=self.check_failed_automatic_catalog
                )
                return
            self._window.status_label.setText("Check the Plex setup and write access first.")
            return
        if self._automatic_sync_paused:
            self._window.status_label.setText("Continue or cancel the paused Plex update first.")
            return
        if self.sync_job.thread is not None or self.automatic_sync_waits():
            self._window.status_label.setText("Plex Check now is blocked by an active update.")
            return
        # 0.9.7: an artist Plex keeps waits for Review or Keep Plex's artist.
        held = failed.keeping(tuple(path for path in failed.paths if not self._retryable(path)))
        retry = failed.keeping(tuple(path for path in failed.paths if self._retryable(path)))
        if retry is None:
            return
        failed = retry
        # Their notes stay until the result: one back in the same words is not offered another
        # comparison (``followup_notes``'s ``earlier``).
        self._failed_automatic = held
        if held is not None:
            self._show_failed_banner()
        self._clear_overnight_retries(failed.paths)
        self.start_plex_sync_worker(
            "preview",
            failed.paths,
            automatic=True,
            scan_required=failed.scan_required,
            extras=replace(failed.extras, check_catalog=True),
        )
        self._save_automatic_checkpoint()

    def _clear_overnight_retries(self, paths: tuple[Path, ...]) -> None:
        requested = set(paths)
        self._nightly_retries = tuple(
            entry for entry in self._nightly_retries if entry.path not in requested
        )

    @Slot()
    def synchronize_failed_automatic(self) -> None:
        """Synchronize now: the files of the last automatic sync that did not update Plex."""

        if self._window.database_writer_state != "ready" or self._window._safe_mode:
            self._window.status_label.setText(
                "Synchronizing Plex needs write access to the library."
            )
            if not self._window._safe_mode:
                # 0.9.7: while another program writes, the click asks whether to switch.
                self._window.writer_lease_controller.ask_to_write(
                    "synchronize Plex", retry=self.synchronize_failed_automatic
                )
            return
        failed, self._failed_automatic = self._failed_automatic, None
        if failed is None or not failed.paths:
            return
        # 0.9.7: a file only a person can settle (an artist Plex keeps) waits for Review or
        # Keep Plex's artist; comparing it again would change nothing.
        retry = tuple(path for path in failed.paths if self._retryable(path))
        held = failed.keeping(tuple(path for path in failed.paths if path not in retry))
        if not retry:
            self._failed_automatic = held
            self._show_failed_banner()
            return
        failed = cast(_FailedAutomaticSync, failed.keeping(retry))
        gap = automatic_setup_gap(self._window._user_settings)
        if not self._window._user_settings.plex_enabled:
            gap = "Plex is turned off in Settings."
        if gap is not None:
            self._failed_automatic = held
            self._report_automatic_problem(
                gap, failed.paths, failed.scan_required, setup=True, extras=failed.extras
            )
            return
        # Their notes stay until the result (see Check now).
        self._failed_automatic = held
        if held is not None:
            self._show_failed_banner()
        self._clear_overnight_retries(failed.paths)
        self._requeue_automatic(
            failed.paths,
            failed.scan_required,
            failed.extras.former_paths,
            failed.extras.pending_discovery,
            failed.extras.projections,
        )
        if self._pending_watermark is None:
            self._pending_watermark = failed.extras.watermark
        self._save_automatic_checkpoint()
        self._automatic_timer.start(0)

    # Recycle Bin moves: the Plex folder rescan ---------------------------------------------------

    def report_removal_rescan(self, paths: tuple[Path, ...], rescan: object) -> None:
        """The Plex rescan a Recycle Bin move ran (``library.delete.execute``'s ``plex_rescan``):
        an unverified one is the "Plex wasn't updated" banner, with Synchronize now."""

        if not isinstance(rescan, Mapping) or rescan.get("verified") is not False:
            if isinstance(rescan, Mapping):
                self._window.banners.area.remove(REMOVAL_RESCAN_BANNER_KEY)
            return
        status = str(rescan.get("status") or "")
        message = str(rescan.get("message") or rescan.get("note") or "")
        still = rescan.get("still_listed_count")
        count = len(paths)
        files = f"{count:,} file{'' if count == 1 else 's'}"
        if status == "unavailable":
            reason = "Plex couldn't be asked to rescan their folders."
        elif isinstance(still, int) and still > 0:
            reason = f"Plex still lists {still:,} of them after rescanning their folders."
        else:
            reason = "Plex's rescan of their folders could not be verified."
        self._failed_removal_paths = paths
        text = f"{files} moved to the Recycle Bin, but {reason}"
        if message:
            text += f"\n\nDiagnostic: {safe_status_error(message)}"
        self._window.banners.problem(
            NOT_UPDATED_TITLE,
            text,
            tone="warning",
            key=REMOVAL_RESCAN_BANNER_KEY,
            name="plexRemovalNotUpdatedBanner",
            actions=(
                BannerAction(
                    SYNCHRONIZE_NOW_LABEL,
                    self.rescan_failed_removals,
                    name="plexRescanRemovedNowButton",
                    tooltip="Ask Plex to rescan those folders again and check what it lists.",
                    dismisses=True,
                ),
            ),
        )
        diagnostic_event(
            "plex_removal_rescan",
            stage="not_updated",
            status=status,
            reason=reason,
            path_count=count,
        )

    @Slot()
    def rescan_failed_removals(self) -> None:
        """Synchronize now after a removal: rescan the removed files' folders again."""

        paths = self._failed_removal_paths
        job = self.removal_rescan_job
        if not paths or job.thread is not None:
            return
        holder = self._new_sync_service()
        if holder is None:
            return
        self._failed_removal_paths = ()
        self._removal_rescan_paths = paths
        self._removal_rescan_result = None
        self._removal_rescan_error = None
        removed = list(paths)
        job.begin(None)
        thread = QThread(self._window)
        worker = MaintenanceWorker(
            lambda _progress: holder.get().rescan_removed_plex_folders(removed),
            accepts_progress=True,
        )
        worker.moveToThread(thread)
        worker.finished.connect(self._on_removal_rescan_result)
        worker.failed.connect(self._on_removal_rescan_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        worker.failed.connect(worker.deleteLater)
        thread.finished.connect(self._on_removal_rescan_thread_finished)
        thread.finished.connect(thread.deleteLater)
        job.thread = thread
        job.worker = worker
        self._window.status_label.setText("Asking Plex to rescan the removed files' folders…")
        thread_lifetime.start_worker(thread, worker)

    @Slot(object)
    def _on_removal_rescan_result(self, result: object) -> None:
        self._removal_rescan_result = result

    @Slot(str)
    def _on_removal_rescan_failed(self, error: str) -> None:
        self._removal_rescan_error = error

    @Slot()
    def _on_removal_rescan_thread_finished(self) -> None:
        paths = self._removal_rescan_paths
        result = self._removal_rescan_result
        error = self._removal_rescan_error
        self.removal_rescan_job.release()
        self._removal_rescan_paths = ()
        self._removal_rescan_result = None
        self._removal_rescan_error = None
        if error is not None or not isinstance(result, Mapping):
            self.report_removal_rescan(
                paths,
                {
                    "verified": False,
                    "status": "failed",
                    "message": error or "The rescan returned no result.",
                },
            )
            return
        self.report_removal_rescan(paths, result)
        if result.get("verified") is not False:
            self._window.status_label.setText("Plex rescanned the removed files' folders")
            self._window.shell.announce(
                "Plex updated.",
                "It no longer lists the files moved to the Recycle Bin.",
            )

    def _new_sync_service(self) -> _SyncService | None:
        """A sync's service, built on first use in the worker (None: no database binding)."""

        session_factory = self._window._session_factory
        bind = session_factory.kw.get("bind")
        if bind is None:
            return None
        platform_paths = AppPaths.from_platform()
        database_path = database_path_of(session_factory) or platform_paths.database_path
        paths = AppPaths(
            data_dir=database_path.parent,
            cache_dir=self._window._cache_dir or platform_paths.cache_dir,
            log_dir=(
                self._window._diagnostics_log_path.parent
                if self._window._diagnostics_log_path is not None
                else platform_paths.log_dir
            ),
            database_path=database_path,
        )
        from beatneat.automation.service import AutomationService  # on first use (0.8.x)

        return _SyncService(
            lambda: AutomationService(paths=paths, engine=bind, session_factory=session_factory),
            server_factory=self._window.writer_lease_controller.connect_tool_server,
        )

    def invalidate_plex_verification(self, *, persist: bool) -> None:
        """Forget a stale live-test proof without storing any Plex configuration values."""

        self._window._plex_verified_configuration = None
        if persist:
            with self._window._session_factory.begin() as session:
                PlexVerificationRepository(session).clear()
        if hasattr(self._window.library_page, "sync_plex_button"):
            self._window.library_actions_controller.update_library_actions()

    def plex_setup_blocker(self) -> str | None:
        """What is missing in the saved Plex settings (None: they are complete). 0.9.10: settings
        that nobody tested yet block nothing: the comparison tests them."""

        settings = self._window._user_settings
        if not settings.plex_enabled:
            return "Enable Plex integration in Settings > Plex and media servers > Connection."
        if not settings.plex_credential_ref:
            return "Store a Plex token securely in Settings > Plex and media servers > Connection."
        if not settings.plex_library_key:
            return "Test the connection and select a Plex music library."
        if not settings.plex_windows_root or not settings.plex_server_root:
            return "Complete the Windows-to-Plex music-root mapping."
        return None

    @Slot()
    def _discovery_elapsed(self) -> None:
        self._window.settings_controls.plex_connection_status.setText(
            plex_words.PLEX_DISCOVERY_WAIT(
                step=self._discovery_step, seconds=int(time.monotonic() - self._discovery_started)
            )
        )

    def end_discovery(self) -> None:
        self._discovery_timer.stop()
        if self._discovery_button:
            self._window.settings_controls.plex_test_button.setText(self._discovery_button)
            self._discovery_button = ""

    def _test_plex_connection(self) -> None:
        if self._window.maintenance_controller.is_testing_plex():
            self.discovery_cancelled = True
            self.end_discovery()
            self._window.settings_controls.plex_test_button.setEnabled(False)
            self._window.settings_controls.plex_connection_status.setText(
                plex_words.PLEX_DISCOVERY_CANCELLED()
            )
            return
        self.discovery_cancelled = False
        self.invalidate_plex_verification(persist=False)
        if self._window._safe_mode:
            self._window.settings_controls.plex_connection_status.setText(
                "Unavailable · Safe Mode blocks network requests"
            )
            return
        reference = self._window.settings_controls.plex_credential_setting.text().strip()
        try:
            token = SecureCredentialResolver().resolve(reference) if reference else None
        except CredentialResolutionError:
            self._window.settings_controls.plex_connection_status.setText(
                "Connection blocked · Windows credential storage is unavailable"
            )
            return
        if not token:
            self._window.settings_controls.plex_connection_status.setText(
                discovery_problem("missing")
            )
            return
        server_url = self._window.settings_controls.plex_server_url_setting.text().strip()
        saved_library_key = self._window.settings_controls.plex_library_setting.currentData()
        # 0.7.71 (part D): the configured roots and the saved library roots (with the folders
        # above them), never a hard-coded local path.
        with self._window._session_factory() as session:
            library_roots = [root.path for root in RootRepository(session).list_roots()]
        candidate_roots = windows_root_candidates(
            (
                self._window.settings_controls.plex_windows_root_setting.text(),
                self._window.settings_controls.default_library_location_setting.text(),
            ),
            library_roots,
        )

        def connect() -> dict[str, object]:
            client = PlexClient(server_url, token=token)
            status = client.status()
            if self.discovery_cancelled:
                return {"kind": "plex"}
            self._discovery_step = libraries_step
            libraries = client.list_music_libraries()
            selected = next(
                (library for library in libraries if library.key == saved_library_key),
                libraries[0] if libraries else None,
            )
            mapping = (
                None
                if selected is None
                else discover_mapping(selected, candidate_windows_roots=candidate_roots)
            )
            return {
                "kind": "plex",
                "status": status,
                "libraries": libraries,
                "selected_key": None if selected is None else selected.key,
                "mapping": mapping,
                "token_available": token is not None,
                "verified_configuration": (
                    (
                        server_url.strip().rstrip("/"),
                        reference,
                        selected.key,
                        mapping[0],
                        mapping[1],
                    )
                    if token is not None and selected is not None and mapping is not None
                    else None
                ),
            }

        libraries_step = plex_words.PLEX_DISCOVERY_LIBRARIES()
        self._discovery_step = plex_words.PLEX_DISCOVERY_CONTACT()
        if self._window.maintenance_controller.start_maintenance(
            "plex", connect, self._discovery_step
        ):
            button = self._window.settings_controls.plex_test_button
            self._discovery_button = button.text()
            button.setText(plex_words.PLEX_DISCOVERY_STOP())
            button.setEnabled(True)
            self._discovery_started = time.monotonic()
            self._discovery_timer.start()
            self._discovery_elapsed()
