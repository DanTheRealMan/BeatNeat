"""Read the completeness of an exact chosen album edition using cached tracklists."""

from __future__ import annotations

import csv
import io
import json
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from itertools import batched
from pathlib import PureWindowsPath
from typing import TYPE_CHECKING, Any, Final, Literal

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from beatneat.application.album_index import AlbumIndex, read_album_index
from beatneat.db.engine import SessionFactory
from beatneat.db.models import (
    IdentificationCandidateModel,
    InventoryRecordModel,
    ProviderCacheEntryModel,
)
from beatneat.domain.album_title import album_title_key
from beatneat.domain.pipeline import ReviewState

if TYPE_CHECKING:
    from beatneat.providers.musicbrainz_tracklists import ReleaseTrack, ReleaseTracklist

type CompletenessStatus = Literal["complete", "incomplete", "unknown"]
STATUSES: Final[tuple[CompletenessStatus, ...]] = ("complete", "incomplete", "unknown")
INCOMPLETE_FILTER: Final = "incomplete"
_BATCH: Final = 400
_MAX_LIMIT: Final = 500
_CSV_FIELDS: Final = (
    "album",
    "album_artist",
    "status",
    "release_id",
    "present",
    "expected",
    "missing_tracks",
    "missing_discs",
    "extra_tracks",
    "split_folders",
)


@dataclass(frozen=True, slots=True)
class LocalTrack:
    path: str
    disc: int | None
    track: int | None
    title: str | None


@dataclass(frozen=True, slots=True)
class _Choice:
    release_id: str
    disc: int | None
    track: int | None
    recording_id: str | None


@dataclass(frozen=True, slots=True)
class AlbumCompleteness:
    release_id: str
    present: int
    expected: int
    missing: tuple[ReleaseTrack, ...]
    missing_discs: tuple[int, ...]
    extra: tuple[LocalTrack, ...]
    folders: int

    @property
    def status(self) -> CompletenessStatus:
        return "incomplete" if self.missing else "complete"

    @property
    def label(self) -> str:
        return f"{self.present:,} of {self.expected:,}"

    def document(self) -> dict[str, Any]:
        return {
            "release_id": self.release_id,
            "status": self.status,
            "present": self.present,
            "expected": self.expected,
            "missing_tracks": [
                {"disc": track.disc, "track": track.position, "title": track.title}
                for track in self.missing
            ],
            "missing_discs": list(self.missing_discs),
            "extra_tracks": [asdict(track) for track in self.extra],
            "split_folders": self.folders > 1,
        }


def _choices(session: Session, index: AlbumIndex) -> dict[str, dict[int, _Choice]]:
    candidate, record = IdentificationCandidateModel, InventoryRecordModel
    approved = candidate.status == "selected"
    rows = session.execute(
        select(
            candidate.inventory_record_id,
            candidate.provider_release_id,
            candidate.release_disc_number,
            candidate.release_track_number,
            candidate.provider_recording_id,
            candidate.album,
        )
        .join(record, record.id == candidate.inventory_record_id)
        .where(
            candidate.status.in_(("applied", "selected")),
            or_(
                candidate.status == "applied",
                and_(
                    approved,
                    record.review_state == ReviewState.APPROVED.value,
                    candidate.identification_run_id.is_not_distinct_from(
                        record.current_identification_run_id
                    ),
                ),
            ),
        )
        .order_by(
            candidate.inventory_record_id,
            approved.desc(),
            candidate.retrieved_at.desc(),
            candidate.id.desc(),
        )
    )
    record_keys: dict[int, str] | None = None
    choices: dict[str, dict[int, _Choice]] = defaultdict(dict)
    previous: int | None = None
    for record_id, release_id, disc, track, recording_id, album in rows:
        if record_id == previous:
            continue
        previous = record_id
        if release_id is None:
            continue
        if record_keys is None:
            record_keys = index.record_map()
        key = record_keys.get(record_id)
        if key is not None and _same_name(album, index.by_key[key].title):
            choices[key][record_id] = _Choice(release_id.casefold(), disc, track, recording_id)
    return choices


