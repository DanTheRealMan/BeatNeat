"""Conservative provider-backed identification orchestration."""

from __future__ import annotations

import math
import re
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from difflib import SequenceMatcher
from http.client import IncompleteRead
from pathlib import Path
from typing import Literal, Protocol, cast
from uuid import UUID

from beatneat.application.disc_titles import refresh_researched_disc_title
from beatneat.application.lookup_consent import LookupsOff, until_off
from beatneat.application.manual_research import is_manual_research
from beatneat.application.metadata_comparison import review_values_differ, with_file_spelling
from beatneat.application.proposal_quality import (
    assess_filename_proposal,
    explicit_filename_identity,
    filename_declares_variant,
    tags_name_another_act,
)
from beatneat.application.release_policy import (
    EARLIER_ALBUM_SAME_SONG_MARKER,
    IDENTIFICATION_ALBUM_CHOICE_POLICY,
    OFFICIAL_FIRST_RELEASE_MARKER,
    VARIOUS_ARTISTS,
    AlbumTitleSource,
    OriginalAlbumPolicy,
    RankedReleaseContext,
    album_title_source,
    fold_latin_diacritics,
    has_original_album_context,
    is_chronologically_plausible_original_album,
    looks_like_live_album_title,
    official_date_unverified_groups,
    original_album_display_title,
    original_album_rank_bonus,
    rank_release_contexts,
    release_date_order,
    various_artists_release_credit,
    with_official_first_release_dates,
)
from beatneat.application.written_twin import WrittenTwinChecks, carry_written_twin
from beatneat.db.engine import SessionFactory
from beatneat.db.identification_repository import (
    IdentificationWorkRepository,
    ProviderLookupJobRecord,
)
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.album_title import album_title_key
from beatneat.domain.artist_credit import (
    FeaturedArtistJoinStyle,
    FeaturedArtistPolicy,
    artist_credit_for_policy,
)
from beatneat.domain.duration import (
    duration_integrity_tolerance_seconds,
    effective_local_duration,
    header_duration_note,
    is_strong_duration_anomaly,
)
from beatneat.domain.genre_values import split_genre_values
from beatneat.domain.identification import (
    CandidateProposal,
    CandidateRecord,
    EvidenceItem,
    ResearchSummaryKind,
    carries_exact_values,
)
from beatneat.domain.release_identity import canonical_uuid
from beatneat.domain.review_dates import (
    manual_review_date,
    release_date_evidence_values,
)
from beatneat.domain.transient_errors import is_transient_error
from beatneat.providers.acoustid import (
    AcoustIdLookup,
    AcoustIdUserKeyUnavailableError,
    ProviderBlockedError,
    ProviderCredentialRejectedError,
)
from beatneat.providers.http import (
    ProviderHttpError,
    ProviderResponseError,
    provider_http_error_summary,
)
from beatneat.providers.musicbrainz import MusicBrainzRecording, MusicBrainzRelease, SortNamePage


