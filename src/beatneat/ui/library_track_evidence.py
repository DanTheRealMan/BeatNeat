"""Read the index, Review, Plex plays cache and journals for one exact Library selection.

0.8.64: the Plex lines come from the whole-library Plex read (``db/plex_plays``, read daily):
whether Plex lists the file, its rating (the token's account's) and its plays (everyone in the
Plex Home), by path; the Duplicates snapshot is no longer read here. Review T1011f: a plays cache
that can't be read just now says so ("Plex's plays couldn't be read just now"; review T1011g:
the played-in figures' wording), not "Not read from Plex yet".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from beatneat.application.plex_plays import age_text, library_key_of, track_play_counts
from beatneat.db.engine import SessionFactory
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.plex_plays import PlexPlaysStore, PlexPlaysUnreadable, PlexTrackFacts
from beatneat.db.recent_file_changes import recent_verified_change_for_path
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.library import LibraryPlexSource
from beatneat.domain.pipeline import ReviewState

type DetailField = tuple[str, str, str]


@dataclass(frozen=True, slots=True)
class TrackEvidenceRequest:
    record: InventoryRecord
    model_generation: int
    recent_days: int
    plex_source: LibraryPlexSource | None


@dataclass(frozen=True, slots=True)
class TrackEvidence:
    proposed: tuple[DetailField, ...] = ()
    plex: tuple[DetailField, ...] = ()
    last_change: datetime | None = None


def _identity(record: InventoryRecord) -> tuple[int, str, int, int]:
    return record.id, normalize_path(record.path), record.size_bytes, record.modified_time_ns


def _proposed_fields(queue: ReviewQueueItem | None) -> tuple[DetailField, ...]:
    if queue is None:
        return ()
    result: list[DetailField] = []
    for field in ("title", "artist", "album", "date", "genre"):
        proposed = getattr(queue, f"proposed_{field}")
        current = getattr(queue, f"current_{field}")
        if proposed is not None and proposed != current:
            result.append((f"Proposed {field}", f"{current or '—'} → {proposed}", ""))
    return tuple(result)


def read_track_evidence(factory: SessionFactory, request: TrackEvidenceRequest) -> TrackEvidence:
    """Read only saved evidence. The selection may change while this runs."""
    record = request.record
    identity = _identity(record)
    with factory() as session:
        current = InventoryRepository(session).get_by_path(record.path)
        if current is None or _identity(current) != identity:
            return TrackEvidence()
        proposal = (
            IdentificationReviewRepository(session).get_queue_item(record.path)
            if current.review_state in {ReviewState.REQUIRED, ReviewState.APPROVED}
            else None
        )
        now = datetime.now(UTC)
        cutoff = now - timedelta(days=request.recent_days)
        last_change = recent_verified_change_for_path(session, identity[1], cutoff)
        if last_change is not None and last_change > now:
            last_change = None

    source = request.plex_source
    facts: tuple[DetailField, ...] = ()
    if source is not None:
        try:
            found = PlexPlaysStore(source.data_dir).track(
                source.configuration, library_key_of(identity[1])
            )
        except PlexPlaysUnreadable:
            facts = _UNREADABLE_FIELDS
        else:
            facts = _plex_fields(found, now)
    return TrackEvidence(_proposed_fields(proposal), facts, last_change)


# 0.8.64 (review T1011f): the plays cache can't be read just now (not a first read).
_UNREADABLE_FIELDS: tuple[DetailField, ...] = (
    (
        "Plex",
        "Plex's plays couldn't be read just now",
        "The Plex plays cache on this computer can't be read just now. BeatNeat tries "
        "again at its next read of Plex.",
    ),
)


def _plex_fields(found: PlexTrackFacts | None, now: datetime) -> tuple[DetailField, ...]:
    """The Plex lines of a track's details (see the module)."""

    if found is None:
        return (("Plex", "Not read from Plex yet", "BeatNeat reads your Plex library daily."),)
    stamp = found.read.read_at
    age = age_text(None if stamp is None else max(0, int((now - stamp).total_seconds())))
    fields: list[DetailField] = []
    if found.matched:
        fields.append(
            ("Plex match", "In Plex", f"Plex listed this file when it was last read ({age}).")
        )
        rating = found.user_rating
        fields.append(
            (
                "Plex rating",
                f"{rating:g}/10" if rating is not None else "Unrated",
                "Your rating in Plex.",
            )
        )
    else:
        fields.append(
            (
                "Plex match",
                "Not in Plex",
                f"Plex did not list this file when it was last read ({age}).",
            )
        )
    own, others = track_play_counts(found)
    if found.matched or own or others:
        fields.append(("Plex plays", f"{own + others:,}", _plays_tooltip(found, own, others)))
    return tuple(fields)


def _plays_tooltip(found: PlexTrackFacts, own: int, others: int) -> str:
    if not found.read.history_read:
        return f"Your plays in Plex. {found.read.history_note}".strip()
    if found.read.token is None:
        # 0.8.64: whose plays the play counts are is unknown (the larger counts, never twice).
        history = sum(found.history.values())
        return (
            f"Everyone in your Plex Home: the play count of the account BeatNeat signs in "
            f"with {found.view_count:,}, the play history {history:,}. BeatNeat couldn't tell "
            "which account that is, so the larger counts."
        )
    if others:
        return (
            f"Everyone in your Plex Home: yours {own:,}, others {others:,}. Plays from before "
            "Plex started keeping history count only for yours."
        )
    if own:
        return "Only you have played it in your Plex Home."
    return "Nobody in your Plex Home has played it."
