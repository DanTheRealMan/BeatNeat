"""Select exact Discogs release proofs from the inventory's current review context."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import case, or_, select
from sqlalchemy.orm import Session

from beatneat.application.exact_edition import DISCOGS_SOURCE_NAME, EXACT_SOURCE_EDITION
from beatneat.application.genre_hierarchy_audit import complete_stored_genres
from beatneat.db.inventory_scope import normalize_path, scope_expressions
from beatneat.db.models import (
    CandidateEvidenceModel,
    IdentificationCandidateModel,
    InventoryRecordModel,
    ReviewDecisionModel,
)
from beatneat.domain.genre_hierarchy import GenreHierarchy
from beatneat.domain.genre_policy import GenrePolicy, genre_key
from beatneat.domain.genre_values import writable_genres_refusal
from beatneat.domain.library import InventoryFilter

_RELEASE_URL = re.compile(r"https://www[.]discogs[.]com/release/([1-9][0-9]{0,17})")
_BATCH = 900


def discogs_release_id(url: str | None) -> int | None:
    """The release ID of an exact Discogs release link, or ``None`` for any other link."""

    match = None if url is None else _RELEASE_URL.fullmatch(url)
    return None if match is None else int(match.group(1))


@dataclass(frozen=True, slots=True)
class DiscogsStyleEdition:
    release_id: int
    candidate_id: str
    evidence_id: int
    source_url: str
    retrieved_at: datetime


def exact_discogs_style_editions(
    session: Session, record_ids: Sequence[int]
) -> dict[int, tuple[DiscogsStyleEdition, ...]]:
    """Read exact, current release proofs, leaving competing release IDs visible for review."""
    candidate, evidence = IdentificationCandidateModel, CandidateEvidenceModel
    inventory, decision = InventoryRecordModel, ReviewDecisionModel
    latest_approval = (
        select(case((decision.decision == "approved", decision.candidate_id)))
        .where(decision.inventory_record_id == inventory.id)
        .order_by(decision.sequence.desc())
        .limit(1)
        .correlate(inventory)
        .scalar_subquery()
    )
    statement = (
        select(inventory.id, candidate.id, evidence.id, evidence.source_url, evidence.retrieved_at)
        .join(candidate, candidate.inventory_record_id == inventory.id)
        .join(evidence, evidence.candidate_id == candidate.id)
        .where(
            inventory.status == "ok",
            candidate.status != "rejected",
            or_(
                candidate.status == "applied",
                candidate.id == latest_approval,
                candidate.identification_run_id == inventory.current_identification_run_id,
            ),
            evidence.kind == EXACT_SOURCE_EDITION,
            evidence.source == DISCOGS_SOURCE_NAME,
            evidence.supports.is_(True),
        )
        .order_by(inventory.id, evidence.id)
    )
    found: dict[int, list[DiscogsStyleEdition]] = {}
    ordered_ids = sorted(set(record_ids))
    for start in range(0, len(ordered_ids), _BATCH):
        batch = ordered_ids[start : start + _BATCH]
        for record_id, candidate_id, evidence_id, url, retrieved_at in session.execute(
            statement.where(inventory.id.in_(batch))
        ):
            if url is not None and (release_id := discogs_release_id(url)) is not None:
                found.setdefault(record_id, []).append(
                    DiscogsStyleEdition(release_id, candidate_id, evidence_id, url, retrieved_at)
                )
    return {record_id: tuple(proofs) for record_id, proofs in found.items()}


@dataclass(frozen=True, slots=True)
class ReviewedStyleName:
    style: str
    genre: str | None
    note: str


def review_style_names(
    styles: tuple[str, ...],
    current: tuple[str, ...] | None,
    hierarchy: GenreHierarchy,
    policy: GenrePolicy,
    *,
    album: str | None,
    title: str | None,
) -> tuple[ReviewedStyleName, ...]:
    """Offer a bundled name only when appending it preserves the rules and existing list."""
    names = current or ()
    seen = {genre_key(value) for value in names}
    offers: list[ReviewedStyleName] = []
    for style in styles:
        canonical = hierarchy.canonical_name(policy.merged(style) or style)
        if policy.is_junk(style) or canonical is None:
            note = "No usable MusicBrainz genre matches this style."
        elif current is None:
            note = "Read every genre for this track before adding a genre."
        elif genre_key(canonical) in seen:
            note = "This genre is already present or offered."
        elif (
            policy.is_content_label(canonical)
            or policy.is_descriptor(canonical)
            or any(policy.is_content_label(value) for value in names)
            or (policy.values == "single" and bool(names))
            or (bool(names) and writable_genres_refusal((*names, canonical)) is not None)
            or policy.classify_genres((*names, canonical), album=album, title=title).changes
        ):
            note = "The current genre rules hold this style for reference."
        else:
            offers.append(
                ReviewedStyleName(style, canonical, "Matches a bundled MusicBrainz genre.")
            )
            seen.add(genre_key(canonical))
            continue
        offers.append(ReviewedStyleName(style, None, note))
    return tuple(offers)


@dataclass(frozen=True, slots=True)
class StyleTrack:
    record_id: int
    path: str
    size_bytes: int
    modified_time_ns: int
    title: str | None
    artist: str | None
    album_artist: str | None
    album: str | None
    duration: float | None
    genres: tuple[str, ...] | None


def style_track(session: Session, path: Path, scope: InventoryFilter) -> StyleTrack | None:
    """Read only the inventory facts needed for a selected track's styles."""
    track = InventoryRecordModel
    row = session.execute(
        select(
            track.id,
            track.path,
            track.size_bytes,
            track.modified_time_ns,
            track.title,
            track.artist,
            track.album_artist,
            track.album,
            track.duration_seconds,
            track.genres,
        ).where(
            track.normalized_path == normalize_path(path),
            track.status == "ok",
            *scope_expressions(scope, track),
        )
    ).one_or_none()
    if row is None:
        return None
    record_id, file_path, size, modified, title, artist, album_artist, album, duration, document = (
        row
    )
    return StyleTrack(
        record_id,
        file_path,
        size,
        modified,
        title,
        artist,
        album_artist,
        album,
        duration,
        complete_stored_genres(document),
    )


@dataclass(frozen=True, slots=True)
class StyleReview:
    track: StyleTrack
    message: str
    release_id: int | None = None
    release_url: str | None = None
    proof_ids: tuple[int, ...] = ()
    retrieved_at: datetime | None = None
    styles: tuple[ReviewedStyleName, ...] = ()
