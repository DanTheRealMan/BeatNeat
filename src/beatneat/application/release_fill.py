"""Add only missing release fields, using the last applied approval and saved research."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from itertools import batched
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application import release_folder_evidence as evidence
from beatneat.config import UserSettings
from beatneat.db.models import ReviewDecisionModel
from beatneat.db.repositories import InventoryRecord, ProviderCacheRepository
from beatneat.domain.classical_credits import CreditPlan
from beatneat.domain.conductor import ConductorPlan
from beatneat.domain.identification import carries_exact_values
from beatneat.domain.release_identity import canonical_uuid
from beatneat.domain.song_artists import ID3V23_STATUSES, SongArtistPlan
from beatneat.domain.tag_editor import TagPatch

_FORMATS: Final = frozenset({".mp3", ".mp2", ".flac", ".ogg", ".opus", ".m4a", ".mp4"})
NEEDS_RESEARCH: Final = "Needs research first."
ALBUM_CHANGED: Final = "The album has changed since approval."
DISC_CHANGED: Final = "The disc number has changed since approval."
TRACK_CHANGED: Final = "The track number has changed since approval."
CHANGED: Final = (ALBUM_CHANGED, DISC_CHANGED, TRACK_CHANGED)
UNSUPPORTED: Final = "Not supported for this file format."
type Status = Literal[
    "ready",
    "unchanged",
    "needs_research",
    "unsupported",
    "changed",
    "conflict",
    "excluded",
    "retired",
]


@dataclass(frozen=True, slots=True)
class Fill:
    status: Status
    patch: TagPatch | None
    notes: dict[str, str]
    needs_research: bool = False
    song_artists: SongArtistPlan | None = None
    conductor: ConductorPlan | None = None
    orchestra: CreditPlan | None = None
    soloists: CreditPlan | None = None

    @property
    def conductor_write(self) -> ConductorPlan | None:
        """Skip reasons are visible in the preview but never authorize a patch."""
        return self.conductor if self.conductor and self.conductor.value else None

    @property
    def orchestra_write(self) -> CreditPlan | None:
        return self.orchestra if self.orchestra and self.orchestra.values else None

    @property
    def soloists_write(self) -> CreditPlan | None:
        return self.soloists if self.soloists and self.soloists.values else None

    def credits(self) -> tuple[CreditPlan, ...]:
        return tuple(plan for plan in (self.orchestra, self.soloists) if plan is not None)


def options(settings: UserSettings) -> dict[str, bool]:
    """Keep confirmations made without the new option compatible when it stays off."""
    disc = settings.fill_missing_disc_titles
    sorts = settings.fill_missing_sort_names
    artists = settings.fill_missing_song_artists
    conductor = settings.fill_missing_conductor
    orchestra = settings.fill_missing_orchestra
    soloists = settings.fill_missing_soloists
    if not disc and not sorts and not artists and not conductor and not orchestra and not soloists:
        raise ValueError(
            "Turn on Fill missing disc titles, Fill missing sort names, "
            "Save each song artist separately, Fill missing conductor, "
            "Fill missing orchestra or Fill missing soloists in Settings."
        )
    return {
        "disc": disc,
        "sorts": sorts,
        "retained": settings.backup_strategy == "full_file",
        **({"artists": True} if artists else {}),
        **({"id3v24": True} if artists and settings.song_artists_id3v24 else {}),
        **({"conductor": True} if conductor else {}),
        **({"orchestra": True} if orchestra else {}),
        **({"soloists": True} if soloists else {}),
    }


def credits_enabled(settings: UserSettings) -> bool:
    """Any recording credit: the conductor, the orchestra or the soloists."""
    return (
        settings.fill_missing_conductor
        or settings.fill_missing_orchestra
        or settings.fill_missing_soloists
    )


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
    exact_values: set[int] | None = None,
) -> dict[int, ReviewDecisionModel]:
    """For one bounded portion, share Rename's last non-undone applied release rule."""
    readings: dict[int, evidence.ApprovedRelease | None] = {}
    evidence.read_approved_releases(
        session, records, readings, rename=True, exact_values=exact_values
    )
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


def approved_recording(decision: ReviewDecisionModel | None) -> str | None:
    """Use only a recording identity from the applied approval selected by decisions()."""
    if not decision or decision.decision != "approved" or carries_exact_values(decision.provider):
        return None
    return canonical_uuid(decision.provider_recording_id)


