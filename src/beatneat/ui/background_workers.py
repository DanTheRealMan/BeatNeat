"""The main window's background jobs: the QThread workers and their cancellation token.

Each worker is a ``QObject`` moved to its own ``QThread`` by the window and started through
``thread_lifetime.start_worker``; it reports through queued signals and never touches a widget.
``ScanCancellationToken`` is the cooperative stop every job checks between files. The protocols and
factory aliases are what the window takes in its constructor (tests pass fakes): fingerprint
adapters, identification runners, cover art gateways and artwork services.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast

from PySide6.QtCore import QObject, Signal, Slot

from beatneat.application.artwork_mutation import ArtworkMutationReceipt
from beatneat.application.artwork_service import (
    ArtworkCandidate,
    ArtworkDiscovery,
    ArtworkDiscoveryService,
)
from beatneat.application.audio_integrity import AudioIntegrityAuditService
from beatneat.application.exact_duplicate_service import ExactDuplicateAnalysisService
from beatneat.application.external_edits import collect_external_edits
from beatneat.application.fingerprint_service import FingerprintAdapter, FingerprintService
from beatneat.application.home_overview import plural
from beatneat.application.identification_service import (
    IdentificationOutcome,
    failed_research_outcome,
)
from beatneat.application.job_checkpoints import JobCheckpointStore, make_checkpoint
from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.manual_research import manual_research
from beatneat.application.scan_service import ScanService
from beatneat.automation.full_auto_recovery import CapacityPause, unwritten
from beatneat.config import UserSettings
from beatneat.db.repositories import InventoryRecord
from beatneat.domain.pipeline import FingerprintState
from beatneat.domain.scope import OperationScope
from beatneat.installation_guard import check_installation_admission, installation_changed
from beatneat.providers.artwork import ArtworkImageBytes
from beatneat.providers.coverartarchive import CoverArtRelease
from beatneat.providers.http import tagged_cancellation
from beatneat.ui.gui_thread_priority import long_lived_build
from beatneat.ui.server_full_auto import ServerFullAuto
from beatneat.ui.window_text import safe_status_error

if TYPE_CHECKING:
    from beatneat.application.artwork_projection import ArtworkProjectionResult
    from beatneat.application.saved_covers import SavedCover
    from beatneat.automation.service import AutomationService


class ScanCancellationToken:
    """Thread-safe cooperative cancel, pause, resume, and safe-stop token."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._resume_event = threading.Event()
        self._resume_event.set()
        self._stop_after_current = threading.Event()
        self._paused_boundary = threading.Event()
        self._discard = threading.Event()

    def request_discard(self) -> None:
        """0.8.61: the job's end is a Cancel: its progress (and a server run's saved position)
        is discarded, not kept for Continue. It does not end the job by itself."""

        self._discard.set()

    @property
    def discard_requested(self) -> bool:
        return self._discard.is_set()

    def request_cancel(self) -> None:
        """Ask the scan service to stop at its next safe cancellation point."""
        self._event.set()

    def is_cancelled(self) -> bool:
        """Return whether cancellation has been requested."""
        return self._event.is_set() or installation_changed()

    def request_pause(self) -> None:
        """Pause before the next safe unit of work begins."""

        self._resume_event.clear()

    def request_resume(self) -> None:
        """Release a worker paused at a safe boundary."""

        self._resume_event.set()

    def is_pause_requested(self) -> bool:
        """Return whether the next safe boundary should hold the worker."""

        return not self._resume_event.is_set()

    def request_stop_after_current(self) -> None:
        """Finish the active unit, then leave remaining work resumable."""

        self._stop_after_current.set()
        self._resume_event.set()

    def should_stop_after_current(self) -> bool:
        return self._stop_after_current.is_set()

    def wait_for_permission(self, *, on_paused: Callable[[], None] | None = None) -> bool:
        """Wait at a pause boundary and return whether another unit may start."""

        if self.is_cancelled() or self.should_stop_after_current():
            return False
        pause_announced = False
        while not self._resume_event.wait(timeout=0.05):
            self._paused_boundary.set()
            if not pause_announced and on_paused is not None:
                on_paused()
                pause_announced = True
            if self.is_cancelled() or self.should_stop_after_current():
                self._paused_boundary.clear()
                return False
        self._paused_boundary.clear()
        return not self.is_cancelled() and not self.should_stop_after_current()

    def wait_until_paused(self, *, timeout: float) -> bool:
        """Testing/coordination hook proving the worker reached a safe pause boundary."""

        return self._paused_boundary.wait(timeout)

    def checkpoint(self) -> bool:
        """A safe point between two items (0.8.22): hold here while the job is paused,
        then say whether it should end (cancelled, or stopped after the current item).

        Only a worker thread holds; on the GUI thread (a synchronous test worker) it never
        waits, so a paused job cannot freeze the window.
        """

        if threading.current_thread() is not threading.main_thread():
            return not self.wait_for_permission()
        return self.is_cancelled() or self.should_stop_after_current()


