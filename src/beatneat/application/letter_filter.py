"""The Garbled letters facet reads only the queue and its own saved research."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import lru_cache
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, load_only

from beatneat.application.letter_repair import LETTER_FORMATS, RESEARCH_PROVIDERS, proven_changes
from beatneat.application.review_facets import bits_of
from beatneat.audio.formats import media_format_for_path
from beatneat.config import UserSettings
from beatneat.db.models import IdentificationCandidateModel as Candidate
from beatneat.db.models import IdentificationRunModel as Run
from beatneat.db.models import InventoryRecordModel as Song
from beatneat.db.models import ProviderResultModel as Result
from beatneat.db.models import ReviewDecisionModel as Decision
from beatneat.db.review_repository import _review_decision_record
from beatneat.db.reviewer_decision_repository import active_intent_exists, active_reject_exists
from beatneat.domain.garbled_letters import _readings, scan_spelling
from beatneat.domain.identification import TRANSACTION_ONLY_PROVIDERS, ReviewQueueItem
from beatneat.domain.pipeline import RECORDING_CHECK_REASONS, ReviewState
from beatneat.domain.release_identity import canonical_uuid

_BATCH = 512


def _read_batch(
    session: Session,
    settings: UserSettings,
    items: Sequence[ReviewQueueItem],
    pending: dict[str, list[int]],
    matches: bytearray,
    pause: Callable[[], None],
) -> None:
    # The single-song preview checks the run, evidence and previous decision individually.
    # Correlate those same rows once per batch. In particular, never fall through to an older
    # proposal, another song's research, or a prior approval hidden behind a later decision.
    latest = (
        select(Decision.sequence)
        .where(
            Decision.inventory_record_id == Song.id,
            Decision.provider.not_in(TRANSACTION_ONLY_PROVIDERS),
        )
        .order_by(Decision.sequence.desc())
        .limit(1)
        .correlate(Song)
        .scalar_subquery()
    )
    query = (
        select(
            Song.id,
            Song.path,
            Song.title,
            Song.artist,
            Song.album,
            Song.album_artist,
            Candidate,
            Result,
            Decision,
        )
        .select_from(Candidate)
        .join(Song, Song.id == Candidate.inventory_record_id)
        .join(Run, Run.id == Candidate.identification_run_id)
        .join(
            Result,
            (Result.identification_run_id == Run.id)
            & (Result.external_id == Candidate.provider_recording_id),
        )
        .outerjoin(Decision, Decision.sequence == latest)
        .where(
            Candidate.id.in_(pending.keys()),
            Candidate.status == "proposed",
            Candidate.provider.in_(RESEARCH_PROVIDERS),
            Song.review_state == ReviewState.REQUIRED,
            Song.unresolved_reason.is_(None)
            | Song.unresolved_reason.not_in(RECORDING_CHECK_REASONS),
            Run.inventory_record_id == Song.id,
            Run.id == Song.current_identification_run_id,
            Run.fingerprint_id == Song.current_fingerprint_id,
            Run.source_size_bytes == Song.size_bytes,
            Run.source_modified_time_ns == Song.modified_time_ns,
            Run.status == "completed",
            Result.provider == "musicbrainz",
            Result.result_kind == "recording",
            ~active_intent_exists(Song.id),
            ~active_reject_exists(Song.id, Candidate.provider_release_id),
        )
        .options(
            load_only(
                Candidate.title,
                Candidate.artist,
                Candidate.album,
                Candidate.album_artist,
                Candidate.provider,
                Candidate.provider_release_id,
                Candidate.recording_confidence_score,
                Candidate.release_confidence_score,
            ),
            load_only(Result.external_id, Result.payload),
        )
        .execution_options(yield_per=64)
    )
    for (
        key,
        path,
        title,
        artist,
        album,
        album_artist,
        candidate,
        result,
        decision,
    ) in session.execute(query):
        pause()
        media = media_format_for_path(Path(path))
        if (
            not canonical_uuid(result.external_id)
            or media is None
            or media.key not in LETTER_FORMATS
        ):
            continue
        current = {"title": title, "artist": artist, "album": album, "album_artist": album_artist}
        try:
            previous = _review_decision_record(decision) if decision else None
            proven_changes(current, candidate, result, previous, settings)
        except (ValueError, TypeError, KeyError, RecursionError):
            continue
        for index in pending[candidate.id]:
            row = items[index]
            if (
                key == row.inventory_record_id
                and path == row.path
                and (title, artist, album, album_artist)
                == (
                    row.current_title,
                    row.current_artist,
                    row.current_album,
                    row.current_album_artist,
                )
            ):
                matches[index] = 1


def letter_bits(
    session: Session,
    settings: UserSettings,
    items: Sequence[ReviewQueueItem],
    *,
    pause: Callable[[], None] = lambda: None,
) -> int:
    """A compact bit set in queue order. Ordinary titles never need a provider payload read."""
    if not settings.review_garbled_letters:
        return 0

    @lru_cache(maxsize=2048)
    def possible(value: str) -> bool:
        return (
            not value.isascii() and len(value) <= 4096 and len(_readings(scan_spelling(value))) == 1
        )

    matches = bytearray(len(items))
    pending: dict[str, list[int]] = {}
    for index, row in enumerate(items):
        pause()
        if not any(
            value and possible(value)
            for value in (
                row.current_title,
                row.current_artist,
                row.current_album,
                row.current_album_artist,
            )
        ):
            continue
        pending.setdefault(row.top_candidate_id, []).append(index)
        if len(pending) >= _BATCH:
            _read_batch(session, settings, items, pending, matches, pause)
            pending.clear()
    if pending:
        _read_batch(session, settings, items, pending, matches, pause)
    return bits_of(matches)
