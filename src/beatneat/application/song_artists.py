"""Reconcile an approved recording with the actual native list and its final artist IDs."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from beatneat.application.mutation_plan import MutationManifest
from beatneat.application.song_artist_credits import RecordingCredit, recording_credit
from beatneat.application.sort_names import (
    credit_name_key,
    guest_in_title,
    missing_artist_id,
    saved_credits,
)
from beatneat.audio.id3_version import can_switch
from beatneat.audio.release_identity import read_musicbrainz_identifiers
from beatneat.audio.song_artists import StoredSongArtists, read_song_artists
from beatneat.db.models import (
    FileTransactionEventModel,
    IdentificationCandidateModel,
    IdentificationRunModel,
    ReviewDecisionModel,
)
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ReviewDecisionRecord,
    kept_review_text,
)
from beatneat.db.undone_applies import undone_candidates
from beatneat.domain.album_title import album_title_key
from beatneat.domain.release_identity import MusicBrainzTags, canonical_uuid
from beatneat.domain.song_artists import (
    ID3V24_NAME,
    ID3V24_NOTE,
    MAX_ARTISTS,
    SongArtistPlan,
    valid_artist_text,
    valid_ids,
)

type Decision = ReviewDecisionModel | ReviewDecisionRecord


def song_artist_preview(plan: SongArtistPlan) -> dict[str, Any]:
    """Show the confirmed order, including personal lists which stay untouched."""
    before = list(plan.previous or plan.existing)
    changes = plan.changes()
    return {
        **plan.document(),
        **({"tag_version": changes["tag_version"]} if "tag_version" in changes else {}),
        "field": "Separate artists",
        "source": "Approved MusicBrainz recording" if plan.recording_id else None,
        "before": before,
        "after": list(plan.values) if changes else before,
        "reason": plan.reason,
    }


def song_artist_previews(manifests: Iterable[MutationManifest]) -> dict[str, Any]:
    rows = [
        {"path": str(manifest.source.path), **song_artist_preview(plan)}
        for manifest in manifests
        if (plan := manifest.managed_values.song_artists) is not None
    ]
    if not rows:
        return {}
    return {
        "song_artists": rows,
        **tag_version_preview(sum(row.get("switch_from") is not None for row in rows)),
    }


def tag_version_preview(count: int) -> dict[str, Any]:
    """The files that also change to ID3v2.4, counted apart from the added lists."""
    if not count:
        return {}
    files = "1 file changes" if count == 1 else f"{count:,} files change"
    return {
        "tag_version_count": count,
        "tag_version_note": f"{files} to {ID3V24_NAME} for the separate artists. {ID3V24_NOTE} "
        "Undo brings back the exact original.",
    }


def _approved_credit(
    session: Session,
    source: Path,
    decision: Decision,
    *,
    finished: bool,
) -> tuple[RecordingCredit | None, str]:
    """A later lookup can complete an old credit, never overturn an earlier identity."""
    candidate = session.get(IdentificationCandidateModel, decision.candidate_id)
    recording = canonical_uuid(decision.provider_recording_id)
    release = canonical_uuid(decision.provider_release_id)
    if (
        not recording
        or not release
        or decision.decision != "approved"
        or candidate is None
        or candidate.inventory_record_id != decision.inventory_record_id
        or candidate.provider_release_id != release
        or candidate.provider_recording_id != recording
        or candidate.provider != decision.provider
        or not candidate.identification_run_id
        or album_title_key(candidate.album) != album_title_key(decision.proposed_album)
    ):
        return None, "needs_research"
    run = session.get(IdentificationRunModel, candidate.identification_run_id)
    if (
        run is None
        or run.status != "completed"
        or run.inventory_record_id != candidate.inventory_record_id
    ):
        return None, "needs_research"
    original = False
    proof: RecordingCredit | None = None
    for primary, payload in saved_credits(session, source, candidate, recording, finished=finished):
        releases = payload.get("releases")
        entries = (
            [
                r
                for r in releases
                if isinstance(r, dict) and canonical_uuid(r.get("release_id")) == release
            ]
            if isinstance(releases, list)
            else []
        )
        if not entries and not primary:
            continue
        if len(entries) != 1 or (primary and original):
            return None, "invalid"
        if primary:
            original = True
        display = payload.get("artist_credit")
        if display and credit_name_key(display) != credit_name_key(decision.proposed_artist):
            if primary and guest_in_title(display, decision.proposed_artist):
                return None, "guest_title"
            return None, "changed"
        found = recording_credit(payload)
        if found is None:
            # A partial identity array is not permission to complete only the easy names.
            if missing_artist_id(payload.get("artist_identities")):
                return None, "missing_id"
            if payload.get("artist_identities"):
                return None, "invalid"
            continue
        if proof and (proof.ids != found.ids or proof.names != found.names):
            return None, "changed"
        if proof is None:
            proof = found
    return (proof if original else None), "needs_research"


def _previous_decision(
    session: Session, record: InventoryRecord, current: StoredSongArtists
) -> str | None:
    # Keep Artist can leave an earlier list in place. Editing an album name also
    # says nothing about who performed the song. Require a committed approval on
    # this inventory record and an exact ordered match to both native fields.
    event = FileTransactionEventModel
    decision = ReviewDecisionModel
    applied = session.scalars(
        select(decision)
        .join(event, event.manifest_decision_id == decision.id)
        .where(
            decision.inventory_record_id == record.id,
            decision.decision == "approved",
            event.transaction_kind == "file_apply",
            event.event_type.in_(("COMMITTED", "RECOVERED_COMMITTED")),
        )
        .order_by(decision.sequence.desc())
    ).all()
    undone = undone_candidates(session, [row.candidate_id for row in applied])
    for prior in applied:
        if prior.candidate_id in undone:
            continue
        credit, _ = _approved_credit(session, record.path, prior, finished=False)
        if credit is None:
            credit, _ = _approved_credit(session, record.path, prior, finished=True)
        if credit and credit.ids == current.artist_ids and credit.names == current.names:
            return prior.id
    return None


def _existing(current: StoredSongArtists) -> tuple[str, ...]:
    if len(current.names) <= MAX_ARTISTS and all(map(valid_artist_text, current.names)):
        return current.names
    return ()


def _unavailable(current: StoredSongArtists) -> SongArtistPlan:
    status = "unsafe" if current.names else "invalid"
    if current.secondary_artist:
        status = "secondary"
    return SongArtistPlan(status, current.native, existing=_existing(current))


def _read_only(current: StoredSongArtists) -> SongArtistPlan | None:
    """No approval, including an exact previous credit, can free these slots."""
    if current.native == "unsupported":
        return SongArtistPlan("unsupported")
    return _unavailable(current) if current.protected else None


def resolve_song_artists(
    *,
    current: StoredSongArtists,
    artist: str | None,
    artist_ids: tuple[str, ...],
    credit: RecordingCredit | None,
    previous_decision: str | None,
    release_id: str | None,
    recording_id: str | None,
    finished: bool,
    missing: str = "needs_research",
    id3v24: bool = False,
) -> SongArtistPlan:
    """An existing entry is personal unless the whole previous credit can be proved.

    ``id3v24`` is the person's choice to change an ID3v2.3 tag when a list is added. It never
    adds a list that the credit alone would not.
    """
    older = current.native == "id3v23"
    switch = None
    if older and id3v24:
        older, switch = False, "id3v23" if current.tagged else "untagged"
    if (unchanged := _read_only(current)) is not None:
        return unchanged
    if not valid_ids(artist_ids) or (
        artist is not None and not valid_artist_text(artist, limit=4096)
    ):
        return _unavailable(current)
    plan = SongArtistPlan(
        missing,
        current.native,
        artist,
        artist_ids,
        recording_id=recording_id,
        release_id=release_id,
    )
    if current.names:
        if (
            not finished
            and previous_decision
            and current.artist_ids == artist_ids
            and (
                credit
                and len(credit.names) >= 2
                and credit.ids == artist_ids
                and credit.names != current.names
                and credit_name_key(credit.display) == credit_name_key(artist)
            )
        ):
            return replace(
                plan,
                status="cleared" if older else "ready",
                values=() if older else credit.names,
                main_names=() if older else credit.main_names,
                previous=current.names,
                previous_ids=current.artist_ids,
                previous_decision=previous_decision,
                switch_from=switch,
            )
        if finished or not previous_decision or current.artist_ids == artist_ids:
            matches = bool(
                credit
                and credit.names == current.names
                and credit.ids == artist_ids
                and current.artist_ids == artist_ids
            )
            return replace(
                plan, status="present" if matches else "protected", existing=_existing(current)
            )
        plan = replace(
            plan,
            status="cleared",
            previous=current.names,
            previous_ids=current.artist_ids,
            previous_decision=previous_decision,
        )
        if older:
            return plan
    if not credit:
        return plan
    if not plan.previous and guest_in_title(credit.display, artist):
        return replace(plan, status="guest_title")
    if (
        not credit_name_key(artist)
        or credit_name_key(credit.display) != credit_name_key(artist)
        or credit.ids != artist_ids
    ):
        return plan if plan.previous else replace(plan, status="mismatch")
    if len(credit.names) < 2:
        return plan if plan.previous else replace(plan, status="single")
    if older:
        return replace(plan, status="id3v23")
    return replace(
        plan,
        status="ready",
        values=credit.names,
        main_names=credit.main_names,
        switch_from=switch,
    )


def _plan(
    session: Session,
    record: InventoryRecord,
    decision: Decision,
    *,
    finished: bool,
    artist: str | None,
    album: str | None,
    musicbrainz: MusicBrainzTags | None = None,
    artist_kept: bool,
    album_kept: bool,
    id3v24: bool = False,
) -> SongArtistPlan:
    current = read_song_artists(record.path)
    if (unchanged := _read_only(current)) is not None:
        return unchanged
    identifiers = read_musicbrainz_identifiers(record.path)
    if identifiers is None or identifiers.artist_ids != current.artist_ids:
        return _unavailable(current)
    final = musicbrainz.applied_to(identifiers) if musicbrainz else identifiers
    release = canonical_uuid(decision.provider_release_id)
    recording = canonical_uuid(decision.provider_recording_id)
    matches = (
        not artist_kept
        and not album_kept
        and bool(album_title_key(album))
        and album_title_key(album) == album_title_key(decision.proposed_album)
        and (not final.album_id or final.album_id == (release,))
        and (not final.recording_id or final.recording_id == (recording,))
        and (
            not finished
            or (current.display == artist and record.id == decision.inventory_record_id)
        )
    )
    credit, missing = (
        _approved_credit(session, record.path, decision, finished=finished)
        if matches
        else (None, "mismatch")
    )
    previous = None
    if (
        not finished
        and current.names
        and (current.artist_ids != final.artist_ids or (credit and current.names != credit.names))
    ):
        previous = _previous_decision(session, record, current)
    resolve = partial(
        resolve_song_artists,
        current=current,
        artist=artist,
        artist_ids=final.artist_ids,
        credit=credit,
        previous_decision=previous,
        release_id=release,
        recording_id=recording,
        finished=finished,
        missing=missing,
    )
    plan = resolve(id3v24=id3v24)
    if plan.switch_from is not None and not can_switch(record.path, date_managed=not finished):
        plan = resolve()
        if plan.status == "id3v23":
            plan = replace(plan, status="id3v23_kept")
    return replace(plan, status="kept_artist") if artist_kept and not plan.changes() else plan


def plan_song_artists(
    session: Session,
    candidate_id: str,
    source: Path,
    *,
    artist: str | None,
    album: str | None,
    musicbrainz: MusicBrainzTags | None = None,
    album_kept: bool = False,
    artist_kept: bool = False,
    id3v24: bool = False,
) -> SongArtistPlan:
    """Apply uses the final IDs and display credit, including pending changes."""
    record = InventoryRepository(session).get_by_path(source)
    if not record:
        return SongArtistPlan("mismatch")
    decision = IdentificationReviewRepository(session).get_approved_decision(source, candidate_id)
    if decision is None:
        return SongArtistPlan("mismatch")
    return approved_song_artists(
        session,
        record,
        decision,
        artist=artist,
        album=album,
        musicbrainz=musicbrainz,
        album_kept=album_kept,
        artist_kept=artist_kept,
        id3v24=id3v24,
    )


def approved_song_artists(
    session: Session,
    record: InventoryRecord,
    decision: ReviewDecisionRecord,
    *,
    artist: str | None,
    album: str | None,
    musicbrainz: MusicBrainzTags | None,
    album_kept: bool,
    artist_kept: bool,
    id3v24: bool = False,
) -> SongArtistPlan:
    """Use the approval and song selected together in this planning session."""
    if decision.inventory_record_id != record.id:
        return SongArtistPlan("mismatch")
    kept = decision.keep_current_text_fields or frozenset()
    return _plan(
        session,
        record,
        decision,
        finished=False,
        artist=artist,
        album=album,
        musicbrainz=musicbrainz,
        artist_kept=artist_kept or "artist" in kept,
        album_kept=album_kept or "album" in kept,
        id3v24=id3v24,
    )


def finished_song_artists(
    session: Session,
    record: InventoryRecord,
    decision: ReviewDecisionModel,
    *,
    id3v24: bool = False,
) -> SongArtistPlan:
    """Fill has no authority to change the IDs or to replace a personal spelling."""
    kept = kept_review_text(decision)
    return _plan(
        session,
        record,
        decision,
        finished=True,
        artist=record.artist,
        album=record.album,
        artist_kept="artist" in kept,
        album_kept="album" in kept,
        id3v24=id3v24,
    )
