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
from beatneat.messages import display_number, viewing_draft
from beatneat.ui import messages_pages as msg
from beatneat.ui import review_messages as words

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
    changes: tuple[tuple[str, str], ...] = ()


def _identity(record: InventoryRecord) -> tuple[int, str, int, int]:
    return record.id, normalize_path(record.path), record.size_bytes, record.modified_time_ns


def _proposed_fields(
    queue: ReviewQueueItem | None, changes: list[tuple[str, str]] | None = None
) -> tuple[DetailField, ...]:
    if queue is None:
        return ()
    result: list[DetailField] = []
    for field, label, name in (
        ("title", words.LIBRARY_PROPOSED_TITLE, words.LIBRARY_TITLE),
        ("artist", words.LIBRARY_PROPOSED_ARTIST, words.LIBRARY_ARTIST),
        ("album", words.LIBRARY_PROPOSED_ALBUM, words.LIBRARY_ALBUM),
        ("date", words.LIBRARY_PROPOSED_DATE, msg.LIBRARY_EDIT_DATE),
        ("genre", words.LIBRARY_PROPOSED_GENRE, words.LIBRARY_GENRE),
    ):
        proposed = getattr(queue, f"proposed_{field}")
        current = getattr(queue, f"current_{field}")
        if proposed is not None and proposed != current:
            if changes is not None:
                changes.append((name(), proposed))
            result.append((label(), f"{current or '—'} → {proposed}", ""))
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
            facts = _unreadable_fields()
        else:
            facts = _plex_fields(found, now)
    changes: list[tuple[str, str]] = []
    proposed = _proposed_fields(proposal, changes)
    return TrackEvidence(proposed, facts, last_change, tuple(changes))


# 0.8.64 (review T1011f): the plays cache can't be read just now (not a first read).
def _unreadable_fields() -> tuple[DetailField, ...]:
    return (
        (
            "Plex",
            words.LIBRARY_PLAYS_UNREADABLE(),
            words.LIBRARY_PLAYS_UNREADABLE_TIP(),
        ),
    )


def _read_age(seconds: int | None) -> str:
    """Use the age_text thresholds for the track's last saved Plex read."""
    if not viewing_draft():
        return age_text(seconds)
    if seconds is None:
        return words.LIBRARY_PLAYS_NEVER()
    if seconds < 90:
        return words.LIBRARY_PLAYS_NOW()
    if seconds < 3600:
        return words.HOME_MINUTES_AGO(count=round(seconds / 60))
    if seconds < 48 * 3600:
        return words.HOME_HOURS_AGO(count=round(seconds / 3600))
    return words.HOME_DAYS_AGO(n=round(seconds / 86400))


def _plex_fields(found: PlexTrackFacts | None, now: datetime) -> tuple[DetailField, ...]:
    """The Plex lines of a track's details (see the module)."""

    if found is None:
        return (("Plex", words.LIBRARY_PLAYS_UNREAD(), words.LIBRARY_PLAYS_UNREAD_TIP()),)
    stamp = found.read.read_at
    age = _read_age(None if stamp is None else max(0, int((now - stamp).total_seconds())))
    fields: list[DetailField] = []
    if found.matched:
        fields.append(
            (
                words.LIBRARY_PLEX_MATCH(),
                words.LIBRARY_PLAYS_IN(),
                words.LIBRARY_PLAYS_LISTED(age=age),
            )
        )
        rating = found.user_rating
        fields.append(
            (
                words.LIBRARY_PLAYS_RATING(),
                f"{display_number(rating)}/10"
                if rating is not None and viewing_draft()
                else f"{rating:g}/10"
                if rating is not None
                else words.LIBRARY_PLAYS_UNRATED(),
                words.LIBRARY_PLAYS_YOUR_RATING(),
            )
        )
    else:
        fields.append(
            (
                words.LIBRARY_PLEX_MATCH(),
                words.LIBRARY_PLAYS_NOT_IN(),
                words.LIBRARY_PLAYS_UNLISTED(age=age),
            )
        )
    own, others = track_play_counts(found)
    if found.matched or own or others:
        fields.append(
            (
                words.LIBRARY_PLAYS_TOTAL(),
                display_number(own + others),
                _plays_tooltip(found, own, others),
            )
        )
    return tuple(fields)


def _plays_tooltip(found: PlexTrackFacts, own: int, others: int) -> str:
    if not found.read.history_read:
        return words.LIBRARY_PLAYS_MINE(note=found.read.history_note).strip()
    if found.read.token is None:
        # 0.8.64: whose plays the play counts are is unknown (the larger counts, never twice).
        history = sum(found.history.values())
        return words.LIBRARY_PLAYS_UNKNOWN(account=found.view_count, history=history)
    if others:
        return words.LIBRARY_PLAYS_OTHERS(own=own, others=others)
    if own:
        return words.LIBRARY_PLAYS_ALONE()
    return words.LIBRARY_PLAYS_NOBODY()
