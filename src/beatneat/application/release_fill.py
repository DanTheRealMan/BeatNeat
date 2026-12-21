"""Add only missing release fields, using the last applied approval and saved research."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application import release_folder_evidence as evidence
from beatneat.config import UserSettings
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.repositories import InventoryRecord
from beatneat.domain.song_artists import SongArtistPlan
from beatneat.domain.tag_editor import TagPatch

_FORMATS: Final = frozenset({".mp3", ".mp2", ".flac", ".ogg", ".opus", ".m4a", ".mp4"})
NEEDS_RESEARCH: Final = "Needs research first."
ALBUM_CHANGED: Final = "The album has changed since approval."
DISC_CHANGED: Final = "The disc number has changed since approval."
TRACK_CHANGED: Final = "The track number has changed since approval."
CHANGED: Final = (ALBUM_CHANGED, DISC_CHANGED, TRACK_CHANGED)
UNSUPPORTED: Final = "Not supported for this file format."
type Status = Literal["ready", "unchanged", "needs_research", "unsupported", "changed"]


@dataclass(frozen=True, slots=True)
class Fill:
    status: Status
    patch: TagPatch | None
    notes: dict[str, str]
    needs_research: bool = False
    song_artists: SongArtistPlan | None = None


def options(settings: UserSettings) -> dict[str, bool]:
    """Keep confirmations made without the new option compatible when it stays off."""
    disc = settings.fill_missing_disc_titles
    sorts = settings.fill_missing_sort_names
    artists = settings.fill_missing_song_artists
    if not disc and not sorts and not artists:
        raise ValueError(
            "Turn on Fill missing disc titles, Fill missing sort names or "
            "Save each song artist separately in Settings."
        )
    return {
        "disc": disc,
        "sorts": sorts,
        "retained": settings.backup_strategy == "full_file",
        **({"artists": True} if artists else {}),
    }


def require_no_pending_approval(record: InventoryRecord) -> None:
    """A waiting Apply is the only path that should add these fields to this song."""
    from beatneat.domain.pipeline import ReviewState

    if record.review_state == ReviewState.APPROVED:
        raise ValueError(f"{record.path.name} has an approval that isn't applied yet.")


def decisions(
    session: Session,
    records: Mapping[int, InventoryRecord],
    *,
    album_changes: set[int] | None = None,
) -> dict[int, ReviewDecisionModel]:
    """For one bounded portion, share Rename's last non-undone applied release rule."""
    readings: dict[int, evidence.ApprovedRelease | None] = {}
    evidence.read_approved_releases(session, records, readings, rename=True)
    if album_changes is not None:
        album_changes.update(
            key
            for key, release in readings.items()
            if release and release.decision_id and not release.matches_album(records[key].album)
        )
    by_track = {
        key: release
        for key, release in readings.items()
        if release and release.decision_id and release.matches_album(records[key].album)
    }
    if not by_track:
        return {}
    rows = session.scalars(
        select(ReviewDecisionModel).where(
            ReviewDecisionModel.id.in_(item.decision_id for item in by_track.values())
        )
    )
    return {
        row.inventory_record_id: row
        for row in rows
        if row.decision == "approved"
        and (item := by_track.get(row.inventory_record_id))
        and row.id == item.decision_id
        and row.provider_release_id == item.labels.release_id
    }


def plan(
    session: Session,
    settings: UserSettings,
    record: InventoryRecord,
    decision: ReviewDecisionModel | None,
) -> Fill:
    """Only the native planners can supply values. No lookup or spelling guess."""
    choice = options(settings)
    suffix = record.path.suffix.casefold()
    if suffix not in _FORMATS and not (suffix == ".ape" and choice["disc"]):
        return Fill("unsupported", None, {"file": UNSUPPORTED})
    if decision is None or decision.inventory_record_id != record.id:
        return Fill("needs_research", None, {"file": NEEDS_RESEARCH}, True)
    fields: dict[str, tuple[str, ...]] = {}
    notes: dict[str, str] = {}
    research = unsupported = False
    if choice["disc"]:
        from beatneat.application.disc_titles import finished_disc_title
        from beatneat.domain.disc_titles import DiscTitlePlan

        title, reason = finished_disc_title(
            session, settings, record, decision, include_details=True
        )
        if title:
            fields["disc_title"] = (title,)
        elif reason == "not supported":
            notes["disc_title"] = UNSUPPORTED
            unsupported = True
        elif reason == "needs research first":
            notes["disc_title"] = NEEDS_RESEARCH
            research = True
        elif reason:
            notes["disc_title"] = reason
            research = reason == DiscTitlePlan("incomplete").reason
    if choice["sorts"]:
        from beatneat.application.sort_names import finished_sort_names

        sorts = finished_sort_names(session, record, decision)
        if sorts.values is not None:
            if sorts.values.artist_sort:
                fields["artist_sort"] = (sorts.values.artist_sort,)
            if sorts.values.album_artist_sort:
                fields["album_artist_sort"] = (sorts.values.album_artist_sort,)
        else:
            notes["sort_names"] = sorts.reason
        if sorts.artist_reason:
            notes["artist_sort"] = sorts.artist_reason
        if sorts.album_artist_reason:
            notes["album_artist_sort"] = sorts.album_artist_reason
        research |= sorts.needs_research
        unsupported |= sorts.status == "unsupported"

    artists = None
    if choice.get("artists"):
        from beatneat.application.song_artists import finished_song_artists

        artists = (
            SongArtistPlan("kept_artist")
            if settings.field_policy_artist == "never_change"
            else finished_song_artists(session, record, decision)
        )
        if artists.values:
            fields["song_artists"] = artists.values
        notes["song_artists"] = artists.reason
        research |= artists.status == "needs_research"
        unsupported |= artists.status in {"unsupported", "id3v23"}

    if fields:
        return Fill(
            "ready",
            TagPatch(tuple(sorted(fields.items())), release_fill=True),
            notes,
            research,
            artists,
        )
    if any(note in CHANGED for note in notes.values()):
        return Fill("changed", None, notes, song_artists=artists)
    if research:
        return Fill("needs_research", None, notes, True, artists)
    return Fill("unsupported" if unsupported else "unchanged", None, notes, song_artists=artists)