def usable_conductor_recordings(
    session: Session, recordings: Iterable[str], *, now: datetime | None = None
) -> set[str]:
    """Find current typed answers, including negative and ambiguous ones, without file I/O."""
    from beatneat.providers.musicbrainz_works import recording_work_cache_key, stored_conductor

    instant = now or datetime.now(UTC)
    ids = {identity for value in recordings if (identity := canonical_uuid(value))}
    cache = ProviderCacheRepository(session)
    usable: set[str] = set()
    for group in batched(ids, 256):
        keys = {recording_work_cache_key(identity): identity for identity in group}
        hits = cache.get_many(provider="musicbrainz", keys=list(keys), now=instant)
        for key, record in hits.items():
            identity = keys[key]
            if stored_conductor(record, identity, now=instant).status != "needs_research":
                usable.add(identity)
    return usable


def other_fields_enabled(settings: UserSettings) -> bool:
    return (
        settings.fill_missing_disc_titles
        or settings.fill_missing_sort_names
        or settings.fill_missing_song_artists
    )


def _conductor(
    session: Session,
    settings: UserSettings,
    record: InventoryRecord,
    decision: ReviewDecisionModel | None,
    only_manual: bool,
    usable: set[str] | None,
    retired: set[str] | None,
) -> ConductorPlan:
    from beatneat.application.conductor import plan_conductor
    from beatneat.db.conductor_research import retired_recordings

    if record.path.suffix.casefold() not in _FORMATS:
        return ConductorPlan("unsupported")
    recording = approved_recording(decision)
    if not recording or not decision or decision.inventory_record_id != record.id:
        return ConductorPlan("needs_research")
    # Preview passes one page of IDs. A confirmation always rechecks the current cache.
    if usable is None:
        usable = usable_conductor_recordings(session, [recording])
    if recording not in usable:
        if retired is None:
            retired = retired_recordings(session, [recording])
        return ConductorPlan(
            "retired" if recording in retired else "needs_research",
            recording_id=recording,
            decision_id=decision.id,
            approval="manual" if decision.origin == "manual" else None,
        )
    # The database filter never authorizes a change. Recheck proof, tags and exact evidence.
    return plan_conductor(session, record, decision, only_manual=only_manual, settings=settings)


def _credit(
    session: Session,
    settings: UserSettings,
    record: InventoryRecord,
    decision: ReviewDecisionModel | None,
    role: str,
    only_manual: bool,
    usable: set[str] | None,
    retired: set[str] | None,
) -> CreditPlan:
    """The conductor's checks, for the orchestra or the soloists."""
    from beatneat.application.classical_credits import plan_credit
    from beatneat.audio.classical_credits import soloists_need_id3v24
    from beatneat.db.conductor_research import retired_recordings

    if record.path.suffix.casefold() not in _FORMATS:
        return CreditPlan(role, "unsupported")
    recording = approved_recording(decision)
    if usable is None and recording:
        usable = usable_conductor_recordings(session, [recording])
    if (
        role == "soloists"
        and (not recording or recording not in (usable or ()))
        and soloists_need_id3v24(record.path)
    ):
        # Research could never let soloists into this tag version. Say so first.
        return CreditPlan(role, "id3v23", "id3v23")
    if not recording or not decision or decision.inventory_record_id != record.id:
        return CreditPlan(role, "needs_research")
    if usable is None:
        usable = usable_conductor_recordings(session, [recording])
    if recording not in usable:
        # Like the conductor: the database filter decides before any song is opened.
        if retired is None:
            retired = retired_recordings(session, [recording])
        return CreditPlan(
            role,
            "retired" if recording in retired else "needs_research",
            recording_id=recording,
            decision_id=decision.id,
            approval="manual" if decision.origin == "manual" else None,
        )
    # The database filter never authorizes a change. Recheck proof, tags and exact evidence.
    return plan_credit(session, record, decision, role, only_manual=only_manual, settings=settings)