def _same_name(candidate: str | None, album: str) -> bool:
    return bool(candidate) and " ".join((candidate or "").split()).casefold() == album.casefold()


def _cached_tracklists(
    session: Session, ids: set[str], *, mirror_url: str | None
) -> dict[str, ReleaseTracklist]:
    from beatneat.providers.musicbrainz import musicbrainz_web_service_base
    from beatneat.providers.musicbrainz_tracklists import release_tracklist_cache_key

    bases = dict.fromkeys(
        (musicbrainz_web_service_base(mirror_url), musicbrainz_web_service_base(None))
    )
    provider_cache = ProviderCacheEntryModel
    found: dict[str, ReleaseTracklist] = {}
    now = datetime.now(UTC)
    for base in bases:
        keys = {
            key: release_id
            for release_id in sorted(ids - found.keys())
            if (key := release_tracklist_cache_key(base, release_id)) is not None
        }
        for batch in batched(keys, _BATCH):
            rows = session.execute(
                select(provider_cache.cache_key, provider_cache.payload).where(
                    provider_cache.provider == "musicbrainz",
                    provider_cache.cache_key.in_(batch),
                    or_(provider_cache.expires_at.is_(None), provider_cache.expires_at > now),
                )
            )
            for key, payload in rows:
                release = _complete_tracklist(payload, keys[key])
                if release is not None:
                    found[release.release_id] = release
    return found


def _complete_tracklist(payload: str, release_id: str) -> ReleaseTracklist | None:
    try:
        document = json.loads(payload)
    except (TypeError, ValueError):
        return None
    return complete_tracklist(document, release_id)


def complete_tracklist(document: object, release_id: str) -> ReleaseTracklist | None:
    """Require the exact release and a distinct parsed position for every track."""
    from beatneat.providers.musicbrainz_tracklists import parse_tracklist

    if not isinstance(document, dict) or document.get("id") != release_id:
        return None
    media = document.get("media")
    if not isinstance(media, list) or not media:
        return None
    raw_count = 0
    for medium in media:
        tracks = medium.get("tracks") if isinstance(medium, dict) else None
        if not isinstance(tracks, list) or not tracks:
            return None
        raw_count += len(tracks)
    release = parse_tracklist(document)
    if release is None or len(release.tracks) != raw_count:
        return None
    positions = {(track.disc, track.position) for track in release.tracks}
    if len(positions) != raw_count or any(disc < 1 or track < 1 for disc, track in positions):
        return None
    return release


def _compare(
    release: ReleaseTracklist,
    local: Sequence[tuple[int, LocalTrack]],
    choices: Mapping[int, _Choice],
) -> AlbumCompleteness:
    expected = {(item.disc, item.position): item for item in release.tracks}
    discs = {disc for disc, _ in expected}
    default_disc = next(iter(discs)) if len(discs) == 1 else None
    by_title: dict[str, list[tuple[int, int]]] = defaultdict(list)
    by_recording: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for position, item in expected.items():
        if key := album_title_key(item.title):
            by_title[key].append(position)
        if item.recording_id:
            by_recording[item.recording_id].append(position)
    matched: set[tuple[int, int]] = set()
    unmatched: list[LocalTrack] = []
    for record_id, track in sorted(local, key=lambda item: item[0] not in choices):
        chosen = choices.get(record_id)
        candidate_position = None
        if chosen is not None:
            disc = chosen.disc if chosen.disc is not None else default_disc
            if disc is not None and chosen.track is not None:
                position = (disc, chosen.track)
                found = expected.get(position)
                if found is not None and (
                    not chosen.recording_id
                    or not found.recording_id
                    or chosen.recording_id == found.recording_id
                ):
                    candidate_position = position
            if candidate_position is None and chosen.recording_id:
                possible = by_recording.get(chosen.recording_id, [])
                if len(possible) == 1:
                    candidate_position = possible[0]
        if candidate_position is None:
            matching = [
                position
                for position in by_title.get(album_title_key(track.title), [])
                if (track.disc is None or track.disc == position[0])
                and (track.track is None or track.track == position[1])
            ]
            if len(matching) == 1:
                candidate_position = matching[0]
        if candidate_position is None or candidate_position in matched:
            unmatched.append(track)
        else:
            matched.add(candidate_position)
    return AlbumCompleteness(
        release.release_id,
        len(matched),
        len(expected),
        tuple(expected[position] for position in sorted(expected.keys() - matched)),
        tuple(sorted(discs - {disc for disc, _ in matched})),
        tuple(unmatched),
        len({PureWindowsPath(track.path).parent for _, track in local}),
    )


