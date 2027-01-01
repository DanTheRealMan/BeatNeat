"""End-to-end read-only Library processing through proposal-ready evidence."""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from itertools import batched
from pathlib import Path
from threading import Lock
from typing import Any, Final, Literal, Protocol, cast

from sqlalchemy import select

from beatneat.application.album_rules_version import first_seen
from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.audio_integrity import AUDIT_VERSION as AUDIT_VERSION
from beatneat.application.audio_integrity import (
    AudioIntegrityAuditService,
    audit_version_current,
)
from beatneat.application.deep_research_service import (
    album_before_single_may_change,
    album_part_may_change,
    earlier_album_guards_may_change,
    hits_collection_may_change,
    later_album_guards_may_change,
    official_first_release_may_change,
    same_year_albums_may_change,
    settled_deep_research_resolver_versions,
    standard_edition_bonus_may_change,
    tagged_live_album_may_change,
    year_only_album_may_change,
)
from beatneat.application.fingerprint_service import (
    FingerprintService,
    has_unavailable_fingerprint_anchor,
    is_outdated_failure,
)
from beatneat.application.identification_service import (
    IdentificationOutcome,
    failed_research_outcome,
    research_tag_pairs,
)
from beatneat.application.library_copies import approved_copies
from beatneat.application.metadata_comparison import metadata_values_differ, review_values_differ
from beatneat.application.proposal_quality import (
    artist_identity_similarity,
    assess_filename_proposal,
    identity_similarity,
)
from beatneat.application.release_policy import (
    CORROBORATING_CATALOG_POLICY_MARKER,
    MIN_CORROBORATED_ORIGINAL_RECORDING_CONFIDENCE,
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    PERFORMER_PRIORITY_POLICY_MARKER,
    PRECISION_GUARDS_POLICY_MARKER,
    VERIFIED_AS_IS_REASON,
    looks_like_compilation_title,
    proposal_requires_original_album_recheck,
)
from beatneat.application.research_failure_memory import ResearchFailureMemory
from beatneat.application.stale_inventory import (
    StaleInventoryRefresh,
    refresh_stale_inventory,
)
from beatneat.application.written_twin import (
    WRITTEN_TWIN_MARKER,
    WrittenTwin,
    candidate_follows_twin,
    decision_blocks_written_twin,
    find_written_twin,
)
from beatneat.audio.media import is_hidden_or_staging_name
from beatneat.db.engine import SessionFactory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import IdentificationRunModel, InventoryRecordModel
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.review_repository import (
    PROVIDER_MATCHES_CURRENT_TAGS_REASON,
    IdentificationReviewRepository,
)
from beatneat.db.reviewer_decision_repository import (
    DECISION_WRITTEN_REASON,
    KEPT_AS_REVIEWED_REASON,
    ReviewerDecisionRepository,
)
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.identification import WRITTEN_TWIN_PROVIDER, CandidateRecord
from beatneat.domain.not_in_library import not_in_library
from beatneat.domain.pipeline import FingerprintState, IdentificationState, ReviewState
from beatneat.providers.http import tagged_cancellation

_AUDIT_BATCH_SIZE = 64
_WORK_PAGE = 500
_MAX_PARALLEL_FINGERPRINT_TRACKS = 3
_MAX_PARALLEL_IDENTIFICATION_TRACKS = 3
_MAX_PARALLEL_DEEP_RESEARCH_TRACKS = 6
_MAX_PARALLEL_ARTWORK_TRACKS = 6
_PROVIDER_HEARTBEAT_SECONDS = 2.0
_PROVIDER_RECOVERY_WAIT_BUDGET_SECONDS = 60.0
# How long one answer of ``fingerprint_lookup_ready`` (0.8.x unreleased) stands.
_FINGERPRINT_READY_SECONDS = 15.0
# A Deep Research run keeps at most eight proposals (``maximum_candidates``).
_SETTLED_CANDIDATE_LIMIT = 16


class _ProviderRecoveryCancelled(RuntimeError):
    """Internal cooperative cancellation while a Full Auto provider lane is cooling down."""


@dataclass(slots=True)
class ProviderRecoveryBudget:
    """One thread-safe provider recovery allowance shared by a complete operation."""

    total_seconds: float = field(default_factory=lambda: _PROVIDER_RECOVERY_WAIT_BUDGET_SECONDS)
    waited_seconds: float = 0.0
    exhaustion_reported: bool = False
    recovery_count: int = 0
    _success_counts: dict[str, int] = field(default_factory=dict, repr=False)
    _lock: Lock = field(default_factory=Lock, repr=False)

    @property
    def remaining_seconds(self) -> float:
        with self._lock:
            return max(0.0, self.total_seconds - self.waited_seconds)

    def consume(self, seconds: float) -> float:
        """Consume no more than the remaining allowance and return the amount consumed."""

        if seconds <= 0:
            return 0.0
        with self._lock:
            consumed = min(seconds, max(0.0, self.total_seconds - self.waited_seconds))
            self.waited_seconds += consumed
            return consumed

    def mark_exhaustion_reported(self) -> bool:
        """Return true exactly once so outage telemetry stays cohort-level."""

        with self._lock:
            if self.exhaustion_reported:
                return False
            self.exhaustion_reported = True
            return True

    def observe_provider_status(self, status: Sequence[Mapping[str, object]]) -> bool:
        """Record a proven recovery without replenishing operation-wide wait time."""

        recovered = False
        with self._lock:
            for item in status:
                provider = " ".join(str(item.get("provider", "")).split()).casefold()
                raw_successes = item.get("success_count", 0)
                if (
                    not provider
                    or isinstance(raw_successes, bool)
                    or not isinstance(raw_successes, (int, float, str))
                ):
                    continue
                try:
                    successes = max(0, int(raw_successes))
                except (TypeError, ValueError):
                    continue
                state = " ".join(str(item.get("state", "")).split()).casefold()
                previous = self._success_counts.get(provider)
                self._success_counts[provider] = max(successes, previous or 0)
                # A concurrent success-counter increment is not recovery proof while the shared
                # circuit is still open. Renewing here lets an intermittent outage repeatedly
                # recreate the complete wait budget and strand a preparation wave behind one
                # track. Require the same observation to prove a closed circuit and a new success.
                if state == "closed" and previous is not None and successes > previous:
                    recovered = True
            if recovered:
                self.recovery_count += 1
        return recovered

    def snapshot(self) -> dict[str, object]:
        """Return bounded recovery telemetry without provider query details."""

        with self._lock:
            return {
                "total_seconds": self.total_seconds,
                "waited_seconds": round(self.waited_seconds, 3),
                "remaining_seconds": round(max(0.0, self.total_seconds - self.waited_seconds), 3),
                "exhaustion_reported": self.exhaustion_reported,
                "provider_recovery_count": self.recovery_count,
            }


class IdentificationProcessor(Protocol):
    def identify(
        self,
        path: Path,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> IdentificationOutcome: ...


class ProcessingCancellation(Protocol):
    def is_cancelled(self) -> bool: ...


class _ResearchCancellation:
    """A run's cancellation whose check names batch research (0.7.90 part B); every other
    attribute (``wait_for_permission`` ...) is the run's own."""

    def __init__(self, inner: ProcessingCancellation) -> None:
        self.inner = inner
        self.is_cancelled = tagged_cancellation(inner.is_cancelled, "research")

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


class ArtworkProcessor(Protocol):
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
    ) -> ArtworkDiscovery: ...


# What a waiting update reports, so a reader never interprets the message's wording.
type WaitKind = Literal[
    "provider_recovery_wait", "provider_recovery_exhausted", "provider_lane_queue"
]
RECOVERY_WAIT: Final[WaitKind] = "provider_recovery_wait"
RECOVERY_EXHAUSTED: Final[WaitKind] = "provider_recovery_exhausted"
LANE_QUEUE: Final[WaitKind] = "provider_lane_queue"


@dataclass(frozen=True, slots=True)
class LibraryProcessingProgress:
    """One bounded, color-independent automated-pipeline progress update.

    ``kind``: a provider recovery wait, its exhausted budget, or tracks queued for a lane;
    None for any other update.
    """

    stage: str
    completed: int
    total: int
    path: Path | None
    message: str
    active: bool = False
    stage_completed: int | None = None
    stage_total: int | None = None
    kind: WaitKind | None = None


@dataclass(frozen=True, slots=True)
class LibraryTrackFailure:
    """One track whose identification or Deep Research raised unexpectedly (0.7.29)."""

    path: Path
    stage: str
    reason: str


@dataclass(frozen=True, slots=True)
class LibraryProcessingResult:
    """Terminal summary for one immutable automated Library path snapshot."""

    requested: int
    audited: int
    fingerprinted: int
    identified: int
    deep_researched: int
    review_candidates: int
    unresolved: int
    blocked_or_failed: int
    cancelled: bool
    artwork_researched: int = 0
    artwork_candidates: int = 0
    audit_reused: int = 0
    reconciled_review_candidates: int = 0
    provider_deferred: int = 0
    # 0.7.18: seconds Deep Research tracks spent queued for shared provider rate-limit slots
    # (not charged to their per-track budget), and tracks a per-track safety limit ended.
    deep_research_limiter_wait_seconds: float = 0.0
    deep_research_timeouts: int = 0
    # 0.7.29: tracks whose research raised unexpectedly. Each was recorded on the track
    # (identification "failed", provider state "failed_terminal", with the reason) and its run
    # released; the batch went on with the other tracks instead of failing as a whole.
    failed_tracks: int = 0
    track_failures: tuple[LibraryTrackFailure, ...] = ()
    # 0.7.29: requested paths named like a hidden file or a BeatNeat staging copy; they
    # are not library tracks and were not processed.
    skipped_hidden_or_staging: int = 0
    # 0.7.36: tracks whose research this pass carried the values written to a byte-identical
    # twin (one ``written-twin`` proposal, no provider request).
    written_twin_carried: int = 0
    # 0.7.38: tracks whose file changed since it was inventoried, rescanned before this pass
    # (``stale_inventory.refresh_stale_inventory``), and such tracks left as they were because a
    # transaction for the file still needs recovery attention.
    stale_inventory_rescanned: int = 0
    stale_inventory_held_for_recovery: int = 0
    # 0.7.96 part B, rule (ct): personal recordings (a personal
    # folder, the private grouping's own tags, a voice-recorder file name without readable
    # tags, personal words in the name) are kept out of research and provider lookups.
    skipped_personal_recordings: int = 0
    # 0.9.10: the lookups were switched off on the way: why the rest was not looked up.
    lookups_off: str | None = field(default=None, metadata={"omit_if_none": True})


@dataclass(frozen=True, slots=True)
class _FailureSource:
    """Only the original fields used by research failure memory, across all phases."""

    path: Path
    size_bytes: int
    modified_time_ns: int
    current_fingerprint_id: int | None
    identification_state: IdentificationState


