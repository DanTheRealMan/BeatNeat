"""Plan sort names from the saved credits of a single approved release. No lookups."""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.mutation_plan import MutationManifest
from beatneat.audio.album_frames import read_album_frames
from beatneat.audio.media import inspect_media
from beatneat.audio.sort_names import StoredSortNames, read_sort_names, supports_sort_names
from beatneat.db.inventory_scope import normalize_path
from beatneat.db.models import (
    IdentificationCandidateModel,
    IdentificationRunModel,
    InventoryRecordModel,
    ProviderResultModel,
    ReviewDecisionModel,
)
from beatneat.db.repositories import InventoryRecord
from beatneat.domain.album_frames import AlbumFramePlan
from beatneat.domain.album_title import album_title_key
from beatneat.domain.artist_names import split_featured_credit
from beatneat.domain.identification import carries_exact_values
from beatneat.domain.release_identity import (
    VARIOUS_ARTISTS_ID,
    MusicBrainzTags,
    ReleaseContext,
    canonical_uuid,
)
from beatneat.domain.sort_names import (
    PROTECTED_SORT,
    SORT_LOOKUP_UNAVAILABLE,
    SortNamePlan,
    SortNames,
    SortStatus,
    sort_belongs_to_old_artist,
    stale_album_artist_values,
    valid_spelling,
)
from beatneat.domain.various_artists import is_various_artists_name


class _Role(NamedTuple):
    status: SortStatus
    reason: str | None
    value: str | None = None
    artist_id: str | None = None


class _PreviousSorts(NamedTuple):
    """A native sort without an artist may be replaced, never just removed."""

    artist: str | None = None
    album_artist: str | None = None
    artist_missing: bool = False
    album_artist_missing: bool = False

    def confirmed(self, values: SortNames | None = None) -> SortNames | None:
        track = self.artist if not self.artist_missing or (values and values.artist_sort) else None
        album = (
            self.album_artist
            if not self.album_artist_missing or (values and values.album_artist_sort)
            else None
        )
        return SortNames(track, album) if track or album else None


def credit_name_key(value: object) -> str:
    if not isinstance(value, str):
        return ""
    # Punctuation, case and accent marks may differ. Never drop articles or substitute aliases.
    text = unicodedata.normalize("NFD", value.casefold())
    return "".join(char for char in text if char.isalnum())


def sort_name_previews(manifests: Sequence[MutationManifest]) -> dict[str, Any]:
    """Expose each role, including skips, without counting skipped fields as changes."""
    rows = []
    for manifest in manifests:
        plan = manifest.managed_values.sort_names
        if plan is None:
            continue
        changes = plan.changes()
        for key, field, reason in (
            ("artist_sort", "Artist sort", plan.artist_reason),
            ("album_artist_sort", "Album artist sort", plan.album_artist_reason),
        ):
            status: str = "skipped" if reason and plan.values else plan.status
            change = changes.get(key)
            explanation = reason or plan.reason
            if change and change["planned"] is None:
                status = "cleared"
                if key == "album_artist_sort" and plan.cleared_album_artist_sort:
                    explanation = "The old Various Artists sort name is cleared. " + explanation
                else:
                    explanation = "The previous artist's sort name is cleared. " + explanation
            rows.append(
                {
                    "path": str(manifest.source.path),
                    "source": None
                    if plan.status == "no_release"
                    else "Approved MusicBrainz release",
                    "field": field,
                    "status": status,
                    **({"before": change["current"], "after": change["planned"]} if change else {}),
                    "reason": explanation,
                }
            )
    return {"sort_names": rows} if rows else {}


def guest_in_title(display: object, written: str | None) -> bool:
    split = split_featured_credit(display) if isinstance(display, str) else None
    return bool(split and credit_name_key(split.primary) == credit_name_key(written))


def missing_artist_id(identities: object) -> bool:
    return isinstance(identities, list) and any(
        isinstance(person, dict) and not canonical_uuid(person.get("artist_id"))
        for person in identities
    )