def plan(
    session: Session,
    settings: UserSettings,
    record: InventoryRecord,
    decision: ReviewDecisionModel | None,
    *,
    only_manual: bool = False,
    usable_conductors: set[str] | None = None,
    retired_conductors: set[str] | None = None,
    exact_values: bool = False,
) -> Fill:
    """Only the native planners can supply values. No lookup or spelling guess."""
    choice = options(settings)
    other_fields = other_fields_enabled(settings)
    suffix = record.path.suffix.casefold()
    notes: dict[str, str] = {}
    if suffix not in _FORMATS and not (suffix == ".ape" and choice["disc"]):
        conductor = ConductorPlan("unsupported") if choice.get("conductor") else None
        if conductor:
            notes["conductor"] = conductor.reason
        skipped = {
            role: CreditPlan(role, "unsupported")
            for role in ("orchestra", "soloists")
            if choice.get(role)
        }
        for role, credit in skipped.items():
            notes[role] = credit.reason
        if other_fields:
            notes["file"] = UNSUPPORTED
        return Fill(
            "unsupported",
            None,
            notes,
            conductor=conductor,
            orchestra=skipped.get("orchestra"),
            soloists=skipped.get("soloists"),
        )
    fields: dict[str, tuple[str, ...]] = {}
    research = unsupported = False
    conductor = None
    if choice.get("conductor"):
        conductor = (
            ConductorPlan("conflict", conflict="exact_values")
            if exact_values or (decision is not None and carries_exact_values(decision.provider))
            else _conductor(
                session,
                settings,
                record,
                decision,
                only_manual,
                usable_conductors,
                retired_conductors,
            )
        )
        if conductor.value:
            fields["conductor"] = (conductor.value,)
        notes["conductor"] = conductor.reason
        research = conductor.status == "needs_research"
        unsupported = conductor.status == "unsupported"
    credits: dict[str, CreditPlan] = {}
    for role in ("orchestra", "soloists"):
        if not choice.get(role):
            continue
        credit = (
            CreditPlan(role, "conflict", conflict="exact_values")
            if exact_values or (decision is not None and carries_exact_values(decision.provider))
            else _credit(
                session,
                settings,
                record,
                decision,
                role,
                only_manual,
                usable_conductors,
                retired_conductors,
            )
        )
        credits[role] = credit
        if credit.values:
            fields[role] = credit.values
        notes[role] = credit.reason
        research |= credit.status == "needs_research"
        unsupported |= credit.status in {"unsupported", "id3v23"}
    skips = [plan for plan in (conductor, *credits.values()) if plan is not None]
    if decision is None or decision.inventory_record_id != record.id:
        if other_fields:
            notes["file"] = NEEDS_RESEARCH
        elif skips and all(plan.conflict == "exact_values" for plan in skips):
            return Fill(
                "conflict",
                None,
                notes,
                conductor=conductor,
                orchestra=credits.get("orchestra"),
                soloists=credits.get("soloists"),
            )
        return Fill(
            "needs_research",
            None,
            notes,
            True,
            conductor=conductor,
            orchestra=credits.get("orchestra"),
            soloists=credits.get("soloists"),
        )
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
            research |= reason == DiscTitlePlan("incomplete").reason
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
            # Undo has to bring the older tag back, so a switch also needs full backups.
            else finished_song_artists(
                session, record, decision, id3v24=bool(choice.get("id3v24") and choice["retained"])
            )
        )
        if artists.status == "id3v23" and choice.get("id3v24") and not choice["retained"]:
            artists = replace(artists, status="id3v23_backup")
        if artists.values:
            fields["song_artists"] = artists.values
        notes["song_artists"] = artists.reason
        research |= artists.status == "needs_research"
        unsupported |= artists.status in ID3V23_STATUSES or artists.status == "unsupported"

    if fields:
        return Fill(
            "ready",
            TagPatch(tuple(sorted(fields.items())), release_fill=True),
            notes,
            research,
            artists,
            conductor,
            orchestra=credits.get("orchestra"),
            soloists=credits.get("soloists"),
        )
    if any(note in CHANGED for note in notes.values()):
        return Fill(
            "changed",
            None,
            notes,
            song_artists=artists,
            conductor=conductor,
            orchestra=credits.get("orchestra"),
            soloists=credits.get("soloists"),
        )
    statuses = {plan.status for plan in skips}
    for status in ("conflict", "excluded", "retired"):
        if status in statuses:
            return Fill(
                status,
                None,
                notes,
                research,
                artists,
                conductor,
                orchestra=credits.get("orchestra"),
                soloists=credits.get("soloists"),
            )
    if research:
        return Fill(
            "needs_research",
            None,
            notes,
            True,
            artists,
            conductor,
            orchestra=credits.get("orchestra"),
            soloists=credits.get("soloists"),
        )
    return Fill(
        "unsupported" if unsupported else "unchanged",
        None,
        notes,
        song_artists=artists,
        conductor=conductor,
        orchestra=credits.get("orchestra"),
        soloists=credits.get("soloists"),
    )