class LibraryProcessingService:
    """Audit, fingerprint, identify, and deeply research exact inventory paths."""

    def __init__(
        self,
        *,
        session_factory: SessionFactory,
        fingerprint: FingerprintService,
        identification_factory: Callable[[], IdentificationProcessor],
        deep_research_factory: Callable[[], IdentificationProcessor],
        artwork_factory: Callable[[], ArtworkProcessor] | None = None,
        provider_circuit_status: Callable[[], Sequence[Mapping[str, object]]] | None = None,
        deep_research_policy_version: str | None = None,
        trusted_tag_folders: Sequence[str] = (),
        written_twins: Callable[[InventoryRecord], WrittenTwin | None] | None = None,
        personal_recordings: Callable[[InventoryRecord], tuple[str, ...]] | None = None,
        deep_research_lanes: int = _MAX_PARALLEL_DEEP_RESEARCH_TRACKS,
        fingerprint_lookup_ready: Callable[[], bool] | None = None,
        retry_outdated_fingerprints: bool = False,
        repeat_failure_backoff: str = "until_change",
        album_rules_version: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        # 0.8.37 part AC2 (research_tag_match_rerun): a fingerprint match
        # that agrees with the tags is researched again once when the album-choice rules change
        # version (``album_rules_version``); None: never.
        self._album_rules_version = album_rules_version
        self._album_rules_first_seen: datetime | None = None
        # 0.8.37 part AC2 (limitation FA-9, research_repeat_failure_backoff): a track whose
        # research failed the same way twice waits until the app version or the file changes.
        # Lightweight unit-test doubles of the session factory have no memory.
        self._failure_memory: ResearchFailureMemory | None = (
            ResearchFailureMemory(session_factory)
            if repeat_failure_backoff == "until_change"
            and callable(getattr(session_factory, "begin", None))
            else None
        )
        # 0.8.x (unreleased; part Y, fingerprint_retry_outdated_failures = automatic): a file
        # whose fingerprint an older engine failed is fingerprinted again once before research,
        # even when an unavailable anchor made it researchable from its tags.
        self._retry_outdated_fingerprints = retry_outdated_fingerprints
        # 0.8.x (unreleased): whether AcoustID can be asked again now (a key is configured and
        # it is not one AcoustID rejected); None: owed lookups are not retried
        # (``_fingerprint_lookup_owed``).
        self._fingerprint_lookup_ready = fingerprint_lookup_ready
        self._fingerprint_ready_checked: tuple[float, bool] | None = None
        # 0.7.96 part B, ruling ct: the personal markers of a record (None: off).
        self._personal_recordings = personal_recordings
        # 0.7.96 part C (N3, processing_lanes_deep_research): how many tracks the
        # Deep Research stage works on at once (deep_research_lanes, 6 by default).
        self._deep_research_lanes = max(1, int(deep_research_lanes))
        self._fingerprint = fingerprint
        self._identification_factory = identification_factory
        self._deep_research_factory = deep_research_factory
        self._artwork_factory = artwork_factory
        self._provider_circuit_status = provider_circuit_status
        # 0.7.16: the scoring-policy stamp today's Deep Research writes; with it, a completed Deep
        # Research of the exact current source is not repeated just because it ended ambiguous.
        self._deep_research_policy_version = deep_research_policy_version
        self._trusted_tag_folders = tuple(trusted_tag_folders)
        # 0.7.36: the qualifying written twin of a record (``written_twin.find_written_twin``).
        # Lightweight unit-test doubles of the session factory have no transaction contract and
        # no transaction history, so they have no twins.
        if written_twins is not None:
            self._written_twins: Callable[[InventoryRecord], WrittenTwin | None] | None = (
                written_twins
            )
        elif callable(getattr(session_factory, "begin", None)):
            self._written_twins = lambda record: find_written_twin(session_factory, record)
        else:
            self._written_twins = None

    def process(
        self,
        paths: Sequence[Path],
        cancellation: ProcessingCancellation,
        *,
        progress: Callable[[LibraryProcessingProgress], None] | None = None,
        resume_completed_units: int = 0,
        research_artwork: bool = True,
        wait_for_provider_recovery: bool = False,
        provider_recovery_budget: ProviderRecoveryBudget | None = None,
        retry_due_provider_work: bool = False,
    ) -> LibraryProcessingResult:
        """Process a distinct source snapshot without ever changing media bytes or tags.

        ``retry_due_provider_work`` (0.7.27) researches a source again when a provider retry of
        its current research is due (``_current_provider_retry_is_due``), even when that research
        is otherwise settled. Full Auto and ``library.provider_retries.run_due`` pass it: before,
        neither retried such a track, since a due retry only permitted research and nothing else
        asked for it.
        """

        # 0.7.90 (part B): every provider request of this run is batch research for the shared
        # rate limiters (its lanes pass this cancellation along, into their own threads).
        cancellation = _ResearchCancellation(cancellation)
        normalized = tuple(dict.fromkeys(path.absolute() for path in paths))
        if not normalized:
            raise ValueError("Automated Library processing requires at least one file.")
        if not _permission_granted(cancellation):
            return replace(self._result((), 0, 0, 0, 0, cancelled=True), requested=len(normalized))
        # 0.7.29: a hidden file or a BeatNeat staging copy is never processed as a track
        # (inventory 164943, ".Michael Schenker Group - Into the Arena.<operation>.undo-stage.mp3").
        skipped = tuple(path for path in normalized if is_hidden_or_staging_name(path.name))
        hidden = set(skipped)
        selected = tuple(path for path in normalized if path not in hidden)
        for path in skipped:
            _report(
                progress,
                "Audit",
                0,
                len(selected) * 5,
                path,
                "Skipped a hidden file or BeatNeat staging copy; it is not a library track.",
            )
        # 0.8.37 part AC2 (ID-2 b): the album-choice rules version this run works under.
        self._observe_album_rules()
        # Keep the five original phase boundaries: a saved unit still identifies
        # the same stage and file. Only the live records and jobs are paged.
        rescanned = held = 0
        personal: set[Path] = set()
        sources: dict[Path, _FailureSource] = {}
        for part in batched(selected, _WORK_PAGE):
            if cancellation.is_cancelled():
                return replace(
                    self._result((), 0, 0, 0, 0, cancelled=True), requested=len(selected)
                )
            records = self._records(part)
            refresh = self._refresh_stale_inventory(records, progress=progress, total=len(selected))
            rescanned += len(refresh.rescanned)
            held += len(refresh.held_for_recovery)
            if refresh.rescanned:
                records = self._records(part)
            for record in records:
                if self._personal_recordings is not None and self._personal_recordings(record):
                    personal.add(record.path)
                elif self._failure_memory is not None:
                    sources[record.path] = _FailureSource(
                        record.path,
                        record.size_bytes,
                        record.modified_time_ns,
                        record.current_fingerprint_id,
                        record.identification_state,
                    )
        if personal:
            selected = tuple(path for path in selected if path not in personal)
            for path in personal:
                _report(
                    progress,
                    "Audit",
                    0,
                    len(selected) * 5,
                    path,
                    "Skipped a personal recording: kept out of research and provider "
                    "lookups under your Personal recordings setting.",
                )
        result = (
            self._process_selected(
                selected,
                cancellation,
                records_by_path=sources,
                progress=progress,
                resume_completed_units=resume_completed_units,
                research_artwork=research_artwork,
                wait_for_provider_recovery=wait_for_provider_recovery,
                provider_recovery_budget=provider_recovery_budget,
                retry_due_provider_work=retry_due_provider_work,
            )
            if selected
            else self._result((), 0, 0, 0, 0, cancelled=False)
        )
        if skipped:
            result = replace(result, skipped_hidden_or_staging=len(skipped))
        if personal:
            result = replace(result, skipped_personal_recordings=len(personal))
        if rescanned or held:
            result = replace(
                result,
                stale_inventory_rescanned=rescanned,
                stale_inventory_held_for_recovery=held,
            )
        return result

    def _refresh_stale_inventory(
        self,
        records: tuple[InventoryRecord, ...],
        *,
        progress: Callable[[LibraryProcessingProgress], None] | None,
        total: int,
    ) -> StaleInventoryRefresh:
        """Rescan the rows whose file changed since inventory before research (0.7.38).

        Until 0.7.37 such a row was audited as it stood: the audit reported ``stale_inventory``,
        a failure, and Full Auto refused the file as unreadable until it was scanned by hand.
        """

        if not records or not callable(getattr(self._session_factory, "begin", None)):
            # Lightweight unit-test doubles implement only the callable session contract.
            return StaleInventoryRefresh()
        refresh = refresh_stale_inventory(self._session_factory, records)
        total_units = total * 5
        for path in refresh.rescanned:
            _report(
                progress,
                "Audit",
                0,
                total_units,
                path,
                "Rescanned a file that changed since it was inventoried.",
            )
        for path in refresh.held_for_recovery:
            _report(
                progress,
                "Audit",
                0,
                total_units,
                path,
                (
                    "Did not rescan a file that changed since it was inventoried: a transaction "
                    "for it still needs recovery attention (Activity > All journal entries > "
                    "Recovery attention)."
                ),
            )
        return refresh

    def _process_selected(
        self,
        normalized: tuple[Path, ...],
        cancellation: ProcessingCancellation,
        *,
        progress: Callable[[LibraryProcessingProgress], None] | None,
        resume_completed_units: int,
        research_artwork: bool,
        wait_for_provider_recovery: bool,
        provider_recovery_budget: ProviderRecoveryBudget | None,
        retry_due_provider_work: bool,
        records_by_path: dict[Path, _FailureSource],
    ) -> LibraryProcessingResult:
        provider_recovery_lock = Lock()
        recovery_budget = provider_recovery_budget or ProviderRecoveryBudget()
        if self._provider_circuit_status is not None:
            recovery_budget.observe_provider_status(self._provider_circuit_status())
        total_units = len(normalized) * 5
        if (
            isinstance(resume_completed_units, bool)
            or not isinstance(resume_completed_units, int)
            or not 0 <= resume_completed_units <= total_units
        ):
            raise ValueError("Automated Library processing resume progress is invalid.")
        completed_units = resume_completed_units
        audited = 0
        audit_reused = 0
        # 0.7.36: tracks whose research carried a byte-identical written twin's values.
        written_twin_carried = 0
        fingerprinted = 0
        identified = 0
        deep_researched = 0
        artwork_researched = 0
        artwork_candidates = 0
        reconciled_review_candidates = 0
        provider_deferred_paths: set[Path] = set()
        deep_limiter_wait_seconds = 0.0
        deep_timeouts = 0
        track_failures: list[LibraryTrackFailure] = []
        lookups_off: str | None = None

        def isolated_provider_job(
            processor: IdentificationProcessor, path: Path, *, stage: str
        ) -> IdentificationOutcome | LibraryTrackFailure:
            """Research one track; its unexpected error is its own outcome (0.7.29).

            Example: a ``library.process`` of 40 paths returned HTTP 400 "Provider lookup job
            is already terminal." twice: Deep Research of one track raised, and
            the error ended the batch for the other 39 tracks too. The processor has released
            the run it began and recorded the reason on the track (identification "failed",
            provider state "failed_terminal"); the batch reports the track and goes on.
            Cancellation of a provider recovery wait still ends the batch.
            """

            try:
                return execute_provider_job(processor, path, stage=stage)
            except _ProviderRecoveryCancelled:
                raise
            except Exception as error:
                return LibraryTrackFailure(
                    path=path,
                    stage=stage,
                    reason=failed_research_outcome(stage, error).summary,
                )

        def record_track_failure(failure: LibraryTrackFailure) -> None:
            track_failures.append(failure)
            self._remember_failure(records_by_path.get(failure.path), failure.reason)
            _report(
                progress,
                failure.stage,
                completed_units,
                total_units,
                failure.path,
                (
                    "Recorded an unexpected research error on this track and continued with "
                    f"the other tracks: {failure.reason}"
                ),
                active=True,
            )

        def execute_provider_job(
            processor: IdentificationProcessor,
            path: Path,
            *,
            stage: str,
        ) -> IdentificationOutcome:
            """Give a provider one bounded recovery window, then use independent sources."""

            if (
                not wait_for_provider_recovery
                or self._provider_cooldown_remaining("MusicBrainz") <= 0
            ):
                outcome = processor.identify(path, is_cancelled=cancellation.is_cancelled)
                self._observe_provider_recovery(
                    recovery_budget,
                    progress=progress,
                    stage=stage,
                    path=path,
                    completed=completed_units,
                    total=total_units,
                )
                return outcome
            # Exactly one waiting worker owns the recovery probe. Other rolling lanes remain
            # parked until that complete track either closes or reopens the shared circuit.
            # A persistent outage must never hold an exact Full Auto cohort indefinitely: once
            # the shared wait budget is exhausted, provider calls fail fast through the circuit
            # while the processor continues with its independent catalog and filename evidence.
            bypass_recovery_wait = False
            with provider_recovery_lock:
                while True:
                    remaining = self._provider_cooldown_remaining("MusicBrainz")
                    if remaining <= 0:
                        break
                    budget_remaining = recovery_budget.remaining_seconds
                    if budget_remaining <= 0:
                        if recovery_budget.mark_exhaustion_reported():
                            _report(
                                progress,
                                stage,
                                completed_units,
                                total_units,
                                path,
                                (
                                    "MusicBrainz recovery budget exhausted · continuing through "
                                    "independent catalogs; a durable provider retry remains only "
                                    "where no safe proposal can be established."
                                ),
                                active=True,
                                kind=RECOVERY_EXHAUSTED,
                            )
                        bypass_recovery_wait = True
                        break
                    if cancellation.is_cancelled():
                        raise _ProviderRecoveryCancelled
                    bounded_wait = min(remaining, budget_remaining)
                    _report(
                        progress,
                        stage,
                        completed_units,
                        total_units,
                        path,
                        (
                            "MusicBrainz recovery wait active · checking recovery for at most "
                            f"{bounded_wait:.0f}s before independent catalogs continue."
                        ),
                        active=True,
                        kind=RECOVERY_WAIT,
                    )
                    sleep_seconds = min(1.0, max(0.05, remaining), budget_remaining)
                    time.sleep(sleep_seconds)
                    recovery_budget.consume(sleep_seconds)
                if cancellation.is_cancelled():
                    raise _ProviderRecoveryCancelled
                if not bypass_recovery_wait:
                    outcome = processor.identify(path, is_cancelled=cancellation.is_cancelled)
                    self._observe_provider_recovery(
                        recovery_budget,
                        progress=progress,
                        stage=stage,
                        path=path,
                        completed=completed_units,
                        total=total_units,
                    )
                    return outcome
            outcome = processor.identify(path, is_cancelled=cancellation.is_cancelled)
            self._observe_provider_recovery(
                recovery_budget,
                progress=progress,
                stage=stage,
                path=path,
                completed=completed_units,
                total=total_units,
            )
            return outcome

        audit_offset = min(resume_completed_units, len(normalized))
        for start in range(audit_offset, len(normalized), _AUDIT_BATCH_SIZE):
            if not _permission_granted(cancellation):
                return self._result(
                    normalized,
                    audited,
                    fingerprinted,
                    identified,
                    deep_researched,
                    cancelled=True,
                    audit_reused=audit_reused,
                    provider_deferred=len(provider_deferred_paths),
                )
            audit_batch = self._records(normalized[start : start + _AUDIT_BATCH_SIZE])
            pending_audit = tuple(record for record in audit_batch if not _audit_is_current(record))
            pending_indexes = {
                record.path: start + offset + 1
                for offset, record in enumerate(audit_batch)
                if record in pending_audit
            }
            for offset, record in enumerate(audit_batch):
                if record in pending_audit:
                    continue
                audit_reused += 1
                _report(
                    progress,
                    "Audit",
                    start + offset + 1,
                    total_units,
                    record.path,
                    (
                        f"Reused source-bound integrity audit {start + offset + 1:,} "
                        f"of {len(normalized):,}."
                    ),
                )

            def audit_started(
                index: int,
                _total: int,
                path: Path,
                *,
                selected: tuple[InventoryRecord, ...] = pending_audit,
                indexes: dict[Path, int] = pending_indexes,
            ) -> None:
                record = selected[index - 1]
                source_index = indexes[record.path]
                _report(
                    progress,
                    "Audit",
                    source_index - 1,
                    total_units,
                    path,
                    f"Auditing file {source_index:,} of {len(normalized):,}.",
                    active=True,
                )

            def audit_completed(
                completed: int,
                _total: int,
                path: Path,
                *,
                selected: tuple[InventoryRecord, ...] = pending_audit,
                indexes: dict[Path, int] = pending_indexes,
            ) -> None:
                record = selected[completed - 1]
                source_index = indexes[record.path]
                _report(
                    progress,
                    "Audit",
                    source_index,
                    total_units,
                    path,
                    f"Audited file {source_index:,} of {len(normalized):,}.",
                    stage_completed=completed,
                    stage_total=_total,
                )

            audit = (
                AudioIntegrityAuditService(self._session_factory).audit(
                    pending_audit,
                    cancellation,
                    started=audit_started,
                    progress=audit_completed,
                )
                if pending_audit
                else None
            )
            audited += len(audit.results) if audit is not None else 0
            completed_units += len(audit_batch)
            if audit is not None and audit.cancelled:
                return self._result(
                    normalized,
                    audited,
                    fingerprinted,
                    identified,
                    deep_researched,
                    cancelled=True,
                    audit_reused=audit_reused,
                    provider_deferred=len(provider_deferred_paths),
                )

        fingerprint_offset = min(max(0, resume_completed_units - len(normalized)), len(normalized))
        for start in range(fingerprint_offset, len(normalized), _WORK_PAGE):
            fingerprint_entries: tuple[tuple[int, Path], ...] = tuple(
                enumerate(normalized[start : start + _WORK_PAGE], start=start + 1)
            )
            fingerprint_jobs: list[tuple[int, Path]] = []
            for index, path in fingerprint_entries:
                if not _permission_granted(cancellation):
                    return self._result(
                        normalized,
                        audited,
                        fingerprinted,
                        identified,
                        deep_researched,
                        cancelled=True,
                        audit_reused=audit_reused,
                        provider_deferred=len(provider_deferred_paths),
                    )
                _report(
                    progress,
                    "Fingerprint",
                    completed_units,
                    total_units,
                    path,
                    f"Fingerprinting file {index:,} of {len(normalized):,}.",
                    active=True,
                )
                record = self._record(path)
                # 0.7.18: an unavailable anchor records that fpcalc cannot decode this exact source
                # (the repaired temporary copy failed too); retrying it on every pass would only
                # discard the text research that the anchor made possible.
                # 0.7.55: nor is an unchanged track fingerprinted whose manual decision closes its
                # research (``review.approve_values`` on a track never identified records a minimal
                # manual run without a fingerprint): attaching a fingerprint resets the current
                # identification run, which would drop the reviewer's approval before Apply.
                if self._fingerprint_due(record):
                    fingerprint_jobs.append((index, path))

            def fingerprint_finished(
                finished: int, total: int, units: int = completed_units
            ) -> None:
                # A queued path is not a finished fingerprint. Only the ordered
                # pass below advances the durable checkpoint.
                _report(
                    progress,
                    "Fingerprint",
                    units,
                    total_units,
                    None,
                    f"Fingerprint stage {finished:,} of {total:,}.",
                    active=True,
                    stage_completed=finished,
                    stage_total=total,
                )

            fingerprint_futures = _run_bounded_rolling_futures(
                fingerprint_jobs,
                maximum_workers=_MAX_PARALLEL_FINGERPRINT_TRACKS,
                thread_name_prefix="fingerprint-track",
                worker=lambda job: self._fingerprint.fingerprint_file(job[1]),
                completion_progress=fingerprint_finished,
            )
            ready_paths = {
                path
                for (_index, path), fingerprint_future in fingerprint_futures
                if getattr(fingerprint_future.result(), "fingerprint_state", None)
                is FingerprintState.READY
            }
            fingerprinted += len(ready_paths)
            for index, path in fingerprint_entries:
                completed_units += 1
                _report(
                    progress,
                    "Fingerprint",
                    completed_units,
                    total_units,
                    path,
                    f"Fingerprint stage {index:,} of {len(normalized):,}.",
                )

        identification_offset = min(
            max(0, resume_completed_units - len(normalized) * 2), len(normalized)
        )
        for start in range(identification_offset, len(normalized), _WORK_PAGE):
            identification_entries: tuple[tuple[int, Path], ...] = tuple(
                enumerate(normalized[start : start + _WORK_PAGE], start=start + 1)
            )
            identification_jobs: list[tuple[int, Path, IdentificationProcessor, Lock]] = []
            identification_fingerprint_locks: dict[int, Lock] = {}
            for index, path in identification_entries:
                if not _permission_granted(cancellation):
                    return self._result(
                        normalized,
                        audited,
                        fingerprinted,
                        identified,
                        deep_researched,
                        cancelled=True,
                        audit_reused=audit_reused,
                        provider_deferred=len(provider_deferred_paths),
                    )
                record = self._record(path)
                needs_identification = bool(
                    record.fingerprint_state is FingerprintState.READY
                    and self._needs_identification(record)
                )
                if not needs_identification:
                    continue
                if not wait_for_provider_recovery and self._provider_is_in_cooldown("MusicBrainz"):
                    provider_deferred_paths.add(path)
                    _report(
                        progress,
                        "Identify & research",
                        completed_units,
                        total_units,
                        path,
                        (
                            "Deferred provider lookup because MusicBrainz is in the shared "
                            "outage cooldown; durable retry evidence was retained."
                        ),
                        active=True,
                    )
                    continue
                processor = self._identification_factory()
                progress_setter = getattr(processor, "set_progress_callback", None)
                if callable(progress_setter):

                    def forward_identification_progress(
                        stage: str,
                        current_path: Path = path,
                        outer_completed: int = completed_units,
                    ) -> None:
                        _report(
                            progress,
                            "Identify & research",
                            outer_completed,
                            total_units,
                            current_path,
                            str(stage),
                            active=True,
                        )

                    progress_setter(forward_identification_progress)
                _report(
                    progress,
                    "Identify & research",
                    completed_units,
                    total_units,
                    path,
                    f"Queued research for file {index:,} of {len(normalized):,}.",
                    active=True,
                )
                fingerprint_lock = (
                    Lock()
                    if record.current_fingerprint_id is None
                    else identification_fingerprint_locks.setdefault(
                        record.current_fingerprint_id,
                        Lock(),
                    )
                )
                identification_jobs.append((index, path, processor, fingerprint_lock))

            def execute_identification_provider_job(
                job: tuple[int, Path, IdentificationProcessor, Lock],
            ) -> IdentificationOutcome | LibraryTrackFailure:
                # Provider jobs are globally deduplicated by fingerprint. Two files with identical
                # audio share a narrow lock so the second can reuse the retained evidence.
                with job[3]:
                    return isolated_provider_job(
                        job[2],
                        job[1],
                        stage="Identify & research",
                    )

            def identification_heartbeat(
                units: int = completed_units,
                paths: tuple[Path, ...] = tuple(job[1] for job in identification_jobs),
            ) -> None:
                _report(
                    progress,
                    "Identify & research",
                    units,
                    total_units,
                    paths[0],
                    (
                        "Provider work remains active; the next queued track starts as soon as "
                        "a lane frees."
                    ),
                    active=True,
                    kind=LANE_QUEUE,
                )

            def identification_completion_progress(
                finished: int,
                total: int,
                units: int = completed_units,
                paths: tuple[Path, ...] = tuple(job[1] for job in identification_jobs),
            ) -> None:
                _report(
                    progress,
                    "Identify & research",
                    units,
                    total_units,
                    paths[min(finished, total - 1)],
                    (
                        f"Identification active · {finished:,} of {total:,} provider track "
                        "lookups completed."
                    ),
                    active=True,
                    stage_completed=finished,
                    stage_total=total,
                )

            identification_futures = _run_bounded_rolling_futures(
                identification_jobs,
                maximum_workers=_MAX_PARALLEL_IDENTIFICATION_TRACKS,
                thread_name_prefix="identification-track",
                worker=execute_identification_provider_job,
                heartbeat=identification_heartbeat,
                completion_progress=identification_completion_progress,
            )
            not_identified = 0
            try:
                for _job, identification_future in identification_futures:
                    identification_result = identification_future.result()
                    if isinstance(identification_result, LibraryTrackFailure):
                        record_track_failure(identification_result)
                    else:
                        if getattr(identification_result, "lookups_off", None):
                            lookups_off = identification_result.summary
                            not_identified += 1
                            continue
                        self._settle_failure(records_by_path.get(_job[1]), identification_result)
                        if _carried_written_twin(identification_result):
                            written_twin_carried += 1
            except _ProviderRecoveryCancelled:
                return self._result(
                    normalized,
                    audited,
                    fingerprinted,
                    identified,
                    deep_researched,
                    cancelled=True,
                    audit_reused=audit_reused,
                    provider_deferred=len(provider_deferred_paths),
                    track_failures=track_failures,
                )
            identified += len(identification_futures) - not_identified
            for index, path in identification_entries:
                completed_units += 1
                _report(
                    progress,
                    "Identify & research",
                    completed_units,
                    total_units,
                    path,
                    f"Research stage {index:,} of {len(normalized):,}.",
                )

        deep_research_offset = min(
            max(0, resume_completed_units - len(normalized) * 3), len(normalized)
        )
        for start in range(deep_research_offset, len(normalized), _WORK_PAGE):
            deep_entries: tuple[tuple[int, Path, InventoryRecord], ...] = tuple(
                (index, record.path, record)
                for index, record in enumerate(
                    self._records(normalized[start : start + _WORK_PAGE]), start=start + 1
                )
            )

            def needs_deep_research_now(record: InventoryRecord) -> bool:
                return _research_evidence_ready(record) and (
                    self._needs_deep_research(record)
                    or (retry_due_provider_work and self._needs_due_retry_research(record))
                )

            deep_work_total = sum(
                needs_deep_research_now(record) for _index, _path, record in deep_entries
            )
            deep_work_completed = 0
            deep_jobs: list[tuple[int, Path, IdentificationProcessor, Lock]] = []
            deep_fingerprint_locks: dict[int, Lock] = {}
            for index, path, record in deep_entries:
                if not _permission_granted(cancellation):
                    return self._result(
                        normalized,
                        audited,
                        fingerprinted,
                        identified,
                        deep_researched,
                        cancelled=True,
                        audit_reused=audit_reused,
                        provider_deferred=len(provider_deferred_paths),
                        track_failures=track_failures,
                    )
                needs_deep_research = needs_deep_research_now(record)
                if not needs_deep_research:
                    continue
                if not wait_for_provider_recovery and self._provider_is_in_cooldown("MusicBrainz"):
                    provider_deferred_paths.add(path)
                    _report(
                        progress,
                        "Deep Research",
                        completed_units,
                        total_units,
                        path,
                        (
                            "Deferred Deep Research because MusicBrainz is in the shared "
                            "outage cooldown; the Identify and Deep Research stages share one "
                            "failure budget."
                        ),
                        active=True,
                        stage_completed=deep_work_completed,
                        stage_total=deep_work_total,
                    )
                    continue
                processor = self._deep_research_factory()
                progress_setter = getattr(processor, "set_progress_callback", None)
                if callable(progress_setter):

                    def forward_deep_progress(
                        stage: str,
                        current_path: Path = path,
                        outer_completed: int = completed_units,
                        stage_completed_snapshot: int = deep_work_completed,
                        stage_total_snapshot: int = deep_work_total,
                    ) -> None:
                        _report(
                            progress,
                            "Deep Research",
                            outer_completed,
                            total_units,
                            current_path,
                            str(stage),
                            active=True,
                            stage_completed=stage_completed_snapshot,
                            stage_total=stage_total_snapshot,
                        )

                    progress_setter(forward_deep_progress)
                _report(
                    progress,
                    "Deep Research",
                    completed_units,
                    total_units,
                    path,
                    f"Queued Deep Research for file {index:,} of {len(normalized):,}.",
                    active=True,
                    stage_completed=deep_work_completed,
                    stage_total=deep_work_total,
                )
                fingerprint_lock = (
                    Lock()
                    if record.current_fingerprint_id is None
                    else deep_fingerprint_locks.setdefault(
                        record.current_fingerprint_id,
                        Lock(),
                    )
                )
                deep_jobs.append((index, path, processor, fingerprint_lock))

            def execute_deep_provider_job(
                job: tuple[int, Path, IdentificationProcessor, Lock],
            ) -> IdentificationOutcome | LibraryTrackFailure:
                # Serialize exact duplicates so they can share retained evidence.
                with job[3]:
                    return isolated_provider_job(job[2], job[1], stage="Deep Research")

            def deep_heartbeat(
                units: int = completed_units,
                paths: tuple[Path, ...] = tuple(job[1] for job in deep_jobs),
                deep_done: int = deep_work_completed,
                deep_total: int = deep_work_total,
            ) -> None:
                _report(
                    progress,
                    "Deep Research",
                    units,
                    total_units,
                    paths[0],
                    "Deep Research remains active; a queued track starts whenever a lane frees.",
                    active=True,
                    stage_completed=deep_done,
                    stage_total=deep_total,
                    kind=LANE_QUEUE,
                )

            def deep_completion_progress(
                finished: int,
                total: int,
                units: int = completed_units,
                paths: tuple[Path, ...] = tuple(job[1] for job in deep_jobs),
            ) -> None:
                _report(
                    progress,
                    "Deep Research",
                    units,
                    total_units,
                    paths[min(finished, total - 1)],
                    (
                        f"Deep Research active · {finished:,} of {total:,} provider track "
                        "lookups completed."
                    ),
                    active=True,
                    stage_completed=finished,
                    stage_total=total,
                )

            deep_futures = _run_bounded_rolling_futures(
                deep_jobs,
                maximum_workers=self._deep_research_lanes,
                thread_name_prefix="deep-research-track",
                worker=execute_deep_provider_job,
                heartbeat=deep_heartbeat,
                completion_progress=deep_completion_progress,
            )
            not_researched: set[Path] = set()
            try:
                for _deep_job, deep_future in deep_futures:
                    deep_outcome = deep_future.result()
                    if getattr(deep_outcome, "lookups_off", None):
                        lookups_off = cast(IdentificationOutcome, deep_outcome).summary
                        not_researched.add(_deep_job[1])
                        continue
                    if isinstance(deep_outcome, LibraryTrackFailure):
                        record_track_failure(deep_outcome)
                    elif isinstance(deep_outcome, IdentificationOutcome):
                        self._settle_failure(records_by_path.get(_deep_job[1]), deep_outcome)
                        deep_limiter_wait_seconds += deep_outcome.limiter_wait_seconds
                        deep_timeouts += int(deep_outcome.timed_out)
                        written_twin_carried += int(_carried_written_twin(deep_outcome))
            except _ProviderRecoveryCancelled:
                return self._result(
                    normalized,
                    audited,
                    fingerprinted,
                    identified,
                    deep_researched,
                    cancelled=True,
                    audit_reused=audit_reused,
                    provider_deferred=len(provider_deferred_paths),
                    deep_research_limiter_wait_seconds=deep_limiter_wait_seconds,
                    deep_research_timeouts=deep_timeouts,
                    track_failures=track_failures,
                )

            deep_job_paths = {
                path for (_index, path, _processor, _lock), _future in deep_futures
            } - not_researched
            for index, path, _record in deep_entries:
                if path in deep_job_paths:
                    deep_researched += 1
                    deep_work_completed += 1
                completed_units += 1
                _report(
                    progress,
                    "Deep Research",
                    completed_units,
                    total_units,
                    path,
                    f"Deep Research check {index:,} of {len(normalized):,}.",
                    stage_completed=deep_work_completed,
                    stage_total=deep_work_total,
                )

        reconciled_review_candidates = self._reconcile_stale_review_states(normalized)
        if reconciled_review_candidates:
            _report(
                progress,
                "Review",
                completed_units,
                total_units,
                None,
                (
                    f"Reopened {reconciled_review_candidates:,} retained proposal(s) because "
                    "supported fields differ from the current tags."
                ),
            )

        artwork = (
            self._artwork_factory()
            if research_artwork and self._artwork_factory is not None
            else None
        )
        artwork_offset = min(max(0, resume_completed_units - len(normalized) * 4), len(normalized))
        for start in range(artwork_offset, len(normalized), _WORK_PAGE):
            artwork_jobs: list[tuple[int, Path, CandidateRecord, tuple[str, ...]]] = []
            for index, path in enumerate(normalized[start : start + _WORK_PAGE], start=start + 1):
                if not _permission_granted(cancellation):
                    return self._result(
                        normalized,
                        audited,
                        fingerprinted,
                        identified,
                        deep_researched,
                        cancelled=True,
                        artwork_researched=artwork_researched,
                        artwork_candidates=artwork_candidates,
                        audit_reused=audit_reused,
                        reconciled_review_candidates=reconciled_review_candidates,
                        provider_deferred=len(provider_deferred_paths),
                        deep_research_limiter_wait_seconds=deep_limiter_wait_seconds,
                        deep_research_timeouts=deep_timeouts,
                        track_failures=track_failures,
                    )
                _report(
                    progress,
                    "Artwork",
                    completed_units,
                    total_units,
                    path,
                    f"Retaining artwork research for file {index:,} of {len(normalized):,}.",
                    active=True,
                )
                record = self._record(path)
                candidate, alternate_release_ids = (
                    self._artwork_context(record) if artwork is not None else (None, ())
                )
                should_research = bool(
                    artwork is not None
                    and candidate is not None
                    and candidate.artist
                    and (candidate.album or candidate.title)
                    and (record.artwork_count == 0 or _text_differs(record.album, candidate.album))
                    # 0.7.36: a written twin's proposal carries the twin's own cover, if any.
                    and getattr(candidate, "provider", None) != WRITTEN_TWIN_PROVIDER
                )
                if (
                    should_research
                    and artwork is not None
                    and (switched_off := getattr(artwork, "lookups_off", lambda: None)())
                    is not None
                ):
                    lookups_off = switched_off
                    should_research = False
                if should_research and artwork is not None and candidate is not None:
                    artwork_researched += 1
                    artwork_jobs.append((index, path, candidate, alternate_release_ids))
                    continue
                completed_units += 1
                _report(
                    progress,
                    "Artwork",
                    completed_units,
                    total_units,
                    path,
                    f"Artwork check {index:,} of {len(normalized):,} needed no provider lookup.",
                )

            if artwork is not None and artwork_jobs:
                _report(
                    progress,
                    "Artwork",
                    completed_units,
                    total_units,
                    artwork_jobs[0][1],
                    f"Researching {len(artwork_jobs):,} album cover(s) through rolling lanes.",
                    active=True,
                )

                def artwork_heartbeat(
                    units: int = completed_units,
                    paths: tuple[Path, ...] = tuple(job[1] for job in artwork_jobs),
                ) -> None:
                    _report(
                        progress,
                        "Artwork",
                        units,
                        total_units,
                        paths[0],
                        "Artwork lookup remains active; a queued album starts whenever "
                        "a lane frees.",
                        active=True,
                    )

                def artwork_completion_progress(
                    finished: int,
                    total: int,
                    units: int = completed_units,
                    paths: tuple[Path, ...] = tuple(job[1] for job in artwork_jobs),
                ) -> None:
                    _report(
                        progress,
                        "Artwork",
                        units,
                        total_units,
                        paths[min(finished, total - 1)],
                        (
                            f"Artwork lookup active · {finished:,} of {total:,} album "
                            "searches completed."
                        ),
                        active=True,
                        stage_completed=finished,
                        stage_total=total,
                    )

                artwork_futures = _run_bounded_rolling_futures(
                    artwork_jobs,
                    maximum_workers=_MAX_PARALLEL_ARTWORK_TRACKS,
                    thread_name_prefix="artwork-track",
                    worker=lambda job: artwork.discover(
                        job[2].provider_release_id,
                        artist=job[2].artist,
                        album=job[2].album,
                        title=job[2].title,
                        context_id=job[2].id,
                        release_group_id=job[2].release_group_id,
                        source_path=job[1],
                        alternate_release_ids=job[3],
                        is_cancelled=cancellation.is_cancelled,
                        load_previews=False,
                    ),
                    heartbeat=artwork_heartbeat,
                    completion_progress=artwork_completion_progress,
                )
                for (index, path, _candidate, _alternate_ids), artwork_future in artwork_futures:
                    try:
                        discovery = artwork_future.result()
                    except (OSError, RuntimeError, ValueError):
                        if cancellation.is_cancelled():
                            return self._result(
                                normalized,
                                audited,
                                fingerprinted,
                                identified,
                                deep_researched,
                                cancelled=True,
                                artwork_researched=artwork_researched,
                                artwork_candidates=artwork_candidates,
                                audit_reused=audit_reused,
                                reconciled_review_candidates=reconciled_review_candidates,
                                provider_deferred=len(provider_deferred_paths),
                                deep_research_limiter_wait_seconds=deep_limiter_wait_seconds,
                                deep_research_timeouts=deep_timeouts,
                                track_failures=track_failures,
                            )
                    else:
                        artwork_candidates += len(discovery.candidates)
                    completed_units += 1
                    _report(
                        progress,
                        "Artwork",
                        completed_units,
                        total_units,
                        path,
                        f"Artwork research retained {index:,} of {len(normalized):,}.",
                    )

        return self._result(
            normalized,
            audited,
            fingerprinted,
            identified,
            deep_researched,
            cancelled=cancellation.is_cancelled(),
            artwork_researched=artwork_researched,
            artwork_candidates=artwork_candidates,
            audit_reused=audit_reused,
            reconciled_review_candidates=reconciled_review_candidates,
            provider_deferred=len(provider_deferred_paths),
            deep_research_limiter_wait_seconds=deep_limiter_wait_seconds,
            deep_research_timeouts=deep_timeouts,
            track_failures=track_failures,
            written_twin_carried=written_twin_carried,
            lookups_off=lookups_off,
        )

    def _provider_is_in_cooldown(self, provider: str) -> bool:
        """Return whether the shared provider breaker is actively deferring requests."""

        return self._provider_cooldown_remaining(provider) > 0

    def _observe_provider_recovery(
        self,
        budget: ProviderRecoveryBudget,
        *,
        progress: Callable[[LibraryProcessingProgress], None] | None,
        stage: str,
        path: Path,
        completed: int,
        total: int,
    ) -> None:
        """Record when the shared breaker closes after a successful request."""

        if self._provider_circuit_status is None:
            return
        if budget.observe_provider_status(self._provider_circuit_status()):
            _report(
                progress,
                stage,
                completed,
                total,
                path,
                "Provider recovery confirmed by a successful request; due deferred tracks are "
                "eligible for the next bounded recovery drain.",
                active=True,
            )

    def _provider_cooldown_remaining(self, provider: str) -> float:
        """Return the longest sanitized active cooldown for one shared provider."""

        if self._provider_circuit_status is None:
            return 0.0
        wanted = " ".join(provider.split()).casefold()
        remaining = 0.0
        for item in self._provider_circuit_status():
            name = " ".join(str(item.get("provider", "")).split()).casefold()
            if name != wanted or item.get("state") != "open":
                continue
            raw_value = item.get("cooldown_remaining_seconds", 0.0)
            if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float, str)):
                continue
            try:
                value = float(raw_value)
            except ValueError:
                continue
            if value > remaining:
                remaining = value
        return max(0.0, remaining)

    def _reconcile_stale_review_states(self, paths: tuple[Path, ...]) -> int:
        begin = getattr(self._session_factory, "begin", None)
        if not callable(begin):
            # Lightweight unit-test doubles may implement only the callable session contract.
            return 0
        with begin() as session:
            repository = IdentificationReviewRepository(session)
            return sum(repository.reconcile_current_candidate_review_state(path) for path in paths)

    def research_due(
        self, paths: tuple[Path, ...], *, retry_due_provider_work: bool = True
    ) -> dict[Path, str | None]:
        """Why ``process`` would fingerprint or research each path again, else None (0.7.82).

        Read-only: the same predicates ``process`` asks (``fingerprint``, ``identification``,
        ``deep_research``, ``provider_retry_due``), without a provider request or a write. Full
        Auto's dry-run plan (``library.full_auto.plan``) says when research may still change a
        track's proposal before Full Auto decides it.
        """

        due: dict[Path, str | None] = {}
        for record in (row for part in batched(paths, _WORK_PAGE) for row in self._records(part)):
            reason: str | None = None
            if self._fingerprint_due(record):
                reason = "fingerprint"
            elif record.fingerprint_state is FingerprintState.READY and self._needs_identification(
                record
            ):
                reason = "identification"
            elif _research_evidence_ready(record) and self._needs_deep_research(record):
                reason = "deep_research"
            elif (
                retry_due_provider_work
                and _research_evidence_ready(record)
                and self._needs_due_retry_research(record)
            ):
                reason = "provider_retry_due"
            due[record.path] = reason
        return due

    def _fingerprint_due(self, record: InventoryRecord) -> bool:
        """Whether ``process`` fingerprints the record (see the fingerprint stage).

        0.8.x (unreleased; part Y): an unavailable anchor no longer stops a retry when an older
        engine made the failure (``fingerprint_retry_outdated_failures`` = ``automatic``); the
        attempt records the current engine, so it is retried once."""

        return (
            record.fingerprint_state is not FingerprintState.READY
            and (
                not has_unavailable_fingerprint_anchor(record)
                or (self._retry_outdated_fingerprints and is_outdated_failure(record))
            )
            and not self._decision_closes_research(record)
        )

    def _records(self, paths: tuple[Path, ...]) -> tuple[InventoryRecord, ...]:
        return tuple(self._record(path) for path in paths)

    def _record(self, path: Path) -> InventoryRecord:
        with self._session_factory() as session:
            record = InventoryRepository(session).get_by_path(path)
        if record is None:
            raise ValueError(not_in_library(path))
        return record

    def _research_is_settled(self, record: InventoryRecord) -> bool:
        if self._deep_research_policy_version is None:
            return False
        # 0.7.20: a run of the previous resolver stays settled unless the source's header
        # duration disagrees with its decoded duration, the only case resolver 20 changed.
        # 0.7.22: and unless a proposal of the run is one the later-album guards can change (a
        # reused proposal, or a later-disc or bonus track), the only case resolver 21 changed.
        # 0.7.23: and unless one is a proposal the earlier-album guards can change (resolver 22).
        # 0.7.24: and unless one is marked as a bonus track (resolver 23's standard edition).
        # 0.7.25: and unless one is a proposal the album-before-single guard can change (24).
        # 0.7.26: and unless one is a proposal the hits-collection rule can change (25).
        # 0.7.31: and unless the run is one the same-year album rules can change (26).
        # 0.7.32: and unless its leading proposal is one the official first-release date can
        # change (27).
        # 0.7.33: and unless its leading proposal is one the live-album check can change for
        # this source's own album (28).
        candidates: list[CandidateRecord] = []
        if getattr(record, "candidate_count", 0):
            with self._session_factory() as session:
                candidates = IdentificationReviewRepository(session).list_current_candidates(
                    record.path, limit=_SETTLED_CANDIDATE_LIMIT
                )

        def discogs_answers() -> tuple[tuple[str | None, str | None], ...]:
            # 0.7.79: the current run's Discogs catalog answers, for the Discogs release proof.
            with self._session_factory() as session:
                return IdentificationWorkRepository(session).current_run_discogs_answers(record.id)

        def twin_copies() -> bool:
            # 0.7.94 (part B, A2): whether approved copies match the file's fingerprint; read
            # only when no cheaper rule already decides the run.
            fingerprint = getattr(record, "fingerprint", None)
            if not fingerprint:
                return False
            copies = approved_copies(
                self._session_factory,
                inventory_id=record.id,
                title=getattr(record, "title", None),
                duration_seconds=getattr(record, "duration_seconds", None),
                fingerprint=fingerprint,
            )
            return any(copy.approved and copy.fingerprint_matches for copy in copies)

        from beatneat.domain.folder_trust import research_version

        version_for_file = research_version(
            self._deep_research_policy_version, record.path, self._trusted_tag_folders
        )
        versions = settled_deep_research_resolver_versions(
            getattr(record, "duration_seconds", None),
            getattr(record, "fingerprint_duration_seconds", None),
            candidates,
            record,
            discogs_answers,
            twin_copies,
        )
        with self._session_factory() as session:
            work = IdentificationWorkRepository(session)
            return any(
                work.current_run_is_settled_research(
                    record.id,
                    resolver_version=version,
                    scoring_policy_version=version_for_file,
                )
                for version in versions
            )

    def _same_year_albums_may_change(
        self, record: InventoryRecord, candidate: CandidateRecord
    ) -> bool:
        """Whether resolver 26 can change the current run of this proposal (0.7.31).

        The rule reads the whole run (``same_year_albums_may_change``), so the run's proposals
        are read only when the leading one could qualify.
        """

        if not (album_part_may_change(candidate) or year_only_album_may_change(candidate)):
            return False
        with self._session_factory() as session:
            run = IdentificationReviewRepository(session).list_current_candidates(
                record.path, limit=_SETTLED_CANDIDATE_LIMIT
            )
        return same_year_albums_may_change(run or (candidate,))

    def _is_manually_approved(self, record: InventoryRecord, candidate: CandidateRecord) -> bool:
        """The current candidate is the one a reviewer approved (selected or applied)."""

        if getattr(candidate, "status", None) not in {"selected", "applied"}:
            return False
        with self._session_factory() as session:
            decision = IdentificationReviewRepository(session).get_latest_decision(record.path)
        return bool(
            decision is not None
            and decision.decision == "approved"
            and decision.origin == "manual"
            and decision.candidate_id == candidate.id
        )

    def _decision_closes_research(self, record: InventoryRecord) -> bool:
        """A review decision that no research repeats while the file is unchanged."""

        if record.review_state is ReviewState.APPROVED:
            # 0.7.17 (user decision): an explicit manual approval is authoritative. It is never
            # researched again or album-rechecked, even when its album looks like a collection;
            # changing the file resets the approval, and the reviewer can reopen it in Review.
            with self._session_factory() as session:
                approval = IdentificationReviewRepository(session).get_latest_decision(record.path)
            if (
                approval is not None
                and approval.decision == "approved"
                and approval.origin == "manual"
            ):
                return True
        if record.review_state is ReviewState.REJECTED:
            # "Verified correct as is" (0.7.8): the album folder already names the right album;
            # a file change resets the record, which is when research is worth repeating.
            with self._session_factory() as session:
                decision = IdentificationReviewRepository(session).get_latest_decision(record.path)
            if (
                decision is not None
                and decision.decision == "kept_unresolved"
                and (decision.reason or "").startswith(VERIFIED_AS_IS_REASON)
            ):
                return True
        if record.review_state in {ReviewState.REJECTED, ReviewState.NOT_READY} and str(
            getattr(record, "unresolved_reason", None) or ""
        ).startswith((KEPT_AS_REVIEWED_REASON, DECISION_WRITTEN_REASON)):
            # 0.7.70: a Review row a reviewer decision closed (a keep, or a written decision the
            # file still carries) is not researched again while the file is unchanged.
            # 0.7.71 (part D): only while Research after a decision
            # (reviewer_decisions_close_research) is on; off, such a row is researched again
            # under the ordinary rules and its new proposals return it to Review.
            with self._session_factory() as session:
                if not UserSettingsRepository(session).load().reviewer_decisions_close_research:
                    return False
                inventory = session.get(InventoryRecordModel, record.id)
                if inventory is not None and ReviewerDecisionRepository(session).closes_research(
                    inventory
                ):
                    return True
        return False

    def _needs_due_retry_research(self, record: InventoryRecord) -> bool:
        """Research again to run a due provider retry of the current research (0.7.27).

        Full Auto reported The Manhattans "Kiss and Say Goodbye" and Nelly "My Place" as "retry
        remains eligible after <time>" and, hours later, again with
        the same past time: a due retry only permitted research, and nothing in
        ``_needs_deep_research`` asked for it on a settled, confident proposal. A manual approval
        or a "Verified correct as is" decision still closes research.
        """

        return self._current_provider_retry_is_due(record) and not self._decision_closes_research(
            record
        )

    def _needs_deep_research(self, record: InventoryRecord) -> bool:
        # 0.7.36: a proposal that follows a byte-identical written twin is the answer, and a
        # file with such a twin is researched (no provider request) until its proposal follows
        # it, whatever its earlier research settled and whatever the provider back-off.
        twin_state = self._written_twin_state(record)
        if twin_state is not None:
            return twin_state != "follows"
        if not self._provider_retry_is_due(record):
            return False
        if self._decision_closes_research(record):
            return False
        if self._tag_match_rerun_due(record):
            return True
        # 0.7.16: an ambiguous or unresolved result of a completed Deep Research of this exact
        # source under today's policy is the answer. Before, Full Auto researched every such
        # track again on each pass (in one measurement 48 of 50 reviewed tracks went back to Review)
        # and the repeat dropped manual approvals made on that research.
        settled = self._research_is_settled(record)
        if (
            record.candidate_count == 0
            and record.identification_state
            in {
                IdentificationState.IDENTIFIED,
                IdentificationState.AMBIGUOUS,
                IdentificationState.UNRESOLVED,
            }
            and not settled
        ):
            # Repair older/inconsistent projections that claimed identification completed but
            # retained nothing actionable. A zero-candidate row must never remain stranded as
            # "Ready"; complete processing gives it the filename/catalog fallback opportunity.
            return True
        if (
            record.identification_state
            in {
                IdentificationState.AMBIGUOUS,
                IdentificationState.UNRESOLVED,
            }
            and not settled
        ):
            return True
        with self._session_factory() as session:
            candidates = IdentificationReviewRepository(session).list_current_candidates(
                record.path, limit=1
            )
        if not candidates:
            return True
        candidate = candidates[0]
        if _candidate_has_unreviewed_metadata_changes(record, candidate):
            # A prior no-change identification can become stale after tags are edited outside
            # that run (or after a newer Apply projection). Re-run Deep Research instead of
            # treating a still-``proposed`` dossier as proof that every managed field matches.
            # Applied/selected candidates are excluded because their immutable Review decision,
            # including Keep Current choices, remains authoritative.
            return True
        # Historical Apply is not proof that an old album proposal remains valid under the
        # current original-release policy. Reprocess applied/not-ready rows whose retained
        # evidence is a collection, missing album, or an obsolete Deep Research proof. This is
        # intentionally evaluated before the normal Review-state gate so legacy v5/v6 decisions
        # cannot remain permanently stranded as apparently valid applied proposals.
        if proposal_requires_original_album_recheck(
            candidate.album,
            candidate.query_summary,
            provider=getattr(candidate, "provider", None),
        ) and not self._is_manually_approved(record, candidate):
            # 0.7.17: an applied manual approval stays authoritative too (user decision).
            return True
        if (
            record.review_state is ReviewState.APPROVED
            and getattr(candidate, "provider", None) == "musicbrainz-deep-research"
            and PRECISION_GUARDS_POLICY_MARKER not in candidate.query_summary
        ):
            # An automatic approval that was never applied is only as good as the research
            # behind it: 386 Full Auto approvals from before the precision guards were still
            # waiting in the library (0.7.8). Refresh them once; a manual approval is the
            # reviewer's decision and stays authoritative.
            with self._session_factory() as session:
                decision = IdentificationReviewRepository(session).get_latest_decision(record.path)
            if decision is not None and decision.origin == "full_auto":
                return True
        if (
            record.review_state in {ReviewState.APPROVED, ReviewState.REQUIRED}
            and getattr(candidate, "status", None) in {"proposed", "selected"}
            and (
                later_album_guards_may_change(candidate)
                or earlier_album_guards_may_change(candidate)
                or standard_edition_bonus_may_change(candidate)
                or album_before_single_may_change(candidate)
                or hits_collection_may_change(candidate)
                or self._same_year_albums_may_change(record, candidate)
                or official_first_release_may_change(candidate)
                or tagged_live_album_may_change(candidate, record)
            )
        ):
            # 0.7.22: a proposal reused from an earlier run outranked fresh research whatever
            # its date (Al Green "Tired of Being Alone" kept a 2016 reissue), and a much later
            # album's bonus-disc track was written as the original (Earth, Wind & Fire, "Now,
            # Then & Forever", 2013). Research such a proposal once under the later-album
            # guards; a manual decision stays authoritative.
            # 0.7.23: likewise an album the earlier-album guards can change (an album after the
            # song's single, a pre-LP-era album, a two-act split release, a Wikipedia-style
            # album title): Nick Gilder, Kay Starr, The 5th Dimension, Rose Royce.
            # 0.7.24: likewise a proposal marked as a bonus track before the standard-edition
            # rule (Harry Belafonte "Jamaica Farewell" on Calypso was held for Review).
            # 0.7.25: likewise a pre-LP-era album or an earlier-album hold saved before the
            # album-before-single guard (The Chordettes' 1950 "Little Adventures" went strong).
            # 0.7.26: likewise a pre-LP-era album, or one that collected the song's single years
            # later, saved before the hits-collection rule (Fats Domino Swings went strong).
            # 0.7.31: likewise a run the same-year album rules can change (Kelly Clarkson "Miss
            # Independent" on "Breakaway", Cream "Politician" on "Wheels of Fire: In the
            # Studio", both strong).
            # 0.7.32: likewise an album whose saved original date is earlier than its own
            # edition's, which a promotional edition may have set (Ne-Yo "In My Own Words"
            # "2005", official 2006-02-27).
            # 0.7.33: likewise another album of the act than the file's own, which may be a live
            # release (The Band "It Makes No Difference" tagged "The Last Waltz").
            with self._session_factory() as session:
                decision = IdentificationReviewRepository(session).get_latest_decision(record.path)
            if decision is None or decision.origin != "manual":
                return True
        if record.review_state is not ReviewState.REQUIRED:
            return False
        if (
            getattr(candidate, "status", None) == "proposed"
            and getattr(candidate, "provider", None) == "musicbrainz-deep-research"
            and PERFORMER_PRIORITY_POLICY_MARKER not in candidate.query_summary
            and getattr(record, "artist", None)
            and all(
                identity_similarity(record.artist, generic) < 1.0
                for generic in (
                    "unknown",
                    "unknown artist",
                    "various",
                    "various artist",
                    "various artists",
                )
            )
            and identity_similarity(getattr(record, "title", None), candidate.title) >= 0.90
            and artist_identity_similarity(record.artist, candidate.artist) < 0.90
            and assess_filename_proposal(
                record.path, title=candidate.title, artist=candidate.artist
            ).state
            == "no_explicit_filename"
        ):
            # Old title-only cover dossiers could stop before the named performer's
            # recordings were inspected. Refresh once under the new research policy,
            # not as release authority. Due backoff was checked above; any historical
            # decision (including automatic) excludes this additional refresh path.
            with self._session_factory() as session:
                decision = IdentificationReviewRepository(session).get_latest_decision(record.path)
            if decision is None:
                return True
        if (
            getattr(candidate, "status", None) == "proposed"
            and getattr(candidate, "provider", None) == "musicbrainz-deep-research"
            and CORROBORATING_CATALOG_POLICY_MARKER not in candidate.query_summary
            and (
                getattr(candidate, "recording_confidence_score", None) or candidate.confidence_score
            )
            < MIN_CORROBORATED_ORIGINAL_RECORDING_CONFIDENCE
            and (
                not record.album
                or looks_like_compilation_title(record.album)
                or (record.album_artist or "").strip().casefold()
                in {"various artist", "various artists"}
            )
        ):
            # Original-release authority v17 predates independent-catalog corroboration.
            # An unreviewed hold below the weakest automatic recording boundary could
            # otherwise reuse its old dossier forever. Reconsider it once under the new
            # capability; do not invalidate stronger evidence or manual decisions. The
            # durable provider backoff above still governs incomplete/outage research.
            with self._session_factory() as session:
                decision = IdentificationReviewRepository(session).get_latest_decision(record.path)
            if decision is None or decision.origin != "manual":
                return True
        if (
            getattr(candidate, "status", None) == "proposed"
            and getattr(candidate, "provider", None) == "musicbrainz-deep-research"
            and PRECISION_GUARDS_POLICY_MARKER not in candidate.query_summary
        ):
            # v0.7.2 added precision guards (original-tracklist absence, reissue-series
            # editions, original-single leads) without a new verification stamp, so older
            # confident proposals were reused as they were: Otis Spann's 1990 reissue-series
            # CD stayed strong. Refresh once; manual decisions stay authoritative.
            with self._session_factory() as session:
                decision = IdentificationReviewRepository(session).get_latest_decision(record.path)
            if decision is None or decision.origin != "manual":
                return True
        filename_assessment = assess_filename_proposal(
            record.path,
            title=candidate.title,
            artist=candidate.artist,
        )
        return bool(
            record.confidence_score is None
            or record.confidence_score < 0.80
            or filename_assessment.state not in {"no_explicit_filename", "agrees"}
            or not candidate.album
            or candidate.album.strip() in {"-", "—"}
            or looks_like_compilation_title(candidate.album)
            or ORIGINAL_ALBUM_VERIFICATION_MARKER not in candidate.query_summary
        )

    def _written_twin_state(self, record: InventoryRecord) -> str | None:
        """How a record stands to its byte-identical written twin (0.7.36).

        ``"follows"``: the current proposal carries exactly the values of the record's qualifying
        twin, or is a ``written-twin`` proposal the file's own manual decision or keep governs:
        no research. ``"stale"``: a ``written-twin`` proposal no qualifying twin backs any more
        (the twin's write was undone or rewritten, or this file changed): research again.
        ``"due"``: the record has a qualifying twin its proposal does not follow yet: research
        (which carries the twin, without a provider request). ``None``: twins do not apply,
        including to every record whose own latest decision is manual or a keep (a twin never
        overrides it) and to a decision that closes research.
        """

        if self._written_twins is None:
            return None
        candidate: CandidateRecord | None = None
        if getattr(record, "candidate_count", 0):
            with self._session_factory() as session:
                candidates = IdentificationReviewRepository(session).list_current_candidates(
                    record.path, limit=1
                )
            candidate = candidates[0] if candidates else None
        follows_twin = (
            candidate is not None and getattr(candidate, "provider", None) == WRITTEN_TWIN_PROVIDER
        )
        # Cheap for nearly every file: no committed write started from a file of its size.
        twin = self._written_twins(record)
        if twin is None and not follows_twin:
            return None
        if self._decision_closes_research(record):
            return None
        with self._session_factory() as session:
            latest = IdentificationReviewRepository(session).get_latest_decision(record.path)
        if decision_blocks_written_twin(latest):
            return "follows" if follows_twin else None
        if candidate is not None and follows_twin:
            if twin is not None and candidate_follows_twin(candidate, twin):
                return "follows"
            return "stale"
        return "due"

    def _needs_identification(self, record: InventoryRecord) -> bool:
        if _needs_identification(record) and self._provider_retry_is_due(record):
            return True
        return self._fingerprint_lookup_owed(record)

    def _fingerprint_lookup_owed(self, record: InventoryRecord) -> bool:
        """Ask AcoustID again for a lookup it refused, once it can answer (0.8.x unreleased).

        Example: AcoustID refused every lookup (a rejected key); Deep Research then
        researched the files without a fingerprint match and left them "identified", so the next
        ``library.process``, after the key was fixed, fingerprinted 0 and skipped fingerprint
        matching; only a forced ``library.identify`` recovered. Now a record whose current
        fingerprint's AcoustID lookup the provider refused (``IdentificationWorkRepository.
        fingerprint_lookup_owed``) is identified again by the next pass, once AcoustID can be
        asked (``fingerprint_lookup_ready``: a key, not one AcoustID rejected), unless a
        reviewer's decision closes its research.
        """

        if (
            self._fingerprint_lookup_ready is None
            or record.current_fingerprint_id is None
            or record.fingerprint_state is not FingerprintState.READY
        ):
            return False
        if not self._fingerprint_lookup_ready_now():
            return False
        with self._session_factory() as session:
            owed = IdentificationWorkRepository(session).fingerprint_lookup_owed(
                record.id, now=datetime.now(UTC)
            )
        return owed and not self._decision_closes_research(record)

    def _fingerprint_lookup_ready_now(self) -> bool:
        """``fingerprint_lookup_ready``, asked at most every few seconds (it reads the key)."""

        ready = self._fingerprint_lookup_ready
        if ready is None:
            return False
        now = time.monotonic()
        checked = self._fingerprint_ready_checked
        if checked is not None and now - checked[0] < _FINGERPRINT_READY_SECONDS:
            return checked[1]
        try:
            answer = bool(ready())
        except Exception:  # a credential store that cannot be read: nothing is retried
            answer = False
        self._fingerprint_ready_checked = (now, answer)
        return answer

    def _observe_album_rules(self) -> None:
        """Record the album-choice rules version a processing run works under (ID-2 b)."""

        if self._album_rules_version is None or not callable(
            getattr(self._session_factory, "begin", None)
        ):
            return
        self._album_rules_first_seen = first_seen(
            self._session_factory, self._album_rules_version, record=True
        )

    def _tag_match_rerun_due(self, record: InventoryRecord) -> bool:
        """A fingerprint match that agrees with the tags, researched before the album-choice
        rules took their present version (0.8.37 part AC2)."""

        if self._album_rules_version is None or not callable(
            getattr(self._session_factory, "begin", None)
        ):
            return False
        state = getattr(record.identification_state, "value", record.identification_state)
        review = getattr(record.review_state, "value", record.review_state)
        if (
            state != IdentificationState.IDENTIFIED.value
            or review != ReviewState.NOT_READY.value
            or record.unresolved_reason != PROVIDER_MATCHES_CURRENT_TAGS_REASON
        ):
            return False
        if self._album_rules_first_seen is None:
            self._album_rules_first_seen = first_seen(
                self._session_factory, self._album_rules_version, record=False
            )
        with self._session_factory() as session:
            latest = session.scalar(
                select(IdentificationRunModel.created_at)
                .where(IdentificationRunModel.inventory_record_id == record.id)
                .order_by(IdentificationRunModel.created_at.desc())
                .limit(1)
            )
        if latest is None:
            return False
        created = latest if latest.tzinfo is not None else latest.replace(tzinfo=UTC)
        return created < self._album_rules_first_seen

    def _remember_failure(self, record: _FailureSource | None, reason: str) -> None:
        """Remember a failed research (0.8.37, limitation FA-9); a memory that cannot be
        written never stops the batch."""

        if self._failure_memory is None or record is None:
            return
        try:
            self._failure_memory.remember(record, reason)
        except Exception:  # the memory is advice; the failure itself is already recorded
            return

    def _settle_failure(self, record: _FailureSource | None, outcome: object) -> None:
        """A research outcome of a track that had failed before: a failure is remembered, any
        other outcome forgets the earlier failures (0.8.37, limitation FA-9)."""

        if self._failure_memory is None or record is None:
            return
        disposition = getattr(outcome, "disposition", None)
        if disposition in {"failed", "failed_terminal"}:
            # An unexpected error, or a provider's final refusal: the same again next pass.
            self._remember_failure(record, str(getattr(outcome, "summary", "") or ""))
            return
        if disposition == "failed_retryable":
            return  # a passing provider fault keeps its own retry schedule
        state = getattr(record.identification_state, "value", record.identification_state)
        if state != IdentificationState.FAILED.value:
            return
        try:
            self._failure_memory.forget((record.path,))
        except Exception:
            return

    def _repeat_failure_waits(self, record: InventoryRecord) -> bool:
        """The track's research failed the same way twice in its present state (FA-9)."""

        if self._failure_memory is None:
            return False
        state = getattr(record.identification_state, "value", record.identification_state)
        if state != IdentificationState.FAILED.value:
            return False
        try:
            return self._failure_memory.waits(record)
        except Exception:
            return False

    def _provider_retry_is_due(self, record: InventoryRecord) -> bool:
        """Honor the durable provider backoff schedule before opening another network run.

        0.7.30: research that application shutdown interrupted has no back-off, so the next pass
        researches it at once, as it does a track whose research failed (0.7.29).

        0.8.37 (limitation FA-9): unless that research failed the same way twice in the file's
        present state and the app's present version (``research_repeat_failure_backoff``).
        """

        if self._repeat_failure_waits(record):
            return False
        provider_state = getattr(record, "provider_lookup_state", None)
        state_value = getattr(provider_state, "value", provider_state)
        if state_value not in {"partial", "failed_retryable"}:
            return True
        if record.current_fingerprint_id is None:
            return True
        with self._session_factory() as session:
            retry_at = IdentificationWorkRepository(session).next_current_inventory_retry_at(
                record.id
            )
        return retry_at is None or retry_at <= datetime.now(UTC)

    def _current_provider_retry_is_due(self, record: InventoryRecord) -> bool:
        """A provider retry of this source's current research exists and is due now (0.7.27).

        The same retry ``_provider_retry_is_due`` honours: a failed-retryable job attempted in
        the source's current research run of its current fingerprint, on a "partial" or
        "failed_retryable" source. Once research runs again the new run holds no failed attempt
        of that job (or a failed one with a new, later retry time), so a due retry forces at most
        one research run.
        """

        provider_state = getattr(record, "provider_lookup_state", None)
        state_value = getattr(provider_state, "value", provider_state)
        if state_value not in {"partial", "failed_retryable"}:
            return False
        if record.current_fingerprint_id is None:
            return False
        with self._session_factory() as session:
            retry_at = IdentificationWorkRepository(session).next_current_inventory_retry_at(
                record.id
            )
        return retry_at is not None and retry_at <= datetime.now(UTC)

    def _artwork_context(
        self, record: InventoryRecord
    ) -> tuple[CandidateRecord | None, tuple[str, ...]]:
        if record.review_state is not ReviewState.REQUIRED:
            return None, ()
        with self._session_factory() as session:
            candidates = IdentificationReviewRepository(session).list_current_candidates(
                record.path, limit=9
            )
        if not candidates:
            return None, ()
        candidate = candidates[0]
        alternates = tuple(
            dict.fromkeys(
                value.provider_release_id
                for value in candidates[1:]
                if value.release_group_id == candidate.release_group_id
                and value.provider_release_id is not None
            )
        )[:8]
        return candidate, alternates

    def _result(
        self,
        paths: tuple[Path, ...],
        audited: int,
        fingerprinted: int,
        identified: int,
        deep_researched: int,
        *,
        cancelled: bool,
        artwork_researched: int = 0,
        artwork_candidates: int = 0,
        audit_reused: int = 0,
        reconciled_review_candidates: int = 0,
        provider_deferred: int = 0,
        deep_research_limiter_wait_seconds: float = 0.0,
        deep_research_timeouts: int = 0,
        track_failures: Sequence[LibraryTrackFailure] = (),
        written_twin_carried: int = 0,
        lookups_off: str | None = None,
    ) -> LibraryProcessingResult:
        required = unresolved = blocked = 0
        for part in batched(paths, _WORK_PAGE):
            if cancelled:
                break
            for record in self._records(part):
                required += record.review_state is ReviewState.REQUIRED
                unresolved += record.identification_state in {
                    IdentificationState.AMBIGUOUS,
                    IdentificationState.UNRESOLVED,
                }
                blocked += record.fingerprint_state in {
                    FingerprintState.BLOCKED,
                    FingerprintState.FAILED,
                } or record.identification_state in {
                    IdentificationState.BLOCKED,
                    IdentificationState.FAILED,
                }
        return LibraryProcessingResult(
            requested=len(paths),
            audited=audited,
            fingerprinted=fingerprinted,
            identified=identified,
            deep_researched=deep_researched,
            artwork_researched=artwork_researched,
            artwork_candidates=artwork_candidates,
            audit_reused=audit_reused,
            reconciled_review_candidates=reconciled_review_candidates,
            provider_deferred=provider_deferred,
            deep_research_limiter_wait_seconds=round(deep_research_limiter_wait_seconds, 3),
            deep_research_timeouts=deep_research_timeouts,
            failed_tracks=len(track_failures),
            track_failures=tuple(track_failures),
            written_twin_carried=written_twin_carried,
            lookups_off=lookups_off,
            review_candidates=required,
            unresolved=unresolved,
            blocked_or_failed=blocked,
            cancelled=cancelled,
        )


