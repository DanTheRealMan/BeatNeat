"""Read current proposals for an exact, folder-scoped album and separate exceptions."""

from __future__ import annotations

import os
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from beatneat.application.proposal_quality import proposal_has_filename_identity_conflict
from beatneat.application.release_policy import proposal_requires_original_album_recheck
from beatneat.application.review_warnings import approval_warnings
from beatneat.db.decode_verify_repository import current_damaged_ids_in
from beatneat.db.inventory_scope import companion_filter, normalize_path, scope_expressions
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.db.review_repository import IdentificationReviewRepository
from beatneat.db.reviewer_decision_repository import active_intent_exists
from beatneat.db.settings_repository import UserSettingsRepository
from beatneat.domain.apply_damage import layer_ii_hold_reason, stored_skip_reason
from beatneat.domain.audit_currency import effective_verdict
from beatneat.domain.cohort import cohort_tag_key
from beatneat.domain.identification import ReviewQueueItem
from beatneat.domain.pipeline import MetadataState, ReviewState
from beatneat.domain.placeholder_tags import album_folder
from beatneat.domain.plugin_provider import is_plugin_provider

MAX_ALBUM_TRACKS = 256  # The existing Bulk Apply transaction limit.


@dataclass(frozen=True, slots=True)
class AlbumReviewField:
    name: str
    current: str | None
    proposed: str | None


@dataclass(frozen=True, slots=True)
class AlbumReviewTrack:
    """One inventory track and the current proposal, if any."""

    inventory_record_id: int
    path: str
    current_title: str | None
    disc: int | None
    track: int | None
    size_bytes: int
    modified_time_ns: int
    proposal: ReviewQueueItem | None
    proposed_album: str | None
    proposed_album_artist: str | None
    proposed_date: str | None
    release_group_id: str | None
    release_track: int | None
    release_disc: int | None
    state: Literal["ready", "approved", "separate", "no_proposal"]
    reasons: tuple[str, ...] = ()
    fields: tuple[AlbumReviewField, ...] = ()
    held: bool = False
    current_artwork_count: int = 0


@dataclass(frozen=True, slots=True)
class AlbumReview:
    """A complete current view of one bounded album, including its exceptions."""

    album: str
    album_artist: str | None
    folder: str
    tracks: tuple[AlbumReviewTrack, ...]


def inspect_album(session: Session, path: Path) -> AlbumReview:
    """Read only this album's indexed inventory range and its current Review projections."""
    model = InventoryRecordModel
    anchor = session.scalar(select(model).where(model.normalized_path == normalize_path(path)))
    if anchor is None or anchor.status == "unavailable":
        raise ValueError("Choose an available Library track to review its album.")
    if not anchor.album or not cohort_tag_key(anchor.album):
        raise ValueError("This track has no current album tag. Review it on its own.")
    folder = Path(album_folder(anchor.path))
    records = _album_tracks(session, folder, anchor)
    ids = tuple(record.id for record in records)
    decode_held_ids = current_damaged_ids_in(session, ids)
    proposals = {
        item.inventory_record_id: item
        for item in IdentificationReviewRepository(session).list_queue_for_inventory(ids)
    }
    held_ids = set(
        session.scalars(select(model.id).where(model.id.in_(ids), active_intent_exists(model.id)))
    )
    # 0.8.61 (part repair-on-apply): a damaged track is held only when Apply would skip it (When
    # an approved file is damaged); a track the repairs can fix joins the album and is repaired
    # first, after the album's confirmation.
    saved = UserSettingsRepository(session).load()
    damage_mode = saved.approved_damage_handling
    # 0.8.63: whether Apply converts a Layer II file first (and may: Convert to a real MP3).
    layer_ii_modes = (saved.approved_layer_ii_handling, saved.mp2_in_mp3_container)
    candidates = {
        candidate.id: candidate
        for candidate in session.scalars(
            select(IdentificationCandidateModel).where(
                IdentificationCandidateModel.id.in_(
                    [item.top_candidate_id for item in proposals.values()]
                )
            )
        )
    }
    tracks = tuple(
        _album_track(
            record,
            item,
            candidates.get(item.top_candidate_id) if item is not None else None,
            held=record.id in held_ids,
            decode_damaged=record.id in decode_held_ids,
            damage_mode=damage_mode,
            layer_ii_modes=layer_ii_modes,
        )
        for record in records
        for item in (proposals.get(record.id),)
    )
    return AlbumReview(
        anchor.album,
        anchor.album_artist or anchor.artist,
        str(folder),
        _separate_disagreement(tracks),
    )