class AcoustIdProvider(Protocol):
    def lookup(
        self,
        *,
        fingerprint: str,
        duration_seconds: float,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AcoustIdLookup: ...


class MusicBrainzProvider(Protocol):
    def recording(
        self,
        recording_id: str,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> MusicBrainzRecording: ...


# The fingerprint identification's resolver version (0.7.94 part B: named so the research
# completion audit can tell its runs from Deep Research's).
IDENTIFICATION_RESOLVER_VERSION = "3-original-album-context"


@dataclass(frozen=True, slots=True)
class IdentificationOutcome:
    """Terminal, non-mutating result of one identification attempt."""

    disposition: str
    candidate_count: int
    run_id: str
    summary: str
    # Deep Research only (0.7.18): seconds this track spent queued for shared provider
    # rate-limit slots, and whether a per-track safety limit ended it.
    limiter_wait_seconds: float = 0.0
    timed_out: bool = False
    summary_kind: ResearchSummaryKind | None = field(default=None, metadata={"omit_if_none": True})
    # 0.9.10: the lookups were switched off, so this song was not looked up (or not to the end).
    lookups_off: bool | None = field(default=None, metadata={"omit_if_none": True})


def not_looked_up(reason: str) -> IdentificationOutcome:
    """A song research did not begin with, because its lookups are off: nothing is written."""

    return IdentificationOutcome("cancelled", 0, "", reason, lookups_off=True)


class CurrentFingerprintRequired(ValueError):
    """Deep Research cannot prove duration until the file has a current fingerprint."""


def _failure_kind(error: BaseException) -> ResearchSummaryKind:
    if isinstance(error, CurrentFingerprintRequired):
        return "stale_fingerprint"
    # A tag library or worker can wrap a network error ("MutagenError: [WinError 64] ..."):
    # read the whole cause chain and the message, not only the raised type.
    if is_transient_error(error):
        return "network_failure"
    if isinstance(error, ProviderHttpError):
        return "network_failure" if error.failure_kind == "network" else "answer"
    if isinstance(error, (IncompleteRead, ConnectionError, TimeoutError)):
        return "network_failure"
    return "answer"


def unexpected_research_error_reason(stage: str, error: BaseException) -> str:
    """The reason recorded on a track whose research raised unexpectedly (0.7.29)."""

    message = " ".join(str(error).split())
    detail = type(error).__name__ + (f": {message}" if message else "")
    if len(detail) > 300:
        detail = detail[:297] + "..."
    return (
        f"{stage} stopped on an unexpected error ({detail}); the track was released and the "
        "next pass researches it again."
    )


def release_failed_research_run(
    session_factory: SessionFactory,
    run_id: str,
    error: BaseException,
    *,
    stage: str,
    now: datetime,
) -> bool:
    """Close the run a research raised in, before the error propagates (0.7.29).

    See ``IdentificationWorkRepository.release_failed_identification_run``. A failure to
    release is noted on the original error, which still propagates; the batch surfaces, startup
    recovery and the next research of the track remain.
    """

    try:
        with session_factory() as session:
            released = IdentificationWorkRepository(session).release_failed_identification_run(
                run_id,
                reason=unexpected_research_error_reason(stage, error),
                now=now,
                summary_kind=_failure_kind(error) if stage == "Deep Research" else None,
            )
            session.commit()
    except Exception as release_error:
        error.add_note(
            f"Releasing identification run {run_id} also failed: {type(release_error).__name__}."
        )
        return False
    return released


def failed_research_outcome(stage: str, error: BaseException) -> IdentificationOutcome:
    """The ``failed`` outcome a batch records for a track whose research raised (0.7.29).

    Batch surfaces (``library.process``, ``library.identify``, ``library.deep_research`` and the
    Review recheck) record it and go on with the other tracks: before, a ``library.process``
    of 40 paths returned HTTP 400 "Provider lookup job is already terminal." twice because of
    one track. The processor has already released the run it began
    (``release_failed_research_run``), which recorded the same reason on the track.
    """

    return IdentificationOutcome(
        "failed",
        0,
        "",
        unexpected_research_error_reason(stage, error),
        summary_kind=_failure_kind(error) if stage == "Deep Research" else None,
    )


class IdentificationService:
    """Combine fingerprint and provider evidence without auto-writing metadata."""

    def __init__(
        self,
        *,
        session_factory: SessionFactory,
        acoustid: AcoustIdProvider,
        musicbrainz: MusicBrainzProvider,
        now: Callable[[], datetime],
        minimum_candidate_score: float = 0.55,
        maximum_candidates: int = 10,
        maximum_recording_lookups: int | None = None,
        high_confidence_threshold: float = 0.80,
        original_album_policy: OriginalAlbumPolicy = "earliest_album",
        featured_artist_policy: FeaturedArtistPolicy = "primary_only",
        featured_artist_join_style: FeaturedArtistJoinStyle = "feat.",
        written_twin_checks: WrittenTwinChecks = "todays_rules",
        album_title_source: AlbumTitleSource = "release_title",
        plain_punctuation: bool = True,
        lookups_off: LookupsOff | None = None,
    ) -> None:
        if not 0 <= minimum_candidate_score <= 1:
            raise ValueError("Candidate threshold must be between zero and one.")
        if maximum_candidates < 1:
            raise ValueError("At least one candidate slot is required.")
        recording_lookup_limit = (
            maximum_candidates if maximum_recording_lookups is None else maximum_recording_lookups
        )
        if not 1 <= recording_lookup_limit <= maximum_candidates:
            raise ValueError(
                "MusicBrainz recording lookups must be between one and the candidate limit."
            )
        if not 0 <= high_confidence_threshold <= 1:
            raise ValueError("High-confidence threshold must be between zero and one.")
        if original_album_policy not in {
            "earliest_album",
            "earliest_release",
            "prefer_user_edition",
        }:
            raise ValueError("Unknown original-album policy.")
        if featured_artist_policy not in {"primary_only", "include_featured"}:
            raise ValueError("Unknown featured-artist policy.")
        if featured_artist_join_style not in {"feat.", "featuring", "ft."}:
            raise ValueError("Unknown featured-artist join style.")
        self._session_factory = session_factory
        self._plain_punctuation = plain_punctuation
        self._acoustid = acoustid
        self._musicbrainz = musicbrainz
        self._now = now
        # 0.9.10: why the lookups must stop now, or None.
        self._lookups_off = lookups_off
        self._minimum_candidate_score = minimum_candidate_score
        self._maximum_candidates = maximum_candidates
        self._maximum_recording_lookups = recording_lookup_limit
        self._high_confidence_threshold = high_confidence_threshold
        self._original_album_policy = (
            "earliest_album"
            if original_album_policy == "prefer_user_edition"
            else original_album_policy
        )
        self._featured_artist_policy = featured_artist_policy
        self._featured_artist_join_style = featured_artist_join_style
        # 0.7.77: whether a byte-identical twin's values must pass today's rules to be carried.
        self._written_twin_checks: WrittenTwinChecks = written_twin_checks
        # 0.7.91: a proposal's album title is its release's own title by default.
        self._album_title_source: AlbumTitleSource = album_title_source
        self._progress_callback: Callable[[str], None] | None = None
        # 0.7.29: the run the calling thread's identification began, released on an error.
        self._track_state = threading.local()

    def set_progress_callback(self, callback: Callable[[str], None] | None) -> None:
        """Set a worker-owned, non-persistent provider-stage observer."""

        self._progress_callback = callback

    def _report_progress(self, stage: str) -> None:
        if self._progress_callback is not None:
            self._progress_callback(stage)

    def identify(
        self,
        path: Path,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> IdentificationOutcome:
        """Research one current fingerprint and persist reviewable evidence.

        0.7.29: an unexpected error after the run began closes the run and releases the source
        (``release_failed_research_run``) before it propagates, instead of leaving the source
        "querying" until the application restarts.

        0.7.36: a file byte-identical to the original of another file whose reviewed metadata was
        written gets that twin's written values as its only proposal, without a provider request
        (``written_twin.carry_written_twin``).
        """

        carried = carry_written_twin(
            self._session_factory,
            path,
            now=_as_utc(self._now()),
            checks=getattr(self, "_written_twin_checks", "todays_rules"),
        )
        if carried is not None:
            self._report_progress("Carried the values written to a byte-identical twin")
            return IdentificationOutcome("review_required", 1, carried.run_id, carried.summary)
        if (switched_off := self._switched_off()) is not None:
            return not_looked_up(switched_off)
        self._track_state.run_id = None
        try:
            with album_title_source(getattr(self, "_album_title_source", "release_title")):
                return self._identify_track(path, is_cancelled=is_cancelled)
        except Exception as error:
            run_id = getattr(self._track_state, "run_id", None)
            if run_id is not None:
                release_failed_research_run(
                    self._session_factory,
                    run_id,
                    error,
                    stage="Identification",
                    now=_as_utc(self._now()),
                )
            raise
        finally:
            self._track_state.run_id = None

    def _switched_off(self) -> str | None:
        off = getattr(self, "_lookups_off", None)
        return None if off is None else off(fresh=True)

    def _identify_track(
        self,
        path: Path,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> IdentificationOutcome:
        cancellation_requested = until_off(is_cancelled, getattr(self, "_lookups_off", None)) or (
            lambda: False
        )
        timestamp = _as_utc(self._now())
        with self._session_factory() as session:
            inventory = InventoryRepository(session).get_by_path(path)
            if inventory is None:
                raise ValueError(f"Unknown inventory path: {path}")
            if inventory.fingerprint is None or inventory.fingerprint_duration_seconds is None:
                raise ValueError("Identification requires a current fingerprint.")
            work = IdentificationWorkRepository(session)
            run = work.begin_identification_run(
                inventory_record_id=inventory.id,
                resolver_version=IDENTIFICATION_RESOLVER_VERSION,
                scoring_policy_version=(
                    f"conservative-v4-{self._original_album_policy}-{self._featured_artist_policy}-"
                    f"{self._featured_artist_join_style.replace('.', '')}"
                ),
                now=timestamp,
            )
            lookup_job = work.enqueue_provider_lookup(
                fingerprint_id=run.fingerprint_id,
                identification_run_id=run.id,
                provider="acoustid",
                lookup_kind="fingerprint",
                request_summary="AcoustID fingerprint lookup (credentials omitted)",
                now=timestamp,
            )
            work.mark_identification_running(run.id, now=timestamp)
            work.mark_provider_lookup_running(
                lookup_job.id,
                attempt_id=lookup_job.attempt_id,
                identification_run_id=run.id,
                now=timestamp,
            )
            session.commit()
        self._track_state.run_id = run.id

        try:
            self._report_progress("AcoustID fingerprint lookup")
            acoustid_lookup = self._acoustid.lookup(
                fingerprint=inventory.fingerprint,
                duration_seconds=inventory.fingerprint_duration_seconds,
                is_cancelled=cancellation_requested,
            )
            _validate_acoustid_lookup(acoustid_lookup)
        except ProviderBlockedError as blocked:
            # A missing personal key or a provider rejection keeps the lookup due
            # for the next library.process once both keys are ready.
            retryable_key = isinstance(
                blocked, (AcoustIdUserKeyUnavailableError, ProviderCredentialRejectedError)
            )
            reason = (
                " ".join(str(blocked).split())
                if retryable_key
                else "AcoustID credential is unavailable or not configured."
            )
            with self._session_factory() as session:
                work = IdentificationWorkRepository(session)
                work.finish_provider_lookup(
                    lookup_job.id,
                    attempt_id=lookup_job.attempt_id,
                    status="blocked",
                    http_status=(
                        blocked.http_status
                        if isinstance(blocked, ProviderCredentialRejectedError)
                        else None
                    ),
                    error=f"{reason} [credential]" if retryable_key else reason,
                    now=timestamp,
                )
                stale_outcome = self._supersede_stale_run(work, run.id, timestamp)
                if stale_outcome is not None:
                    session.commit()
                    return stale_outcome
                work.finish_identification_run(
                    run.id,
                    status="blocked",
                    final_disposition="blocked",
                    summary=reason,
                    now=timestamp,
                )
                work.mark_inventory_identification_blocked(
                    inventory.id,
                    reason=reason,
                    now=timestamp,
                )
                session.commit()
            return IdentificationOutcome(
                disposition="blocked",
                candidate_count=0,
                run_id=run.id,
                summary=reason,
            )
        except ProviderHttpError as error:
            if cancellation_requested() or self._switched_off() is not None:
                return self._cancel_run(
                    run_id=run.id,
                    inventory_record_id=inventory.id,
                    musicbrainz_jobs={"acoustid": lookup_job},
                    completed_job_ids=set(),
                    timestamp=timestamp,
                )
            provider_state: Literal["failed_retryable", "failed_terminal"] = (
                "failed_retryable" if error.retryable else "failed_terminal"
            )
            reason = provider_http_error_summary("AcoustID", "fingerprint lookup", error)
            if error.provider_reason == "request_rejected":
                # 0.8.x (unreleased): AcoustID refused this file's request (an invalid
                # fingerprint or duration): terminal for this fingerprint, unlike a refused key,
                # a quota or an outage, which leave the file retryable.
                reason = (
                    f"AcoustID refused this file's fingerprint lookup (HTTP {error.status}"
                    + (
                        f", AcoustID error {error.provider_code}"
                        if error.provider_code is not None
                        else ""
                    )
                    + ") [request]"
                )
                provider_state = "failed_terminal"
            with self._session_factory() as session:
                work = IdentificationWorkRepository(session)
                work.finish_provider_lookup(
                    lookup_job.id,
                    attempt_id=lookup_job.attempt_id,
                    status=provider_state,
                    http_status=error.status,
                    error=reason,
                    now=timestamp,
                )
                stale_outcome = self._supersede_stale_run(work, run.id, timestamp)
                if stale_outcome is not None:
                    session.commit()
                    return stale_outcome
                work.finish_identification_run(
                    run.id,
                    status="failed",
                    final_disposition=provider_state,
                    summary=reason,
                    now=timestamp,
                )
                work.mark_inventory_identification_failed(
                    inventory.id,
                    provider_state=provider_state,
                    reason=reason,
                    now=timestamp,
                )
                session.commit()
            return IdentificationOutcome(
                disposition=provider_state,
                candidate_count=0,
                run_id=run.id,
                summary=reason,
            )
        except Exception as error:
            reason = (
                "AcoustID returned an invalid response."
                if isinstance(error, ProviderResponseError)
                else "AcoustID lookup failed unexpectedly."
            )
            with self._session_factory() as session:
                work = IdentificationWorkRepository(session)
                work.finish_provider_lookup(
                    lookup_job.id,
                    attempt_id=lookup_job.attempt_id,
                    status="failed_terminal",
                    error=reason,
                    now=timestamp,
                )
                stale_outcome = self._supersede_stale_run(work, run.id, timestamp)
                if stale_outcome is not None:
                    session.commit()
                    return stale_outcome
                work.finish_identification_run(
                    run.id,
                    status="failed",
                    final_disposition="failed_terminal",
                    summary=reason,
                    now=timestamp,
                )
                work.mark_inventory_identification_failed(
                    inventory.id,
                    provider_state="failed_terminal",
                    reason=reason,
                    now=timestamp,
                )
                session.commit()
            return IdentificationOutcome(
                disposition="failed_terminal",
                candidate_count=0,
                run_id=run.id,
                summary=reason,
            )

        recording_ids = tuple(
            dict.fromkeys(
                recording_id
                for match in sorted(acoustid_lookup.matches, key=lambda item: -item.score)
                for recording_id in match.recording_ids
            )
        )[: self._maximum_recording_lookups]
        with self._session_factory() as session:
            work = IdentificationWorkRepository(session)
            for match in acoustid_lookup.matches:
                work.store_provider_result(
                    identification_run_id=run.id,
                    provider_lookup_job_id=lookup_job.id,
                    provider="acoustid",
                    result_kind="fingerprint_match",
                    external_id=match.acoustid_id,
                    payload={
                        "score": match.score,
                        "recording_ids": list(match.recording_ids),
                    },
                    from_cache=acoustid_lookup.from_cache,
                    retrieved_at=acoustid_lookup.retrieved_at,
                )
            work.finish_provider_lookup(
                lookup_job.id,
                attempt_id=lookup_job.attempt_id,
                status="succeeded" if acoustid_lookup.matches else "no_match",
                now=timestamp,
            )
            session.commit()

        recordings: dict[str, MusicBrainzRecording] = {}
        # 0.7.32: release groups read for their earliest official release, and those whose date
        # it changed: group -> (MusicBrainz's date, the official date).
        official_reads: dict[str, str | None] = {}
        official_dates: dict[str, tuple[str, str]] = {}
        official_reader = getattr(
            self._musicbrainz, "release_group_official_first_release_date", None
        )
        provider_failures: list[Literal["failed_retryable", "failed_terminal"]] = []
        completed_musicbrainz_jobs: set[str] = set()
        musicbrainz_jobs: dict[str, ProviderLookupJobRecord] = {}
        for recording_index, recording_id in enumerate(recording_ids, start=1):
            if cancellation_requested():
                return self._cancel_run(
                    run_id=run.id,
                    inventory_record_id=inventory.id,
                    musicbrainz_jobs=musicbrainz_jobs,
                    completed_job_ids=completed_musicbrainz_jobs,
                    timestamp=timestamp,
                )
            with self._session_factory() as session:
                musicbrainz_job = IdentificationWorkRepository(session).enqueue_provider_lookup(
                    fingerprint_id=run.fingerprint_id,
                    identification_run_id=run.id,
                    provider="musicbrainz",
                    lookup_kind="recording",
                    lookup_identity=recording_id,
                    request_summary=f"MusicBrainz recording lookup {recording_id}",
                    now=timestamp,
                )
                session.commit()
            musicbrainz_jobs[recording_id] = musicbrainz_job
            with self._session_factory() as session:
                IdentificationWorkRepository(session).mark_provider_lookup_running(
                    musicbrainz_job.id,
                    attempt_id=musicbrainz_job.attempt_id,
                    identification_run_id=run.id,
                    now=timestamp,
                )
                session.commit()
            try:
                self._report_progress(
                    f"MusicBrainz recording {recording_index} of {len(recording_ids)} "
                    "and original-album chronology"
                )
                recording = self._musicbrainz.recording(
                    recording_id, is_cancelled=cancellation_requested
                )
                _validate_musicbrainz_recording(recording, expected_recording_id=recording_id)
            except ProviderHttpError as error:
                if cancellation_requested() or self._switched_off() is not None:
                    return self._cancel_run(
                        run_id=run.id,
                        inventory_record_id=inventory.id,
                        musicbrainz_jobs=musicbrainz_jobs,
                        completed_job_ids=completed_musicbrainz_jobs,
                        timestamp=timestamp,
                    )
                failure_state: Literal["failed_retryable", "failed_terminal"] = (
                    "failed_retryable" if error.retryable else "failed_terminal"
                )
                provider_failures.append(failure_state)
                with self._session_factory() as session:
                    IdentificationWorkRepository(session).finish_provider_lookup(
                        musicbrainz_job.id,
                        attempt_id=musicbrainz_job.attempt_id,
                        status=failure_state,
                        http_status=error.status,
                        error=provider_http_error_summary(
                            "MusicBrainz", "recording enrichment", error
                        ),
                        now=timestamp,
                    )
                    session.commit()
                completed_musicbrainz_jobs.add(musicbrainz_job.id)
                continue
            except Exception as error:
                provider_failures.append("failed_terminal")
                reason = (
                    "MusicBrainz returned an invalid response."
                    if isinstance(error, ProviderResponseError)
                    else "MusicBrainz lookup failed unexpectedly."
                )
                with self._session_factory() as session:
                    IdentificationWorkRepository(session).finish_provider_lookup(
                        musicbrainz_job.id,
                        attempt_id=musicbrainz_job.attempt_id,
                        status="failed_terminal",
                        error=reason,
                        now=timestamp,
                    )
                    session.commit()
                completed_musicbrainz_jobs.add(musicbrainz_job.id)
                continue
            recordings[recording_id] = recording
            with self._session_factory() as session:
                work = IdentificationWorkRepository(session)
                work.store_provider_result(
                    identification_run_id=run.id,
                    provider_lookup_job_id=musicbrainz_job.id,
                    provider="musicbrainz",
                    result_kind="recording",
                    external_id=recording.recording_id,
                    payload=_recording_payload(recording),
                    from_cache=recording.from_cache,
                    retrieved_at=recording.retrieved_at,
                )
                work.finish_provider_lookup(
                    musicbrainz_job.id,
                    attempt_id=musicbrainz_job.attempt_id,
                    status="succeeded",
                    now=timestamp,
                )
                session.commit()
            completed_musicbrainz_jobs.add(musicbrainz_job.id)
            if callable(official_reader):
                # The stored dossier stays what MusicBrainz returned; the proposals date its
                # albums by their earliest official release (0.7.32).
                recordings[recording_id] = official_first_release_recording(
                    recording,
                    lambda group_id: cast(
                        str | None,
                        official_reader(group_id, is_cancelled=cancellation_requested),
                    ),
                    reads=official_reads,
                    corrections=official_dates,
                    is_cancelled=cancellation_requested,
                )
            interim_proposals = self._proposals(
                inventory, acoustid_lookup, recordings, official_dates=official_dates
            )
            if (
                interim_proposals
                and interim_proposals[0].confidence_score >= self._high_confidence_threshold
                and interim_proposals[0].album is not None
                and has_original_album_context(
                    recording.releases,
                    recording_artist=recording.artist_credit,
                )
                and recording_index < len(recording_ids)
            ):
                self._report_progress(
                    f"High-confidence original-album context reached after {recording_index} of "
                    f"{len(recording_ids)} recording lookups"
                )
                break

        if cancellation_requested() or self._switched_off() is not None:
            return self._cancel_run(
                run_id=run.id,
                inventory_record_id=inventory.id,
                musicbrainz_jobs=musicbrainz_jobs,
                completed_job_ids=completed_musicbrainz_jobs,
                timestamp=timestamp,
            )

        if recording_ids and not recordings:
            failure_disposition: Literal["failed_retryable", "failed_terminal"] = (
                "failed_retryable" if "failed_retryable" in provider_failures else "failed_terminal"
            )
            summary = "MusicBrainz enrichment failed; no candidate dossier was produced."
            with self._session_factory() as session:
                work = IdentificationWorkRepository(session)
                stale_outcome = self._supersede_stale_run(work, run.id, timestamp)
                if stale_outcome is not None:
                    session.commit()
                    return stale_outcome
                work.finish_identification_run(
                    run.id,
                    status="failed",
                    final_disposition=failure_disposition,
                    summary=summary,
                    now=timestamp,
                )
                work.mark_inventory_identification_failed(
                    inventory.id,
                    provider_state="partial",
                    reason=summary,
                    now=timestamp,
                )
                session.commit()
            return IdentificationOutcome(
                disposition=failure_disposition,
                candidate_count=0,
                run_id=run.id,
                summary=summary,
            )

        self._report_progress("Ranking original-album evidence")
        proposals = self._proposals(
            inventory,
            acoustid_lookup,
            recordings,
            official_dates=official_dates,
            witnesses=self._cached_fingerprint_recordings(acoustid_lookup, recordings),
        )
        sort_page = None
        if is_manual_research():
            refresh_researched_disc_title(
                self._musicbrainz, proposals, is_cancelled=cancellation_requested
            )
            sort_page = _researched_sort_page(
                self._musicbrainz, proposals, is_cancelled=cancellation_requested
            )
        filename_conflict = (
            bool(explicit_filename_identity(inventory.path))
            and bool(recordings)
            and all(
                not _recording_matches_explicit_filename(inventory, recording)
                for recording in recordings.values()
            )
        )
        duration_conflict = bool(recordings) and all(
            _duration_materially_conflicts(
                effective_local_duration(
                    inventory.duration_seconds,
                    inventory.fingerprint_duration_seconds,
                    header_estimate=getattr(inventory, "header_duration_seconds", None),
                ),
                recording.duration_ms,
            )
            for recording in recordings.values()
        )
        current_metadata = bool(
            proposals
            and inventory.artwork_count > 0
            and _proposal_matches_current_metadata(
                proposals[0], inventory, plain_punctuation=self._plain_punctuation
            )
        )
        summary = (
            "Provider identification matches the current title, artist, album, and album "
            "date; existing "
            "artwork is already present, so no Review change was created."
            if current_metadata
            else f"{len(proposals)} provider-backed candidate(s) require review."
            if proposals
            else (
                "Fingerprint candidates conflicted with the explicit Artist - Title filename. "
                "No Ready proposal was created; Deep Research should verify the filename identity."
                if filename_conflict
                else (
                    "Fingerprint candidates materially disagreed with the local song length. "
                    "No Ready proposal was created; Deep Research should verify the recording "
                    "or a declared alternate version."
                    if duration_conflict
                    else "The recording identity was found, but no verified original album was "
                    "resolved. Run Deep Research to continue album discovery."
                )
                if recordings
                else "No provider-backed candidate met the conservative threshold."
            )
        )
        header_note = header_duration_note(
            inventory.duration_seconds,
            inventory.fingerprint_duration_seconds,
            header_estimate=getattr(inventory, "header_duration_seconds", None),
        )
        if header_note is not None:
            # 0.7.20: say that the header length was set aside for the decoded one.
            summary = f"{summary} {header_note}"
        disposition = (
            "current_metadata"
            if current_metadata
            else "review_required"
            if proposals
            else "unresolved"
        )
        provider_projection: Literal["completed", "partial", "no_match"] = (
            "partial"
            if provider_failures
            else ("completed" if acoustid_lookup.matches else "no_match")
        )
        with self._session_factory() as session:
            self._report_progress("Saving identification evidence")
            work = IdentificationWorkRepository(session)
            stale_outcome = self._supersede_stale_run(work, run.id, timestamp)
            if stale_outcome is not None:
                session.commit()
                return stale_outcome
            _save_sort_page(work, run.id, sort_page)
            review = IdentificationReviewRepository(session)
            review.replace_candidates(
                path,
                proposals,
                identification_run_id=run.id,
                review_required=not current_metadata,
            )
            work.finish_identification_run(
                run.id,
                status="completed",
                final_disposition=disposition,
                summary=summary,
                now=timestamp,
            )
            work.set_inventory_provider_state(
                inventory.id,
                state=provider_projection,
                now=timestamp,
            )
            session.commit()
        return IdentificationOutcome(
            disposition=disposition,
            candidate_count=len(proposals),
            run_id=run.id,
            summary=summary,
        )

    def _cancel_run(
        self,
        *,
        run_id: str,
        inventory_record_id: int,
        musicbrainz_jobs: dict[str, ProviderLookupJobRecord],
        completed_job_ids: set[str],
        timestamp: datetime,
    ) -> IdentificationOutcome:
        switched_off = self._switched_off()
        reason = (
            switched_off or "Identification was cancelled before provider enrichment completed."
        )
        with self._session_factory() as session:
            work = IdentificationWorkRepository(session)
            for job in musicbrainz_jobs.values():
                if job.id in completed_job_ids:
                    continue
                work.finish_provider_lookup(
                    job.id,
                    attempt_id=job.attempt_id,
                    status="blocked",
                    error=reason,
                    now=timestamp,
                )
            stale_outcome = self._supersede_stale_run(work, run_id, timestamp)
            if stale_outcome is not None:
                session.commit()
                return stale_outcome
            work.finish_identification_run(
                run_id,
                status="blocked",
                final_disposition="cancelled",
                summary=reason,
                now=timestamp,
            )
            work.mark_inventory_identification_blocked(
                inventory_record_id,
                reason=reason,
                now=timestamp,
            )
            session.commit()
        return IdentificationOutcome(
            disposition="cancelled",
            candidate_count=0,
            run_id=run_id,
            summary=reason,
            lookups_off=True if switched_off else None,
        )

    @staticmethod
    def _supersede_stale_run(
        work: IdentificationWorkRepository,
        run_id: str,
        timestamp: datetime,
    ) -> IdentificationOutcome | None:
        if work.identification_run_is_current(
            run_id
        ) and work.claim_current_identification_projection(run_id):
            return None
        summary = "Source changed while identification was running; results were not applied."
        work.finish_identification_run(
            run_id,
            status="superseded",
            final_disposition="stale_source",
            summary=summary,
            now=timestamp,
        )
        return IdentificationOutcome(
            disposition="stale_source",
            candidate_count=0,
            run_id=run_id,
            summary=summary,
        )

    def _cached_fingerprint_recordings(
        self,
        acoustid_lookup: AcoustIdLookup,
        recordings: Mapping[str, MusicBrainzRecording],
    ) -> tuple[MusicBrainzRecording, ...]:
        """The fingerprint's unopened recordings the MusicBrainz cache holds (0.7.34).

        The lookups stop at the first high-confidence album, so the act's earlier album of the
        song on another recording of the same audio can stay unopened (America "Sister Golden
        Hair": the 2006 "Here & Now" take first, "Hearts", 1975, never read). The next
        CACHED_FINGERPRINT_WITNESSES recording IDs are read from the cache only, never
        requested, and serve only as ``_fingerprint_earlier_album`` witnesses.
        """

        reader = getattr(self._musicbrainz, "cached_recording", None)
        if not callable(reader):
            return ()
        unopened = [
            recording_id
            for recording_id in dict.fromkeys(
                recording_id
                for match in sorted(acoustid_lookup.matches, key=lambda item: -item.score)
                for recording_id in match.recording_ids
            )
            if recording_id not in recordings
        ][:CACHED_FINGERPRINT_WITNESSES]
        witnesses: list[MusicBrainzRecording] = []
        for recording_id in unopened:
            try:
                cached = reader(recording_id)
                if cached is None:
                    continue
                _validate_musicbrainz_recording(cached, expected_recording_id=recording_id)
            except (ProviderResponseError, ValueError, TypeError):
                continue
            witnesses.append(cast(MusicBrainzRecording, cached))
        return tuple(witnesses)

    def _proposals(
        self,
        inventory: InventoryRecord,
        acoustid_lookup: AcoustIdLookup,
        recordings: dict[str, MusicBrainzRecording],
        *,
        official_dates: Mapping[str, tuple[str, str]] | None = None,
        witnesses: tuple[MusicBrainzRecording, ...] = (),
    ) -> tuple[CandidateProposal, ...]:
        """Ranked AcoustID proposals (``_acoustid_proposals``), their album titles named by
        ``album_title_source`` (0.7.91)."""

        with album_title_source(getattr(self, "_album_title_source", "release_title")):
            return self._acoustid_proposals(
                inventory,
                acoustid_lookup,
                recordings,
                official_dates=official_dates,
                witnesses=witnesses,
            )

    def _acoustid_proposals(
        self,
        inventory: InventoryRecord,
        acoustid_lookup: AcoustIdLookup,
        recordings: dict[str, MusicBrainzRecording],
        *,
        official_dates: Mapping[str, tuple[str, str]] | None = None,
        witnesses: tuple[MusicBrainzRecording, ...] = (),
    ) -> tuple[CandidateProposal, ...]:
        """Ranked AcoustID proposals; ``official_dates`` (0.7.32) are the release groups the
        recordings date by their earliest official release, group -> (MusicBrainz's date, the
        official date), whose proposals say so.

        0.7.34: a proposal of an album later than the act's album of the song on another
        recording the fingerprint names (opened, or one of the cached ``witnesses``) is marked
        EARLIER_ALBUM_SAME_SONG_MARKER and ranks below every unmarked proposal.
        """

        official = official_dates or {}
        local_seconds = effective_local_duration(
            inventory.duration_seconds,
            inventory.fingerprint_duration_seconds,
            header_estimate=getattr(inventory, "header_duration_seconds", None),
        )
        # (later than an album another fingerprint recording carries, rank score, policy rank,
        # proposal); the first flag sorts such a proposal below every other (0.7.34).
        candidates: list[tuple[bool, float, int, CandidateProposal]] = []
        seen_recordings: set[str] = set()
        for match in acoustid_lookup.matches:
            for recording_id in match.recording_ids:
                if recording_id in seen_recordings:
                    continue
                seen_recordings.add(recording_id)
                recording = recordings.get(recording_id)
                if recording is None:
                    continue
                score, evidence = _recording_evidence(inventory, match.score, recording)
                if score < self._minimum_candidate_score:
                    continue
                ranked_releases: tuple[RankedReleaseContext | None, ...] = (
                    tuple(
                        ranked
                        for ranked in rank_release_contexts(
                            recording.releases,
                            policy=self._original_album_policy,
                            current_album=inventory.album,
                            recording_artist=recording.artist_credit,
                        )
                        if original_album_rank_bonus(
                            ranked.release,
                            recording_artist=recording.artist_credit,
                        )
                        >= 0.10
                    )[:3]
                    if recording.releases
                    else (None,)
                )
                if not ranked_releases:
                    ranked_releases = (None,)
                for policy_rank, ranked_release in enumerate(ranked_releases):
                    release = None if ranked_release is None else ranked_release.release
                    candidate_score = score
                    if candidate_score < self._minimum_candidate_score:
                        continue
                    release_confidence = (
                        None if ranked_release is None else ranked_release.confidence
                    )
                    reported = (
                        None
                        if release is None
                        else official.get(release.release_group_id or "", (None, None))[0]
                    )
                    # 0.7.34: another recording the fingerprint names carries the song on the
                    # act's earlier album, so this later album is not the song's original.
                    earlier = (
                        None
                        if release is None
                        else _fingerprint_earlier_album(
                            (*recordings.values(), *witnesses),
                            recording=recording,
                            release=release,
                            local_seconds=local_seconds,
                        )
                    )
                    release_evidence = evidence + _release_evidence(
                        recording,
                        release,
                        policy_summary=(None if ranked_release is None else ranked_release.summary),
                        reported_first_release_date=reported,
                    )
                    proposal = CandidateProposal(
                        provider="acoustid+musicbrainz",
                        provider_recording_id=recording.recording_id,
                        provider_release_id=None if release is None else release.release_id,
                        title=recording.title,
                        artist=artist_credit_for_policy(
                            recording.artist_credit,
                            self._featured_artist_policy,
                            self._featured_artist_join_style,
                        ),
                        album=(None if release is None else original_album_display_title(release)),
                        release_group_id=None if release is None else release.release_group_id,
                        release_date=None if release is None else release.date,
                        original_release_date=(
                            None if release is None else release.release_group_first_release_date
                        ),
                        edition=None if release is None else _edition_label(release),
                        source_url=f"https://musicbrainz.org/recording/{recording.recording_id}",
                        confidence_score=candidate_score,
                        recording_confidence_score=score,
                        release_confidence_score=release_confidence,
                        rank=1,
                        query_summary=(
                            "Chromaprint matched an AcoustID recording; MusicBrainz supplied "
                            "recording and release context"
                            + ("" if reported is None else f"; {OFFICIAL_FIRST_RELEASE_MARKER}")
                            + ("" if earlier is None else f"; {EARLIER_ALBUM_SAME_SONG_MARKER}")
                            + ". Human review remains required."
                        ),
                        retrieved_at=max(acoustid_lookup.retrieved_at, recording.retrieved_at),
                        evidence=release_evidence,
                        # 0.7.92: a soundtrack or compilation credited to
                        # Various Artists keeps it as the album artist, never the performer.
                        album_artist=(
                            VARIOUS_ARTISTS
                            if release is not None and various_artists_release_credit(release)
                            else None
                        ),
                    )
                    rank_score = candidate_score + original_album_rank_bonus(
                        release,
                        recording_artist=recording.artist_credit,
                    )
                    if proposal.album and proposal.album.strip() not in {"-", "—"}:
                        candidates.append((earlier is not None, rank_score, policy_rank, proposal))
        candidates.sort(
            key=lambda item: (
                item[0],
                -item[1],
                item[2],
                # 0.7.31: dates compare at the precision both share ("2003" is not before
                # "2003-04-15"), as the release contexts' own order does.
                release_date_order(item[3].original_release_date),
                release_date_order(item[3].release_date),
                item[3].provider_recording_id or "",
                item[3].provider_release_id or "",
            )
        )
        ranked: list[CandidateProposal] = []
        for rank, (_, _, _, proposal) in enumerate(candidates[: self._maximum_candidates], start=1):
            ranked.append(
                CandidateProposal(
                    provider=proposal.provider,
                    provider_recording_id=proposal.provider_recording_id,
                    provider_release_id=proposal.provider_release_id,
                    title=proposal.title,
                    artist=proposal.artist,
                    album=proposal.album,
                    release_group_id=proposal.release_group_id,
                    release_date=proposal.release_date,
                    original_release_date=proposal.original_release_date,
                    edition=proposal.edition,
                    source_url=proposal.source_url,
                    confidence_score=proposal.confidence_score,
                    recording_confidence_score=proposal.recording_confidence_score,
                    release_confidence_score=proposal.release_confidence_score,
                    rank=rank,
                    query_summary=proposal.query_summary,
                    retrieved_at=proposal.retrieved_at,
                    evidence=proposal.evidence,
                    genre=proposal.genre,
                    composer=proposal.composer,
                    producer=proposal.producer,
                    publisher=proposal.publisher,
                    album_artist=proposal.album_artist,
                )
            )
        return tuple(ranked)


@dataclass(frozen=True, slots=True)
class FingerprintAlbumWitness:
    """The act's earliest album of the song on a recording the file's fingerprint names."""

    recording_id: str
    artist_credit: str
    duration_ms: int | None
    date: str
    year: int
    album: str
    release_group_id: str | None


# Punctuation a song title's comparison form drops ("Burnin' for You", a typographic apostrophe).
_TITLE_PUNCTUATION = re.compile(r"[^\w\s]")


def fingerprint_album_witness(
    recording: MusicBrainzRecording,
    *,
    title: str,
    artist: str,
    local_seconds: float | None,
) -> FingerprintAlbumWitness | None:
    """The act's earliest album ``recording`` carries the song on, or None (0.7.34).

    ``recording`` is one the file's AcoustID fingerprint names: the same audio, which
    MusicBrainz often files as several recordings, one per compilation that copied it. AcoustID
    also names other songs (mislinks), so the recording witnesses the song's album only when its
    title is the song's (``_song_title_key``: case, diacritics, punctuation and "&"/"and" aside;
    "The Unforgiven" is not "The Unforgiven II", "Song (Live)" not "Song"), credits the same act
    (``tags_name_another_act``'s test: spelling, credit style, one credit's words inside the
    other's, so "The Jimi Hendrix Experience" for "Jimi Hendrix"), has a known length within the
    duration tolerance of the file's, and an artist album release (``original_album_rank_bonus``
    0.10 or more: official, not a compilation, soundtrack, live or various-artists release) that
    passes the original-album chronology and is not titled as a concert album.

    Example: Jimi Hendrix "All Along the Watchtower" (from a 2007 compilation) went to
    "Hey Joe" (1975, from Discogs; its MusicBrainz group holds one undated bootleg) on the
    catalog route, while recording 44f896ea, which the file's fingerprint names, is the
    Experience's on "Electric Ladyland" (1968-10-25).
    """

    if (
        recording.duration_ms is None
        or local_seconds is None
        or _duration_materially_conflicts(local_seconds, recording.duration_ms)
        or not _song_title_key(title)
        or _song_title_key(recording.title) != _song_title_key(title)
        or tags_name_another_act(artist, recording.artist_credit)
    ):
        return None
    albums: list[FingerprintAlbumWitness] = []
    for release in recording.releases:
        date = release.release_group_first_release_date or release.date
        year = _date_year(date)
        if (
            date is None
            or year is None
            or original_album_rank_bonus(release, recording_artist=recording.artist_credit) < 0.10
            or looks_like_live_album_title(release.title)
            or not is_chronologically_plausible_original_album(
                release,
                releases=recording.releases,
                recording_artist=recording.artist_credit,
                # 0.7.84: Identification keeps the album-choice rules before ruling r.
                policy=IDENTIFICATION_ALBUM_CHOICE_POLICY,
            )
        ):
            continue
        albums.append(
            FingerprintAlbumWitness(
                recording.recording_id,
                recording.artist_credit,
                recording.duration_ms,
                date,
                year,
                original_album_display_title(release),
                release.release_group_id,
            )
        )
    return min(albums, key=lambda item: release_date_order(item.date), default=None)


def _fingerprint_earlier_album(
    recordings: Iterable[MusicBrainzRecording],
    *,
    recording: MusicBrainzRecording,
    release: MusicBrainzRelease,
    local_seconds: float | None,
) -> FingerprintAlbumWitness | None:
    """Another fingerprint recording's act album of the song, earlier than ``release`` (0.7.34).

    The AcoustID proposals rank each recording's releases on their own, so a later album of
    the fingerprint's best-scoring recording could outrank the act's earlier album that another
    recording of the same audio carries. Such a proposal is marked
    EARLIER_ALBUM_SAME_SONG_MARKER, as Deep Research's earlier-album guard marks it (0.7.23),
    and ranks below every proposal without the mark.
    """

    year = _date_year(release.release_group_first_release_date or release.date)
    if year is None:
        return None
    album_key = album_title_key(original_album_display_title(release))
    earlier = [
        witness
        for other in recordings
        if other.recording_id != recording.recording_id
        and (
            witness := fingerprint_album_witness(
                other,
                title=recording.title,
                artist=recording.artist_credit,
                local_seconds=local_seconds,
            )
        )
        is not None
        and witness.year < year
        and (
            witness.release_group_id is None or witness.release_group_id != release.release_group_id
        )
        and album_title_key(witness.album) != album_key
    ]
    return min(earlier, key=lambda item: release_date_order(item.date), default=None)


def _song_title_key(value: str) -> str:
    folded = fold_latin_diacritics(value).casefold().replace("&", " and ")
    return " ".join(_TITLE_PUNCTUATION.sub(" ", folded).split())


def _date_year(value: str | None) -> int | None:
    text = (value or "").strip()
    return int(text[:4]) if len(text) >= 4 and text[:4].isdigit() else None


def research_tag_pairs(
    proposal: CandidateProposal | CandidateRecord,
    inventory: InventoryRecord | InventoryRecordModel,
    *,
    plain_punctuation: bool = True,
) -> tuple[tuple[str | None, str | None], ...]:
    """The current tags and the effective researched values Review will show."""
    title, artist, album = proposal.title, proposal.artist, proposal.album
    current_title = getattr(inventory, "title", None)
    current_artist = getattr(inventory, "artist", None)
    current_date = getattr(inventory, "date", None)
    edition_date = getattr(proposal, "release_date", None)
    proposed_date = getattr(proposal, "original_release_date", None) or edition_date
    if not carries_exact_values(getattr(proposal, "provider", None)):
        title = (
            with_file_spelling(
                current_title, title, title=True, plain_punctuation=plain_punctuation
            )
            or title
        )
        artist = with_file_spelling(current_artist, artist, credit=True) or artist
        album = with_file_spelling(inventory.album, album, plain_punctuation=plain_punctuation)
        dates = _research_date_evidence(proposal)
        proposed_date = manual_review_date(
            current_date, proposed_date, (edition_date, *dates)
        ).proposed
    genre = getattr(inventory, "genre", None)
    return (
        (current_title, title),
        (current_artist, artist),
        (inventory.album, album or inventory.album),
        (current_date, proposed_date or current_date),
        (
            "; ".join(split_genre_values((genre,))),
            "; ".join(split_genre_values((getattr(proposal, "genre", None) or genre,))),
        ),
        *(
            (before, getattr(proposal, field, None) or before)
            for field in ("composer", "producer", "publisher")
            for before in (getattr(inventory, field, None),)
        ),
    )


def _proposal_matches_current_metadata(
    proposal: CandidateProposal,
    inventory: InventoryRecord,
    *,
    plain_punctuation: bool = True,
) -> bool:
    """Return whether Review would propose any change to the current tags."""
    return not any(
        review_values_differ(current, proposed)
        for current, proposed in research_tag_pairs(
            proposal, inventory, plain_punctuation=plain_punctuation
        )
    )


def _research_date_evidence(proposal: CandidateProposal | CandidateRecord) -> tuple[str, ...]:
    if isinstance(proposal, CandidateProposal):
        return release_date_evidence_values((item.kind, item.summary) for item in proposal.evidence)
    return getattr(proposal, "date_evidence", ())


def _researched_sort_page(
    gateway: object,
    proposals: tuple[CandidateProposal, ...],
    *,
    is_cancelled: Callable[[], bool] | None,
) -> SortNamePage | None:
    """Optional enrichment follows the ranking. Do not reopen all the recordings compared."""
    refresh = getattr(gateway, "refresh_sort_name_page", None)
    if not proposals or not callable(refresh):
        return None
    lead = proposals[0]
    recording_id = canonical_uuid(lead.provider_recording_id)
    release_id = canonical_uuid(lead.provider_release_id)
    if not recording_id or not release_id:
        return None
    try:
        page = refresh(recording_id, release_id, is_cancelled=is_cancelled)
    except (ProviderHttpError, ProviderResponseError, ValueError):
        return None
    if not isinstance(page, SortNamePage) or page.recording.recording_id != recording_id:
        return None
    releases = tuple(r for r in page.recording.releases if r.release_id == release_id)
    if len(releases) != 1:
        return None
    return replace(page, recording=replace(page.recording, releases=releases))


def _save_sort_page(
    work: IdentificationWorkRepository, run_id: str, page: SortNamePage | None
) -> None:
    """Keep the original lookup immutable, even on a reused proposal without its own lookup."""
    if page is None:
        return
    recording = page.recording
    payload = _recording_payload(recording)
    if page.unavailable:
        payload["sort_lookup_unavailable"] = True
    work.store_provider_result(
        identification_run_id=run_id,
        provider_lookup_job_id=None,
        provider="musicbrainz",
        result_kind="sort_names",
        external_id=recording.recording_id,
        payload=payload,
        from_cache=recording.from_cache,
        retrieved_at=recording.retrieved_at,
    )


def _recording_payload(recording: MusicBrainzRecording) -> dict[str, object]:
    return {
        "recording_id": recording.recording_id,
        "title": recording.title,
        "artist_credit": recording.artist_credit,
        "artist_identities": [
            {
                "artist_id": identity.artist_id,
                "credited_name": identity.credited_name,
                "canonical_name": identity.canonical_name,
                "sort_name": identity.sort_name,
                "aliases": list(identity.aliases),
                **(
                    {"join_phrase": identity.join_phrase}
                    if identity.join_phrase is not None
                    else {}
                ),
            }
            for identity in recording.artist_identities
        ],
        "duration_ms": recording.duration_ms,
        "releases": [
            {
                "release_id": release.release_id,
                "title": release.title,
                "date": release.date,
                "country": release.country,
                "status": release.status,
                "release_group_id": release.release_group_id,
                "release_group_title": release.release_group_title,
                "release_group_first_release_date": release.release_group_first_release_date,
                "primary_type": release.primary_type,
                "secondary_types": list(release.secondary_types),
                # 0.7.69: only when MusicBrainz has one (earlier payloads are unchanged).
                **(
                    {}
                    if release.disambiguation is None
                    else {"disambiguation": release.disambiguation}
                ),
                # 0.7.92: the release's credit, so a write knows a soundtrack
                # or compilation credited to Various Artists (only when MusicBrainz has one).
                **(
                    {}
                    if release.artist_credit is None
                    else {"artist_credit": release.artist_credit}
                ),
                # 0.7.95 (ruling cj): the credit's artist names, so a write knows a
                # joint album ("Diana Ross & The Supremes" is one artist; only when there are
                # two or more).
                **(
                    {"artist_credit_names": list(release.artist_credit_names)}
                    if release.artist_credit_names and len(release.artist_credit_names) >= 2
                    else {}
                ),
                **(
                    {"artist_identities": release.artist_evidence()}
                    if release.artist_identities
                    else {}
                ),
            }
            for release in recording.releases
        ],
    }


def _recording_evidence(
    inventory: InventoryRecord,
    acoustid_score: float,
    recording: MusicBrainzRecording,
) -> tuple[float, tuple[EvidenceItem, ...]]:
    title_similarity = _similarity(inventory.title, recording.title)
    artist_similarity = _similarity(inventory.artist, recording.artist_credit)
    # 0.7.20: the decoded (fingerprint) length replaces a header length it refutes.
    local_duration = effective_local_duration(
        inventory.duration_seconds,
        inventory.fingerprint_duration_seconds,
        header_estimate=getattr(inventory, "header_duration_seconds", None),
    )
    duration_similarity = _duration_similarity(local_duration, recording.duration_ms)
    score = min(
        0.99,
        0.65 * acoustid_score
        + 0.15 * title_similarity
        + 0.10 * artist_similarity
        + 0.10 * duration_similarity,
    )
    filename_identity = explicit_filename_identity(inventory.path)
    filename_title_similarity = 0.0
    filename_artist_similarity = 0.0
    filename_supports = True
    if filename_identity is not None:
        filename_artist, filename_title = filename_identity
        filename_assessment = assess_filename_proposal(
            inventory.path,
            title=recording.title,
            artist=recording.artist_credit,
        )
        filename_title_similarity = filename_assessment.title_similarity
        filename_artist_similarity = filename_assessment.artist_similarity
        filename_supports = filename_assessment.agrees
        if filename_supports:
            score = min(
                0.99,
                0.60 * acoustid_score
                + 0.15 * filename_title_similarity
                + 0.15 * filename_artist_similarity
                + 0.10 * duration_similarity,
            )
        else:
            # An explicit, conventionally structured filename is independent local evidence.
            # Standard identification may not turn a conflicting provider result into Ready;
            # cue-driven Deep Research must arbitrate the identity instead.
            score = 0.0
    duration_conflicts = _duration_materially_conflicts(
        local_duration,
        recording.duration_ms,
    )
    if duration_conflicts:
        score = score * 0.85 if filename_declares_variant(inventory.path) else 0.0
    retrieved_at = recording.retrieved_at
    evidence: tuple[EvidenceItem, ...] = (
        EvidenceItem(
            source="AcoustID",
            kind="fingerprint",
            supports=True,
            weight=min(1.0, acoustid_score),
            summary=f"Chromaprint lookup returned recording score {acoustid_score:.3f}.",
            source_url=None,
            retrieved_at=retrieved_at,
        ),
        EvidenceItem(
            source="MusicBrainz",
            kind="recording",
            supports=True,
            weight=0.70,
            summary=f"Recording {recording.recording_id} supplies canonical title and artist.",
            source_url=f"https://musicbrainz.org/recording/{recording.recording_id}",
            retrieved_at=retrieved_at,
        ),
        EvidenceItem(
            source="Existing tags",
            kind="metadata_similarity",
            supports=title_similarity >= 0.8 and artist_similarity >= 0.8,
            weight=min(1.0, (title_similarity + artist_similarity) / 2),
            summary=(
                f"Title similarity {title_similarity:.2f}; artist similarity "
                f"{artist_similarity:.2f}; duration similarity {duration_similarity:.2f}."
            ),
            source_url=None,
            retrieved_at=retrieved_at,
        ),
    )
    if filename_identity is not None:
        filename_artist, filename_title = filename_identity
        evidence += (
            EvidenceItem(
                source="Filename",
                kind="filename_identity",
                supports=filename_supports,
                weight=min(
                    1.0,
                    (filename_title_similarity + filename_artist_similarity) / 2,
                ),
                summary=(
                    f'Explicit filename cue "{filename_artist} - {filename_title}" has title '
                    f"similarity {filename_title_similarity:.2f} and artist similarity "
                    f"{filename_artist_similarity:.2f}."
                ),
                source_url=None,
                retrieved_at=retrieved_at,
            ),
        )
    duration_integrity = _duration_integrity_evidence(
        local_duration,
        recording.duration_ms,
        recording_id=recording.recording_id,
        retrieved_at=retrieved_at,
        header_note=header_duration_note(
            inventory.duration_seconds,
            inventory.fingerprint_duration_seconds,
            header_estimate=getattr(inventory, "header_duration_seconds", None),
        ),
    )
    if duration_integrity is not None:
        evidence += (duration_integrity,)
    return score, evidence


def _recording_matches_explicit_filename(
    inventory: InventoryRecord,
    recording: MusicBrainzRecording,
) -> bool:
    return assess_filename_proposal(
        inventory.path,
        title=recording.title,
        artist=recording.artist_credit,
    ).agrees


def _duration_materially_conflicts(
    local_seconds: float | None,
    reference_duration_ms: int | None,
) -> bool:
    if (
        local_seconds is None
        or reference_duration_ms is None
        or local_seconds <= 0
        or reference_duration_ms <= 0
    ):
        return False
    reference_seconds = reference_duration_ms / 1000
    return abs(local_seconds - reference_seconds) > duration_integrity_tolerance_seconds(
        reference_seconds
    )


def duration_integrity_summary(
    local_seconds: float,
    reference_seconds: float,
    *,
    reference_label: str = "reference",
) -> str:
    """Describe a duration comparison using the shared material-anomaly vocabulary."""

    tolerance = duration_integrity_tolerance_seconds(reference_seconds)
    delta = local_seconds - reference_seconds
    absolute_delta = abs(delta)
    if absolute_delta <= tolerance:
        return (
            f"No material anomaly: Local duration {local_seconds:.1f} s; "
            f"{reference_label} {reference_seconds:.1f} s; difference {delta:+.1f} s is within "
            f"the {tolerance:.1f} s tolerance."
        )
    direction = "longer" if delta > 0 else "shorter"
    return (
        f"Material duration anomaly: Local duration {local_seconds:.1f} s; "
        f"{reference_label} {reference_seconds:.1f} s; difference {delta:+.1f} s "
        f"({absolute_delta / reference_seconds:.1%} {direction}). A different edit, truncated "
        "file, or extended recording remains possible."
    )


def _duration_integrity_evidence(
    local_seconds: float | None,
    reference_duration_ms: int | None,
    *,
    recording_id: str,
    retrieved_at: datetime,
    header_note: str | None = None,
) -> EvidenceItem | None:
    """Flag a materially short or long local file against a matched reference recording.

    ``header_note`` (0.7.20) records that the file header's duration was set aside for the
    decoded one (``header_duration_note``).
    """

    if (
        local_seconds is None
        or reference_duration_ms is None
        or local_seconds <= 0
        or reference_duration_ms <= 0
    ):
        return None
    reference_seconds = reference_duration_ms / 1000
    delta_seconds = local_seconds - reference_seconds
    absolute_delta = abs(delta_seconds)
    relative_delta = absolute_delta / reference_seconds
    if absolute_delta <= duration_integrity_tolerance_seconds(reference_seconds):
        return None
    direction = "longer" if delta_seconds > 0 else "shorter"
    severity = (
        "Strong duration anomaly"
        if is_strong_duration_anomaly(delta_seconds, reference_seconds)
        else "Duration anomaly"
    )
    return EvidenceItem(
        source="MusicBrainz",
        kind="duration_integrity",
        supports=False,
        weight=min(1.0, max(0.25, relative_delta)),
        summary=(
            f"{severity}: local audio is {local_seconds:.1f} s, {absolute_delta:.1f} s "
            f"({relative_delta:.1%}) {direction} than the {reference_seconds:.1f} s reference. "
            "Possible truncated or extended audio; listen before any recoverable removal."
            + (f" {header_note}" if header_note else "")
        ),
        source_url=f"https://musicbrainz.org/recording/{recording_id}",
        retrieved_at=retrieved_at,
    )


# 0.7.34: at most this many of the fingerprint's unopened recordings are read from the MusicBrainz
# cache (never requested) to see whether one carries the act's earlier album of the song.
CACHED_FINGERPRINT_WITNESSES = 10

# 0.7.32: at most this many release groups per opened recording are read for their earliest
# official release. In a measured library 86% of the current proposals' recordings need none,
# 13% one.
OFFICIAL_DATE_READS_PER_RECORDING = 2


def official_first_release_recording(
    recording: MusicBrainzRecording,
    read_official_date: Callable[[str], str | None],
    *,
    reads: dict[str, str | None],
    corrections: dict[str, tuple[str, str]],
    is_cancelled: Callable[[], bool] = lambda: False,
) -> MusicBrainzRecording:
    """``recording`` with its albums dated by their earliest official release (0.7.32).

    MusicBrainz dates a release group by its earliest release of any status, so a promotional
    sampler, a bootleg or a pseudo-release can set an album's original date (Ne-Yo "In My Own
    Words": "2005" from a promotional "Album Sampler"; every official edition is 2006-02-27 or
    later). At most OFFICIAL_DATE_READS_PER_RECORDING of the groups MusicBrainz dates earlier
    than the recording's own editions do (``official_date_unverified_groups``) are read with
    ``read_official_date`` (``MusicBrainzGateway.release_group_official_first_release_date``),
    each once: ``reads`` keeps every answer of the run, a failed read as None (MusicBrainz's
    date stands). The returned copy's releases carry the official dates
    (``with_official_first_release_dates``) and ``corrections`` gains group -> (MusicBrainz's
    date, the official date); ``recording`` itself when nothing changes. Deep Research and
    AcoustID identification both rank with the copy and store the dossier MusicBrainz returned.
    """

    unverified = official_date_unverified_groups(
        recording.releases, recording_artist=recording.artist_credit
    )
    for group_id in unverified[:OFFICIAL_DATE_READS_PER_RECORDING]:
        if group_id in reads:
            continue
        if is_cancelled():
            break
        try:
            reads[group_id] = read_official_date(group_id)
        except (ProviderHttpError, ProviderResponseError, TypeError, ValueError):
            reads[group_id] = None
    dated = with_official_first_release_dates(
        recording.releases,
        {group_id: date for group_id, date in reads.items() if date is not None},
    )
    if dated is recording.releases:
        return recording
    for before, after in zip(recording.releases, dated, strict=True):
        reported = before.release_group_first_release_date
        first = after.release_group_first_release_date
        if before.release_group_id and reported and first and reported != first:
            corrections.setdefault(before.release_group_id, (reported, first))
    return replace(recording, releases=dated)


def _release_evidence(
    recording: MusicBrainzRecording,
    release: MusicBrainzRelease | None,
    *,
    policy_summary: str | None,
    reported_first_release_date: str | None = None,
) -> tuple[EvidenceItem, ...]:
    """The release chronology evidence of a proposal's release.

    ``reported_first_release_date`` (0.7.32): MusicBrainz's own first release date of the group
    when a release that is not official set it; the release then carries the group's earliest
    official date, and the summary says so.
    """

    if release is None:
        return ()
    official_note = (
        ""
        if reported_first_release_date is None
        else (
            f"MusicBrainz dates the group {reported_first_release_date} by a release that is "
            "not official (a promotion, bootleg or pseudo-release); its earliest official "
            f"release is {release.release_group_first_release_date or 'unknown'}. "
        )
    )
    return (
        EvidenceItem(
            source="MusicBrainz",
            kind="release_chronology",
            supports=True,
            weight=0.55,
            summary=(
                f"Release {release.release_id} date {release.date or 'unknown'}; release-group "
                f"first release {release.release_group_first_release_date or 'unknown'}. "
                f"{official_note}"
                f"Exact release title {release.title!r}; group title "
                f"{release.release_group_title!r}; proposed album title "
                f"{original_album_display_title(release)!r}. "
                f"{policy_summary or ''}"
            ),
            source_url=f"https://musicbrainz.org/release/{release.release_id}",
            retrieved_at=recording.retrieved_at,
        ),
    )


def _edition_label(release: MusicBrainzRelease) -> str | None:
    parts = [part for part in (release.country, release.status) if part]
    return " · ".join(parts) or None


def _similarity(left: str | None, right: str | None) -> float:
    if not left or not right:
        return 0.0
    return SequenceMatcher(None, left.casefold().strip(), right.casefold().strip()).ratio()


def _duration_similarity(duration_seconds: float | None, duration_ms: int | None) -> float:
    if duration_seconds is None or duration_ms is None or duration_seconds <= 0:
        return 0.0
    delta = abs(duration_seconds - duration_ms / 1000)
    return max(0.0, 1.0 - delta / max(5.0, duration_seconds * 0.05))


def _validate_acoustid_lookup(lookup: AcoustIdLookup) -> None:
    if (
        not isinstance(lookup.matches, tuple)
        or not isinstance(lookup.retrieved_at, datetime)
        or not isinstance(lookup.from_cache, bool)
    ):
        raise ProviderResponseError("AcoustID lookup object is malformed.")
    for match in lookup.matches:
        if (
            not isinstance(match.acoustid_id, str)
            or not _is_canonical_uuid(match.acoustid_id)
            or isinstance(match.score, bool)
            or not isinstance(match.score, (int, float))
            or not math.isfinite(float(match.score))
            or not 0 <= float(match.score) <= 1
        ):
            raise ProviderResponseError("AcoustID result identity or score is invalid.")
        if not isinstance(match.recording_ids, tuple) or any(
            not isinstance(recording_id, str) or not _is_canonical_uuid(recording_id)
            for recording_id in match.recording_ids
        ):
            raise ProviderResponseError("AcoustID recording identity is invalid.")


def _is_canonical_uuid(value: str) -> bool:
    try:
        return str(UUID(value)) == value
    except (ValueError, AttributeError):
        return False


def _validate_musicbrainz_recording(
    recording: MusicBrainzRecording, *, expected_recording_id: str
) -> None:
    if (
        not isinstance(recording, MusicBrainzRecording)
        or recording.recording_id != expected_recording_id
        or not _is_canonical_uuid(recording.recording_id)
        or not isinstance(recording.title, str)
        or not recording.title.strip()
        or len(recording.title) > 500
        or not isinstance(recording.artist_credit, str)
        or not recording.artist_credit.strip()
        or len(recording.artist_credit) > 500
        or not isinstance(recording.retrieved_at, datetime)
        or not isinstance(recording.from_cache, bool)
        or not isinstance(recording.releases, tuple)
        or (
            recording.duration_ms is not None
            and (
                isinstance(recording.duration_ms, bool)
                or not isinstance(recording.duration_ms, int)
                or recording.duration_ms < 0
            )
        )
    ):
        raise ProviderResponseError("MusicBrainz recording result is invalid.")
    for release in recording.releases:
        if (
            not isinstance(release, MusicBrainzRelease)
            or not _is_canonical_uuid(release.release_id)
            or not isinstance(release.title, str)
            or not release.title.strip()
            or len(release.title) > 500
            or not _is_valid_release_date(release.date)
            or not _is_optional_bounded_text(release.country, max_length=32)
            or not _is_optional_bounded_text(release.status, max_length=64)
            or (
                release.release_group_id is not None
                and not _is_canonical_uuid(release.release_group_id)
            )
            or not _is_optional_bounded_text(release.release_group_title, max_length=500)
            or not _is_valid_release_date(release.release_group_first_release_date)
            or not _is_optional_bounded_text(release.primary_type, max_length=100)
            or not isinstance(release.secondary_types, tuple)
            or len(release.secondary_types) > 32
            or any(
                not isinstance(item, str) or not item.strip() or len(item) > 100
                for item in release.secondary_types
            )
        ):
            raise ProviderResponseError("MusicBrainz release result is invalid.")


def _is_optional_bounded_text(value: object, *, max_length: int) -> bool:
    return value is None or (
        isinstance(value, str) and bool(value.strip()) and len(value) <= max_length
    )


def _is_valid_release_date(value: object) -> bool:
    if value is None:
        return True
    if not isinstance(value, str) or len(value) not in {4, 7, 10}:
        return False
    parts = value.split("-")
    expected_lengths = (4, 2, 2)[: len(parts)]
    if len(parts) not in {1, 2, 3} or any(
        len(part) != expected or not part.isascii() or not part.isdigit()
        for part, expected in zip(parts, expected_lengths, strict=True)
    ):
        return False
    year = int(parts[0])
    if year < 1:
        return False
    if len(parts) >= 2 and not 1 <= int(parts[1]) <= 12:
        return False
    if len(parts) == 3:
        try:
            date(year, int(parts[1]), int(parts[2]))
        except ValueError:
            return False
    return True


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