def _carried_written_twin(outcome: object) -> bool:
    """A research outcome that carried a byte-identical written twin's values (0.7.36)."""

    return isinstance(outcome, IdentificationOutcome) and WRITTEN_TWIN_MARKER in outcome.summary


def _research_evidence_ready(record: InventoryRecord) -> bool:
    """Deep Research needs a current fingerprint row: Chromaprint, or an unavailable anchor.

    With the anchor (0.7.18) a track fpcalc cannot decode is researched from its tags, filename
    and media duration instead of dead-ending as blocked; its fingerprint stays failed.
    """

    return record.fingerprint_state is FingerprintState.READY or (
        has_unavailable_fingerprint_anchor(record)
    )


def _audit_is_current(record: InventoryRecord) -> bool:
    """Return whether unchanged source-bound integrity evidence can be reused safely."""

    if (
        getattr(record, "audio_integrity_state", None) not in {"pass", "attention", "fail"}
        or not audit_version_current(
            getattr(record, "audio_integrity_version", None),
            getattr(record, "header_duration_seconds", None),
            duration_seconds=getattr(record, "duration_seconds", None),
            decoded_seconds=getattr(record, "fingerprint_duration_seconds", None),
            findings=getattr(record, "audio_integrity_findings", None),
            fingerprint_failure_kind=getattr(record, "fingerprint_failure_kind", None),
        )
        or getattr(record, "audio_integrity_checked_at", None) is None
    ):
        return False
    try:
        identity = record.path.lstat()
    except OSError:
        return False
    return identity.st_size == record.size_bytes and identity.st_mtime_ns == record.modified_time_ns