def _role(
    evidence: dict[str, Any],
    written: str | None,
    ids: tuple[str, ...],
    existing: tuple[str, ...],
    *,
    song: bool = True,
) -> _Role:
    if existing:
        return _Role("present", "Already filled.")
    identities = evidence.get("artist_identities")
    if song and guest_in_title(evidence.get("artist_credit"), written):
        return _Role("mismatch", "The guest is in the title, by your setting.")
    if missing_artist_id(identities):
        return _Role("mismatch", "MusicBrainz has no ID for one of the artists.")
    if not isinstance(identities, list) or not identities:
        return _Role("needs_research", "Needs research first. No saved artist ID.")
    credit = evidence.get("artist_credit_names")
    if len(identities) != 1 or (credit is not None and credit != [evidence.get("artist_credit")]):
        return _Role("mismatch", "A joint credit has no single sort name.")
    identity = identities[0]
    if not isinstance(identity, dict):
        return _Role("needs_research", "Needs research first. No saved artist ID.")
    artist_id = canonical_uuid(identity.get("artist_id"))
    if artist_id is None or not ids:
        return _Role("needs_research", "Needs research first. No matching artist ID.")
    if ids != (artist_id,) or artist_id == VARIOUS_ARTISTS_ID:
        return _Role("mismatch", "The artist IDs do not match one artist.")
    if (
        not written
        or not credit_name_key(written)
        or is_various_artists_name(written)
        or credit_name_key(identity.get("credited_name")) != credit_name_key(written)
        or credit_name_key(evidence.get("artist_credit")) != credit_name_key(written)
    ):
        return _Role("mismatch", "The name differs from the saved artist credit.")
    main_name = credit_name_key(identity.get("canonical_name"))
    if not main_name:
        return _Role("needs_research", "Needs research first. No saved main name.")
    if credit_name_key(identity.get("credited_name")) != main_name:
        return _Role("mismatch", "This artist is credited under another name.")
    value = identity.get("sort_name")
    if not isinstance(value, str) or not valid_spelling(value) or is_various_artists_name(value):
        return _Role("needs_research", "Needs research first. No usable sort name.")
    return _Role("ready", None, value, artist_id)


def saved_credits(
    session: Session,
    source: Path,
    candidate: IdentificationCandidateModel,
    recording_id: str,
    *,
    finished: bool,
) -> Iterator[tuple[bool, dict[str, Any]]]:
    """First the approval's research, then only for Fill, newer runs on the same song."""
    if candidate.identification_run_id is None:
        return
    query = (
        select(ProviderResultModel.result_kind, ProviderResultModel.payload)
        .join(
            IdentificationRunModel,
            IdentificationRunModel.id == ProviderResultModel.identification_run_id,
        )
        .join(
            InventoryRecordModel,
            InventoryRecordModel.id == IdentificationRunModel.inventory_record_id,
        )
        .where(
            InventoryRecordModel.id == candidate.inventory_record_id,
            InventoryRecordModel.normalized_path == normalize_path(source),
            ProviderResultModel.provider == "musicbrainz",
            ProviderResultModel.result_kind.in_(("recording", "sort_names")),
            ProviderResultModel.external_id == recording_id,
        )
    )
    original = query.where(IdentificationRunModel.id == candidate.identification_run_id)
    queries = [original]
    if finished:
        run = session.get(IdentificationRunModel, candidate.identification_run_id)
        if (
            run is None
            or run.inventory_record_id != candidate.inventory_record_id
            or run.status != "completed"
        ):
            return
        queries.append(
            query.where(
                IdentificationRunModel.status == "completed",
                IdentificationRunModel.completed_at.is_not(None),
                IdentificationRunModel.created_at > run.created_at,
            ).order_by(IdentificationRunModel.created_at.desc(), IdentificationRunModel.id.desc())
        )
    for index, statement in enumerate(queries):
        # Read the original credits first. The optional supplement can only fill missing roles.
        statement = statement.order_by(ProviderResultModel.result_kind)
        for kind, raw in session.execute(statement).yield_per(1):
            try:
                payload = json.loads(raw)
            except (ValueError, TypeError, RecursionError):
                continue
            if (
                isinstance(payload, dict)
                and canonical_uuid(payload.get("recording_id")) == recording_id
            ):
                yield kind == "recording" and index == 0, payload