def _album_tracks(
    session: Session, folder: Path, anchor: InventoryRecordModel
) -> list[InventoryRecordModel]:
    model = InventoryRecordModel
    folder_key = normalize_path(folder)
    prefix = folder_key.rstrip("\\/") + os.sep
    upper = prefix[:-1] + chr(ord(os.sep) + 1)
    relative = func.substr(model.normalized_path, len(prefix) + 1)
    separator_count = func.length(relative) - func.length(func.replace(relative, os.sep, ""))
    key = _tag_key(anchor.album, anchor.album_artist, anchor.artist)
    ids = []
    rows = session.execute(
        select(model.id, model.path, model.album, model.album_artist, model.artist)
        .where(
            model.normalized_path >= prefix,
            model.normalized_path < upper,
            model.album.is_not(None),
            separator_count <= 1,
            *scope_expressions(companion_filter(session, anchor.path, folder)),
        )
        .order_by(model.normalized_path),
        execution_options={"yield_per": MAX_ALBUM_TRACKS},
    )
    for record_id, path, album, album_artist, artist in rows:
        if _tag_key(album, album_artist, artist) != key:
            continue
        if normalize_path(Path(album_folder(path))) != folder_key:
            continue
        ids.append(record_id)
        if len(ids) > MAX_ALBUM_TRACKS:
            raise ValueError("This album has more than 256 tracks. Review its tracks individually.")
    if anchor.id not in ids:
        raise ValueError("This track is outside the current album scope.")
    records = session.scalars(select(model).where(model.id.in_(ids)))
    return sorted(
        records,
        key=lambda row: (row.disc_number or 1, row.track_number or 0, row.normalized_path),
    )


def _tag_key(album: str | None, album_artist: str | None, artist: str | None) -> tuple[str, str]:
    return cohort_tag_key(album), cohort_tag_key(album_artist) or cohort_tag_key(artist)


def _album_track(
    record: InventoryRecordModel,
    item: ReviewQueueItem | None,
    candidate: IdentificationCandidateModel | None,
    *,
    held: bool,
    decode_damaged: bool,
    damage_mode: str = "repair_first",
    layer_ii_modes: tuple[str, str] = ("leave_out", "convert_to_mp3"),
) -> AlbumReviewTrack:
    reason = _hold_reason(
        record,
        item,
        held=held,
        decode_damaged=decode_damaged,
        damage_mode=damage_mode,
        layer_ii_modes=layer_ii_modes,
    )
    state: Literal["ready", "approved", "separate", "no_proposal"]
    if reason:
        state = "separate"
    elif item is None or item.candidate_status == "applied":
        state = "no_proposal"
    else:
        state = "approved" if item.review_state == ReviewState.APPROVED.value else "ready"
    proposed_album = (item.proposed_album if item is not None else None) or record.album
    proposed_artist = candidate.album_artist if candidate is not None else None
    if not proposed_artist:
        proposed_artist = (
            item.proposed_artist
            if item is not None and cohort_tag_key(proposed_album) != cohort_tag_key(record.album)
            else (record.album_artist or record.artist)
        )
    return AlbumReviewTrack(
        inventory_record_id=record.id,
        path=record.path,
        current_title=record.title,
        disc=record.disc_number,
        track=record.track_number,
        size_bytes=record.size_bytes,
        modified_time_ns=record.modified_time_ns,
        proposal=item,
        proposed_album=proposed_album,
        proposed_album_artist=proposed_artist,
        proposed_date=(item.proposed_date if item is not None else None) or record.date,
        release_group_id=candidate.release_group_id if candidate is not None else None,
        release_track=candidate.release_track_number if candidate is not None else None,
        release_disc=candidate.release_disc_number if candidate is not None else None,
        state=state,
        reasons=(reason,) if reason else (),
        fields=_comparison_fields(record, item, candidate, proposed_artist),
        held=reason is not None,
        current_artwork_count=record.artwork_count,
    )


def _comparison_fields(
    record: InventoryRecordModel,
    item: ReviewQueueItem | None,
    candidate: IdentificationCandidateModel | None,
    proposed_album_artist: str | None,
) -> tuple[AlbumReviewField, ...]:
    pending = item if item is not None and item.candidate_status != "applied" else None
    candidate = candidate if pending is not None else None
    current_year = record.date or (str(record.year) if record.year is not None else None)
    proposed = (
        {
            name: getattr(pending, f"proposed_{name}")
            for name in (
                "title",
                "artist",
                "album",
                "date",
                "genre",
                "composer",
                "producer",
                "publisher",
            )
        }
        if pending is not None
        else {}
    )
    offered_album = proposed.get("album")
    album_changed = bool(offered_album) and cohort_tag_key(offered_album) != cohort_tag_key(
        record.album
    )
    matching_release_artist = (
        candidate is not None
        and bool(candidate.album_artist)
        and cohort_tag_key(candidate.album) == cohort_tag_key(offered_album)
    )
    proposed["album_artist"] = (
        proposed_album_artist
        if candidate is not None and (album_changed or matching_release_artist)
        else None
    )
    proposed["track"] = (
        _number(candidate.release_track_number, candidate.release_track_total)
        if candidate is not None
        else None
    )
    proposed["disc"] = (
        _number(candidate.release_disc_number, candidate.release_disc_total)
        if candidate is not None
        else None
    )
    current = {
        "title": record.title,
        "artist": record.artist,
        "album": record.album,
        "album_artist": record.album_artist,
        "track": _number(record.track_number, record.track_total),
        "disc": _number(record.disc_number, record.disc_total),
        "date": current_year,
        "genre": record.genre,
        "composer": record.composer,
        "producer": record.producer,
        "publisher": record.publisher,
    }
    kept = set(pending.field_policy_kept) if pending is not None else set()
    return tuple(
        AlbumReviewField(
            name,
            value,
            value if name in kept and proposed.get(name) is not None else proposed.get(name),
        )
        for name, value in current.items()
    )