class PausingCancellation:
    """A cancellation signal whose every check is a safe point between two items (0.8.22 part
    S): a service that asks it before each item holds there while its job is paused."""

    def __init__(self, token: ScanCancellationToken) -> None:
        self._token = token

    def is_cancelled(self) -> bool:
        return self._token.checkpoint()


class ScanWorker(QObject):
    """QObject wrapper that lets the scan service run outside the UI thread."""

    progress = Signal(object)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        service: ScanService,
        scope: OperationScope | None,
        cancellation_token: ScanCancellationToken,
        *,
        job_id: str | None = None,
    ) -> None:
        super().__init__()
        if (scope is None) == (job_id is None):
            raise ValueError("Scan worker requires exactly one new scope or resumable job ID.")
        self._service = service
        self._scope = scope
        self._job_id = job_id
        self._cancellation_token = cancellation_token

    @Slot()
    def run(self) -> None:
        """Run the scan and convert ordinary exceptions to a queued failure signal."""
        try:
            check_installation_admission()
            result = (
                self._service.resume(
                    self._job_id,
                    progress_callback=self.progress.emit,
                    cancellation_token=self._cancellation_token,
                )
                if self._job_id is not None
                else self._service.scan(
                    cast(OperationScope, self._scope),
                    progress_callback=self.progress.emit,
                    cancellation_token=self._cancellation_token,
                )
            )
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)
            return
        self.finished.emit(result)