def finished_sort_names(
    session: Session, record: InventoryRecord, decision: ReviewDecisionModel
) -> SortNamePlan:
    """The saved approval fixes both IDs. New research can supply only a missing credit."""
    candidate = session.get(IdentificationCandidateModel, decision.candidate_id)
    if (
        decision.decision != "approved"
        or decision.inventory_record_id != record.id
        or candidate is None
        or candidate.inventory_record_id != record.id
        or candidate.provider != decision.provider
        or candidate.provider_release_id != decision.provider_release_id
        or candidate.provider_recording_id != decision.provider_recording_id
        or album_title_key(record.album) != album_title_key(decision.proposed_album)
    ):
        return SortNamePlan("mismatch")
    return _plan(
        session,
        candidate,
        record.path,
        artist=record.artist,
        album_artist=record.album_artist,
        album=record.album,
        finished=True,
    )


def plan_sort_names(
    session: Session,
    candidate_id: str,
    source: Path,
    *,
    artist: str | None,
    album_artist: str | None,
    album: str | None,
    musicbrainz: MusicBrainzTags | None = None,
    context: ReleaseContext | None = None,
    album_kept: bool = False,
    album_frames: AlbumFramePlan | None = None,
) -> SortNamePlan:
    """Match each role to the ID the song will carry. The caller verifies approval authority."""
    return _plan(
        session,
        session.get(IdentificationCandidateModel, candidate_id),
        source,
        artist=artist,
        album_artist=album_artist,
        album=album,
        musicbrainz=musicbrainz,
        context=context,
        album_kept=album_kept,
        album_frames=album_frames,
        finished=False,
    )


def _previous_sorts(
    source: Path,
    current: StoredSortNames,
    musicbrainz: MusicBrainzTags | None,
    context: ReleaseContext | None,
    artist: str | None,
    album_artist: str | None,
) -> _PreviousSorts:
    """Check the actual source credits. Fill and unchanged roles never give up a slot."""
    if not (current.native_artist or current.native_album_artist):
        return _PreviousSorts()
    media = inspect_media(source)
    if media.status == "error":
        return _PreviousSorts()
    before = media.metadata
    # The release writer emits only changes. An omitted role can mean the same ID was
    # confirmed or simply that the file's old ID is carried along without evidence.
    artist_ids = musicbrainz.artist_ids if musicbrainz else None
    album_artist_ids = musicbrainz.album_artist_ids if musicbrainz else None
    if context is not None:
        if artist_ids is None:
            artist_ids = context.artist_ids
        if album_artist_ids is None:
            album_artist_ids = context.album_artist_ids
    track = album = None
    if current.native_artist and (
        (not before.artists and artist)
        or sort_belongs_to_old_artist(
            "; ".join(before.artists),
            artist,
            current.artist_sort[0],
            current.identifiers.artist_ids,
            artist_ids or (),
        )
    ):
        track = current.artist_sort[0]
    if current.native_album_artist and (
        (not before.album_artist and album_artist)
        or sort_belongs_to_old_artist(
            before.album_artist,
            album_artist,
            current.album_artist_sort[0],
            current.identifiers.album_artist_ids,
            album_artist_ids or (),
        )
    ):
        album = current.album_artist_sort[0]
    return _PreviousSorts(track, album, not before.artists, not before.album_artist)