def read_album_completeness(
    factory: SessionFactory, index: AlbumIndex, *, mirror_url: str | None = None
) -> dict[str, AlbumCompleteness]:
    """Read only albums with an unambiguous choice and a present, fresh exact tracklist."""

    with factory() as session:
        choices = _choices(session, index)
        editions = {
            key: next(iter(ids))
            for key, entries in choices.items()
            if len(ids := {choice.release_id for choice in entries.values()}) == 1
        }
        releases = _cached_tracklists(session, set(editions.values()), mirror_url=mirror_url)
        known = {key: releases[edition] for key, edition in editions.items() if edition in releases}
        if not known:
            return {}
        record = InventoryRecordModel
        record_keys = {
            record_id: key for key in known for record_id in index.by_key[key].record_ids
        }
        local: dict[str, list[tuple[int, LocalTrack]]] = defaultdict(list)
        statement = select(
            record.id, record.path, record.disc_number, record.track_number, record.title
        )
        for batch in batched(record_keys, _BATCH):
            for record_id, path, disc, track, title in session.execute(
                statement.where(record.id.in_(batch)).order_by(record.id)
            ):
                local[record_keys[record_id]].append(
                    (record_id, LocalTrack(path, disc, track, title))
                )
    return {key: _compare(release, local[key], choices[key]) for key, release in known.items()}


def audit_album_completeness(
    factory: SessionFactory,
    *,
    status: str,
    limit: int,
    offset: int,
    csv_output: bool,
    mirror_url: str | None = None,
) -> dict[str, Any]:
    if status not in (*STATUSES, "all"):
        raise ValueError("status must be incomplete, complete, unknown or all.")
    if not 1 <= limit <= _MAX_LIMIT or offset < 0:
        raise ValueError(f"limit must be 1 to {_MAX_LIMIT} and offset must be non-negative.")
    index = read_album_index(factory)
    known = read_album_completeness(factory, index, mirror_url=mirror_url)
    counts = Counter(item.status for item in known.values())
    counts["unknown"] = len(index.albums) - len(known)
    filtered = [
        entry
        for entry in index.albums
        if status == "all"
        or status == (known[entry.key].status if entry.key in known else "unknown")
    ]
    albums = [
        {
            "key": entry.key,
            "album": entry.title,
            "album_artist": entry.owner,
            **(
                known[entry.key].document()
                if entry.key in known
                else {
                    "status": "unknown",
                    "release_id": None,
                    "present": None,
                    "expected": None,
                    "missing_tracks": [],
                    "missing_discs": [],
                    "extra_tracks": [],
                    "split_folders": None,
                }
            ),
        }
        for entry in filtered[offset : offset + limit]
    ]
    result: dict[str, Any] = {
        "status": status,
        "albums": albums,
        "total": len(filtered),
        "count": len(albums),
        "counts": {value: counts[value] for value in STATUSES},
        "limit": limit,
        "offset": offset,
    }
    if csv_output:
        result["csv"] = completeness_csv(albums)
    return result


def completeness_csv(albums: Sequence[Mapping[str, Any]]) -> str:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, _CSV_FIELDS)
    writer.writeheader()
    writer.writerows({field: _csv_cell(album[field]) for field in _CSV_FIELDS} for album in albums)
    return output.getvalue()


def _csv_cell(value: Any) -> Any:
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value
