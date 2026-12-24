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
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path, PureWindowsPath
from threading import Lock
from typing import TYPE_CHECKING, Any, Final, Literal, cast

from PySide6.QtCore import Qt, QThread, QTimer, Slot
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableView,
    QVBoxLayout,
)

from beatneat.application.plex_attention import (
    NOT_IN_PLEX,
    AttentionNote,
    can_keep,
    keep_artists,
    notes_for,
    reopen_artists,
    stored_notes,
)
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
    discover_mapping,
    windows_root_candidates,
)
from beatneat.automation.desktop_server import (
    DesktopServer,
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
from beatneat.db.settings_repository import PlexVerificationRepository
from beatneat.filesystem.path_identity import library_key
from beatneat.logging import diagnostic_event
from beatneat.messages import current_catalog, using_catalog, viewing_draft
from beatneat.providers.credentials import CredentialResolutionError, SecureCredentialResolver
from beatneat.ui import review_messages as msg
from beatneat.ui import table_widgets, thread_lifetime
from beatneat.ui.background_workers import MaintenanceWorker, ScanCancellationToken
from beatneat.ui.job_choices import guard_start
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.shell_banners import BannerAction
from beatneat.ui.table_fit import TableFit
from beatneat.ui.window_jobs import NOTE_ONE_ITEM, JobController, JobControls, WindowJob
from beatneat.ui.window_text import folder_art_attention_notice, safe_status_error
from beatneat.ui.write_access_question import SameClick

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


def _unfound_sentence(settings: UserSettings, catalog_pending: int, needs_you: bool) -> str:
    """What looks for the files Plex has not found: the overnight check or Check now."""

    if not catalog_pending:
        return ""
    if settings.plex_nightly_followup and not needs_you:
        return f" The overnight check will look for {catalog_pending:,} unfound file(s)."
    return f" Use Check now to look for {catalog_pending:,} unfound file(s)."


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
    return "the update stopped before it finished; Activity shows what Plex received."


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


_SYNC_FIELDS = {
    "title": msg.FIELD_TITLE,
    "artist": msg.FIELD_ARTIST,
    "album_artist": msg.SYNC_DIALOG_ALBUM_ARTIST,
    "album": msg.FIELD_ALBUM,
    "date": msg.SYNC_DIALOG_DATE,
    "artwork": msg.SYNC_DIALOG_ARTWORK,
}
_ARTWORK_STATES = {
    item.text: item
    for item in (
        msg.SYNC_DIALOG_ART_PRESENT,
        msg.SYNC_DIALOG_ART_MISSING,
        msg.SYNC_DIALOG_ART_MEDIA,
        msg.SYNC_DIALOG_ART_UNAVAILABLE,
        msg.SYNC_DIALOG_ART_DIFFERENT,
    )
}


def _artwork_state(value: str) -> str:
    message = _ARTWORK_STATES.get(value)
    return message() if message else value


def _setup_notice(original: str) -> str:
    """Translate only built-in setup guidance at the point of display."""
    for message in (
        msg.SYNC_DIALOG_ENABLE,
        msg.SYNC_DIALOG_STORE,
        msg.SYNC_DIALOG_LIBRARY,
        msg.SYNC_DIALOG_MAPPING,
        msg.SYNC_DIALOG_TEST,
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


def _plex_difference_rows(
    preview_scope: dict[str, object],
) -> tuple[tuple[str, str, str, str], ...]:
    """Flatten exact Plex comparison differences for the confirmation table."""

    comparisons = preview_scope.get("comparisons", [])
    if not isinstance(comparisons, list):
        return ()
    rows: list[tuple[str, str, str, str]] = []
    for comparison in comparisons:
        if not isinstance(comparison, dict):
            continue
        source = str(comparison.get("source_path") or msg.SYNC_DIALOG_UNKNOWN())
        filename = PureWindowsPath(source).name or source
        if comparison.get("status") == "not_in_plex":
            rows.append(
                (
                    filename,
                    msg.SYNC_DIALOG_MATCH(),
                    msg.SYNC_DIALOG_PRESENT(),
                    msg.SYNC_DIALOG_PENDING(),
                )
            )
            continue
        differences = comparison.get("differences", {})
        if not isinstance(differences, dict):
            continue
        for field, values in differences.items():
            if not isinstance(values, (list, tuple)) or len(values) != 2:
                continue
            mp3_value = (str(values[0]).strip() if values[0] is not None else "") or "—"
            plex_value = (str(values[1]).strip() if values[1] is not None else "") or "—"
            label = _SYNC_FIELDS.get(field)
            if field == "artwork":
                mp3_value = _artwork_state(mp3_value)
                plex_value = _artwork_state(plex_value)
            rows.append(
                (
                    filename,
                    label() if label else str(field).replace("_", " ").title(),
                    mp3_value,
                    plex_value,
                )
            )
    return tuple(rows)


def _plex_plan_rows(result: dict[str, object]) -> tuple[tuple[str, str, str, str], ...]:
    """0.9.8: what the sync also changes besides the tag differences, as comparison rows: each
    album Plex splits that it merges and each track listed under another Plex artist."""

    rows: list[tuple[str, str, str, str]] = []
    merges = result.get("album_split_merges")
    for merge in merges if isinstance(merges, list) else ():
        if not isinstance(merge, dict):
            continue
        paths = merge.get("paths")
        albums = merge.get("plex_album_count")
        rows.append(
            (
                msg.TOOL_SYNC_SPLIT_TRACKS(
                    album=str(merge.get("album") or "—"),
                    n=len(paths) if isinstance(paths, list) else 0,
                ),
                msg.TOOL_SYNC_SPLIT_FIELD(),
                msg.TOOL_SYNC_SPLIT_ONE(),
                msg.TOOL_SYNC_SPLIT_PLEX(n=albums if isinstance(albums, int) else 0),
            )
        )
    checks = result.get("artist_container_checks")
    for check in checks if isinstance(checks, list) else ():
        if not isinstance(check, dict) or not isinstance(check.get("paths"), list):
            continue
        for path in check["paths"]:
            source = str(path)
            rows.append(
                (
                    PureWindowsPath(source).name or source,
                    msg.TOOL_SYNC_PLEX_ARTIST(),
                    str(check.get("expected_album_artist") or "—"),
                    str(check.get("plex_artist") or "—"),
                )
            )
    return tuple(rows)


def _plex_sync_rows(result: dict[str, object]) -> tuple[tuple[str, str, str, str], ...]:
    """Every row of a Sync to Plex comparison: the tag differences, then what else it changes."""

    scope = result.get("preview")
    return (_plex_difference_rows(scope) if isinstance(scope, dict) else ()) + _plex_plan_rows(
        result
    )


@dataclass(frozen=True, slots=True)
class _ToolSyncPreview:
    form: PlexSyncForm
    service: _SyncService
    paths: tuple[Path, ...]
    roots: tuple[Path, ...]
    scan_required: bool
    confirmation: str
    preview: dict[str, object]
    differences: tuple[tuple[str, str, str, str], ...]
    settings_signature: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _ToolSyncComparison:
    result: dict[str, object]
    rows: tuple[tuple[str, str, str, str], ...]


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


class PlexSyncController(JobController):
    """Runs Sync to Plex (manual and automatic) and the Plex connection test."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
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
        self._tool_preview: _ToolSyncPreview | None = None
        self._tool_comparison: _ToolSyncComparison | None = None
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
        self._stopped_sync = None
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
            )
            if extras is not None and self._pending_watermark is None:
                self._pending_watermark = extras.watermark
            self._save_automatic_checkpoint()
            self.start_pending_automatic_plex_sync()
            return self.sync_job.active() or bool(self._pending_automatic_plex_paths)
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

    def _confirm_manual_plex_comparison(self) -> bool:
        """Ask before using the sync worker while an automatic update stays paused."""
        if self._checkpoint_reader is not None:
            if self._checkpoint_reader.done():
                self._poll_automatic_checkpoint()
            else:
                self._window.status_label.setText(msg.TOOL_SYNC_LOADING())
                return False
        if not self._automatic_sync_paused:
            return True
        paused = self._stopped_sync
        question = QMessageBox(self._window)
        question.setObjectName("pausedPlexComparisonDialog")
        question.setIcon(QMessageBox.Icon.Question)
        question.setWindowTitle(msg.TOOL_SYNC_PAUSED())
        question.setText(msg.TOOL_SYNC_PAUSED_ASK())
        resume = question.addButton(msg.TOOL_RUN_CONTINUE(), QMessageBox.ButtonRole.AcceptRole)
        compare = question.addButton(
            msg.TOOL_SYNC_PAUSED_COMPARE(), QMessageBox.ButtonRole.ActionRole
        )
        question.addButton(QMessageBox.StandardButton.Cancel)
        question.setDefaultButton(compare)
        question.exec()
        if self._stopped_sync is not paused or self.sync_job.active():
            return False
        if question.clickedButton() is resume:
            self.sync_job.continue_()
        return question.clickedButton() is compare

    @Slot()
    def start_manual_plex_sync(self) -> None:
        setup_blocker = self.plex_setup_blocker()
        if setup_blocker is not None:
            self._window.status_label.setText(
                msg.SYNC_DIALOG_UNAVAILABLE(reason=_setup_notice(setup_blocker))
            )
            self._window.navigation_controller.setup_open_settings("plex_enabled")
            return
        paths = self._window.library_actions_controller.selected_inventory_paths()
        if not paths:
            self._window.status_label.setText(msg.SYNC_DIALOG_SELECT())
            return
        if not self._confirm_manual_plex_comparison():
            return
        if not self._automatic_sync_paused and not guard_start(self._window, self.sync_job):
            return
        self.start_plex_sync_worker("preview", paths)

    @Slot()
    def start_manual_plex_folder_sync(self) -> None:
        setup_blocker = self.plex_setup_blocker()
        if setup_blocker is not None:
            self._window.status_label.setText(
                msg.SYNC_DIALOG_FOLDERS_UNAVAILABLE(reason=_setup_notice(setup_blocker))
            )
            self._window.navigation_controller.setup_open_settings("plex_enabled")
            return
        roots = self.selected_sync_roots()
        if not roots:
            self._window.status_label.setText(msg.SYNC_DIALOG_SELECT_FOLDER())
            return
        if self._confirm_manual_plex_comparison():
            self.start_plex_sync_worker("preview", (), roots=roots, folder_mode=True)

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
    ) -> None:
        """Compare exact Library paths or saved folder roots on the existing sync job.

        0.9.8: ``tracks`` is the selection count the page shows; when Library's selection
        changed since, the page shows the new count and nothing is compared until Compare is
        clicked again (it compared the new selection under the old count)."""

        self.clear_tool_preview(form)
        if self._window._safe_mode:
            form.show_result(msg.TOOL_SYNC_SAFE())
            return
        if reason := self.plex_setup_blocker():
            form.show_setup_needed(_setup_notice(reason))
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
            selection = self._window.library_actions_controller
            count = selection.inventory_selection_count()
            if tracks is not None and count != tracks:
                form.selection_changed(count)
                return
            if 1 <= count <= 100_000:
                paths = selection.selected_inventory_paths()
            if not paths:
                form.show_result(msg.TOOL_SYNC_TRACKS_NEEDED())
                return
        if not self._confirm_manual_plex_comparison():
            return
        self.start_plex_sync_worker(
            "preview", paths, roots=roots, folder_mode=folders, tool_form=form
        )
        if not self.sync_job.active():
            form.show_result(self._window.status_label.text())

    def apply_tool_preview(self, form: PlexSyncForm) -> None:
        """Ask for confirmation, then consume only the comparison the page is showing."""

        preview = self._tool_preview
        if preview is None or preview.form is not form or self.sync_job.active():
            form.show_result(msg.TOOL_SYNC_AGAIN())
            return
        # 0.9.8 (owner ruling of 0.9.7): a comparison made in this read-only window only read;
        # its Apply needs writing: say why and ask whether to switch, keeping the comparison.
        # Once the window writes, the same comparison is applied (after its confirmation).
        if (
            not preview.service.use_server
            and self._window.database_writer_state != "ready"
            and self._window.writer_lease_controller.change_refused(
                form.status.setText,
                action="synchronize Plex",
                retry=SameClick(
                    lambda: self.apply_tool_preview(form),
                    lambda: self._tool_preview,
                    "Synchronize Plex",
                ),
            )
        ):
            return
        if not self._tool_writer_current(preview):
            self.clear_tool_preview(form)
            form.show_result(msg.TOOL_SYNC_WRITER_CHANGED())
            return
        sources = preview.preview.get("sources", [])
        tracks = len(sources) if isinstance(sources, list) else 0
        if not self._confirm_plex_sync_preview(
            preview.preview, track_count=tracks, difference_rows=preview.differences
        ):
            form.status.setText(msg.TOOL_SYNC_CANCELLED())
            return
        if (
            self._tool_preview is not preview
            or self.sync_job.active()
            or not self._tool_writer_current(preview)
        ):
            self.clear_tool_preview(form)
            form.show_result(msg.TOOL_SYNC_PREVIEW_CHANGED())
            return
        self._tool_preview = None
        self.start_plex_sync_worker(
            "execute",
            preview.paths,
            preview.confirmation,
            roots=preview.roots,
            folder_mode=bool(preview.roots),
            scan_required=preview.scan_required,
            service=preview.service,
            tool_form=form,
        )

    def _tool_writer_current(self, preview: _ToolSyncPreview) -> bool:
        window = self._window
        if (
            window._safe_mode
            or self.plex_setup_blocker()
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
    ) -> None:
        """Start a sync's preview or (``confirmation_id``) its execute.

        ``service``: the execute passes the preview's (``_on_plex_sync_thread_finished``), so it
        finds the confirmed preview in that service's cache. ``extras`` (0.8.37): an automatic
        sync's watermark and former paths.
        """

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

        if via_server:

            def server_action(progress_callback: Callable[[int, int, str], None]) -> object:
                server = holder.server()
                if server is None:
                    raise DesktopServerUnavailable("The database writer changed. Preview again.")
                arguments: dict[str, Any] = (
                    {"roots": [str(root) for root in roots]}
                    if folder_mode
                    else {"paths": [str(path) for path in paths], "scan_required": scan_required}
                )
                if phase == "execute":
                    if confirmation_id is None:
                        raise ValueError("Plex execution requires the current preview ID.")
                    arguments["confirmation_id"] = confirmation_id

                def control() -> str | None:
                    # 0.8.61: a Pause keeps a write paused on the server (Continue resumes it
                    # after a new comparison); a Cancel, or a comparison, ends the run.
                    if cancellation.is_cancelled():
                        keep = phase == "execute" and not self.sync_job.cancel_requested
                        return "pause" if keep else "cancel"
                    return "pause" if cancellation.is_pause_requested() else None

                scope = "folder_sync" if folder_mode else "sync"
                return server.run_operation(
                    f"plex.{scope}.{phase}",
                    arguments,
                    progress=progress_callback,
                    control=control,
                    resume_id=holder.paused_run_id if phase == "execute" else None,
                )

            action: Callable[..., object] = server_action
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

            def execute_action(progress_callback: Callable[[int, int, str], None]) -> object:
                service = holder.get()
                if folder_mode:
                    return service.execute_plex_folder_sync(
                        list(roots),
                        confirmation_id=confirmed,
                        is_cancelled=cancellation.is_cancelled,
                        progress=progress_callback,
                    )
                targets = holder.automatic_targets
                selected = paths if targets is None else targets.paths
                fence = self.history_capture_fence
                generation = holder.history_generation
                result = service.execute_plex_sync(
                    list(selected),
                    can_carry_history=None
                    if generation is None
                    else lambda: fence.can_carry(generation),
                    confirmation_id=confirmed,
                    is_cancelled=cancellation.is_cancelled,
                    progress=progress_callback,
                    new_items_after=None if extras is None else extras.new_items_after(),
                    **followup_scope(),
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

            def add_comparison(progress_callback: Callable[[int, int, str], None]) -> object:
                result = compare(progress_callback)
                comparison = result.get("preview") if isinstance(result, dict) else None
                if isinstance(result, dict) and isinstance(comparison, dict):
                    # The comparison is service evidence. Render only the table in this scope.
                    with using_catalog(catalog):
                        return _ToolSyncComparison(result, _plex_sync_rows(result))
                return result

            action = add_comparison

        self._tool_sync_form = tool_form
        self._tool_comparison = None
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
                if via_server and phase == "execute"
                else self._local_sync_controls
            )
            self._stopped_sync = None
        self.sync_job.begin(None)
        self.sync_job.thread = QThread(self._window)
        self.sync_job.worker = MaintenanceWorker(action, accepts_progress=True)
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
            tool_form.begin(phase)
        thread_lifetime.start_worker(self.sync_job.thread, self.sync_job.worker)

    @Slot(int, int, str)
    def _on_plex_sync_progress(self, completed: int, total: int, message: str) -> None:
        """Render verbose stage, throughput, and rolling time-remaining feedback."""

        self._window.progress_bar.setRange(0, max(1, total))
        self._window.progress_bar.setValue(min(max(0, completed), max(1, total)))
        if total > 0:
            self.sync_job.advance(completed, total)
        self._window.status_label.setText(message)
        self._window.status_label.setToolTip(message)
        if self._tool_sync_form is not None:
            self._tool_sync_form.progress(message)

    @Slot(object)
    def _on_plex_sync_result(self, result: object) -> None:
        if isinstance(result, _ToolSyncComparison):
            self._tool_comparison = result
            result = result.result
        if isinstance(result, dict):
            self._plex_sync_result = cast(dict[str, object], result)
        else:
            self._plex_sync_error = "Plex returned an invalid result."

    @Slot(str)
    def _on_plex_sync_failed(self, error_kind: str) -> None:
        self._plex_sync_error = error_kind

    def _confirm_plex_sync_preview(
        self,
        preview_scope: dict[str, object],
        *,
        track_count: int,
        difference_rows: tuple[tuple[str, str, str, str], ...] | None = None,
    ) -> bool:
        """Show exact MP3-versus-Plex differences before a targeted synchronization."""

        comparisons = preview_scope.get("comparisons", [])
        comparison_items = comparisons if isinstance(comparisons, list) else []
        different = sum(
            isinstance(item, dict) and item.get("status") == "different"
            for item in comparison_items
        )
        field_differences = sum(
            len(item.get("differences", {}))
            for item in comparison_items
            if isinstance(item, dict) and isinstance(item.get("differences"), dict)
        )
        missing = sum(
            isinstance(item, dict) and item.get("status") == "not_in_plex"
            for item in comparison_items
        )
        directories = preview_scope.get("target_directories", [])
        directory_count = len(directories) if isinstance(directories, list) else 0
        all_rows = (
            _plex_difference_rows(preview_scope) if difference_rows is None else difference_rows
        )
        rows = all_rows[:2000]

        dialog = QDialog(self._window)
        dialog.setObjectName("plexComparisonDialog")
        dialog.setWindowTitle(msg.TOOL_SYNC_CONFIRM())
        dialog.setModal(True)
        dialog.resize(980, 560)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        title = QLabel(msg.TOOL_SYNC_TITLE())
        title.setObjectName("plexComparisonTitle")
        layout.addWidget(title)
        summary = QLabel(
            " · ".join(
                (
                    msg.TOOL_SYNC_COMPARED(n=track_count),
                    msg.TOOL_SYNC_DIFFERENT(n=different),
                    msg.TOOL_SYNC_FIELD_COUNT(n=field_differences),
                    msg.TOOL_SYNC_MISSING(count=missing),
                    msg.TOOL_SYNC_SCAN_COUNT(n=directory_count),
                )
            )
        )
        summary.setObjectName("plexComparisonSummary")
        summary.setWordWrap(True)
        layout.addWidget(summary)

        reconciliation_enabled = preview_scope.get("refresh_metadata") is not False
        if directory_count:
            action = (
                msg.TOOL_SYNC_SCAN_CHANGES()
                if reconciliation_enabled
                else msg.TOOL_SYNC_SCAN_ONLY()
            )
            action += " " + msg.TOOL_SYNC_RETRY()
        else:
            action = (
                msg.TOOL_SYNC_MATCHED_CHANGES()
                if reconciliation_enabled
                else msg.TOOL_SYNC_MATCHED_ONLY()
            )
        # An omitted flag is the sync service's default. An explicit False forbids merges.
        if preview_scope.get("merge_album_splits") is not False:
            action += " " + msg.SCOPE_MERGES()
        # The action must be separated from the next sentence.
        action += " "
        explanation = QLabel(msg.TOOL_SYNC_EXPLANATION(action=action))
        explanation.setObjectName("plexComparisonExplanation")
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        if len(all_rows) > len(rows):
            overflow = QLabel(msg.TOOL_SYNC_OVERFLOW(shown=len(rows), total=len(all_rows)))
            overflow.setObjectName("plexComparisonOverflow")
            overflow.setWordWrap(True)
            layout.addWidget(overflow)

        table = QTableView()
        table.setObjectName("plexComparisonTable")
        table.setAccessibleName(msg.TOOL_SYNC_TABLE())
        model = QStandardItemModel(0, 4, table)
        columns = (
            msg.TOOL_SERVER_FILE,
            msg.TOOL_SYNC_FIELD,
            msg.TOOL_SYNC_MP3,
            msg.TOOL_SYNC_DATABASE,
        )
        model.setHorizontalHeaderLabels(tuple(column() for column in columns))
        column_ids = tuple(column.text for column in columns)
        for filename, field, mp3_value, plex_value in rows:
            model.appendRow(
                [
                    QStandardItem(filename),
                    QStandardItem(field),
                    QStandardItem(mp3_value),
                    QStandardItem(plex_value),
                ]
            )
        # 0.9.8: no made-up "No Differences" row: without a tag difference the table is left
        # out (the summary above says "0 differences" and what the sync still does).
        table.setVisible(bool(rows))
        table.setModel(model)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSortingEnabled(True)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        header.setSectionsMovable(True)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        bind_layout = getattr(table_widgets, "remember_table_layout", None)
        if bind_layout is not None:
            bind_layout(
                table, self._window._session_factory, "plex-check-results", column_ids=column_ids
            )
        else:
            # The released branch already remembers widths and sorting. The shared list
            # binding adds column order when the desktop list changes are integrated.
            table_widgets.PersistentTableBehavior(
                table,
                self._window._session_factory,
                table_id="plex-check-results",
                column_ids=column_ids,
                default_widths=(180, 95, 280, 280),
                fit=TableFit(elastic={2: 12, 3: 12}),
            )
        layout.addWidget(table, 1)

        actions = QHBoxLayout()
        actions.addStretch(1)
        cancel = QPushButton(msg.TOOL_SYNC_CANCEL())
        cancel.setObjectName("cancelPlexComparisonButton")
        cancel.clicked.connect(dialog.reject)
        synchronize = QPushButton(
            msg.TOOL_SYNC_SCAN_SYNC() if directory_count else msg.TOOL_SYNC_SYNC()
        )
        synchronize.setObjectName("confirmPlexSyncButton")
        synchronize.setProperty("variant", "primary")
        synchronize.clicked.connect(dialog.accept)
        actions.addWidget(cancel)
        actions.addWidget(synchronize)
        layout.addLayout(actions)
        return dialog.exec() == QDialog.DialogCode.Accepted

    @Slot()
    def _on_plex_sync_thread_finished(self) -> None:
        if self._checkpoint_closed:
            self.sync_job.release()
            return
        close_after = self._window._close_after_scan
        phase = self._plex_sync_phase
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
        settings_signature = self._tool_settings_signature
        self._tool_settings_signature = None
        tool_ready = False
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
            service.paused_run_id = paused_id
            self.sync_job.state = "paused"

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
        if paused:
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
                self._window.status_label.setText(_failure_notice(reason))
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
                    msg.SYNC_DIALOG_SENT(scans=scans, refreshes=refreshes)
                )
                detail = (
                    "No further requests were sent. Plex may still process "
                    f"{scans:,} scan(s) and {refreshes:,} refresh(es) accepted before cancellation."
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
                self._tool_preview = _ToolSyncPreview(
                    tool_form,
                    service,
                    paths,
                    roots,
                    scan_required,
                    confirmation,
                    cast(dict[str, object], preview_scope),
                    comparison.rows,
                    settings_signature,
                )
                sources = preview_scope.get("sources", [])
                directories = preview_scope.get("target_directories", [])
                tool_form.show_comparison(
                    comparison.rows,
                    len(sources) if isinstance(sources, list) else 0,
                    len(directories) if isinstance(directories, list) else 0,
                )
                if compare_only:
                    self._tool_preview = None
                    tool_form.show_result(msg.TOOL_SYNC_COMPARISON_READY())
                    self._window.status_label.setText(msg.TOOL_SYNC_COMPARISON_READY())
                else:
                    self._window.status_label.setText(msg.TOOL_SYNC_REVIEW_READY())
                tool_ready = True
            elif compare_only:
                sources = preview_scope.get("sources", [])
                count = len(sources) if isinstance(sources, list) else 0
                self._window.status_label.setText(msg.SYNC_DIALOG_COMPARE_ONLY(count=count))
            elif tool_form is None:
                answer = (
                    QMessageBox.StandardButton.Yes
                    if automatic
                    else (
                        QMessageBox.StandardButton.Yes
                        if self._confirm_plex_sync_preview(
                            cast(dict[str, object], preview_scope),
                            track_count=len(cast(list[object], preview_scope.get("sources", []))),
                            difference_rows=_plex_sync_rows(result),
                        )
                        else QMessageBox.StandardButton.No
                    )
                )
                if answer == QMessageBox.StandardButton.Yes:
                    self.start_plex_sync_worker(
                        "execute",
                        paths,
                        confirmation,
                        automatic=automatic,
                        roots=roots,
                        folder_mode=folder_mode,
                        scan_required=scan_required,
                        service=service,
                        extras=extras,
                    )
                else:
                    self._window.status_label.setText(msg.SYNC_DIALOG_CANCELLED())
            else:
                self._window.status_label.setText(msg.SYNC_DIALOG_NO_PREVIEW())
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
                    msg.SYNC_DIALOG_NEEDS_YOU(
                        still=still,
                        updates=updates,
                        scans=scans,
                        refreshes=refreshes,
                        fallbacks=fallbacks,
                        failed=failed,
                    )
                    if still or failed
                    # 0.9.8: only while nothing needs you and nothing failed, so it no longer
                    # says "0 track(s) need attention · 0 request failure(s)".
                    else msg.SYNC_DIALOG_VERIFIED(
                        scans=scans,
                        updates=updates,
                        refreshes=refreshes,
                        fallbacks=fallbacks,
                    )
                )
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
                        + msg.SYNC_DIALOG_FORMER(count=former_scans)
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
                self._window.show_startup_notice(
                    msg.SYNC_DIALOG_ATTENTION(),
                    msg.SYNC_DIALOG_ATTENTION_DETAIL(
                        updates=updates, attention=still if automatic else attention, failed=failed
                    )
                    + failure_details,
                    warning=True,
                )
            self._window.history_controller.reload_all_history()
            if not (failed or (still if automatic else attention) or close_after):
                self._window.shell.offer_duplicate_plex_refresh("Plex Sync verified")
        if tool_form is not None and not tool_ready:
            tool_form.show_result(
                self._window.status_label.text(),
                verified=(
                    phase == "execute"
                    and error is None
                    and result is not None
                    and not stopped
                    and result.get("cancelled") is not True
                ),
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
        elif self._pending_automatic_plex_paths:
            self._automatic_timer.start(0)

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

    def queue_automatic_plex_sync(
        self,
        paths: tuple[Path, ...],
        *,
        scan_required: bool = False,
        former_paths: tuple[Path, ...] = (),
        pending_discovery: tuple[Path, ...] = (),
        projections: tuple[PlexAwaitingProjection, ...] = (),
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
        self._requeue_automatic(paths, scan_required, former_paths, pending_discovery, projections)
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
    ) -> None:
        self._pending_automatic_plex_paths = tuple(
            dict.fromkeys((*self._pending_automatic_plex_paths, *paths))
        )[:MAX_PENDING_PATHS]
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

        paths = self._pending_automatic_plex_paths
        if (
            self._checkpoint_closed
            or self._window.database_writer_state != "ready"
            or self._window._safe_mode
            or not paths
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
        scan_required = self._pending_automatic_plex_scan_required
        extras = _AutomaticExtras(
            watermark=self._pending_watermark,
            former_paths=self._pending_former_paths,
            pending_discovery=self._pending_discovery_paths,
            projections=self._pending_plex_projections,
        )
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
        message = f"Automatic Plex update needs attention for {count:,} file(s). {reason}"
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
                    f"{len(rest):,} more file(s) still need you in Plex, such as "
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
                f" {len(needs_you):,} file(s) need you after three overnight checks. "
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
            self._window.status_label.setText("Check the Plex setup and database writing role.")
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
            self._window.status_label.setText("Synchronizing Plex needs the database writing role.")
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
        settings = self._window._user_settings
        if not settings.plex_enabled:
            return "Enable Plex integration in Settings > Plex and media servers > Connection."
        if not settings.plex_credential_ref:
            return "Store a Plex token securely in Settings > Plex and media servers > Connection."
        if not settings.plex_library_key:
            return "Test the connection and select a Plex music library."
        if not settings.plex_windows_root or not settings.plex_server_root:
            return "Complete the Windows-to-Plex music-root mapping."
        if self._window._plex_verified_configuration != self._window._plex_configuration_signature(
            settings
        ):
            return "Test the saved Plex configuration successfully in this application session."
        return None

    @Slot()
    def _test_plex_connection(self) -> None:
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

        self._window.settings_controls.plex_test_button.setEnabled(False)
        self._window.maintenance_controller.start_maintenance(
            "plex", connect, "Testing Plex connection…"
        )
        self._window.settings_controls.plex_connection_status.setText(
            "Testing connection and discovering music libraries…"
        )