def _plan(
    session: Session,
    candidate: IdentificationCandidateModel | None,
    source: Path,
    *,
    artist: str | None,
    album_artist: str | None,
    album: str | None,
    finished: bool,
    musicbrainz: MusicBrainzTags | None = None,
    context: ReleaseContext | None = None,
    album_kept: bool = False,
    album_frames: AlbumFramePlan | None = None,
) -> SortNamePlan:
    if not supports_sort_names(source):
        return SortNamePlan("unsupported")
    current = read_sort_names(source)
    if current is None:
        return SortNamePlan("unsupported")
    # The existing compilation cleanup can free a slot even if the credit stays.
    cleared = None
    originals: tuple[str, ...] = ()
    if (
        album_frames is not None
        and album_frames.clear_various_artists_sort
        and stale_album_artist_values(current.album_artist_sort)
    ):
        managed = (read_album_frames(source) or {}).get("album_artist_sort", [])
        observed = sorted(current.album_artist_sort)
        # Compare multisets. A legacy key or secondary APE tag can name the same
        # compilation but is outside the album writer's scope and would survive.
        if sorted(item.partition("=")[2] for item in managed) == observed:
            cleared = observed[0].strip()
            if observed != [cleared]:
                originals = tuple(observed)

    ids = (
        current.identifiers if musicbrainz is None else musicbrainz.applied_to(current.identifiers)
    )
    previous = (
        _PreviousSorts()
        if finished
        else _previous_sorts(
            source, current, musicbrainz, context, artist, None if cleared else album_artist
        )
    )
    protected_artist = bool(not finished and current.artist_sort and not current.native_artist)
    protected_album = bool(
        not finished
        and current.album_artist_sort
        and not current.native_album_artist
        and not stale_album_artist_values(current.album_artist_sort)
    )

    def skip(status: SortStatus) -> SortNamePlan:
        return SortNamePlan(
            status,
            cleared_album_artist_sort=cleared,
            cleared_album_artist_values=originals,
            previous=previous.confirmed(),
            artist_reason=PROTECTED_SORT if protected_artist else None,
            album_artist_reason=PROTECTED_SORT if protected_album else None,
        )

    if candidate is None:
        return skip("needs_research")
    release_id = canonical_uuid(candidate.provider_release_id)
    recording_id = canonical_uuid(candidate.provider_recording_id)
    if not release_id and carries_exact_values(candidate.provider):
        return skip("no_release")
    if not release_id or not recording_id:
        return skip("needs_research")
    title = album_title_key(album)
    if album_kept or not title or album_title_key(candidate.album) != title:
        return skip("mismatch")
    if (ids.album_id and ids.album_id != (release_id,)) or (
        ids.recording_id and ids.recording_id != (recording_id,)
    ):
        return skip("mismatch")
    track: _Role | None = None
    release: _Role | None = None
    for _, payload in saved_credits(session, source, candidate, recording_id, finished=finished):
        if not isinstance(payload.get("releases"), list):
            continue
        releases = [
            entry
            for entry in payload["releases"]
            if isinstance(entry, dict) and canonical_uuid(entry.get("release_id")) == release_id
        ]
        if len(releases) != 1:
            if releases and track is None:
                return skip("mismatch")
            continue
        if track is None or track.status == "needs_research":
            track = _role(
                payload,
                artist,
                ids.artist_ids,
                () if previous.artist else current.artist_sort,
            )
        if release is None or release.status == "needs_research":
            release = _role(
                releases[0],
                album_artist,
                ids.album_artist_ids,
                () if cleared or previous.album_artist else current.album_artist_sort,
                song=False,
            )
        if payload.get("sort_lookup_unavailable") is True:
            if track.status == "needs_research":
                track = _Role("needs_research", SORT_LOOKUP_UNAVAILABLE)
            if release.status == "needs_research":
                release = _Role("needs_research", SORT_LOOKUP_UNAVAILABLE)
        if "needs_research" not in {track.status, release.status}:
            break
    if track is None or release is None:
        return skip("needs_research")
    if previous.artist_missing and track.value and track.value == previous.artist:
        track = _Role("present", "Already filled.")
    if previous.album_artist_missing and release.value and release.value == previous.album_artist:
        release = _Role("present", "Already filled.")
    states = {track.status, release.status}
    status: SortStatus = "present"
    for state in ("ready", "needs_research", "mismatch"):
        if state in states:
            status = state
            break
    values = SortNames(track.value, release.value) if status == "ready" else None
    return SortNamePlan(
        status=status,
        values=values,
        release_id=release_id,
        recording_id=recording_id,
        artist_id=track.artist_id,
        album_artist_id=release.artist_id,
        artist_reason=PROTECTED_SORT if protected_artist else track.reason,
        album_artist_reason=PROTECTED_SORT if protected_album else release.reason,
        cleared_album_artist_sort=cleared,
        cleared_album_artist_values=originals,
        previous=previous.confirmed(values),
    )