def _candidate_has_unreviewed_metadata_changes(
    record: InventoryRecord, candidate: CandidateRecord
) -> bool:
    """Detect a stale no-change projection without reopening an authoritative decision."""

    if (
        record.review_state is not ReviewState.NOT_READY
        or getattr(candidate, "status", "proposed") != "proposed"
    ):
        return False
    return any(
        review_values_differ(current, proposed) and metadata_values_differ(current, proposed)
        for current, proposed in research_tag_pairs(candidate, record)
    )


def _needs_identification(record: InventoryRecord) -> bool:
    """Whether identification of the record's current bytes has still to run.

    0.8.13 (part X): a state carried through BeatNeat's own write (no current research run, no
    candidates: ``db.identification_carry``) counts as not started here, so processing
    researches the written bytes exactly as it did when the write reset the state.
    """

    if record.identification_state in {
        IdentificationState.NOT_STARTED,
        IdentificationState.BLOCKED,
        IdentificationState.FAILED,
    }:
        return True
    return bool(getattr(record, "carried_identification", False))


def _text_differs(current: str | None, proposed: str | None) -> bool:
    return metadata_values_differ(current, proposed)


def _permission_granted(cancellation: ProcessingCancellation) -> bool:
    if cancellation.is_cancelled():
        return False
    wait = getattr(cancellation, "wait_for_permission", None)
    return bool(wait()) if callable(wait) else True