class ExactDuplicateWorker(QObject):
    """Run bounded exact-byte verification outside the GUI thread."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        service: ExactDuplicateAnalysisService,
        fingerprint_digest: str,
        cancellation_token: ScanCancellationToken,
        duration_ms: int | None = None,
    ) -> None:
        super().__init__()
        self._service = service
        self._fingerprint_digest = fingerprint_digest
        self._duration_ms = duration_ms
        self._cancellation_token = cancellation_token

    @Slot()
    def run(self) -> None:
        try:
            check_installation_admission()
            result = self._service.classify(
                self._fingerprint_digest,
                duration_ms=self._duration_ms,
                is_cancelled=self._cancellation_token.is_cancelled,
            )
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)
            return
        self.finished.emit(result)


class FingerprintWorker(QObject):
    """Run selected local fingerprints outside the GUI thread."""

    file_started = Signal(int, int, str)
    progress = Signal(int, int, str)
    finished = Signal(int, int, int, bool)
    failed = Signal(str)

    def __init__(
        self,
        service: FingerprintService,
        paths: tuple[Path, ...],
        cancellation_token: ScanCancellationToken,
    ) -> None:
        super().__init__()
        self._service = service
        self._paths = paths
        self._cancellation_token = cancellation_token

    @Slot()
    def run(self) -> None:
        """Fingerprint the immutable selected paths and summarize terminal states."""
        ready = blocked = failed = 0
        try:
            check_installation_admission()
            for index, path in enumerate(self._paths, start=1):
                # 0.8.22: Pause holds here, between two files.
                if self._cancellation_token.checkpoint():
                    self.finished.emit(ready, blocked, failed, True)
                    return
                self.file_started.emit(index, len(self._paths), str(path))
                record = self._service.fingerprint_file(path)
                # 0.7.96 part B: a clip too short to fingerprint is done, not failed.
                if record.fingerprint_state in {FingerprintState.READY, FingerprintState.TOO_SHORT}:
                    ready += 1
                elif record.fingerprint_state is FingerprintState.BLOCKED:
                    blocked += 1
                else:
                    failed += 1
                self.progress.emit(index, len(self._paths), str(path))
                if self._cancellation_token.is_cancelled():
                    self.finished.emit(ready, blocked, failed, True)
                    return
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)
            return
        self.finished.emit(ready, blocked, failed, False)


type FingerprintAdapterFactory = Callable[[str], FingerprintAdapter]


class IdentificationRunner(Protocol):
    """Worker-facing identification boundary."""

    def identify(
        self,
        path: Path,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> IdentificationOutcome: ...


type IdentificationServiceFactory = Callable[[UserSettings], IdentificationRunner]


class CoverArtMetadataGateway(Protocol):
    """Worker-facing metadata-only Cover Art Archive boundary."""

    def release(
        self,
        release_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> CoverArtRelease: ...


type CoverArtGatewayFactory = Callable[[UserSettings], CoverArtMetadataGateway]


class ArtworkService(Protocol):
    """Worker-facing bounded multi-source artwork boundary."""

    def discover(
        self,
        release_id: str | None,
        *,
        artist: str | None = None,
        album: str | None = None,
        title: str | None = None,
        context_id: str | None = None,
        release_group_id: str | None = None,
        source_path: Path | None = None,
        alternate_release_ids: tuple[str, ...] = (),
        is_cancelled: Callable[[], bool] | None = None,
        load_previews: bool = True,
    ) -> ArtworkDiscovery | CoverArtRelease: ...

    def fetch_full_resolution(
        self, discovery: ArtworkDiscovery, candidate: ArtworkCandidate
    ) -> ArtworkImageBytes: ...


type ArtworkServiceFactory = Callable[[UserSettings], ArtworkService]


class IdentificationWorker(QObject):
    """Run selected provider identifications outside the GUI thread."""

    progress = Signal(int, int, str)
    file_started = Signal(int, int, str)
    stage = Signal(int, int, str, str)
    # A track research could not go through, and why.
    left_out = Signal(str, str)
    finished = Signal(int, int, int, int, int, str)
    failed = Signal(str)

    def __init__(
        self,
        service_factory: Callable[[], IdentificationRunner],
        paths: tuple[Path, ...],
        cancellation_token: ScanCancellationToken,
        *,
        maximum_parallel_tracks: int = 1,
    ) -> None:
        super().__init__()
        if not 1 <= maximum_parallel_tracks <= 3:
            raise ValueError("Identification parallelism must be between one and three tracks.")
        self._service_factory = service_factory
        self._paths = paths
        self._cancellation_token = cancellation_token
        self._maximum_parallel_tracks = maximum_parallel_tracks
        self.stopped_because = ""

    @Slot()
    def run(self) -> None:
        """Identify immutable selected paths and summarize controlled terminal outcomes."""
        review_candidates = current_matches = unresolved = blocked = failed = 0
        if self._cancellation_token.is_cancelled():
            self.finished.emit(
                review_candidates, current_matches, unresolved, blocked, failed, "cancelled"
            )
            return
        try:
            check_installation_admission()
            for start in range(0, len(self._paths), self._maximum_parallel_tracks):
                if not self._cancellation_token.wait_for_permission():
                    termination = (
                        "cancelled" if self._cancellation_token.is_cancelled() else "stopped"
                    )
                    self.finished.emit(
                        review_candidates,
                        current_matches,
                        unresolved,
                        blocked,
                        failed,
                        termination,
                    )
                    return
                indexed_paths = tuple(
                    enumerate(
                        self._paths[start : start + self._maximum_parallel_tracks],
                        start=start + 1,
                    )
                )
                services: list[tuple[int, Path, IdentificationRunner]] = []
                for index, path in indexed_paths:
                    service = self._service_factory()
                    self.file_started.emit(index, len(self._paths), str(path))
                    progress_setter = getattr(service, "set_progress_callback", None)
                    if callable(progress_setter):
                        progress_setter(
                            lambda stage, current=index, current_path=path: self.stage.emit(
                                current,
                                len(self._paths),
                                str(current_path),
                                stage,
                            )
                        )
                    services.append((index, path, service))
                with ThreadPoolExecutor(
                    max_workers=len(services),
                    thread_name_prefix="identification-track",
                ) as executor:
                    futures = [
                        (
                            index,
                            path,
                            executor.submit(self._research, service, path),
                        )
                        for index, path, service in services
                    ]
                    outcomes = [(index, path, future.result()) for index, path, future in futures]
                for index, path, outcome in outcomes:
                    if outcome.lookups_off:
                        # 0.9.10: switched off on the way; the rest was not looked up.
                        self.stopped_because = outcome.summary
                    if outcome.disposition == "cancelled":
                        self.finished.emit(
                            review_candidates,
                            current_matches,
                            unresolved,
                            blocked,
                            failed,
                            "cancelled",
                        )
                        return
                    if outcome.disposition == "review_required":
                        review_candidates += outcome.candidate_count
                    elif outcome.disposition == "current_metadata":
                        current_matches += 1
                    elif outcome.disposition == "unresolved":
                        unresolved += 1
                    elif outcome.disposition in {"blocked", "stale_source"}:
                        blocked += 1
                    else:
                        failed += 1
                    self.progress.emit(index, len(self._paths), str(path))
                if self._cancellation_token.should_stop_after_current():
                    self.finished.emit(
                        review_candidates,
                        current_matches,
                        unresolved,
                        blocked,
                        failed,
                        "stopped",
                    )
                    return
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)
            return
        self.finished.emit(
            review_candidates, current_matches, unresolved, blocked, failed, "completed"
        )

    def _research(self, service: IdentificationRunner, path: Path) -> IdentificationOutcome:
        """Research one track. One that can't be researched (its fingerprint or its record went
        away while the run was on its way, an error nobody expected) is a failed track, as in
        ``library.identify``: it used to end the run for all the tracks after it."""

        try:
            return manual_research(
                service.identify, path, is_cancelled=self._cancellation_token.is_cancelled
            )
        except Exception as error:
            self.left_out.emit(str(path), str(error) or type(error).__name__)
            return failed_research_outcome("Identification", error)


class CoverArtMetadataWorker(QObject):
    """Load one bounded ranked artwork discovery outside the GUI thread."""

    finished = Signal(object, object)
    failed = Signal(object, str)
    cancelled = Signal(object)
    progress = Signal(object, str)
    candidates_changed = Signal(object, object)

    def __init__(
        self,
        service_factory: Callable[[], ArtworkService],
        release_id: str | None,
        *,
        artist: str,
        album: str | None,
        title: str,
        context_id: str,
        release_group_id: str | None,
        alternate_release_ids: tuple[str, ...],
        request_token: ArtworkRequestToken,
        cancellation_token: ScanCancellationToken,
        source_path: Path | None = None,
        release_date: str | None = None,
        original_release_date: str | None = None,
        album_artist: str | None = None,
        reviewer_album: bool = False,
        candidate_discogs: bool | None = None,
    ) -> None:
        super().__init__()
        self._service_factory = service_factory
        self._release_id = release_id
        # 0.7.87: a reviewer's discovery of a candidate asks the Discogs sources too
        # (artwork_candidate_discogs_sources).
        self._candidate_discogs = candidate_discogs
        self._release_date = release_date
        self._original_release_date = original_release_date
        # 0.7.30: a manual-values candidate's album is the reviewer's (artwork_service).
        self._album_artist = album_artist
        self._reviewer_album = reviewer_album
        self._artist = artist
        self._album = album
        self._title = title
        self._context_id = context_id
        self._release_group_id = release_group_id
        self._source_path = source_path
        self._alternate_release_ids = alternate_release_ids
        self._request_token = request_token
        self._cancellation_token = cancellation_token

    @Slot()
    def run(self) -> None:
        if self._cancellation_token.is_cancelled():
            self.cancelled.emit(self._request_token)
            return
        try:
            check_installation_admission()
            self.progress.emit(self._request_token, "Preparing the bounded artwork search.")
            service = self._service_factory()
            self.progress.emit(
                self._request_token,
                "Querying independent artwork providers in parallel and validating provenance.",
            )
            result: ArtworkDiscovery | CoverArtRelease
            if isinstance(service, ArtworkDiscoveryService):
                result = service.discover(
                    self._release_id,
                    artist=self._artist,
                    album=self._album,
                    title=self._title,
                    context_id=self._context_id,
                    release_group_id=self._release_group_id,
                    source_path=self._source_path,
                    alternate_release_ids=self._alternate_release_ids,
                    release_date=self._release_date,
                    original_release_date=self._original_release_date,
                    album_artist=self._album_artist,
                    reviewer_album=self._reviewer_album,
                    candidate_discogs=self._candidate_discogs,
                    # 0.7.90 (part B): a person waits for this search: interactive for the
                    # shared provider rate limiters (it goes before batch work).
                    is_cancelled=tagged_cancellation(
                        self._cancellation_token.is_cancelled, "interactive"
                    ),
                    on_source_outcome=lambda outcome: self.progress.emit(
                        self._request_token,
                        f"{outcome.source}: {outcome.state.replace('_', ' ')} · {outcome.summary}",
                    ),
                    on_candidates_changed=lambda candidates: self.candidates_changed.emit(
                        self._request_token, candidates
                    ),
                )
            else:
                result = service.discover(
                    self._release_id,
                    artist=self._artist,
                    album=self._album,
                    title=self._title,
                    context_id=self._context_id,
                )
            if isinstance(result, ArtworkDiscovery):
                self.progress.emit(
                    self._request_token,
                    f"Ranking {plural(len(result.candidates), 'validated artwork candidate')}.",
                )
            else:
                self.progress.emit(
                    self._request_token,
                    "Cover Art Archive returned "
                    f"{plural(len(result.ranked_images), 'ranked image')}.",
                )
        except Exception as exc:
            if self._cancellation_token.is_cancelled():
                self.cancelled.emit(self._request_token)
                return
            self.failed.emit(self._request_token, str(exc) or type(exc).__name__)
            return
        if self._cancellation_token.is_cancelled():
            self.cancelled.emit(self._request_token)
            return
        self.finished.emit(self._request_token, result)


@dataclass(frozen=True, slots=True)
class ArtworkRequestToken:
    """Immutable identity for one discovery or full-image worker response."""

    generation: int
    operation: Literal["discovery", "full", "embed", "bundle"]
    review_path: Path
    review_candidate_id: str
    release_id: str | None
    image_id: int | None = None
    expected_url: str | None = None
    provider_key: str | None = None
    provider_name: str | None = None
    provider_url: str | None = None
    context_id: str | None = None


class ArtworkFullImageWorker(QObject):
    """Fetch one selected original image only after an explicit user click."""

    finished = Signal(object, object)
    failed = Signal(object, str)
    cancelled = Signal(object)

    def __init__(
        self,
        service_factory: Callable[[], ArtworkService],
        discovery: ArtworkDiscovery,
        candidate: ArtworkCandidate,
        request_token: ArtworkRequestToken,
        cancellation_token: ScanCancellationToken,
    ) -> None:
        super().__init__()
        self._service_factory = service_factory
        self._discovery = discovery
        self._candidate = candidate
        self._request_token = request_token
        self._cancellation_token = cancellation_token

    @Slot()
    def run(self) -> None:
        if self._cancellation_token.is_cancelled():
            self.cancelled.emit(self._request_token)
            return
        try:
            check_installation_admission()
            service = self._service_factory()
            if isinstance(service, ArtworkDiscoveryService):
                result = service.fetch_full_resolution(
                    self._discovery,
                    self._candidate,
                    is_cancelled=self._cancellation_token.is_cancelled,
                )
            else:
                result = service.fetch_full_resolution(self._discovery, self._candidate)
        except Exception as exc:
            if self._cancellation_token.is_cancelled():
                self.cancelled.emit(self._request_token)
                return
            self.failed.emit(self._request_token, str(exc) or type(exc).__name__)
            return
        if self._cancellation_token.is_cancelled():
            self.cancelled.emit(self._request_token)
            return
        self.finished.emit(self._request_token, result)


class ArtworkMutationWorker(QObject):
    """Commit or undo one verified artwork transaction outside the GUI thread."""

    progress = Signal(object)
    external_edits = Signal(object)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        action: Callable[
            ..., ArtworkMutationResult | ArtworkMutationReceipt | ArtworkProjectionResult | None
        ],
        *,
        accepts_progress: bool = False,
    ) -> None:
        super().__init__()
        self._action = action
        self._accepts_progress = accepts_progress

    @Slot()
    def run(self) -> None:
        try:
            check_installation_admission()
            with collect_external_edits() as edits:
                try:
                    result = (
                        self._action(self.progress.emit)
                        if self._accepts_progress
                        else self._action()
                    )
                finally:
                    if edits:
                        self.external_edits.emit(edits)
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)


class FileMutationWorker(QObject):
    """Commit or undo one verified managed-tag/path transaction off the GUI thread."""

    progress = Signal(int, int, str)
    external_edits = Signal(object)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, action: Callable[..., object], *, accepts_progress: bool = False) -> None:
        super().__init__()
        self._action = action
        self._accepts_progress = accepts_progress

    @Slot()
    def run(self) -> None:
        try:
            check_installation_admission()
            with collect_external_edits() as edits:
                try:
                    result = (
                        self._action(
                            lambda completed, total, path: self.progress.emit(
                                completed, total, path
                            )
                        )
                        if self._accepts_progress
                        else self._action()
                    )
                finally:
                    if edits:
                        self.external_edits.emit(edits)
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)


class FilePreflightWorker(QObject):
    """Prepare an exact file-write preview without blocking the interface."""

    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, action: Callable[[], object]) -> None:
        super().__init__()
        self._action = action

    @Slot()
    def run(self) -> None:
        try:
            check_installation_admission()
            self.finished.emit(self._action())
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)


class FullAutoWorker(QObject):
    """Run one explicitly confirmed Full Auto batch outside the GUI thread."""

    progress = Signal(int, int, str)
    activity_event = Signal(object)
    external_edits = Signal(object)
    companion_preview = Signal(object)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        service: AutomationService | ServerFullAuto,
        paths: tuple[Path, ...],
        cancellation_token: ScanCancellationToken,
    ) -> None:
        super().__init__()
        self._service = service
        self._paths = paths
        self._cancellation_token = cancellation_token
        self._companion_decision = threading.Event()
        self._companions_confirmed = False
        self.confirm_selection = False
        self.capacity_store: JobCheckpointStore | None = None
        self.capacity_total: int | None = None
        self.raise_limits = False
        self.change_anyway = False
        self._write_boundary = threading.Lock()
        self._entering_write = False

    def abandon_server_preview(self) -> bool:
        with self._write_boundary:
            if self._entering_write:
                return False
            self._cancellation_token.request_cancel()
            return True

    def answer_companion_preview(self, confirmed: bool) -> None:
        """The GUI supplies a decision without calling any worker-thread Qt methods."""

        self._companions_confirmed = confirmed
        self._companion_decision.set()

    @Slot()
    def run(self) -> None:
        try:
            check_installation_admission()
            from beatneat.automation.full_auto_selection import FullAutoSelection
            from beatneat.automation.service import AutomationService

            selection = (
                FullAutoSelection(self._service, self._paths)
                if isinstance(self._service, AutomationService)
                else None
            )
            alternate_selection = None
            preview = (
                selection.preview(self._cancellation_token.is_cancelled, self.activity_event.emit)
                if selection
                else self._service.preview_full_auto(list(self._paths))
            )
            if self._cancellation_token.is_cancelled():
                self.finished.emit({"count": 0, "cancelled": True})
                return
            authority = cast(dict[str, Any], preview.get("preview") or {})
            cue_holds = list(authority.get("cue_sheet_holds", []))
            if nested := authority.get("full_auto"):
                authority = nested
                cue_holds.extend(authority.get("cue_sheet_holds", []))
            holds = authority.get("media_server_review_holds", [])
            held_count = authority.get("held_count", len(holds))
            servers = authority.get("servers")
            alternate = None
            if (
                holds
                and not nested
                and not isinstance(self._service, ServerFullAuto)
                and hasattr(self._service, "full_auto_history_choice")
            ):
                with self._service.full_auto_history_choice(True):
                    if selection:
                        alternate_selection = FullAutoSelection(self._service, self._paths)
                        alternate = alternate_selection.preview(
                            self._cancellation_token.is_cancelled, self.activity_event.emit
                        )
                        if self._cancellation_token.is_cancelled():
                            self.finished.emit({"count": 0, "cancelled": True})
                            return
                    else:
                        alternate = self._service.preview_full_auto(list(self._paths))
                # Show possible moves too, before asking about the risk. The original
                # preview remains the authority until the user explicitly opts in.
                # The server choice can change which song carries a folder's files.
                # Merge display rows only. Both executable previews remain untouched.
                safe = authority
                authority = dict(alternate["preview"])
                for key in (
                    "companion_moves",
                    "numbered_names",
                    "album_undo_groups",
                    "folder_image_holds",
                    "folder_rests",
                    "playlist_review_holds",
                    "cue_sheet_holds",
                ):
                    extra = authority.get(key, ())
                    authority[key] = [
                        *extra,
                        *(row for row in safe.get(key, ()) if row not in extra),
                    ]
                cue_holds = authority["cue_sheet_holds"]
            companions = [
                group
                for group in authority.get("companion_moves", [])
                if group.get("companions")
                or group.get("retains_album_companions")
                or group.get("path_change_hold")
                or group.get("lyrics_notes")
            ]
            albums = authority.get("album_undo_groups", [])
            numbers = authority.get("numbered_names", [])
            companions.extend({**row, "companions": []} for row in numbers)
            companions.extend(
                {"path": hold["path"], "path_change_hold": hold["reason"], "companions": []}
                for hold in authority.get("folder_image_holds", ())
            )
            image_notes = authority.get("folder_image_notes")
            album_years = authority.get("album_years")
            artist_note = preview.get("song_artists_note")
            version_note = preview.get("tag_version_note")
            folder_rests = authority.get("folder_rests", [])
            staying = preview.get("staying_files", [])
            playlist_holds = authority.get("playlist_review_holds", [])
            files_move_along = any(folder["count"] for folder in folder_rests)
            # Larger selections have one question after the whole preview and space check.
            space = preview.get("space")
            whole = (
                self.confirm_selection
                or bool(holds)
                or len(self._paths) > 256
                or bool(preview.get("recovery_notice"))
                or bool(space and (space.room or space.conversions))
            )
            if (
                whole
                or companions
                or files_move_along
                or albums
                or playlist_holds
                or cue_holds
                or image_notes
            ):
                self.companion_preview.emit(
                    {
                        "companions": companions,
                        "albums": albums,
                        **({"selected_tracks": self._paths} if whole else {}),
                        "space": space,
                        "recovery_notice": preview.get("recovery_notice"),
                        "alternate_space": alternate.get("space") if alternate else None,
                        **({"album_years": album_years} if album_years else {}),
                        **({"folder_image_notes": image_notes} if image_notes else {}),
                        **({"song_artists_note": artist_note} if artist_note else {}),
                        **({"tag_version_note": version_note} if version_note else {}),
                        "playlist_holds": playlist_holds,
                        "media_server_review_holds": holds,
                        "held_count": held_count,
                        "servers": servers,
                        "offer_history_choice": alternate is not None,
                        **({"folder_rests": folder_rests} if folder_rests else {}),
                        **({"staying_files": staying} if staying else {}),
                        **({"cue_sheet_holds": cue_holds} if cue_holds else {}),
                        **(
                            {"media_server_warning": authority["media_server_warning"]}
                            if authority.get("media_server_warning")
                            else {}
                        ),
                    }
                    if whole
                    or albums
                    or album_years
                    or image_notes
                    or artist_note
                    or folder_rests
                    or staying
                    or playlist_holds
                    or cue_holds
                    or authority.get("media_server_warning")
                    else companions
                )
                while not self._companion_decision.wait(0.1):
                    if self._cancellation_token.is_cancelled():
                        break
                if not self._companions_confirmed or self._cancellation_token.is_cancelled():
                    self.finished.emit(
                        {
                            "count": len(self._paths),
                            "applied_count": 0,
                            "failed_count": 0,
                            "cancelled": True,
                            "companion_confirmation_cancelled": (
                                self._companion_decision.is_set() and not self._companions_confirmed
                            ),
                        }
                    )
                    return
            if (
                self._cancellation_token.is_cancelled()
                or self._cancellation_token.should_stop_after_current()
            ):
                self.finished.emit({"count": 0, "cancelled": True})
                return
            if isinstance(self._service, ServerFullAuto):
                with self._write_boundary:
                    cancelled = self._cancellation_token.is_cancelled()
                    self._entering_write = not cancelled
                if cancelled:
                    self.finished.emit({"count": 0, "cancelled": True})
                    return
                self.finished.emit(
                    self._service.execute(
                        self._paths,
                        str(preview["confirmation_id"]),
                        progress=self.progress.emit,
                        control=self._server_control,
                        completed=self.activity_event.emit,
                    )
                )
                return
            from contextlib import nullcontext

            use_alternate = alternate is not None and self.change_anyway
            if use_alternate and alternate is not None:
                preview = alternate
                selection = alternate_selection
            with self._service.full_auto_history_choice(True) if use_alternate else nullcontext():
                callbacks: dict[str, Any] = dict(
                    progress=lambda completed, total, path: self.progress.emit(
                        completed, total, str(path)
                    ),
                    is_cancelled=self._cancellation_token.is_cancelled,
                    wait_for_permission=self._wait_for_permission,
                    event_callback=self.activity_event.emit,
                )
                with collect_external_edits() as edits:
                    try:
                        if selection:
                            result = selection.execute(raise_limits=self.raise_limits, **callbacks)
                        else:
                            result = self._service.execute_full_auto(
                                list(self._paths),
                                confirmation_id=preview["confirmation_id"],
                                **callbacks,
                            )
                    finally:
                        if edits:
                            self.external_edits.emit(edits)
            self.keep_capacity_queue(result)
            self.finished.emit(result)
        except CapacityPause as pause:
            result = dict(
                count=len(self._paths),
                cancelled=True,
                stop_reason="recovery_capacity_blocked",
                recovery_capacity_block=pause.details,
                recovery_message=str(pause),
                cleanup_preview=pause.cleanup,
            )
            self.keep_capacity_queue(result)
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)

    def keep_capacity_queue(self, result: dict[str, Any]) -> None:
        """Persist large selections here, before the queued delivery reaches the window."""
        if not self.capacity_store or result.get("stop_reason") != "recovery_capacity_blocked":
            return
        start = int(result.get("capacity_offset", 0))
        rows = result.get("capacity_items", result.get("items", ()))
        done = {Path(row["path"]) for row in rows if not unwritten(row)}
        left = tuple(path for path in self._paths[start:] if path not in done)
        if not left:
            return
        saved = make_checkpoint(
            "full_auto",
            left,
            total=self.capacity_total or len(self._paths),
            unit="tracks",
            label="Full Auto",
        )
        result["capacity_left"] = left
        result["capacity_checkpoint"] = saved
        result["capacity_saved"] = (
            self.capacity_store.save(saved) or not self.capacity_store.durable
        )

    def _server_control(self) -> str | None:
        # 0.8.61: ending after the current track keeps the tracks left (a Pause, or the window
        # closing) and pauses the server's run; only a Cancel cancels it (and discards them).
        token = self._cancellation_token
        if token.should_stop_after_current():
            return "pause"
        if token.is_cancelled():
            return "cancel" if token.discard_requested else "pause"
        return "pause" if token.is_pause_requested() else None

    def _wait_for_permission(self) -> bool:
        pause_announced = False

        def announce_pause() -> None:
            nonlocal pause_announced
            pause_announced = True
            self.activity_event.emit({"event": "batch_paused"})

        allowed = self._cancellation_token.wait_for_permission(on_paused=announce_pause)
        if pause_announced and allowed:
            self.activity_event.emit({"event": "batch_resumed"})
        return allowed


@dataclass(frozen=True, slots=True)
class ArtworkMutationResult:
    """A committed artwork write plus the state of its inventory projection."""

    receipt: ArtworkMutationReceipt
    projection_pending: bool = False
    cohort_receipts: tuple[ArtworkMutationReceipt, ...] = ()
    projection_pending_paths: tuple[Path, ...] = ()
    partial_failure: str | None = None
    # The primary receipt controls its Undo button. A group can include covers confirmed
    # under different backup settings, so its completion message needs the count too.
    backup_retained: bool | None = None
    backups_retained_count: int | None = None
    # Why a backup had to stay after all, and where it is.
    backup_notices: tuple[str, ...] = ()
    # A bundled cover can finish while the startup read still lists it as waiting.
    bundled_cover: SavedCover | None = None


class MaintenanceWorker(QObject):
    """Run one bounded maintenance or update action outside the GUI thread."""

    progress = Signal(int, int, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, action: Callable[..., object], *, accepts_progress: bool = False) -> None:
        super().__init__()
        self._action = action
        self._accepts_progress = accepts_progress

    @Slot()
    def run(self) -> None:
        try:
            check_installation_admission()
            result = (
                self._action(
                    lambda completed, total, path: self.progress.emit(completed, total, path)
                )
                if self._accepts_progress
                else self._action()
            )
            self.finished.emit(result)
        except Exception as exc:
            self.failed.emit(
                (str(exc) or type(exc).__name__) if self._accepts_progress else type(exc).__name__
            )


class AudioIntegrityWorker(QObject):
    """Run a bounded selected-file integrity audit outside the GUI thread."""

    file_started = Signal(int, int, str)
    progress = Signal(int, int, str)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        service: AudioIntegrityAuditService,
        records: tuple[InventoryRecord, ...],
        cancellation_token: ScanCancellationToken,
    ) -> None:
        super().__init__()
        self._service = service
        self._records = records
        self._cancellation_token = cancellation_token

    @Slot()
    def run(self) -> None:
        try:
            check_installation_admission()
            self.finished.emit(
                self._service.audit(
                    self._records,
                    # 0.8.22: the audit asks before each file, so Pause holds there.
                    PausingCancellation(self._cancellation_token),
                    started=lambda index, total, path: self.file_started.emit(
                        index, total, str(path)
                    ),
                    progress=lambda completed, total, path: self.progress.emit(
                        completed, total, str(path)
                    ),
                )
            )
        except Exception as exc:
            self.failed.emit(type(exc).__name__)


class LibraryProcessingWorker(QObject):
    """Run one end-to-end proposal-preparation pipeline outside the GUI thread."""

    prepared = Signal(object, int)
    progress = Signal(object)
    finished = Signal(object)
    failed = Signal(str)

    def __init__(
        self,
        service: LibraryProcessingService,
        paths: tuple[Path, ...] | Callable[[], tuple[Path, ...]],
        cancellation_token: ScanCancellationToken,
        *,
        resume_completed_units: int = 0,
    ) -> None:
        super().__init__()
        self._service = service
        self._paths = paths
        self._cancellation_token = cancellation_token
        self._resume_completed_units = resume_completed_units

    @Slot()
    def run(self) -> None:
        try:
            check_installation_admission()
            paths = self._paths
            if callable(paths):
                with long_lived_build():
                    paths = paths()
                    self.prepared.emit(frozenset(paths), len(paths))
            self.finished.emit(
                self._service.process(
                    paths,
                    self._cancellation_token,
                    progress=self.progress.emit,
                    resume_completed_units=self._resume_completed_units,
                )
            )
        except Exception as exc:
            self.failed.emit(safe_status_error(str(exc)))