def _number(number: int | None, total: int | None) -> str | None:
    if number is None:
        return None
    return f"{number} / {total}" if total is not None else str(number)


def _hold_reason(
    record: InventoryRecordModel,
    item: ReviewQueueItem | None,
    *,
    held: bool,
    decode_damaged: bool,
    damage_mode: str = "repair_first",
    layer_ii_modes: tuple[str, str] = ("leave_out", "convert_to_mp3"),
) -> str | None:
    if record.status in {"unavailable", "missing", "error"}:
        return "The file is unavailable."
    if held:
        return "A saved reviewer decision holds this track."
    if decode_damaged:
        return "The full audio decode found damage."
    if item is not None and (
        # 0.8.63: an outdated saved verdict holds nothing; Apply judges it again in memory.
        skip := stored_skip_reason(*effective_verdict(record), damage_mode)
    ):
        return skip
    # 0.8.63: MPEG Layer II under an .mp3 name joins the album only when Apply converts it first
    # (When an approved file is MPEG Layer II under .mp3).
    if item is not None and (
        layer_ii := layer_ii_hold_reason(
            record.audio_integrity_findings,
            layer_ii_mode=layer_ii_modes[0],
            container_mode=layer_ii_modes[1],
        )
    ):
        return layer_ii
    if record.metadata_state != MetadataState.READ.value:
        return "The file's current tags could not be read."
    if item is None or item.candidate_status == "applied":
        return None
    # 0.8.62: Album mode never approves a plugin's proposal with the others.
    if item.review_state == ReviewState.REQUIRED and (warnings := approval_warnings(item)):
        return " ".join(warnings)
    if is_plugin_provider(item.provider):
        return "A plugin proposed this change. Review it on its own."
    if item.field_policy_hold:
        return item.field_policy_hold
    if item.effective_change_state == "no_changes" and item.review_state == ReviewState.REQUIRED:
        return "No tag changes are proposed. Review any filename or artwork change individually."
    if proposal_has_filename_identity_conflict(item):
        return "The file name and the proposed recording disagree."
    if proposal_requires_original_album_recheck(
        item.proposed_album, item.reason, provider=item.provider
    ):
        return "The proposed album needs another check."
    return None


def _separate_disagreement(tracks: tuple[AlbumReviewTrack, ...]) -> tuple[AlbumReviewTrack, ...]:
    included = tuple(track for track in tracks if track.state in {"ready", "approved"})
    findings: dict[int, list[str]] = defaultdict(list)
    comparisons: tuple[tuple[Callable[[AlbumReviewTrack], str | None], str], ...] = (
        (lambda track: track.proposed_album, "The proposed album differs from the other tracks."),
        (
            lambda track: track.proposed_album_artist,
            "The proposed album artist differs from the other tracks.",
        ),
        (
            lambda track: track.proposed_date,
            "The proposed release date differs from the other tracks.",
        ),
        (
            lambda track: track.release_group_id,
            "The proposals identify different release groups for this album.",
        ),
    )
    for value_of, reason in comparisons:
        values = [
            (track.inventory_record_id, cohort_tag_key(value_of(track))) for track in included
        ]
        votes = Counter(value for _, value in values if value)
        if len(votes) <= 1:
            continue
        majority, count = votes.most_common(1)[0]
        for record_id, value in values:
            if value and (value != majority or count * 2 <= votes.total()):
                findings[record_id].append(reason)

    positions: dict[tuple[int, int], list[int]] = defaultdict(list)
    for track in included:
        if track.release_track and not findings.get(track.inventory_record_id):
            positions[(track.release_disc or 1, track.release_track)].append(
                track.inventory_record_id
            )
    for (disc, number), members in positions.items():
        if len(members) > 1:
            for record_id in members:
                findings[record_id].append(
                    f"More than one proposal names disc {disc}, track {number}."
                )
    return tuple(
        replace(track, state="separate", reasons=tuple(findings[track.inventory_record_id]))
        if track.inventory_record_id in findings
        else track
        for track in tracks
    )