def _run_bounded_rolling_futures[Job, JobResult](
    jobs: Sequence[Job],
    *,
    maximum_workers: int,
    thread_name_prefix: str,
    worker: Callable[[Job], JobResult],
    heartbeat: Callable[[], None] | None = None,
    completion_progress: Callable[[int, int], None] | None = None,
) -> tuple[tuple[Job, Future[JobResult]], ...]:
    """Keep a bounded worker pool full without fixed-cohort tail barriers.

    Results remain in input order for deterministic downstream decisions. Only provider/read work
    overlaps; callers still consume and commit the completed evidence through their ordered lane.
    """

    if not jobs:
        return ()
    worker_count = max(1, min(maximum_workers, len(jobs)))
    submitted: list[tuple[Job, Future[JobResult]] | None] = [None] * len(jobs)
    in_flight: dict[Future[JobResult], int] = {}
    next_index = 0
    finished_count = 0

    def submit_next(executor: ThreadPoolExecutor) -> bool:
        nonlocal next_index
        if next_index >= len(jobs):
            return False
        index = next_index
        next_index += 1
        future = executor.submit(worker, jobs[index])
        submitted[index] = (jobs[index], future)
        in_flight[future] = index
        return True

    with ThreadPoolExecutor(
        max_workers=worker_count,
        thread_name_prefix=thread_name_prefix,
    ) as executor:
        for _slot in range(worker_count):
            submit_next(executor)
        while in_flight:
            completed, _pending = wait(
                tuple(in_flight),
                timeout=_PROVIDER_HEARTBEAT_SECONDS,
                return_when=FIRST_COMPLETED,
            )
            if not completed:
                if heartbeat is not None:
                    heartbeat()
                if completion_progress is not None:
                    completion_progress(finished_count, len(jobs))
                continue
            for future in sorted(completed, key=lambda value: in_flight[value]):
                in_flight.pop(future)
                finished_count += 1
                submit_next(executor)
            if completion_progress is not None:
                completion_progress(finished_count, len(jobs))
    return tuple(value for value in submitted if value is not None)


def _wait_for_provider_futures(
    futures: Sequence[Future[Any]],
    *,
    progress: Callable[[LibraryProcessingProgress], None] | None,
    stage: str,
    completed: int,
    total: int,
    path: Path,
    stage_completed: int | None = None,
    stage_total: int | None = None,
) -> None:
    """Wait responsively and emit bounded heartbeats while provider workers are active."""

    pending = set(futures)
    started = time.monotonic()
    while pending:
        _done, pending = wait(
            pending,
            timeout=_PROVIDER_HEARTBEAT_SECONDS,
            return_when=FIRST_COMPLETED,
        )
        if pending and not _done:
            elapsed = max(0.0, time.monotonic() - started)
            finished = len(futures) - len(pending)
            _report(
                progress,
                stage,
                completed,
                total,
                path,
                (
                    f"Provider wait active · {finished:,} of {len(futures):,} worker(s) "
                    f"finished · {elapsed:.0f}s elapsed."
                ),
                active=True,
                stage_completed=stage_completed,
                stage_total=stage_total,
            )


def _report(
    callback: Callable[[LibraryProcessingProgress], None] | None,
    stage: str,
    completed: int,
    total: int,
    path: Path | None,
    message: str,
    *,
    active: bool = False,
    stage_completed: int | None = None,
    stage_total: int | None = None,
    kind: WaitKind | None = None,
) -> None:
    if callback is not None:
        callback(
            LibraryProcessingProgress(
                stage,
                completed,
                total,
                path,
                message,
                active,
                stage_completed,
                stage_total,
                kind,
            )
        )
